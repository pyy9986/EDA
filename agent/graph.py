"""LangGraph StateGraph orchestration for autonomous RTL optimization."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from agent import eda, llm_client, prompts, report
from agent.state import OptState


def _log(msg: str) -> None:
    print(f"[agent] {msg}", flush=True)


def analyze_node(state: OptState) -> dict[str, Any]:
    """Node 1: Synthesize baseline RTL, extract compact circuit profile, initialize Best-so-far."""
    baseline_path = os.path.abspath(state["baseline_path"])
    top = state.get("top") or eda.detect_top(baseline_path)
    if not top:
        raise RuntimeError(f"无法自动探测顶层模块名: {baseline_path}")

    baseline_rtl = open(baseline_path, encoding="utf-8", errors="replace").read()
    work_dir = os.path.abspath(state["work_dir"])
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(os.path.abspath(state["outdir"]), exist_ok=True)

    _log(f"[{state.get('case_name', top)}] Analyze baseline ({top}) ...")
    prof = eda.synthesize_and_profile(
        baseline_path,
        top,
        work_dir,
        tag="baseline",
        timeout=int(state.get("eda_timeout", 120)),
    )
    if not prof["ok"]:
        raise RuntimeError(f"基线 RTL 综合失败: {prof['error']}")

    tb_file = state.get("tb_file", "")
    equiv_mode = state.get("equiv_tb_mode", "file")
    if equiv_mode == "file" and not tb_file:
        tb_file = eda.resolve_tb_file(baseline_path)

    _log(
        f"[{state.get('case_name', top)}] Baseline: type={prof['circuit_type']}, "
        f"area={prof['area']:.3f}, ltp={prof['depth']}"
    )

    return {
        "top": top,
        "tb_file": tb_file,
        "baseline_rtl": baseline_rtl,
        "circuit_type": prof["circuit_type"],
        "base_area": prof["area"],
        "base_seq_area": prof["seq_area"],
        "base_depth": prof["depth"],
        "base_summary": prof["summary"],
        "round_idx": 1,
        "repair_idx": 0,
        "action_mode": "init",
        "best_rtl": baseline_rtl,
        "best_area": prof["area"],
        "best_depth": prof["depth"],
        "best_summary": prof["summary"],
        "best_round": 0,
        "best_equiv": "BASELINE",
        "accepted": False,
        "no_improve_streak": 0,
        "history": [],
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "llm_calls": 0,
        "start_time": state.get("start_time") or time.time(),
        "stop_reason": "",
    }


def optimize_node(state: OptState) -> dict[str, Any]:
    """Node 2: Build scenario-specific prompt, invoke LLM, account tokens, extract Verilog."""
    mode = state.get("action_mode", "init")
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    case_name = state.get("case_name", state.get("top", ""))

    if mode == "repair":
        prompt = prompts.build_repair_prompt(state)
    elif mode == "refine":
        prompt = prompts.build_refine_prompt(state)
    else:
        prompt = prompts.build_init_prompt(state)

    cfg = llm_client.resolve_llm_config(
        env_file=state.get("env_file", ".env"),
        backend=state.get("backend", ""),
        mock_mode=state.get("mock_mode", ""),
    )

    tag = f"r{r_idx}_fix{rep_idx}"
    _log(f"[{case_name}] Optimize {tag} (mode={mode}, model={cfg.get('model') or '-'}) ...")

    try:
        resp = llm_client.call_llm_with_usage(
            prompt=prompt,
            cfg=cfg,
            temperature=float(state.get("temperature", 0.2)),
            timeout=int(state.get("llm_timeout", 300)),
            mock_mode=state.get("mock_mode", ""),
            mock_ctx={
                "top": state.get("top", ""),
                "baseline_rtl": state.get("baseline_rtl", ""),
                "round_idx": r_idx,
                "repair_idx": rep_idx,
                "action_mode": mode,
            },
        )
    except Exception as e:  # noqa: BLE001
        _log(f"[{case_name}] LLM error on {tag}: {e}")
        return {
            "last_prompt": prompt,
            "last_raw_response": "",
            "candidate_ok": False,
            "fail_stage": "llm_error",
            "last_error": str(e),
            "stop_reason": f"llm_error: {str(e)[:120]}",
        }

    raw_text = resp["content"]
    raw_path = os.path.join(state["work_dir"], f"{tag}_raw.md")
    with open(raw_path, "w", encoding="utf-8") as fh:
        fh.write(raw_text)

    new_p = int(state.get("prompt_tokens", 0)) + int(resp["prompt_tokens"])
    new_c = int(state.get("completion_tokens", 0)) + int(resp["completion_tokens"])
    new_t = int(state.get("total_tokens", 0)) + int(resp["total_tokens"])
    new_calls = int(state.get("llm_calls", 0)) + 1

    ok, code, err_msg = llm_client.extract_verilog_safe(raw_text, state.get("top", ""))
    cand_path = os.path.join(state["work_dir"], f"{tag}_cand.v")
    if ok:
        with open(cand_path, "w", encoding="utf-8") as fh:
            fh.write(code.rstrip() + "\n")
    else:
        _log(f"[{case_name}] Extract failed on {tag}: {err_msg}")

    # Store last call's token delta inside state via a transient field or compute from total
    return {
        "model_name": resp.get("model") or state.get("model_name") or cfg.get("model") or "-",
        "last_prompt": prompt,
        "last_raw_response": raw_text,
        "candidate_rtl": code if ok else "",
        "candidate_path": cand_path if ok else "",
        "candidate_ok": ok,
        "fail_stage": "" if ok else "extract",
        "last_error": "" if ok else err_msg,
        "prompt_tokens": new_p,
        "completion_tokens": new_c,
        "total_tokens": new_t,
        "llm_calls": new_calls,
    }


def verify_node(state: OptState) -> dict[str, Any]:
    """Node 3: Run Yosys synthesis check and equivalence verification on the candidate RTL."""
    case_name = state.get("case_name", state.get("top", ""))
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    mode = state.get("action_mode", "init")
    max_repairs = int(state.get("max_repairs", 2))
    max_tokens = int(state.get("max_total_tokens", 30000))
    history = list(state.get("history", []))
    tag = f"r{r_idx}_fix{rep_idx}"

    # Token spent since previous history entry (approximate per-attempt delta)
    prev_tok = sum(int(h.get("tokens", 0)) for h in history)
    call_tok = max(0, int(state.get("total_tokens", 0)) - prev_tok)

    def _fail_update(stage: str, status_label: str, err: str, area=None, depth=None) -> dict[str, Any]:
        short_note = err.splitlines()[0][:120] if err else status_label
        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": mode,
            "area": area,
            "depth": depth,
            "status": status_label,
            "tokens": call_tok,
            "note": short_note,
        })
        can_repair = (
            stage != "llm_error"
            and rep_idx < max_repairs
            and int(state.get("total_tokens", 0)) < max_tokens
        )
        upd: dict[str, Any] = {
            "candidate_ok": False,
            "should_repair": can_repair,
            "fail_stage": stage,
            "last_error": err,
            "equiv_status": "FAIL" if stage == "equiv" else "ERROR",
            "history": history,
        }
        if can_repair:
            upd["repair_idx"] = rep_idx + 1
            upd["action_mode"] = "repair"
            _log(f"[{case_name}] {tag} {status_label} -> retry repair #{rep_idx + 1}")
        else:
            _log(f"[{case_name}] {tag} {status_label} (repair budget exhausted)")
        return upd

    # 3.0 Previous LLM / extract failure
    if not state.get("candidate_ok"):
        return _fail_update(
            state.get("fail_stage", "extract"),
            "LLM_ERR" if state.get("fail_stage") == "llm_error" else "EXTRACT_FAIL",
            state.get("last_error", "extract failed"),
        )

    # 3.1 Yosys synthesis + PPA profiling
    prof = eda.synthesize_and_profile(
        state["candidate_path"],
        state["top"],
        state["work_dir"],
        tag=tag,
        timeout=int(state.get("eda_timeout", 120)),
    )
    if not prof["ok"]:
        return _fail_update("synthesis", "SYNTH_FAIL", prof["error"])

    # 3.2 Equivalence verification
    eq_dir = os.path.join(state["work_dir"], f"equiv_{tag}")
    eq = eda.check_equivalence(
        gold_rtl=state["baseline_path"],
        opt_rtl=state["candidate_path"],
        top=state["top"],
        equiv_dir=eq_dir,
        tb_file=state.get("tb_file", ""),
        equiv_tb_mode=state.get("equiv_tb_mode", "file"),
        env_file=state.get("env_file", ".env"),
        timeout=int(state.get("eda_timeout", 120)),
    )
    if not eq["ok"]:
        return _fail_update(
            "equiv",
            f"EQUIV_{eq['status']}",
            eq["summary"],
            area=prof["area"],
            depth=prof["depth"],
        )

    _log(
        f"[{case_name}] {tag} VERIFIED ({eq['status']}): "
        f"area={prof['area']:.3f}, ltp={prof['depth']}"
    )
    return {
        "candidate_ok": True,
        "should_repair": False,
        "fail_stage": "",
        "last_error": "",
        "candidate_area": prof["area"],
        "candidate_seq_area": prof["seq_area"],
        "candidate_depth": prof["depth"],
        "candidate_summary": prof["summary"],
        "equiv_status": eq["status"],
        "equiv_log_path": eq["log_path"],
        "equiv_tb_source": eq["tb_source"],
    }


def route_after_verify(state: OptState) -> Literal["optimize", "evaluate", "report"]:
    """Conditional edge after verify_node."""
    if state.get("fail_stage") == "llm_error":
        return "report"
    if state.get("should_repair"):
        return "optimize"
    return "evaluate"


def evaluate_node(state: OptState) -> dict[str, Any]:
    """Node 4: Update Best-so-far, record trajectory, and decide next round or stop."""
    case_name = state.get("case_name", state.get("top", ""))
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    mode = state.get("action_mode", "init")
    history = list(state.get("history", []))

    best_rtl = state["best_rtl"]
    best_area = float(state["best_area"])
    best_depth = int(state["best_depth"])
    best_summary = state["best_summary"]
    best_round = int(state.get("best_round", 0))
    best_equiv = state.get("best_equiv", "BASELINE")
    accepted = bool(state.get("accepted", False))
    streak = int(state.get("no_improve_streak", 0))

    if state.get("candidate_ok"):
        prev_tok = sum(int(h.get("tokens", 0)) for h in history)
        call_tok = max(0, int(state.get("total_tokens", 0)) - prev_tok)
        cand_area = float(state["candidate_area"])
        cand_depth = int(state["candidate_depth"])
        better, reason = eda.is_better_candidate(
            cand_area=cand_area,
            cand_depth=cand_depth,
            best_area=best_area,
            best_depth=best_depth,
            base_depth=int(state["base_depth"]),
        )
        if better:
            best_rtl = state["candidate_rtl"]
            best_area = cand_area
            best_depth = cand_depth
            best_summary = state["candidate_summary"]
            best_round = r_idx
            best_equiv = state.get("equiv_status", "PASS")
            accepted = True
            streak = 0
            note = f"NEW BEST ({reason})"
            _log(
                f"[{case_name}] Round {r_idx} NEW BEST: "
                f"area={best_area:.3f} (base {state['base_area']:.3f}), ltp={best_depth}"
            )
        else:
            streak += 1
            note = f"kept previous best ({reason})"
            _log(f"[{case_name}] Round {r_idx} no improvement: {reason} (streak={streak})")

        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": mode,
            "area": cand_area,
            "depth": cand_depth,
            "status": state.get("equiv_status", "PASS"),
            "tokens": call_tok,
            "note": note,
        })
    else:
        streak += 1

    max_rounds = int(state.get("max_rounds", 3))
    patience = int(state.get("patience", 2))
    max_tokens = int(state.get("max_total_tokens", 30000))
    total_tokens = int(state.get("total_tokens", 0))

    stop_reason = ""
    if total_tokens >= max_tokens:
        stop_reason = f"token_budget_reached ({total_tokens}>={max_tokens})"
    elif r_idx >= max_rounds:
        stop_reason = f"max_rounds_reached ({max_rounds})"
    elif streak >= patience:
        stop_reason = f"early_stop_no_improve ({streak})"

    upd: dict[str, Any] = {
        "best_rtl": best_rtl,
        "best_area": best_area,
        "best_depth": best_depth,
        "best_summary": best_summary,
        "best_round": best_round,
        "best_equiv": best_equiv,
        "accepted": accepted,
        "no_improve_streak": streak,
        "history": history,
        "stop_reason": stop_reason,
    }
    if not stop_reason:
        upd["round_idx"] = r_idx + 1
        upd["repair_idx"] = 0
        upd["action_mode"] = "refine"
        upd["fail_stage"] = ""
        upd["last_error"] = ""
    return upd


def route_after_evaluate(state: OptState) -> Literal["optimize", "report"]:
    """Conditional edge after evaluate_node."""
    if state.get("stop_reason"):
        return "report"
    return "optimize"


def report_node(state: OptState) -> dict[str, Any]:
    """Node 5: Emit final Best-so-far RTL, Markdown report, and CSV experiment entry."""
    elapsed = time.time() - float(state.get("start_time") or time.time())
    merged = dict(state)
    merged["elapsed_sec"] = elapsed
    if not merged.get("stop_reason"):
        merged["stop_reason"] = "completed"

    final_rtl_path, report_path, report_text = report.write_case_outputs(merged)
    _log(
        f"[{state.get('case_name', state.get('top', ''))}] Done in {elapsed:.2f}s | "
        f"accepted={state.get('accepted')} | "
        f"area {state.get('base_area', 0):.3f}->{state.get('best_area', 0):.3f} | "
        f"ltp {state.get('base_depth', 0)}->{state.get('best_depth', 0)} | "
        f"tokens={state.get('total_tokens', 0)}"
    )
    return {
        "elapsed_sec": elapsed,
        "stop_reason": merged["stop_reason"],
        "final_rtl_path": final_rtl_path,
        "report_path": report_path,
        "report_text": report_text,
    }


def build_graph():
    """Compile and return the 5-node LangGraph StateGraph."""
    builder = StateGraph(OptState)
    builder.add_node("analyze", analyze_node)
    builder.add_node("optimize", optimize_node)
    builder.add_node("verify", verify_node)
    builder.add_node("evaluate", evaluate_node)
    builder.add_node("report", report_node)

    builder.add_edge(START, "analyze")
    builder.add_edge("analyze", "optimize")
    builder.add_edge("optimize", "verify")
    builder.add_conditional_edges(
        "verify",
        route_after_verify,
        {
            "optimize": "optimize",
            "evaluate": "evaluate",
            "report": "report",
        },
    )
    builder.add_conditional_edges(
        "evaluate",
        route_after_evaluate,
        {
            "optimize": "optimize",
            "report": "report",
        },
    )
    builder.add_edge("report", END)
    return builder.compile()


def export_mermaid(out_path: str) -> str:
    """Export the compiled LangGraph diagram in Mermaid syntax."""
    app = build_graph()
    mmd = app.get_graph().draw_mermaid()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(mmd)
    return mmd


def run_single_case(initial_state: OptState) -> OptState:
    """Execute the full LangGraph optimization workflow for one RTL case."""
    app = build_graph()
    max_rounds = int(initial_state.get("max_rounds", 3))
    max_repairs = int(initial_state.get("max_repairs", 2))
    rec_limit = max(50, (max_rounds * (max_repairs + 2)) * 4 + 15)
    return app.invoke(initial_state, config={"recursion_limit": rec_limit})
