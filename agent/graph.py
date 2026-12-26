"""LangGraph StateGraph orchestration for autonomous RTL optimization."""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from agent import classifier, eda, experience, llm_client, local_opt, prompts, report
from agent.state import OptState


_BLOATED_WIRE_RE = re.compile(r"\bwire\s+_\d+_")


def _is_v4_plus(strategy: str) -> bool:
    """Return True for modern guardrailed strategies (`langgraph_v4`, `langgraph_sta`, etc.)."""
    return str(strategy or "") not in ("langgraph_v1", "langgraph_v2", "langgraph_v3")


def _is_bloated_netlist(cand_rtl: str, baseline_rtl: str) -> bool:
    """Detect flattened Yosys gate-level netlists so we don't blow up LLM context."""
    if not cand_rtl:
        return False
    if _BLOATED_WIRE_RE.search(cand_rtl):
        return True
    base_len = len(baseline_rtl or "")
    return len(cand_rtl) > max(4000, int(base_len * 2.2))


def _compact_refine_state(state: OptState) -> tuple[dict[str, Any], str, bool]:
    """Use compact baseline source in LLM prompt when best_rtl is a bloated gate-level netlist."""
    best_rtl = state.get("best_rtl") or ""
    baseline_rtl = state.get("baseline_rtl") or ""
    if _is_bloated_netlist(best_rtl, baseline_rtl):
        prompt_state = dict(state)
        preferred = state.get("compact_best_rtl") or ""
        compact_src = (
            preferred
            if preferred and not _is_bloated_netlist(preferred, baseline_rtl)
            else baseline_rtl
        )
        prompt_state["best_rtl"] = compact_src
        prompt_state["best_summary"] = state.get("base_summary", "")
        hist = list(state.get("history", []))
        hist.append({
            "round": int(state.get("round_idx", 1)),
            "repair": 0,
            "mode": "context_guard",
            "area": state.get("best_area"),
            "depth": state.get("best_depth"),
            "status": "COMPACT_BASE",
            "tokens": 0,
            "note": (
                f"当前最优 ({float(state.get('best_area', 0.0)):.3f}µm², ltp={state.get('best_depth')}) "
                "为门级网表，已回填紧凑源码作为改写起点；新候选必须严格优于该最优指标"
            ),
        })
        prompt_state["history"] = hist
        return prompt_state, compact_src, True
    return dict(state), (best_rtl or baseline_rtl), False


def _struct_digest(rtl: str) -> str:
    no_blk = re.sub(r"/\*.*?\*/", "", rtl or "", flags=re.S)
    no_ln = re.sub(r"//.*", "", no_blk)
    norm = re.sub(r"\s+", " ", no_ln).strip()
    return hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _extract_plan_lesson(raw_response: str) -> str:
    if not raw_response:
        return ""
    pre = raw_response.split("```")[0].split("<<<<<<<")[0].strip()
    lines = [ln.strip("- •*\t ") for ln in pre.splitlines() if ln.strip()]
    return " / ".join(lines[:2])[:150]


def _log(msg: str) -> None:
    print(f"[agent] {msg}", flush=True)


def _env_flag(name: str, default: bool) -> bool:
    """Read an optional ablation switch from the environment."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "off", "no", "")


def _ares_fast_stop_enabled() -> bool:
    """ARES saturation/zero-gain fast stop; opt out with OPTI_ARES_FAST_STOP=0."""
    return _env_flag("OPTI_ARES_FAST_STOP", True)


def _ares_skip_llm_enabled(state: OptState) -> bool:
    """Optional ARES zero-token saturation gate (default False so every case runs LLM)."""
    if "ares_skip_llm" in state and state.get("ares_skip_llm") is not None:
        return bool(state["ares_skip_llm"])
    return _env_flag("OPTI_ARES_SKIP_LLM", False)


def _effective_llm_samples(state: OptState) -> int:
    n = int(state.get("llm_samples") or 1)
    raw = os.environ.get("OPTI_LLM_SAMPLES", "").strip()
    if raw:
        try:
            n = max(n, int(raw))
        except ValueError:
            pass
    return max(1, min(5, n))


def _pending_stall_skill_escalation(state: OptState) -> bool:
    """Keep one R2 slot when on_stall is waiting to inject a library after R1."""
    return (
        str(state.get("skill_mode", "")) == "on_stall"
        and bool(state.get("experience_db"))
        and int(state.get("round_idx", 1)) == 1
        and int(state.get("max_rounds", 1)) > 1
    )


def _compute_unresolved_hints(hints: list[str], win_labels: list[str]) -> list[str]:
    """Drop structural bottleneck hints already resolved by 0-token cross-layer wins."""
    if not hints or not win_labels:
        return list(hints)
    wins = set(win_labels)
    out: list[str] = []
    for h in hints:
        if h == "pipelined_multi_op_add" and ({"preadd-retime", "pipeline-enable-sink"} & wins):
            continue
        if h == "redundant_ctrl_or_wide_reg" and (
            {"src-drop-or-flag", "src-drop-neg-msb", "src-combo"} & wins
        ):
            continue
        if (
            h == "mutex_addsub_zero_check"
            and ({"comm-arith-cse", "zero-sum-detect"} & wins)
            and any(w.startswith("cmp-sub-") or w == "hybrid-cmp-sub" for w in wins)
        ):
            continue
        out.append(h)
    return out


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
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    prof = eda.synthesize_and_profile(
        baseline_path,
        top,
        work_dir,
        tag="baseline",
        timeout=int(state.get("eda_timeout", 120)),
        eval_mode=eval_mode,
        constr_path=constr_path,
    )
    if not prof["ok"]:
        raise RuntimeError(f"基线 RTL 综合失败: {prof['error']}")

    tb_file = state.get("tb_file", "")
    equiv_mode = state.get("equiv_tb_mode", "file")
    if equiv_mode == "file" and not tb_file:
        tb_file = eda.resolve_tb_file(baseline_path)

    cls = classifier.classify_circuit(
        rtl_source=baseline_rtl,
        circuit_type=prof["circuit_type"],
        top_cells=prof.get("all_cells", prof.get("top_cells", [])),
        total_area=prof["area"],
        depth=prof["depth"],
        ltp_steps=prof.get("ltp_steps", []),
    )

    delay_log = f", delay={prof['delay_ps']:.2f}ps" if prof.get("delay_ps") is not None else ""
    _log(
        f"[{state.get('case_name', top)}] Baseline ({eval_mode}): type={prof['circuit_type']}, "
        f"area={prof['area']:.3f} (seq={prof['seq_area']:.2f}){delay_log}, "
        f"ltp={prof['depth']}, tags={cls['tags']}"
    )

    best_rtl = baseline_rtl
    best_area = prof["area"]
    best_seq_area = prof["seq_area"]
    best_depth = prof["depth"]
    best_delay_ps = prof.get("delay_ps")
    best_crit_path = prof.get("crit_path_summary", "")
    best_summary = prof["summary"]
    best_round = 0
    best_equiv = "BASELINE"
    best_equiv_evidence = "BASELINE"
    accepted = False
    history: list[dict[str, Any]] = []
    seen = [_struct_digest(baseline_rtl)]
    model_name = state.get("model_name", "-")
    stop_reason = ""

    local_mode = state.get("local_mode", "none")
    unresolved_hints = list(cls.get("structural_hints") or [])
    if local_mode in ("src", "rtlil", "abc", "full"):
        _log(f"[{state.get('case_name', top)}] Running 0-token local cross-layer opt (mode={local_mode}) ...")
        loc_state = dict(state)
        loc_state["eval_mode"] = eval_mode
        loc_state["score_mode"] = score_mode
        loc_state["constr_path"] = constr_path
        loc = local_opt.run_local_cross_layer(
            state=loc_state,
            base_prof=prof,
            baseline_rtl=baseline_rtl,
            top=top,
            tb_file=tb_file,
            local_mode=local_mode,
        )
        history.extend(loc.get("history", []))
        win_labels = list(loc.get("win_labels") or [])
        unresolved_hints = _compute_unresolved_hints(
            list(cls.get("structural_hints") or []), win_labels
        )
        if loc.get("accepted"):
            best_rtl = loc["rtl"]
            best_area = float(loc["area"])
            best_seq_area = float(loc.get("seq_area", best_seq_area))
            best_depth = int(loc["depth"])
            best_delay_ps = loc.get("delay_ps")
            best_crit_path = loc.get("crit_path_summary", "")
            best_summary = loc["summary"]
            best_round = 0
            best_equiv = loc["equiv"]
            best_equiv_evidence = loc.get("equiv_evidence") or "PASS"
            accepted = True
            seen.append(_struct_digest(best_rtl))
            pct = ((best_area - prof["area"]) / prof["area"] * 100.0) if prof["area"] > 0 else 0.0
            d_str = f", delay={best_delay_ps:.2f}ps" if best_delay_ps is not None else ""
            _log(
                f"[{state.get('case_name', top)}] Local {local_mode} BEST: "
                f"area={best_area:.3f} ({pct:+.2f}%){d_str}, ltp={best_depth} (wins={loc['win_labels']})"
            )
        else:
            _log(f"[{state.get('case_name', top)}] Local {local_mode}: no better candidate found")
        if int(state.get("max_rounds", 3)) <= 0:
            model_name = f"local-{local_mode}"
            stop_reason = f"local_only ({local_mode})"
        elif _ares_skip_llm_enabled(state) and not state.get("mock_mode"):
            area_gain = (prof["area"] - best_area) / prof["area"] if prof["area"] > 0 else 0.0
            if eval_mode == "full_sta" and prof.get("delay_ps") and best_delay_ps is not None:
                delay_gain = (float(prof["delay_ps"]) - float(best_delay_ps)) / float(prof["delay_ps"])
            else:
                delay_gain = (prof["depth"] - best_depth) / prof["depth"] if prof["depth"] > 0 else 0.0
            if prof["circuit_type"] == "comb" and prof["area"] < 60.0 and (accepted or score_mode != "weighted"):
                model_name = f"local-{local_mode}"
                stop_reason = "ares_skip_small_comb_saturated"
                _log(f"[{state.get('case_name', top)}] ARES skip LLM ({stop_reason}, 0 tokens)")
            elif accepted and area_gain >= 0.03 and delay_gain >= 0.02:
                model_name = f"local-{local_mode}"
                stop_reason = "ares_skip_local_strong"
                _log(
                    f"[{state.get('case_name', top)}] ARES skip LLM ({stop_reason}: "
                    f"area -{area_gain*100:.2f}%, timing -{delay_gain*100:.2f}%, 0 tokens)"
                )

    return {
        "eval_mode": eval_mode,
        "score_mode": score_mode,
        "constr_path": constr_path,
        "top": top,
        "tb_file": tb_file,
        "baseline_rtl": baseline_rtl,
        "circuit_type": prof["circuit_type"],
        "base_area": prof["area"],
        "base_seq_area": prof["seq_area"],
        "base_depth": prof["depth"],
        "base_delay_ps": prof.get("delay_ps"),
        "base_crit_path": prof.get("crit_path_summary", ""),
        "base_summary": prof["summary"],
        "archetype_tags": cls["tags"],
        "archetype_reasons": cls["reasons"],
        "archetype_summary": cls["summary"],
        "structural_hints": unresolved_hints,
        "model_name": model_name,
        "round_idx": 0 if int(state.get("max_rounds", 3)) <= 0 else 1,
        "repair_idx": 0,
        "action_mode": "init",
        "best_rtl": best_rtl,
        "best_area": best_area,
        "best_seq_area": best_seq_area,
        "best_depth": best_depth,
        "best_delay_ps": best_delay_ps,
        "best_crit_path": best_crit_path,
        "best_summary": best_summary,
        "candidate_ltp_steps": [],
        "candidate_delay_ps": None,
        "candidate_crit_path": "",
        "best_round": best_round,
        "best_equiv": best_equiv,
        "best_equiv_evidence": best_equiv_evidence,
        "accepted": accepted,
        "no_improve_streak": 0,
        "stall_score": 0.0,
        "compact_best_rtl": "",
        "near_best_rtl": "",
        "near_best_area": 0.0,
        "near_best_depth": 0,
        "near_best_delay_ps": None,
        "near_best_crit_path": "",
        "near_best_summary": "",
        "near_best_round": 0,
        "near_best_ltp_steps": [],
        "depth_fix_attempts": 0,
        "portfolio_used": False,
        "portfolio_focus": "",
        "preverified": False,
        "post_abc_rescued": False,
        "seen_digests": seen,
        "history": history,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "llm_calls": 0,
        "start_time": state.get("start_time") or time.time(),
        "stop_reason": stop_reason,
    }


def route_after_analyze(state: OptState) -> Literal["optimize", "report"]:
    """Skip LLM rounds when running pure local 0-token mode (max_rounds <= 0)."""
    if int(state.get("max_rounds", 3)) <= 0 or state.get("stop_reason"):
        return "report"
    return "optimize"


def _should_trigger_portfolio(state: OptState) -> bool:
    if not state.get("enable_portfolio") or state.get("portfolio_used"):
        return False
    mode = state.get("action_mode", "init")
    if mode not in ("init", "refine"):
        return False
    max_tokens = int(state.get("max_total_tokens", 30000))
    if int(state.get("total_tokens", 0)) >= int(max_tokens * 0.75):
        return False
    # Mock portfolio mode always triggers on round 1 init for deterministic testing
    if state.get("mock_mode") == "portfolio" and mode == "init":
        return True
    base_area = float(state.get("base_area", 0.0))
    best_area = float(state.get("best_area", base_area))
    local_gain = (base_area - best_area) / base_area if base_area > 0 else 0.0
    if (
        str(state.get("score_mode", "strict") or "strict") == "weighted"
        and str(state.get("eval_mode", "demo") or "demo") == "full_sta"
        and state.get("base_delay_ps") is not None
        and state.get("best_delay_ps") is not None
        and base_area > 0
    ):
        w_local = eda.ppa_weighted_score(
            best_area,
            float(state["best_delay_ps"]),
            base_area,
            float(state["base_delay_ps"]),
            eval_mode="full_sta",
        )
        local_gain = max(local_gain, w_local)
    tags = set(state.get("archetype_tags") or [])
    light_arith = (
        state.get("circuit_type") == "comb"
        and bool(tags & {"C", "D"})
        and local_gain < 0.02
    )
    hard_seq = (
        state.get("circuit_type") == "seq"
        and bool(state.get("enable_seq_portfolio", False))
        and bool(tags & {"E"})
        and local_gain < 0.02
        and int(state.get("total_tokens", 0)) < int(max_tokens * 0.60)
    )
    # ARES-style escalation: a cheap local pass, then at most one bounded
    # two-branch portfolio only for low-gain wide combinational arithmetic.
    if light_arith and mode == "init":
        return True
    if (
        light_arith
        and mode == "refine"
        and not state.get("accepted")
        and not state.get("near_best_rtl")
        and float(state.get("stall_score", 0.0)) >= 2.0
    ):
        return True
    # Low-gain complex sequential circuits: spend one bounded orthogonal
    # two-branch portfolio instead of relying on a single high-variance sample.
    if hard_seq and mode == "init":
        return True
    if (
        hard_seq
        and mode == "refine"
        and not state.get("accepted")
        and not state.get("near_best_rtl")
        and float(state.get("stall_score", 0.0)) >= 2.0
    ):
        return True
    return False


def _portfolio_branches(circuit_type: str) -> list[tuple[str, str, str]]:
    if circuit_type == "seq":
        return [
            ("A", "seq_ctrl_flatten", "portfolio_A"),
            ("B", "seq_datapath_balance", "portfolio_B"),
        ]
    return [
        ("A", "area_share", "portfolio_A"),
        ("B", "arch_balance", "portfolio_B"),
    ]


def _equiv_port_pass_rate(item: dict[str, Any]) -> float | None:
    """Parse the L2 port pass-rate (k/N) from a failed portfolio branch."""
    if item.get("verified_ok") or item.get("fail_stage") != "equiv":
        return None
    if not str(item.get("status", "")).startswith("EQUIV_FAIL"):
        return None
    m = re.search(r"端口通过率\s*(\d+)\s*/\s*(\d+)", str(item.get("error", "")))
    if not m:
        return None
    passed, total = int(m.group(1)), int(m.group(2))
    if total <= 0 or passed > total:
        return None
    return passed / total


def _portfolio_rank(
    item: dict[str, Any],
    base_depth: int,
    both_equiv_fail: bool = True,
    *,
    eval_mode: str = "demo",
    base_delay_ps: float | None = None,
    base_area: float | None = None,
    score_mode: str = "strict",
) -> tuple[Any, ...]:
    """Lower tuple is better."""
    if item["verified_ok"]:
        area = float(item["area"])
        depth = int(item["depth"])
        d_ps = item.get("delay_ps")
        if eval_mode == "full_sta" and d_ps is not None and base_delay_ps is not None:
            if score_mode == "weighted" and base_area and base_area > 0:
                w = eda.ppa_weighted_score(area, float(d_ps), base_area, base_delay_ps, eval_mode="full_sta")
                in_rail = (
                    area <= base_area * (1.0 + eda.WEIGHTED_MAX_REGRESSION) + 1e-6
                    and float(d_ps) <= base_delay_ps * (1.0 + eda.WEIGHTED_MAX_REGRESSION) + 1e-6
                )
                return (0 if in_rail else 1, -w, area, float(d_ps))
            if float(d_ps) <= base_delay_ps + 1e-6:
                return (0, area, float(d_ps))
            if float(d_ps) <= base_delay_ps * 1.20:
                return (1, area, float(d_ps))
            return (2, area, float(d_ps))
        if depth <= base_depth:
            return (0, area, depth)
        if depth <= base_depth + eda.NEAR_BEST_DEPTH_MARGIN:
            return (1, area, depth)
        return (2, area, depth)
    if item["synth_ok"]:
        if both_equiv_fail:
            rate = _equiv_port_pass_rate(item)
            if rate is not None:
                return (3, -rate, float(item.get("area") or 1e9), int(item.get("depth") or 10**6))
        return (3, float(item.get("area") or 1e9), int(item.get("depth") or 10**6))
    if item["extract_ok"]:
        return (4, 1e9, 10**6)
    return (5, 1e9, 10**6)


def _has_microarch_potential(prof: dict[str, Any], state: dict[str, Any]) -> bool:
    """Return True if a raw LLM candidate deserves cross-layer backend polish before prescreen skip."""
    if str(state.get("eval_mode", "demo") or "demo") != "full_sta" or state.get("mock_mode"):
        return False
    base_area = float(state.get("base_area", 0.0) or 0.0)
    best_area = float(state.get("best_area", base_area) or base_area)
    best_seq = float(state.get("best_seq_area", state.get("base_seq_area", 0.0)) or 0.0)
    base_delay = state.get("base_delay_ps")
    best_delay = state.get("best_delay_ps")
    cand_area = float(prof.get("area", base_area) or base_area)
    cand_seq = float(prof.get("seq_area", 0.0) or 0.0)
    cand_delay = prof.get("delay_ps")
    # Skip expensive cross-layer polish when the LLM produced the exact same
    # synthesized PPA as baseline (e.g. only deleting already-dead registers).
    if (
        abs(cand_area - base_area) < 1e-3
        and abs(cand_seq - float(state.get("base_seq_area", 0.0) or 0.0)) < 1e-3
        and (
            base_delay is None
            or cand_delay is None
            or abs(float(cand_delay) - float(base_delay)) < 1e-2
        )
    ):
        return False
    # Early reject: if no FF reduction and raw candidate blows up area past +15%, skip polish.
    if (
        (best_seq <= 0.0 or cand_seq >= best_seq - 1e-6)
        and base_area > 0.0
        and cand_area > base_area * 1.15
    ):
        return False
    if (
        str(state.get("score_mode", "strict") or "strict") == "weighted"
        and base_area > 0.0
        and base_delay
        and cand_delay is not None
    ):
        raw_w = eda.ppa_weighted_score(
            cand_area, float(cand_delay), base_area, float(base_delay), eval_mode="full_sta"
        )
        best_w = (
            eda.ppa_weighted_score(
                best_area, float(best_delay), base_area, float(base_delay), eval_mode="full_sta"
            )
            if best_delay is not None else 0.0
        )
        # Saturated gate: once R0/best already clears W >= +10%, only polish candidates
        # that reduce FF area, beat best area by >=3%, or stay within 5 W-points of best.
        if best_w >= 0.10:
            if best_seq > 0.0 and cand_seq < best_seq - 1e-6:
                return True
            if best_area > 0.0 and cand_area < best_area * 0.97:
                return True
            return raw_w >= best_w - 0.05
        if best_seq > 0.0 and cand_seq < best_seq - 1e-6:
            return True
        if base_area > 0.0 and cand_area < base_area * 0.98:
            return True
        if best_area > 0.0 and cand_area < best_area * 0.99:
            return True
        if float(cand_delay) < float(base_delay) * 0.90:
            return True
        if raw_w >= max(0.0, best_w - 0.10):
            return True
        # Require substantive area or delay drop if raw weighted score lags best by >0.10
        if (
            cand_area < base_area * 0.96
            or float(cand_delay) < float(base_delay) * 0.92
        ) and raw_w >= best_w - 0.12:
            return True
        return False
    if best_seq > 0.0 and cand_seq < best_seq - 1e-6:
        return True
    if base_area > 0.0 and cand_area < base_area * 0.98:
        return True
    if best_area > 0.0 and cand_area < best_area * 0.99:
        return True
    if base_delay and cand_delay is not None and float(cand_delay) < float(base_delay) * 0.90:
        return True
    return False


def _ppa_fingerprint(prof: dict[str, Any]) -> tuple[Any, ...]:
    cells = prof.get("all_cells", prof.get("top_cells", [])) or []
    d_ps = prof.get("delay_ps")
    return (
        round(float(prof["area"]), 3),
        round(float(d_ps), 2) if d_ps is not None else -1.0,
        int(prof["depth"]),
        tuple((str(n), int(c), round(float(a), 3)) for n, c, a in cells),
    )


def _run_portfolio_optimize(state: OptState, cfg: dict[str, Any]) -> dict[str, Any]:
    """Run 2 orthogonal portfolio branches locally and pass the winner forward."""
    case_name = state.get("case_name", state.get("top", ""))
    mode = state.get("action_mode", "init")
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    base_depth = int(state.get("base_depth", 0))
    base_area = float(state.get("base_area", 0.0))
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = state.get("base_delay_ps")

    branches = _portfolio_branches(str(state.get("circuit_type", "comb")))
    results: list[dict[str, Any]] = []
    add_p = 0
    add_c = 0
    add_t = 0
    add_calls = 0
    seen_fingerprints: set[tuple[Any, ...]] = set()
    model_used = state.get("model_name") or cfg.get("model") or "-"

    for label, focus, mode_tag in branches:
        if mode == "refine":
            branch_state, _, _ = _compact_refine_state(state)
        else:
            branch_state = dict(state)
        branch_state["portfolio_focus"] = focus
        prompt = (
            prompts.build_refine_prompt(branch_state)
            if mode == "refine"
            else prompts.build_init_prompt(branch_state)
        )
        btag = f"r{r_idx}_fix{rep_idx}_p{label}"
        _log(f"[{case_name}] Portfolio branch {label} ({focus}) on {btag} ...")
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
                    "portfolio_focus": focus,
                },
            )
        except Exception as e:  # noqa: BLE001
            _log(f"[{case_name}] Portfolio branch {label} LLM error: {e}")
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": "",
                "extract_ok": False,
                "synth_ok": False,
                "verified_ok": False,
                "fail_stage": "llm_error",
                "status": "LLM_ERR",
                "error": str(e),
                "code": "",
                "cand_path": "",
                "area": None,
                "seq_area": 0.0,
                "depth": None,
                "summary": "",
                "equiv_status": "ERROR",
                "equiv_log": "",
                "equiv_src": "",
                "tokens": 0,
            })
            continue

        model_used = resp.get("model") or model_used
        raw_text = resp["content"]
        raw_path = os.path.join(state["work_dir"], f"{btag}_raw.md")
        with open(raw_path, "w", encoding="utf-8") as fh:
            fh.write(raw_text)

        btok = int(resp["total_tokens"])
        add_p += int(resp["prompt_tokens"])
        add_c += int(resp["completion_tokens"])
        add_t += btok
        add_calls += 1

        ok, code, err_msg = llm_client.extract_verilog_safe(raw_text, state.get("top", ""))
        cand_path = os.path.join(state["work_dir"], f"{btag}_cand.v")
        if not ok:
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": raw_text,
                "extract_ok": False,
                "synth_ok": False,
                "verified_ok": False,
                "fail_stage": "extract",
                "status": "EXTRACT_FAIL",
                "error": err_msg,
                "code": "",
                "cand_path": "",
                "area": None,
                "seq_area": 0.0,
                "depth": None,
                "summary": "",
                "equiv_status": "ERROR",
                "equiv_log": "",
                "equiv_src": "",
                "tokens": btok,
            })
            continue

        with open(cand_path, "w", encoding="utf-8") as fh:
            fh.write(code.rstrip() + "\n")

        syn_ok, syn_err = eda.quick_syntax_check(cand_path)
        if not syn_ok:
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": raw_text,
                "extract_ok": True,
                "synth_ok": False,
                "verified_ok": False,
                "fail_stage": "synthesis",
                "status": "SYNTH_FAIL",
                "error": syn_err,
                "code": code,
                "cand_path": cand_path,
                "area": None,
                "seq_area": 0.0,
                "depth": None,
                "summary": "",
                "equiv_status": "ERROR",
                "equiv_log": "",
                "equiv_src": "",
                "equiv_evidence": "",
                "tokens": btok,
            })
            continue

        # Short PPA pre-screen before any expensive equivalence run.
        prof = eda.synthesize_and_profile(
            cand_path,
            state["top"],
            state["work_dir"],
            tag=btag,
            timeout=min(25 if eval_mode == "full_sta" else 15, int(state.get("eda_timeout", 120))),
            eval_mode=eval_mode,
            constr_path=constr_path,
        )
        if not prof["ok"]:
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": raw_text,
                "extract_ok": True,
                "synth_ok": False,
                "verified_ok": False,
                "fail_stage": "synthesis",
                "status": "SYNTH_FAIL",
                "error": prof["error"],
                "code": code,
                "cand_path": cand_path,
                "area": None,
                "seq_area": 0.0,
                "depth": None,
                "summary": "",
                "equiv_status": "ERROR",
                "equiv_log": "",
                "equiv_src": "",
                "equiv_evidence": "",
                "tokens": btok,
            })
            continue

        fingerprint = _ppa_fingerprint(prof)
        if fingerprint in seen_fingerprints:
            _log(f"[{case_name}] Portfolio branch {label} DUP_SKIP (same synthesized PPA fingerprint)")
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": raw_text,
                "extract_ok": True,
                "synth_ok": True,
                "verified_ok": False,
                "fail_stage": "prescreen",
                "status": "DUP_SKIP",
                "error": "综合后 (area, depth, top_cells) 指纹相同，跳过重复验证",
                "code": code,
                "cand_path": cand_path,
                "area": prof["area"],
                "seq_area": prof["seq_area"],
                "depth": prof["depth"],
                "summary": prof["summary"],
                "equiv_status": "SKIP",
                "equiv_log": "",
                "equiv_src": "",
                "equiv_evidence": "",
                "tokens": btok,
            })
            continue
        seen_fingerprints.add(fingerprint)

        is_better, b_reason = eda.is_better_candidate(
            prof["area"], prof["depth"], float(state.get("best_area", base_area)),
            int(state.get("best_depth", base_depth)), base_depth, base_area=base_area,
            eval_mode=eval_mode, cand_delay_ps=prof.get("delay_ps"),
            best_delay_ps=state.get("best_delay_ps"), base_delay_ps=base_delay_ps,
            score_mode=score_mode,
        )
        is_near, near_reason = eda.is_near_best_candidate(
            prof["area"], prof["depth"], float(state.get("best_area", base_area)), base_depth,
            float(state.get("near_best_area")) if state.get("near_best_rtl") else None,
            int(state.get("near_best_depth")) if state.get("near_best_rtl") else None,
            eval_mode=eval_mode, cand_delay_ps=prof.get("delay_ps"),
            base_delay_ps=base_delay_ps, near_best_delay_ps=state.get("near_best_delay_ps"),
            score_mode=score_mode,
        )
        if not is_better and _has_microarch_potential(prof, state):
            _log(
                f"[{case_name}] Portfolio branch {label} raw has microarch potential "
                f"(area={prof['area']:.3f}, seq={prof['seq_area']:.1f}, delay={prof.get('delay_ps')}); "
                "running cross-layer polish ..."
            )
            xl = local_opt.cross_layer_polish_llm_candidate(
                code, dict(state), raw_prof=prof
            )
            if xl:
                _log(
                    f"[{case_name}] Portfolio branch {label} LLM+CrossLayer WIN ({xl['recipe']}): "
                    f"area={xl['area']:.3f}, delay={xl.get('delay_ps')}, ltp={xl['depth']} ({xl['equiv_src']})"
                )
                results.append({
                    "label": label,
                    "focus": focus,
                    "mode_tag": mode_tag,
                    "prompt": prompt,
                    "raw": raw_text,
                    "extract_ok": True,
                    "synth_ok": True,
                    "verified_ok": True,
                    "fail_stage": "",
                    "status": xl["equiv_status"],
                    "error": f"__xl_polished__:{xl['recipe']}",
                    "code": xl["rtl"],
                    "cand_path": cand_path,
                    "area": xl["area"],
                    "seq_area": xl["seq_area"],
                    "depth": xl["depth"],
                    "delay_ps": xl.get("delay_ps"),
                    "crit_path_summary": xl.get("crit_path_summary", ""),
                    "summary": xl["summary"],
                    "equiv_status": xl["equiv_status"],
                    "equiv_log": "",
                    "equiv_src": xl["equiv_src"],
                    "equiv_evidence": xl.get("equiv_evidence", ""),
                    "tokens": btok,
                    "ltp_steps": [],
                })
                continue
        if not is_better and not is_near:
            _log(
                f"[{case_name}] Portfolio branch {label} PRESCREEN_SKIP: "
                f"area={prof['area']:.3f}, ltp={prof['depth']} ({b_reason})"
            )
            results.append({
                "label": label,
                "focus": focus,
                "mode_tag": mode_tag,
                "prompt": prompt,
                "raw": raw_text,
                "extract_ok": True,
                "synth_ok": True,
                "verified_ok": False,
                "fail_stage": "prescreen",
                "status": "PRESCREEN_SKIP",
                "error": b_reason if not is_better else near_reason,
                "code": code,
                "cand_path": cand_path,
                "area": prof["area"],
                "seq_area": prof["seq_area"],
                "depth": prof["depth"],
                "summary": prof["summary"],
                "equiv_status": "SKIP",
                "equiv_log": "",
                "equiv_src": "",
                "equiv_evidence": "",
                "tokens": btok,
            })
            continue

        eq_dir = os.path.join(state["work_dir"], f"equiv_{btag}")
        eq = eda.check_equivalence(
            gold_rtl=state["baseline_path"],
            opt_rtl=cand_path,
            top=state["top"],
            equiv_dir=eq_dir,
            tb_file=state.get("tb_file", ""),
            equiv_tb_mode=state.get("equiv_tb_mode", "file"),
            env_file=state.get("env_file", ".env"),
            timeout=int(state.get("eda_timeout", 120)),
            circuit_type=state.get("circuit_type", "auto"),
            enable_formal=bool(state.get("enable_formal", True)),
            formal_timeout=int(state.get("formal_timeout", 12)),
        )
        _log(
            f"[{case_name}] Portfolio branch {label} -> "
            f"{eq['status']} ({eq['tb_source']}): area={prof['area']:.3f}, ltp={prof['depth']}"
        )
        results.append({
            "label": label,
            "focus": focus,
            "mode_tag": mode_tag,
            "prompt": prompt,
            "raw": raw_text,
            "extract_ok": True,
            "synth_ok": True,
            "verified_ok": bool(eq["ok"]),
            "fail_stage": "" if eq["ok"] else "equiv",
            "status": eq["status"] if eq["ok"] else f"EQUIV_{eq['status']}",
            "error": "" if eq["ok"] else eq["summary"],
            "code": code,
            "cand_path": cand_path,
            "area": prof["area"],
            "seq_area": prof["seq_area"],
            "depth": prof["depth"],
            "delay_ps": prof.get("delay_ps"),
            "crit_path_summary": prof.get("crit_path_summary", ""),
            "summary": prof["summary"],
            "equiv_status": eq["status"],
            "equiv_log": eq["log_path"],
            "equiv_src": eq["tb_source"],
            "equiv_evidence": eq.get("evidence", ""),
            "tokens": btok,
            "ltp_steps": prof.get("ltp_steps", []),
        })

    # Choose best branch; record loser(s) in history so token accounting stays exact.
    # If both branches failed equivalence, prefer the one whose L2 VCD summary shows
    # a higher port pass-rate; fall back to original area/depth order if unparseable.
    both_equiv_fail = bool(results) and all(
        (not it.get("verified_ok"))
        and it.get("fail_stage") == "equiv"
        and str(it.get("status", "")).startswith("EQUIV_FAIL")
        for it in results
    )
    if both_equiv_fail and not all(_equiv_port_pass_rate(it) is not None for it in results):
        both_equiv_fail = False
    ranked = sorted(
        results,
        key=lambda it: _portfolio_rank(
            it, base_depth, both_equiv_fail=both_equiv_fail,
            eval_mode=eval_mode, base_delay_ps=base_delay_ps,
            base_area=base_area, score_mode=score_mode,
        ),
    )
    winner = ranked[0]
    history = list(state.get("history", []))
    for loser in ranked[1:]:
        if loser["verified_ok"]:
            pct = ((float(loser["area"]) - base_area) / base_area * 100.0) if base_area > 0 else 0.0
            note = f"portfolio 淘汰（保留 {winner['label']}）: 面积 {pct:+.1f}%, ltp={loser['depth']}, src={loser['equiv_src']}"
        else:
            note = f"portfolio 淘汰: {eda.summarize_error_note(loser['fail_stage'], loser['error'])}"
        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": loser["mode_tag"],
            "area": loser["area"],
            "depth": loser["depth"],
            "delay_ps": loser.get("delay_ps"),
            "status": loser["status"],
            "tokens": loser["tokens"],
            "note": note,
        })

    _log(
        f"[{case_name}] Portfolio selected branch {winner['label']} ({winner['focus']}): "
        f"status={winner['status']}, area={winner['area']}, ltp={winner['depth']}"
    )
    out: dict[str, Any] = {
        "model_name": model_used,
        "portfolio_used": True,
        "portfolio_focus": winner["focus"],
        "preverified": True,
        "last_prompt": winner["prompt"],
        "last_raw_response": winner["raw"],
        "candidate_rtl": winner["code"],
        "candidate_path": winner["cand_path"],
        "candidate_ok": winner["verified_ok"],
        "fail_stage": winner["fail_stage"],
        "last_error": winner["error"],
        "equiv_status": winner["equiv_status"],
        "equiv_log_path": winner["equiv_log"],
        "equiv_tb_source": winner["equiv_src"],
        "candidate_equiv_evidence": winner.get("equiv_evidence", ""),
        "history": history,
        "prompt_tokens": int(state.get("prompt_tokens", 0)) + add_p,
        "completion_tokens": int(state.get("completion_tokens", 0)) + add_c,
        "total_tokens": int(state.get("total_tokens", 0)) + add_t,
        "llm_calls": int(state.get("llm_calls", 0)) + add_calls,
    }
    if winner["area"] is not None:
        out["candidate_area"] = float(winner["area"])
        out["candidate_seq_area"] = float(winner["seq_area"])
    if winner["depth"] is not None:
        out["candidate_depth"] = int(winner["depth"])
    out["candidate_delay_ps"] = winner.get("delay_ps")
    out["candidate_crit_path"] = winner.get("crit_path_summary", "")
    if winner["summary"]:
        out["candidate_summary"] = winner["summary"]
    out["candidate_ltp_steps"] = winner.get("ltp_steps", [])
    if winner["fail_stage"] == "llm_error" and add_calls == 0:
        out["stop_reason"] = f"llm_error: {winner['error'][:120]}"
    return out


def _run_best_of_n_optimize(
    state: OptState,
    cfg: dict[str, Any],
    prompt: str,
    patch_base: str,
    n_samples: int,
) -> dict[str, Any]:
    """Sample N diverse LLM candidates, prescreen with 1s Yosys, and verify only the best."""
    case_name = state.get("case_name", state.get("top", ""))
    mode = state.get("action_mode", "init")
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    base_area = float(state.get("base_area", 0.0))
    base_depth = int(state.get("base_depth", 0))
    best_area = float(state.get("best_area", base_area))
    best_depth = int(state.get("best_depth", base_depth))
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = state.get("base_delay_ps")
    best_delay_ps = state.get("best_delay_ps")
    seen = list(state.get("seen_digests") or [])
    seen_fps: set[tuple[Any, ...]] = set()
    temps = [0.25, 0.50, 0.70, 0.80, 0.85]

    add_p = 0
    add_c = 0
    add_t = 0
    add_calls = 0
    model_used = state.get("model_name") or cfg.get("model") or "-"
    samples: list[dict[str, Any]] = []

    for s_idx in range(n_samples):
        s_temp = temps[min(s_idx, len(temps) - 1)]
        stag = f"r{r_idx}_fix{rep_idx}_s{s_idx + 1}"
        _log(f"[{case_name}] Best-of-{n_samples} sample #{s_idx + 1}/{n_samples} ({stag}, T={s_temp:.2f}) ...")
        try:
            resp = llm_client.call_llm_with_usage(
                prompt=prompt,
                cfg=cfg,
                temperature=s_temp,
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
            _log(f"[{case_name}] Sample #{s_idx + 1} LLM error: {e}")
            samples.append({
                "idx": s_idx, "stag": stag, "raw": "", "code": "", "cand_path": "",
                "extract_ok": False, "synth_ok": False, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "llm_error",
                "status": "LLM_ERR", "error": str(e), "prof": None,
                "equiv_status": "ERROR", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": 0,
            })
            continue

        model_used = resp.get("model") or model_used
        raw_text = resp["content"]
        with open(os.path.join(state["work_dir"], f"{stag}_raw.md"), "w", encoding="utf-8") as fh:
            fh.write(raw_text)
        stok = int(resp["total_tokens"])
        add_p += int(resp["prompt_tokens"])
        add_c += int(resp["completion_tokens"])
        add_t += stok
        add_calls += 1

        ok, code, err_msg = llm_client.apply_search_replace_safe(patch_base, raw_text, state.get("top", ""))
        if not ok:
            samples.append({
                "idx": s_idx, "stag": stag, "raw": raw_text, "code": "", "cand_path": "",
                "extract_ok": False, "synth_ok": False, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "extract",
                "status": "EXTRACT_FAIL", "error": err_msg, "prof": None,
                "equiv_status": "ERROR", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": stok,
            })
            continue

        digest = _struct_digest(code)
        if digest in seen:
            samples.append({
                "idx": s_idx, "stag": stag, "raw": raw_text, "code": code, "cand_path": "",
                "extract_ok": True, "synth_ok": False, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "duplicate",
                "status": "DUP_SKIP", "error": "结构重复，跳过预筛", "prof": None,
                "equiv_status": "SKIP", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": stok,
            })
            continue
        seen.append(digest)

        cand_path = os.path.join(state["work_dir"], f"{stag}_cand.v")
        with open(cand_path, "w", encoding="utf-8") as fh:
            fh.write(code.rstrip() + "\n")

        syn_ok, syn_err = eda.quick_syntax_check(cand_path)
        if not syn_ok:
            samples.append({
                "idx": s_idx, "stag": stag, "raw": raw_text, "code": code, "cand_path": cand_path,
                "extract_ok": True, "synth_ok": False, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "synthesis",
                "status": "SYNTH_FAIL", "error": syn_err, "prof": None,
                "equiv_status": "ERROR", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": stok,
            })
            continue

        prof = eda.synthesize_and_profile(
            cand_path, state["top"], state["work_dir"], tag=stag,
            timeout=min(30, int(state.get("eda_timeout", 120))),
            eval_mode=eval_mode, constr_path=constr_path,
        )
        if not prof["ok"]:
            samples.append({
                "idx": s_idx, "stag": stag, "raw": raw_text, "code": code, "cand_path": cand_path,
                "extract_ok": True, "synth_ok": False, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "synthesis",
                "status": "SYNTH_FAIL", "error": prof["error"], "prof": None,
                "equiv_status": "ERROR", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": stok,
            })
            continue

        fp = _ppa_fingerprint(prof)
        if fp in seen_fps:
            samples.append({
                "idx": s_idx, "stag": stag, "raw": raw_text, "code": code, "cand_path": cand_path,
                "extract_ok": True, "synth_ok": True, "verified_ok": False,
                "is_better": False, "is_near": False, "fail_stage": "prescreen",
                "status": "DUP_SKIP", "error": "PPA 指纹重复", "prof": prof,
                "equiv_status": "SKIP", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
                "tokens": stok,
            })
            continue
        seen_fps.add(fp)

        is_better, b_reason = eda.is_better_candidate(
            prof["area"], prof["depth"], best_area, best_depth, base_depth, base_area=base_area,
            eval_mode=eval_mode, cand_delay_ps=prof.get("delay_ps"),
            best_delay_ps=best_delay_ps, base_delay_ps=base_delay_ps,
            score_mode=score_mode,
        )
        is_near, n_reason = eda.is_near_best_candidate(
            prof["area"], prof["depth"], best_area, base_depth,
            float(state.get("near_best_area")) if state.get("near_best_rtl") else None,
            int(state.get("near_best_depth")) if state.get("near_best_rtl") else None,
            eval_mode=eval_mode, cand_delay_ps=prof.get("delay_ps"),
            base_delay_ps=base_delay_ps, near_best_delay_ps=state.get("near_best_delay_ps"),
            score_mode=score_mode,
        )
        samples.append({
            "idx": s_idx, "stag": stag, "raw": raw_text, "code": code, "cand_path": cand_path,
            "extract_ok": True, "synth_ok": True, "verified_ok": False,
            "is_better": is_better, "is_near": is_near,
            "fail_stage": "" if (is_better or is_near) else "prescreen",
            "status": "CAND" if (is_better or is_near) else "PRESCREEN_SKIP",
            "error": "" if (is_better or is_near) else b_reason,
            "prof": prof,
            "equiv_status": "SKIP", "equiv_log": "", "equiv_src": "", "equiv_evidence": "",
            "tokens": stok,
        })

    # Verify promising candidates (better first, then near_best) ranked by weighted PPA.
    def _sample_rank(it: dict[str, Any]) -> tuple[Any, ...]:
        prof = it.get("prof")
        if not prof:
            return (9, 1e9, 1e9, it["idx"])
        area = float(prof["area"])
        d_ps = float(prof.get("delay_ps") or 0.0)
        area_gain = (base_area - area) / base_area if base_area > 0 else 0.0
        delay_gain = (
            (float(base_delay_ps) - d_ps) / max(1.0, float(base_delay_ps))
            if (eval_mode == "full_sta" and base_delay_ps) else 0.0
        )
        if it["is_better"]:
            return (0, -(0.5 * area_gain + 0.3 * delay_gain), area, it["idx"])
        if it["is_near"]:
            return (1, area, d_ps, it["idx"])
        return (2, area, d_ps, it["idx"])

    ordered = sorted(samples, key=_sample_rank)
    winner = ordered[0]
    for cand in ordered:
        if not (cand["is_better"] or cand["is_near"]):
            continue
        eq = eda.check_equivalence(
            gold_rtl=state["baseline_path"],
            opt_rtl=cand["cand_path"],
            top=state["top"],
            equiv_dir=os.path.join(state["work_dir"], f"equiv_{cand['stag']}"),
            tb_file=state.get("tb_file", ""),
            equiv_tb_mode=state.get("equiv_tb_mode", "file"),
            env_file=state.get("env_file", ".env"),
            timeout=int(state.get("eda_timeout", 120)),
            circuit_type=state.get("circuit_type", "auto"),
            enable_formal=bool(state.get("enable_formal", True)),
            formal_timeout=int(state.get("formal_timeout", 12)),
        )
        cand["equiv_status"] = eq["status"]
        cand["equiv_log"] = eq["log_path"]
        cand["equiv_src"] = eq["tb_source"]
        cand["equiv_evidence"] = eq.get("evidence", "")
        if eq["ok"]:
            cand["verified_ok"] = True
            cand["status"] = eq["status"]
            cand["fail_stage"] = ""
            cand["error"] = ""
            winner = cand
            _log(
                f"[{case_name}] Best-of-{n_samples} verified winner {cand['stag']}: "
                f"area={cand['prof']['area']:.3f}, delay={cand['prof'].get('delay_ps')} ({eq['tb_source']})"
            )
            break
        cand["fail_stage"] = "equiv"
        cand["status"] = f"EQUIV_{eq['status']}"
        cand["error"] = eq["summary"]

    history = list(state.get("history", []))
    for item in samples:
        if item is winner:
            continue
        prof = item.get("prof")
        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": f"sample_{item['idx'] + 1}",
            "area": prof["area"] if prof else None,
            "depth": prof["depth"] if prof else None,
            "delay_ps": prof.get("delay_ps") if prof else None,
            "status": item["status"],
            "tokens": item["tokens"],
            "note": f"Best-of-{n_samples} 淘汰: {eda.summarize_error_note(item['fail_stage'], item['error'])}"
            if item["error"] else f"Best-of-{n_samples} 淘汰",
        })

    wprof = winner.get("prof")
    out: dict[str, Any] = {
        "model_name": model_used,
        "preverified": True,
        "seen_digests": seen,
        "last_prompt": prompt,
        "last_raw_response": winner["raw"],
        "candidate_rtl": winner["code"],
        "candidate_path": winner["cand_path"],
        "candidate_ok": winner["verified_ok"],
        "fail_stage": winner["fail_stage"],
        "last_error": winner["error"],
        "equiv_status": winner["equiv_status"],
        "equiv_log_path": winner["equiv_log"],
        "equiv_tb_source": winner["equiv_src"],
        "candidate_equiv_evidence": winner["equiv_evidence"],
        "history": history,
        "prompt_tokens": int(state.get("prompt_tokens", 0)) + add_p,
        "completion_tokens": int(state.get("completion_tokens", 0)) + add_c,
        "total_tokens": int(state.get("total_tokens", 0)) + add_t,
        "llm_calls": int(state.get("llm_calls", 0)) + add_calls,
    }
    if wprof:
        out["candidate_area"] = float(wprof["area"])
        out["candidate_seq_area"] = float(wprof.get("seq_area", 0.0))
        out["candidate_depth"] = int(wprof["depth"])
        out["candidate_delay_ps"] = wprof.get("delay_ps")
        out["candidate_crit_path"] = wprof.get("crit_path_summary", "")
        out["candidate_summary"] = wprof.get("summary", "")
        out["candidate_ltp_steps"] = wprof.get("ltp_steps", [])
    if winner["fail_stage"] == "llm_error" and add_calls == 0:
        out["stop_reason"] = f"llm_error: {winner['error'][:120]}"
    return out


def optimize_node(state: OptState) -> dict[str, Any]:
    """Node 2: Build scenario-specific prompt (or 2-way portfolio / Best-of-N), invoke LLM, extract Verilog."""
    mode = state.get("action_mode", "init")
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    case_name = state.get("case_name", state.get("top", ""))

    cfg = llm_client.resolve_llm_config(
        env_file=state.get("env_file", ".env"),
        backend=state.get("backend", ""),
        model=state.get("model_override", ""),
        mock_mode=state.get("mock_mode", ""),
    )

    if _should_trigger_portfolio(state):
        return _run_portfolio_optimize(state, cfg)

    if mode == "repair":
        prompt = prompts.build_repair_prompt(state)
        patch_base = state.get("candidate_rtl") or state.get("best_rtl") or state.get("baseline_rtl", "")
    elif mode == "depth_fix":
        prompt = prompts.build_depth_fix_prompt(state)
        patch_base = state.get("near_best_rtl") or state.get("best_rtl") or state.get("baseline_rtl", "")
    elif mode == "refine" or (mode == "init" and state.get("accepted") and state.get("local_mode", "none") != "none"):
        prompt_state, patch_base, compacted = _compact_refine_state(state)
        if compacted:
            _log(f"[{case_name}] Compacted bloated gate-level best_rtl to baseline source for LLM prompt")
        prompt = prompts.build_refine_prompt(prompt_state)
    else:
        prompt = prompts.build_init_prompt(state)
        patch_base = state.get("baseline_rtl", "")

    n_samples = _effective_llm_samples(state)
    if n_samples > 1 and mode in ("init", "refine") and not state.get("mock_mode"):
        return _run_best_of_n_optimize(state, cfg, prompt, patch_base, n_samples)

    base_temp = float(state.get("temperature", 0.2))
    eff_temp = base_temp if mode in ("init", "repair") else min(0.65, base_temp + 0.3)

    tag = f"r{r_idx}_fix{rep_idx}"
    _log(f"[{case_name}] Optimize {tag} (mode={mode}, T={eff_temp:.2f}, model={cfg.get('model') or '-'}) ...")

    try:
        resp = llm_client.call_llm_with_usage(
            prompt=prompt,
            cfg=cfg,
            temperature=eff_temp,
            timeout=int(state.get("llm_timeout", 300)),
            mock_mode=state.get("mock_mode", ""),
            mock_ctx={
                "top": state.get("top", ""),
                "baseline_rtl": state.get("baseline_rtl", ""),
                "round_idx": r_idx,
                "repair_idx": rep_idx,
                "action_mode": mode,
                "portfolio_focus": state.get("portfolio_focus", ""),
            },
        )
    except Exception as e:  # noqa: BLE001
        _log(f"[{case_name}] LLM error on {tag}: {e}")
        return {
            "last_prompt": prompt,
            "last_raw_response": "",
            "candidate_ok": False,
            "preverified": False,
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

    ok, code, err_msg = llm_client.apply_search_replace_safe(patch_base, raw_text, state.get("top", ""))
    seen = list(state.get("seen_digests") or [])
    fail_stage = "" if ok else "extract"
    cand_path = os.path.join(state["work_dir"], f"{tag}_cand.v")
    if ok:
        digest = _struct_digest(code)
        # In v4, block verbatim baseline copies during repair or identical reruns
        if (
            _is_v4_plus(state.get("strategy", ""))
            and mode == "repair"
            and digest == _struct_digest(state.get("baseline_rtl", ""))
        ):
            ok = False
            fail_stage = "duplicate"
            err_msg = "repair 直接抄回了原始基线代码，已拦截并跳过无效验证"
            _log(f"[{case_name}] Blocked verbatim baseline copy on {tag}")
        elif _is_v4_plus(state.get("strategy", "")) and digest in seen:
            ok = False
            fail_stage = "duplicate"
            err_msg = "候选代码与历史版本结构完全相同，跳过重复验证"
            _log(f"[{case_name}] Skipped duplicate RTL on {tag}")
        else:
            seen.append(digest)
            with open(cand_path, "w", encoding="utf-8") as fh:
                fh.write(code.rstrip() + "\n")
    else:
        _log(f"[{case_name}] Extract/patch failed on {tag}: {err_msg}")

    return {
        "model_name": resp.get("model") or state.get("model_name") or cfg.get("model") or "-",
        "last_prompt": prompt,
        "last_raw_response": raw_text,
        "candidate_rtl": code if ok else "",
        "candidate_path": cand_path if ok else "",
        "candidate_ok": ok,
        "preverified": False,
        "seen_digests": seen,
        "fail_stage": fail_stage,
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
        short_note = eda.summarize_error_note(stage, err)
        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": mode,
            "area": area,
            "depth": depth,
            "status": status_label,
            "failure_slot": (
                "SYNTH_FAIL" if stage == "synthesis"
                else ("EQUIV_FAIL" if stage == "equiv" else "")
            ),
            "tokens": call_tok,
            "note": short_note,
        })
        r0_strong_skip_repair = False
        if (
            str(state.get("score_mode", "strict") or "strict") == "weighted"
            and str(state.get("eval_mode", "demo") or "demo") == "full_sta"
            and bool(state.get("accepted"))
            and int(state.get("best_round", -1)) == 0
            and stage in ("equiv", "synthesis")
            and float(state.get("base_area", 0.0) or 0.0) > 0.0
            and state.get("base_delay_ps") is not None
            and state.get("best_delay_ps") is not None
        ):
            r0_w = eda.ppa_weighted_score(
                float(state["best_area"]),
                float(state["best_delay_ps"]),
                float(state["base_area"]),
                float(state["base_delay_ps"]),
                eval_mode="full_sta",
            )
            if r0_w >= 0.08:
                r0_strong_skip_repair = True
        can_repair = (
            stage != "llm_error"
            and not r0_strong_skip_repair
            and rep_idx < max_repairs
            and int(state.get("total_tokens", 0)) < max_tokens
        )
        upd: dict[str, Any] = {
            "candidate_ok": False,
            "preverified": False,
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

    # 3.0 Fast path: portfolio winner already synthesized & equivalence-checked
    if state.get("preverified"):
        if state.get("candidate_ok"):
            return {
                "preverified": False,
                "should_repair": False,
                "fail_stage": "",
                "last_error": "",
            }
        st = state.get("fail_stage", "extract")
        if st in ("prescreen", "duplicate"):
            status_label = "DUP_SKIP" if st == "duplicate" else "PRESCREEN_SKIP"
            history.append({
                "round": r_idx,
                "repair": rep_idx,
                "mode": mode,
                "area": state.get("candidate_area"),
                "depth": state.get("candidate_depth"),
                "delay_ps": state.get("candidate_delay_ps"),
                "status": status_label,
                "tokens": call_tok,
                "note": state.get("last_error", status_label),
            })
            return {
                "candidate_ok": False,
                "preverified": False,
                "should_repair": False,
                "fail_stage": st,
                "last_error": state.get("last_error", status_label),
                "history": history,
            }
        status_label = {
            "llm_error": "LLM_ERR",
            "extract": "EXTRACT_FAIL",
            "synthesis": "SYNTH_FAIL",
            "equiv": f"EQUIV_{state.get('equiv_status', 'FAIL')}",
        }.get(st, "ERROR")
        return _fail_update(
            st,
            status_label,
            state.get("last_error", "portfolio branch failed"),
            area=state.get("candidate_area"),
            depth=state.get("candidate_depth"),
        )

    # 3.1 Previous LLM / extract / duplicate failure
    if not state.get("candidate_ok"):
        st = state.get("fail_stage", "extract")
        if st == "duplicate":
            history.append({
                "round": r_idx,
                "repair": rep_idx,
                "mode": mode,
                "area": None,
                "depth": None,
                "status": "DUP_SKIP",
                "tokens": call_tok,
                "note": state.get("last_error", "duplicate RTL"),
            })
            return {
                "candidate_ok": False,
                "preverified": False,
                "should_repair": False,
                "fail_stage": "duplicate",
                "last_error": state.get("last_error", "duplicate RTL"),
                "history": history,
            }
        return _fail_update(
            st,
            "LLM_ERR" if st == "llm_error" else "EXTRACT_FAIL",
            state.get("last_error", "extract failed"),
        )

    # 3.15 Fast 50ms syntax probe (fail fast before Yosys)
    syn_ok, syn_err = eda.quick_syntax_check(state["candidate_path"])
    if not syn_ok:
        return _fail_update("synthesis", "SYNTH_FAIL", syn_err)

    # 3.2 Yosys synthesis + PPA profiling
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    prof = eda.synthesize_and_profile(
        state["candidate_path"],
        state["top"],
        state["work_dir"],
        tag=tag,
        timeout=int(state.get("eda_timeout", 120)),
        eval_mode=eval_mode,
        constr_path=constr_path,
    )
    if not prof["ok"]:
        return _fail_update("synthesis", "SYNTH_FAIL", prof["error"])

    # 3.25 PPA prescreen: skip expensive equiv checks if PPA is clearly worse
    if _is_v4_plus(state.get("strategy", "")) and not state.get("mock_mode"):
        is_better, b_reason = eda.is_better_candidate(
            prof["area"], prof["depth"],
            float(state["best_area"]), int(state["best_depth"]), int(state["base_depth"]),
            base_area=float(state["base_area"]),
            eval_mode=eval_mode,
            cand_delay_ps=prof.get("delay_ps"),
            best_delay_ps=state.get("best_delay_ps"),
            base_delay_ps=state.get("base_delay_ps"),
            score_mode=score_mode,
        )
        is_near, _ = eda.is_near_best_candidate(
            prof["area"], prof["depth"],
            float(state["best_area"]), int(state["base_depth"]),
            float(state["near_best_area"]) if state.get("near_best_rtl") else None,
            int(state.get("near_best_depth")) if state.get("near_best_rtl") else None,
            eval_mode=eval_mode,
            cand_delay_ps=prof.get("delay_ps"),
            base_delay_ps=state.get("base_delay_ps"),
            near_best_delay_ps=state.get("near_best_delay_ps"),
            score_mode=score_mode,
        )
        if not is_better and _has_microarch_potential(prof, state):
            _log(
                f"[{case_name}] {tag} raw has microarch potential "
                f"(area={prof['area']:.3f}, seq={prof['seq_area']:.1f}, delay={prof.get('delay_ps')}); "
                "running cross-layer polish ..."
            )
            xl = local_opt.cross_layer_polish_llm_candidate(
                state["candidate_rtl"], dict(state), raw_prof=prof
            )
            if xl:
                _log(
                    f"[{case_name}] {tag} LLM+CrossLayer WIN ({xl['recipe']}): "
                    f"area={xl['area']:.3f}, delay={xl.get('delay_ps')}, ltp={xl['depth']} ({xl['equiv_src']})"
                )
                return {
                    "candidate_ok": True,
                    "preverified": False,
                    "should_repair": False,
                    "fail_stage": "",
                    "last_error": f"__xl_polished__:{xl['recipe']}",
                    "candidate_rtl": xl["rtl"],
                    "candidate_area": xl["area"],
                    "candidate_seq_area": xl["seq_area"],
                    "candidate_depth": xl["depth"],
                    "candidate_delay_ps": xl.get("delay_ps"),
                    "candidate_crit_path": xl.get("crit_path_summary", ""),
                    "candidate_summary": xl["summary"],
                    "candidate_ltp_steps": [],
                    "equiv_status": xl["equiv_status"],
                    "equiv_log_path": "",
                    "equiv_tb_source": xl["equiv_src"],
                    "candidate_equiv_evidence": xl.get("equiv_evidence", ""),
                }
        if not is_better and not is_near:
            _log(
                f"[{case_name}] {tag} PRESCREEN_SKIP: area={prof['area']:.3f}, "
                f"ltp={prof['depth']} ({b_reason})"
            )
            over_ps = None
            over_pct = None
            fail_slot = "AREA_NO_GAIN"
            if (
                eval_mode == "full_sta"
                and prof.get("delay_ps") is not None
                and state.get("base_delay_ps") is not None
                and float(prof["delay_ps"]) > float(state["base_delay_ps"]) + 1e-6
            ):
                fail_slot = "DELAY_PS_OVERRUN"
                bd = float(state["base_delay_ps"])
                over_ps = float(prof["delay_ps"]) - bd
                over_pct = (over_ps / bd * 100.0) if bd > 0 else 0.0
            history.append({
                "round": r_idx,
                "repair": rep_idx,
                "mode": mode,
                "area": prof["area"],
                "depth": prof["depth"],
                "delay_ps": prof.get("delay_ps"),
                "status": "PRESCREEN_SKIP",
                "failure_slot": fail_slot,
                "delay_overrun_ps": over_ps,
                "delay_overrun_pct": over_pct,
                "tokens": call_tok,
                "note": f"预筛跳过验证 ({b_reason})",
            })
            return {
                "candidate_ok": False,
                "preverified": False,
                "should_repair": False,
                "fail_stage": "prescreen",
                "last_error": b_reason,
                "candidate_area": prof["area"],
                "candidate_depth": prof["depth"],
                "candidate_delay_ps": prof.get("delay_ps"),
                "history": history,
            }

    # 3.3 Layered equivalence verification (L0/L1/L2)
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
        circuit_type=state.get("circuit_type", "auto"),
        enable_formal=bool(state.get("enable_formal", True)),
        formal_timeout=int(state.get("formal_timeout", 12)),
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
        f"[{case_name}] {tag} VERIFIED ({eq['status']}, {eq['tb_source']}): "
        f"area={prof['area']:.3f}, ltp={prof['depth']}"
    )
    return {
        "candidate_ok": True,
        "preverified": False,
        "should_repair": False,
        "fail_stage": "",
        "last_error": "",
        "candidate_area": prof["area"],
        "candidate_seq_area": prof["seq_area"],
        "candidate_depth": prof["depth"],
        "candidate_delay_ps": prof.get("delay_ps"),
        "candidate_crit_path": prof.get("crit_path_summary", ""),
        "candidate_summary": prof["summary"],
        "candidate_ltp_steps": prof.get("ltp_steps", []),
        "equiv_status": eq["status"],
        "equiv_log_path": eq["log_path"],
        "equiv_tb_source": eq["tb_source"],
        "candidate_equiv_evidence": eq.get("evidence", ""),
    }


def route_after_verify(state: OptState) -> Literal["optimize", "evaluate", "report"]:
    """Conditional edge after verify_node."""
    if state.get("fail_stage") == "llm_error":
        return "report"
    if state.get("should_repair"):
        return "optimize"
    return "evaluate"


def evaluate_node(
    state: OptState, allow_bonus_round: bool | None = None
) -> dict[str, Any]:
    """Node 4: Update Best-so-far, record trajectory, and decide next round or stop."""
    case_name = state.get("case_name", state.get("top", ""))
    if allow_bonus_round is None:
        allow_bonus_round = bool(state.get("allow_bonus_round", False))
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    mode = state.get("action_mode", "init")
    history = list(state.get("history", []))

    best_rtl = state["best_rtl"]
    best_area = float(state["best_area"])
    best_seq_area = float(state.get("best_seq_area", state.get("base_seq_area", 0.0)))
    best_depth = int(state["best_depth"])
    best_delay_ps = state.get("best_delay_ps")
    best_crit_path = state.get("best_crit_path", "")
    best_summary = state["best_summary"]
    best_round = int(state.get("best_round", 0))
    best_equiv = state.get("best_equiv", "BASELINE")
    best_equiv_evidence = state.get("best_equiv_evidence", "BASELINE")
    accepted = bool(state.get("accepted", False))
    streak = int(state.get("no_improve_streak", 0))
    stall_score = float(state.get("stall_score", 0.0))
    compact_best_rtl = state.get("compact_best_rtl", "")
    base_area = float(state["base_area"])
    base_depth = int(state["base_depth"])
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    base_delay_ps = state.get("base_delay_ps")

    near_best_rtl = state.get("near_best_rtl", "")
    near_best_area = float(state.get("near_best_area", 0.0))
    near_best_depth = int(state.get("near_best_depth", 0))
    near_best_delay_ps = state.get("near_best_delay_ps")
    near_best_crit_path = state.get("near_best_crit_path", "")
    near_best_summary = state.get("near_best_summary", "")
    near_best_round = int(state.get("near_best_round", 0))
    near_best_ltp_steps = list(state.get("near_best_ltp_steps") or [])
    candidate_ltp_steps = list(state.get("candidate_ltp_steps") or [])
    depth_fix_attempts = int(state.get("depth_fix_attempts", 0))
    near_best_updated = False
    strategy = state.get("strategy", "langgraph_v2")
    made_new_best = False
    legal_no_gain = False
    rescued_success = False

    if state.get("candidate_ok"):
        prev_tok = sum(int(h.get("tokens", 0)) for h in history)
        call_tok = max(0, int(state.get("total_tokens", 0)) - prev_tok)
        cand_area = float(state["candidate_area"])
        cand_depth = int(state["candidate_depth"])
        cand_delay_ps = state.get("candidate_delay_ps")
        better, reason = eda.is_better_candidate(
            cand_area=cand_area,
            cand_depth=cand_depth,
            best_area=best_area,
            best_depth=best_depth,
            base_depth=base_depth,
            base_area=base_area,
            eval_mode=eval_mode,
            cand_delay_ps=cand_delay_ps,
            best_delay_ps=best_delay_ps,
            base_delay_ps=base_delay_ps,
            score_mode=score_mode,
        )
        if better:
            prev_best_area = best_area
            best_rtl = state["candidate_rtl"]
            best_area = cand_area
            best_seq_area = float(state.get("candidate_seq_area", best_seq_area))
            best_depth = cand_depth
            best_delay_ps = cand_delay_ps
            best_crit_path = state.get("candidate_crit_path", "")
            best_summary = state["candidate_summary"]
            best_round = r_idx
            best_equiv = state.get("equiv_status", "PASS")
            best_equiv_evidence = state.get("candidate_equiv_evidence") or "PASS"
            accepted = True
            streak = 0
            made_new_best = True
            compact_best_rtl = ""
            gain_on_prev = (
                max(0.0, (prev_best_area - best_area) / prev_best_area)
                if prev_best_area > 0 else 0.0
            )
            note = f"NEW BEST ({reason})"
            _log(
                f"[{case_name}] Round {r_idx} NEW BEST: "
                f"area={best_area:.3f} (base {base_area:.3f}), ltp={best_depth}"
            )
            already_xl = str(state.get("last_error", "")).startswith("__xl_polished__:")
            if already_xl:
                xl_lbl = str(state.get("last_error", "")).split(":", 1)[1]
                note += f" [LLM+CrossLayer: {xl_lbl}]"
                compact_best_rtl = state.get("compact_best_rtl") or state.get("baseline_rtl", "")
            elif _is_v4_plus(strategy) and not _is_bloated_netlist(
                state["candidate_rtl"], state.get("baseline_rtl", "")
            ):
                polish_state = dict(state)
                polish_state["candidate_area"] = cand_area
                polish_state["candidate_depth"] = cand_depth
                polish_state["candidate_delay_ps"] = cand_delay_ps
                polished = local_opt.polish_best_with_xsafe_abc(
                    state["candidate_rtl"], polish_state
                )
                if polished:
                    best_rtl = polished["rtl"]
                    best_area = float(polished["area"])
                    best_seq_area = float(polished.get("seq_area", best_seq_area))
                    best_depth = int(polished["depth"])
                    best_delay_ps = polished.get("delay_ps")
                    best_crit_path = polished.get("crit_path_summary", "")
                    best_summary = polished["summary"]
                    best_equiv = polished["equiv_status"]
                    best_equiv_evidence = polished.get("equiv_evidence") or "PASS"
                    compact_best_rtl = state["candidate_rtl"]
                    cand_area = best_area
                    cand_depth = best_depth
                    cand_delay_ps = best_delay_ps
                    note += (
                        f" + Post-LLM xsafe-ABC polish ({polished['recipe']}): "
                        f"area={best_area:.3f}, ltp={best_depth}"
                    )
                    _log(
                        f"[{case_name}] Round {r_idx} POST-LLM POLISH WIN "
                        f"({polished['recipe']}): area={best_area:.3f}, ltp={best_depth}"
                    )
            if gain_on_prev >= 0.02:
                stall_score = 0.0
            else:
                stall_score *= max(0.0, 1.0 - gain_on_prev / 0.03)
            if near_best_rtl and best_area <= near_best_area:
                near_best_rtl = ""
                near_best_area = 0.0
                near_best_depth = 0
                near_best_delay_ps = None
                near_best_crit_path = ""
                near_best_summary = ""
                near_best_round = 0
                near_best_ltp_steps = []
            db_p = state.get("experience_db", "")
            if db_p and prompts.should_use_experience(state):
                da = ((best_area - base_area) / base_area * 100.0) if base_area > 0 else 0.0
                dd = ((best_depth - base_depth) / base_depth * 100.0) if base_depth > 0 else 0.0
                lesson = _extract_plan_lesson(state.get("last_raw_response", ""))
                if lesson:
                    experience.record_skill(
                        db_p,
                        state.get("circuit_type", "comb"),
                        list(state.get("archetype_tags") or []),
                        lesson,
                        da,
                        dd,
                    )
        else:
            streak += 1
            legal_no_gain = True
            stall_score += 1.0
            pct = ((cand_area - base_area) / base_area * 100.0) if base_area > 0 else 0.0
            over_timing = (
                (
                    eval_mode == "full_sta"
                    and cand_delay_ps is not None
                    and base_delay_ps is not None
                    and float(cand_delay_ps) > float(base_delay_ps) + 1e-6
                )
                or (eval_mode != "full_sta" and cand_depth > base_depth)
            )
            if strategy != "langgraph_v1" and over_timing:
                is_near, near_reason = eda.is_near_best_candidate(
                    cand_area=cand_area,
                    cand_depth=cand_depth,
                    best_area=best_area,
                    base_depth=base_depth,
                    near_best_area=near_best_area if near_best_rtl else None,
                    near_best_depth=near_best_depth if near_best_rtl else None,
                    eval_mode=eval_mode,
                    cand_delay_ps=cand_delay_ps,
                    base_delay_ps=base_delay_ps,
                    near_best_delay_ps=near_best_delay_ps if near_best_rtl else None,
                    score_mode=score_mode,
                )
                if is_near:
                    near_best_rtl = state["candidate_rtl"]
                    near_best_area = cand_area
                    near_best_depth = cand_depth
                    near_best_delay_ps = cand_delay_ps
                    near_best_crit_path = state.get("candidate_crit_path", "")
                    near_best_summary = state["candidate_summary"]
                    near_best_round = r_idx
                    near_best_ltp_steps = list(candidate_ltp_steps)
                    near_best_updated = True
                    if eval_mode == "full_sta" and cand_delay_ps is not None and base_delay_ps is not None:
                        note = (
                            f"面积已降 {pct:+.1f}% 但 delay={float(cand_delay_ps):.2f}>{float(base_delay_ps):.2f}ps，"
                            f"已缓存为 near_best ({near_reason})"
                        )
                        _log(
                            f"[{case_name}] Round {r_idx} NEAR BEST cached ({near_reason}): "
                            f"area={cand_area:.3f} ({pct:+.1f}%), delay={float(cand_delay_ps):.2f}>{float(base_delay_ps):.2f}ps"
                        )
                    else:
                        note = (
                            f"面积已降 {pct:+.1f}% 但 ltp={cand_depth}>{base_depth}，"
                            f"已缓存为 near_best ({near_reason})"
                        )
                        _log(
                            f"[{case_name}] Round {r_idx} NEAR BEST cached ({near_reason}): "
                            f"area={cand_area:.3f} ({pct:+.1f}%), ltp={cand_depth}>{base_depth}"
                        )
                    # Post-LLM zero-token ABC level/balance rescue for near_best!
                    if _is_v4_plus(strategy):
                        rescued = local_opt.rescue_near_best_with_abc(state["candidate_rtl"], dict(state))
                        if rescued:
                            best_rtl = rescued["rtl"]
                            best_area = float(rescued["area"])
                            best_seq_area = float(rescued.get("seq_area", best_seq_area))
                            best_depth = int(rescued["depth"])
                            best_delay_ps = rescued.get("delay_ps")
                            best_crit_path = rescued.get("crit_path_summary", "")
                            best_summary = rescued["summary"]
                            best_round = r_idx
                            best_equiv = rescued["equiv_status"]
                            best_equiv_evidence = rescued.get("equiv_evidence") or "PASS"
                            accepted = True
                            streak = 0
                            rescued_success = True
                            compact_best_rtl = ""
                            near_best_updated = False
                            near_best_rtl = ""
                            near_best_delay_ps = None
                            near_best_crit_path = ""
                            near_best_ltp_steps = []
                            if eval_mode == "full_sta" and best_delay_ps is not None and base_delay_ps is not None:
                                if score_mode == "weighted":
                                    timing_msg = f"delay={float(best_delay_ps):.2f}ps (base {float(base_delay_ps):.2f}ps), ltp={best_depth}"
                                else:
                                    timing_msg = f"delay={float(best_delay_ps):.2f}<={float(base_delay_ps):.2f}ps, ltp={best_depth}"
                            else:
                                timing_msg = f"ltp={best_depth}<={base_depth}"
                            note = (
                                f"POST-ABC救活 {rescued['recipe']}! "
                                f"area={best_area:.3f}, {timing_msg} ({rescued['equiv_src']})"
                            )
                            _log(
                                f"[{case_name}] Round {r_idx} RESCUED by {rescued['recipe']}: "
                                f"area={best_area:.3f}, {timing_msg}"
                            )
                            db_p = state.get("experience_db", "")
                            if db_p and prompts.should_use_experience(state):
                                da = ((best_area - base_area) / base_area * 100.0) if base_area > 0 else 0.0
                                dd = ((best_depth - base_depth) / base_depth * 100.0) if base_depth > 0 else 0.0
                                experience.record_skill(
                                    db_p,
                                    state.get("circuit_type", "comb"),
                                    list(state.get("archetype_tags") or []),
                                    f"{_extract_plan_lesson(state.get('last_raw_response', ''))} + {rescued['recipe']}",
                                    da,
                                    dd,
                                )
                else:
                    if (
                        eval_mode == "full_sta"
                        and cand_delay_ps is not None
                        and base_delay_ps is not None
                    ):
                        over_ps = float(cand_delay_ps) - float(base_delay_ps)
                        over_pct = (
                            over_ps / float(base_delay_ps) * 100.0
                            if float(base_delay_ps) > 0 else 0.0
                        )
                        note = (
                            f"拒绝: 面积 {pct:+.1f}% 且 delay={float(cand_delay_ps):.2f}"
                            f">{float(base_delay_ps):.2f} ps（超基线 +{over_ps:.2f} ps / +{over_pct:.1f}%），"
                            f"{near_reason}"
                        )
                    else:
                        note = (
                            f"拒绝: 面积 {pct:+.1f}% 且 ltp={cand_depth}>{base_depth} ({near_reason})"
                        )
                    _log(f"[{case_name}] Round {r_idx} no improvement: {reason} / {near_reason} (streak={streak})")
            elif abs(cand_area - best_area) < 1e-6 and cand_depth == best_depth:
                note = "网表指标与当前最优完全相同，下轮需更换实质性重构手法"
                _log(f"[{case_name}] Round {r_idx} no improvement: identical_ppa (streak={streak})")
            else:
                note = f"kept previous best ({reason})"
                _log(f"[{case_name}] Round {r_idx} no improvement: {reason} (streak={streak})")

        fail_slot = ""
        overrun_ps = None
        overrun_pct = None
        if not better and not rescued_success:
            if (
                eval_mode == "full_sta"
                and cand_delay_ps is not None
                and base_delay_ps is not None
                and float(cand_delay_ps) > float(base_delay_ps) + 1e-6
            ):
                fail_slot = "DELAY_PS_OVERRUN"
                overrun_ps = float(cand_delay_ps) - float(base_delay_ps)
                overrun_pct = (
                    overrun_ps / float(base_delay_ps) * 100.0
                    if float(base_delay_ps) > 0 else 0.0
                )
            else:
                fail_slot = "AREA_NO_GAIN"
        history.append({
            "round": r_idx,
            "repair": rep_idx,
            "mode": mode,
            "area": cand_area,
            "depth": cand_depth,
            "delay_ps": cand_delay_ps,
            "status": state.get("equiv_status", "PASS"),
            "failure_slot": fail_slot,
            "delay_overrun_ps": overrun_ps,
            "delay_overrun_pct": overrun_pct,
            "tokens": call_tok,
            "note": note,
        })
        if rescued_success:
            stall_score = 0.0
            made_new_best = True
            legal_no_gain = False
    else:
        streak += 1
        last_status = str(history[-1].get("status", "")) if history else ""
        stall_score += 1.0 if last_status in ("PRESCREEN_SKIP", "DUP_SKIP") else 2.0
        db_p = state.get("experience_db", "")
        if db_p and state.get("fail_stage") == "equiv" and prompts.should_use_experience(state):
            experience.record_anti_pattern(
                db_p,
                state.get("circuit_type", "comb"),
                list(state.get("archetype_tags") or []),
                eda.summarize_error_note("equiv", state.get("last_error", "")),
            )

    max_rounds = int(state.get("max_rounds", 3))
    patience = int(state.get("patience", 2))
    max_tokens = int(state.get("max_total_tokens", 30000))
    total_tokens = int(state.get("total_tokens", 0))
    last_status = str(history[-1].get("status", "")) if history else ""

    r1_stop_reason = ""
    base_area_gain = (base_area - best_area) / base_area if base_area > 0 else 0.0
    if eval_mode == "full_sta" and base_delay_ps is not None and best_delay_ps is not None and float(base_delay_ps) > 0:
        base_delay_gain = (float(base_delay_ps) - float(best_delay_ps)) / float(base_delay_ps)
    else:
        base_delay_gain = (base_depth - best_depth) / base_depth if base_depth > 0 else 0.0
    local_weighted = (
        eda.ppa_weighted_score(
            best_area,
            float(best_delay_ps) if best_delay_ps is not None else float(best_depth),
            base_area,
            float(base_delay_ps) if base_delay_ps is not None else float(base_depth),
            eval_mode=eval_mode,
        )
        if score_mode == "weighted" and base_area > 0
        else 0.0
    )
    has_struct_hints = bool(state.get("structural_hints"))
    high_leverage_hints = bool(
        set(state.get("structural_hints") or [])
        & {"serial_arith_into_acc", "iter_multi_twos_comp"}
    )
    if score_mode == "weighted" and eval_mode == "full_sta":
        # Tiered saturation gate: keep R2 only when substantial unresolved
        # microarchitecture upside remains. Always runs real R1 LLM.
        local_significant = (
            best_round == 0
            and accepted
            and local_weighted >= 0.12
        )
        local_saturated = (
            best_round == 0
            and accepted
            and local_weighted >= 0.08
            and not high_leverage_hints
        )
        llm_breakthrough = (
            made_new_best
            and local_weighted >= 0.06
        )
    else:
        local_significant = (
            best_round == 0
            and accepted
            and (base_area_gain >= 0.015 or base_delay_gain >= 0.10 or local_weighted >= 0.02)
        )
        local_saturated = False
        llm_breakthrough = False
    allow_r2_struct = (
        score_mode == "weighted"
        and eval_mode == "full_sta"
        and has_struct_hints
        and local_weighted < 0.08
        and total_tokens < 12000
        and max_rounds > 1
    )
    r1_benign = (
        not made_new_best
        and (
            legal_no_gain
            or (not state.get("candidate_ok") and last_status in ("PRESCREEN_SKIP", "DUP_SKIP"))
        )
    )
    # ARES-style cheap convergence after a completed R1:
    #   (a) tiny pure-combinational circuits saturate quickly;
    #   (b) any other R1 with zero gain and no Pareto near_best also stops.
    # An on_stall library that has not yet been shown keeps one escalation slot.
    # Fast stop only ends the loop: it never discards best-so-far.
    r1_no_near = not near_best_updated and not near_best_rtl
    r1_zero_gain = not made_new_best and not rescued_success
    small_comb_saturated = (
        state.get("circuit_type") == "comb"
        and base_area > 0.0
        and base_area < 60.0
        and r1_no_near
    )
    pending_stall_skill = _pending_stall_skill_escalation(state)
    if _ares_fast_stop_enabled() and r_idx == 1 and r1_no_near:
        if llm_breakthrough:
            r1_stop_reason = "r1_early_stop_llm_breakthrough"
        elif local_significant and r1_benign:
            r1_stop_reason = "r1_early_stop_local_significant"
        elif local_saturated and r1_benign:
            r1_stop_reason = "r1_early_stop_local_saturated"
        elif small_comb_saturated:
            r1_stop_reason = "r1_early_stop_small_comb_saturated"
        elif r1_zero_gain and not pending_stall_skill and not allow_r2_struct:
            r1_stop_reason = "r1_early_stop_zero_gain"
    if r1_stop_reason:
        _log(
            f"[{case_name}] R1 early stop ({r1_stop_reason}); "
            f"local_area_gain={base_area_gain * 100:.2f}%, zero_gain={r1_zero_gain}, "
            f"stall={stall_score:.2f}"
        )

    # One bounded bonus round for a high-quality un-rescued near_best or a
    # recoverable zero-gain miss. Never extends past max_rounds + 1.
    bonus_round = False
    bonus_near = False
    if (
        allow_bonus_round
        and r_idx == max_rounds
        and total_tokens < int(max_tokens * 0.55)
        and not r1_stop_reason
    ):
        quality_near = (
            bool(near_best_rtl)
            and near_best_area <= best_area * 0.97
            and depth_fix_attempts < 2
        )
        recoverable = (not accepted) and last_status in ("EQUIV_FAIL", "PRESCREEN_SKIP")
        if quality_near or recoverable:
            bonus_round = True
            bonus_near = quality_near
            _log(
                f"[{case_name}] Bonus round enabled "
                f"(quality_near={quality_near}, recoverable={recoverable}, "
                f"tokens={total_tokens}<{int(max_tokens * 0.55)})"
            )

    # Avoid early-stopping immediately after discovering a promising near-best candidate
    can_depth_fix = (near_best_updated or bonus_near) and depth_fix_attempts < 2
    if can_depth_fix and streak >= patience:
        streak = max(0, patience - 1)

    stop_reason = ""
    if total_tokens >= max_tokens:
        stop_reason = f"token_budget_reached ({total_tokens}>={max_tokens})"
    elif r1_stop_reason:
        stop_reason = r1_stop_reason
    elif r_idx >= max_rounds:
        stop_reason = "" if bonus_round else f"max_rounds_reached ({max_rounds})"
    elif streak >= patience:
        stop_reason = f"early_stop_no_improve ({streak})"

    upd: dict[str, Any] = {
        "best_rtl": best_rtl,
        "best_area": best_area,
        "best_seq_area": best_seq_area,
        "best_depth": best_depth,
        "best_delay_ps": best_delay_ps,
        "best_crit_path": best_crit_path,
        "best_summary": best_summary,
        "best_round": best_round,
        "best_equiv": best_equiv,
        "best_equiv_evidence": best_equiv_evidence,
        "accepted": accepted,
        "no_improve_streak": streak,
        "stall_score": stall_score,
        "compact_best_rtl": compact_best_rtl,
        "near_best_rtl": near_best_rtl,
        "near_best_area": near_best_area,
        "near_best_depth": near_best_depth,
        "near_best_delay_ps": near_best_delay_ps,
        "near_best_crit_path": near_best_crit_path,
        "near_best_summary": near_best_summary,
        "near_best_round": near_best_round,
        "near_best_ltp_steps": near_best_ltp_steps,
        "depth_fix_attempts": depth_fix_attempts,
        "history": history,
        "stop_reason": stop_reason,
    }
    if not stop_reason:
        upd["round_idx"] = r_idx + 1
        upd["repair_idx"] = 0
        if can_depth_fix:
            upd["action_mode"] = "depth_fix"
            upd["depth_fix_attempts"] = depth_fix_attempts + 1
            if eval_mode == "full_sta" and base_delay_ps is not None:
                target_txt = f"delay_ps<={float(base_delay_ps):.2f}ps"
            else:
                target_txt = f"ltp<={base_depth}"
            _log(
                f"[{case_name}] Scheduling Round {r_idx + 1} as depth_fix "
                f"(attempt #{depth_fix_attempts + 1}, target {target_txt})"
            )
        else:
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
    builder.add_conditional_edges(
        "analyze",
        route_after_analyze,
        {
            "optimize": "optimize",
            "report": "report",
        },
    )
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
