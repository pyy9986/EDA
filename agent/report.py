"""Report generation, Best-so-far RTL emission, and CSV experiment logging."""

from __future__ import annotations

import csv
import datetime
import os
import subprocess
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CSV_PATH = os.path.join(ROOT_DIR, "experiments", "results.csv")
STA_CSV_PATH = os.path.join(ROOT_DIR, "experiments", "results_sta.csv")

CSV_FIELDS = [
    "timestamp",
    "exp_tag",
    "git_commit",
    "model",
    "strategy",
    "case",
    "top",
    "base_area",
    "opt_area",
    "area_delta_pct",
    "base_depth",
    "opt_depth",
    "depth_delta_pct",
    "equiv",
    "accepted",
    "rounds",
    "llm_calls",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "elapsed_sec",
    "stop_reason",
]

STA_CSV_FIELDS = [
    "timestamp",
    "exp_tag",
    "git_commit",
    "eval_mode",
    "model",
    "strategy",
    "case",
    "top",
    "base_area",
    "opt_area",
    "area_delta_pct",
    "base_seq_area",
    "opt_seq_area",
    "base_delay_ps",
    "opt_delay_ps",
    "delay_delta_pct",
    "base_depth",
    "opt_depth",
    "depth_delta_pct",
    "equiv",
    "equiv_evidence",
    "accepted",
    "rounds",
    "llm_calls",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "elapsed_sec",
    "stop_reason",
]


def _git_short_hash() -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if p.returncode == 0:
            return p.stdout.strip()
    except Exception:
        pass
    return "unknown"


def _pct(base: float, opt: float) -> float:
    if base == 0:
        return 0.0
    return (opt - base) / base * 100.0


def build_case_report(state: dict[str, Any]) -> str:
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    base_area = float(state.get("base_area", 0.0))
    opt_area = float(state.get("best_area", base_area))
    base_seq_area = float(state.get("base_seq_area", 0.0))
    opt_seq_area = float(state.get("best_seq_area", base_seq_area))
    base_depth = int(state.get("base_depth", 0))
    opt_depth = int(state.get("best_depth", base_depth))
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    is_full_sta = eval_mode == "full_sta"
    score_mode = str(state.get("score_mode", "strict") or "strict")
    base_delay_ps = state.get("base_delay_ps")
    opt_delay_ps = state.get("best_delay_ps") if state.get("best_delay_ps") is not None else base_delay_ps
    area_delta = _pct(base_area, opt_area)
    depth_delta = _pct(float(base_depth), float(opt_depth))
    delay_delta = (
        _pct(float(base_delay_ps), float(opt_delay_ps))
        if (is_full_sta and base_delay_ps is not None and opt_delay_ps is not None)
        else 0.0
    )
    weighted_gain = 0.5 * (-area_delta) + 0.3 * (-delay_delta if is_full_sta else -depth_delta)

    accepted = bool(state.get("accepted", False))
    best_round = int(state.get("best_round", 0))
    best_equiv = state.get("best_equiv", "BASELINE")
    best_equiv_evidence = state.get("best_equiv_evidence", "BASELINE")
    elapsed = float(state.get("elapsed_sec", 0.0))
    p_tok = int(state.get("prompt_tokens", 0))
    c_tok = int(state.get("completion_tokens", 0))
    t_tok = int(state.get("total_tokens", 0))
    llm_calls = int(state.get("llm_calls", 0))
    stop_reason = state.get("stop_reason", "")
    ctype = "时序 (Sequential)" if state.get("circuit_type") == "seq" else "组合 (Combinational)"

    if accepted:
        if is_full_sta and base_delay_ps is not None and opt_delay_ps is not None:
            verdict_line = (
                f"**[PASS] 接受优化**（采纳第 {best_round} 轮最优合法版本；"
                f"完整面积变化 `{area_delta:+.2f}%`，ABC 静态延时变化 `{delay_delta:+.2f}%`，"
                f"`ltp` 参考变化 `{depth_delta:+.2f}%`）"
            )
        else:
            verdict_line = (
                f"**[PASS] 接受优化**（采纳第 {best_round} 轮最优合法版本；"
                f"面积变化 `{area_delta:+.2f}%`，逻辑深度变化 `{depth_delta:+.2f}%`）"
            )
    else:
        verdict_line = (
            "**[FALLBACK] 回滚至基线 RTL**（未找到同时满足等价性与延时约束的更优版本，已安全输出原始基线）"
        )
        if state.get("near_best_rtl"):
            nb_area = float(state.get("near_best_area", base_area))
            nb_depth = int(state.get("near_best_depth", base_depth))
            nb_pct = _pct(base_area, nb_area)
            if is_full_sta and state.get("near_best_delay_ps") is not None and base_delay_ps is not None:
                nb_delay = float(state["near_best_delay_ps"])
                verdict_line += (
                    f"\n\n> 注：第 {state.get('near_best_round', '?')} 轮曾发现低面积等价候选 "
                    f"`area={nb_area:.3f}µm² ({nb_pct:+.2f}%)`, `delay={nb_delay:.2f}>{float(base_delay_ps):.2f}ps`，"
                    "但未能将延时压回基线以内，已严格按铁律回滚输出基线。"
                )
            else:
                verdict_line += (
                    f"\n\n> 注：第 {state.get('near_best_round', '?')} 轮曾发现低面积等价候选 "
                    f"`area={nb_area:.3f}µm² ({nb_pct:+.2f}%)`, `ltp={nb_depth}>{base_depth}`，"
                    "但未能将深度压回基线以内，已严格按铁律回滚输出基线。"
                )

    archetype_summary = state.get("archetype_summary", "未启用")
    metric_rows = [
        f"| 完整芯片面积 (µm²) | {base_area:.3f} | {opt_area:.3f} | {area_delta:+.2f}% |"
        if is_full_sta
        else f"| 芯片面积 (µm²) | {base_area:.3f} | {opt_area:.3f} | {area_delta:+.2f}% |"
    ]
    if is_full_sta:
        metric_rows.append(
            f"| 其中寄存器面积 (µm²) | {base_seq_area:.3f} | {opt_seq_area:.3f} | {_pct(base_seq_area, opt_seq_area):+.2f}% |"
            if base_seq_area > 0
            else f"| 其中寄存器面积 (µm²) | {base_seq_area:.3f} | {opt_seq_area:.3f} | +0.00% |"
        )
        if base_delay_ps is not None and opt_delay_ps is not None:
            metric_rows.append(
                f"| ABC 静态时序延时 (ps, 估算) | {float(base_delay_ps):.2f} | {float(opt_delay_ps):.2f} | {delay_delta:+.2f}% |"
            )
            metric_rows.append(
                f"| 综合加权收益 (`0.5×面积降% + 0.3×延时降%`) | 0.00 | {weighted_gain:+.2f} | `score_mode={score_mode}` |"
            )
        metric_rows.append(f"| 逻辑深度 (`ltp`, 仅作参考) | {base_depth} | {opt_depth} | {depth_delta:+.2f}% |")
    else:
        metric_rows.append(f"| 逻辑深度 (`ltp`) | {base_depth} | {opt_depth} | {depth_delta:+.2f}% |")

    lines = [
        f"# RTL 自动优化报告 — {state.get('case_name', state.get('top', ''))}",
        "",
        f"- **生成时间**：{ts}",
        f"- **基线文件**：`{state.get('baseline_path', '')}`",
        f"- **顶层模块**：`{state.get('top', '')}`（{ctype}）",
        f"- **评测口径**：`{eval_mode}`" + ("（`synth -flatten; dfflibmap; abc -constr; stat -liberty`；`INV_X1 / 10 fF / WireLoad=none`）" if is_full_sta else "（历史 Demo 简化口径）"),
        f"- **静态识别方向**：{archetype_summary}",
        f"- **模型 / 策略**：`{state.get('model_name', '-')}` / `{state.get('strategy', 'langgraph_sta')}`",
        f"- **停止原因**：`{stop_reason}`",
        "",
        "## 1. 核心 PPA 与成本汇总",
        "",
        "| 指标 | 基线 | 最终最优 | 变化 |",
        "| :--- | :---: | :---: | :---: |",
        *metric_rows,
        f"| 等价性状态 | — | {best_equiv} | {'PASS' if accepted else 'FALLBACK'} |",
        f"| 验证证据等级 | — | {best_equiv_evidence} | — |",
        f"| LLM 调用次数 | — | {llm_calls} | — |",
        f"| Token 消耗 (in / out / total) | — | {p_tok} / {c_tok} / {t_tok} | — |",
        f"| 端到端耗时 (s) | — | {elapsed:.2f} | — |",
        "",
        "## 2. 验收结论",
        "",
        verdict_line,
        "",
        "## 3. 多轮演进轨迹",
        "",
        "| 轮次 | 修复次 | 模式 | 面积 (µm²) | 延时 (ps) | 深度 (`ltp`) | 验证状态 | 本次 Token | 备注 |"
        if is_full_sta
        else "| 轮次 | 修复次 | 模式 | 面积 (µm²) | 深度 (`ltp`) | 验证状态 | 本次 Token | 备注 |",
        "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |"
        if is_full_sta
        else "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]

    for item in state.get("history", []):
        a_str = f"{item['area']:.3f}" if item.get("area") is not None else "-"
        d_str = str(item["depth"]) if item.get("depth") is not None else "-"
        ps_str = f"{float(item['delay_ps']):.2f}" if item.get("delay_ps") is not None else "-"
        tok_str = str(item.get("tokens", 0))
        note = str(item.get("note", "")).replace("|", "/").replace("\n", " ")
        if is_full_sta:
            lines.append(
                f"| {item.get('round', '-')} | {item.get('repair', 0)} | {item.get('mode', '-')} "
                f"| {a_str} | {ps_str} | {d_str} | {item.get('status', '-')} | {tok_str} | {note} |"
            )
        else:
            lines.append(
                f"| {item.get('round', '-')} | {item.get('repair', 0)} | {item.get('mode', '-')} "
                f"| {a_str} | {d_str} | {item.get('status', '-')} | {tok_str} | {note} |"
            )

    if is_full_sta:
        lines.extend([
            "",
            "> **证据边界**：上述延时为 **ABC 静态时序估算**（Nangate45 typical、`WireLoad = \"none\"`、`set_driving_cell INV_X1`、`set_load 10` fF），不含布局布线寄生、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核。",
        ])

    lines.extend([
        "",
        "## 4. 最优版本综合画像",
        "",
        state.get("best_summary") or state.get("base_summary", ""),
        "",
    ])
    return "\n".join(lines)


def write_case_outputs(state: dict[str, Any]) -> tuple[str, str, str]:
    outdir = state["outdir"]
    os.makedirs(outdir, exist_ok=True)
    final_rtl_path = os.path.join(outdir, "optimized.v")
    report_path = os.path.join(outdir, "report.md")

    best_rtl = state.get("best_rtl") or state.get("baseline_rtl", "")
    with open(final_rtl_path, "w", encoding="utf-8") as fh:
        fh.write(best_rtl.rstrip() + "\n")

    report_text = build_case_report(state)
    with open(report_path, "w", encoding="utf-8") as fh:
        fh.write(report_text)

    if state.get("record_csv", True):
        eval_mode = str(state.get("eval_mode", "demo") or "demo")
        target_csv = state.get("csv_path") or (STA_CSV_PATH if eval_mode == "full_sta" else DEFAULT_CSV_PATH)
        append_csv_record(state, target_csv)

    return final_rtl_path, report_path, report_text


def append_csv_record(state: dict[str, Any], csv_path: str = DEFAULT_CSV_PATH) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    is_full_sta = eval_mode == "full_sta"
    base_area = float(state.get("base_area", 0.0))
    opt_area = float(state.get("best_area", base_area))
    base_seq_area = float(state.get("base_seq_area", 0.0))
    opt_seq_area = float(state.get("best_seq_area", base_seq_area))
    base_depth = int(state.get("base_depth", 0))
    opt_depth = int(state.get("best_depth", base_depth))

    if is_full_sta:
        base_delay_ps = float(state.get("base_delay_ps") or 0.0)
        opt_delay_ps = float(state.get("best_delay_ps") if state.get("best_delay_ps") is not None else base_delay_ps)
        fields = STA_CSV_FIELDS
        row = {
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "exp_tag": state.get("exp_tag", "default"),
            "git_commit": _git_short_hash(),
            "eval_mode": eval_mode,
            "model": state.get("model_name", "-"),
            "strategy": state.get("strategy", "langgraph_sta"),
            "case": state.get("case_name", ""),
            "top": state.get("top", ""),
            "base_area": f"{base_area:.3f}",
            "opt_area": f"{opt_area:.3f}",
            "area_delta_pct": f"{_pct(base_area, opt_area):+.2f}",
            "base_seq_area": f"{base_seq_area:.3f}",
            "opt_seq_area": f"{opt_seq_area:.3f}",
            "base_delay_ps": f"{base_delay_ps:.2f}",
            "opt_delay_ps": f"{opt_delay_ps:.2f}",
            "delay_delta_pct": f"{_pct(base_delay_ps, opt_delay_ps):+.2f}",
            "base_depth": str(base_depth),
            "opt_depth": str(opt_depth),
            "depth_delta_pct": f"{_pct(float(base_depth), float(opt_depth)):+.2f}",
            "equiv": state.get("best_equiv", "BASELINE"),
            "equiv_evidence": state.get("best_equiv_evidence", "BASELINE"),
            "accepted": "1" if state.get("accepted") else "0",
            "rounds": str(state.get("round_idx", 0)),
            "llm_calls": str(state.get("llm_calls", 0)),
            "prompt_tokens": str(state.get("prompt_tokens", 0)),
            "completion_tokens": str(state.get("completion_tokens", 0)),
            "total_tokens": str(state.get("total_tokens", 0)),
            "elapsed_sec": f"{float(state.get('elapsed_sec', 0.0)):.2f}",
            "stop_reason": state.get("stop_reason", ""),
        }
    else:
        fields = CSV_FIELDS
        row = {
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "exp_tag": state.get("exp_tag", "default"),
            "git_commit": _git_short_hash(),
            "model": state.get("model_name", "-"),
            "strategy": state.get("strategy", "langgraph_v1"),
            "case": state.get("case_name", ""),
            "top": state.get("top", ""),
            "base_area": f"{base_area:.3f}",
            "opt_area": f"{opt_area:.3f}",
            "area_delta_pct": f"{_pct(base_area, opt_area):+.2f}",
            "base_depth": str(base_depth),
            "opt_depth": str(opt_depth),
            "depth_delta_pct": f"{_pct(float(base_depth), float(opt_depth)):+.2f}",
            "equiv": state.get("best_equiv", "BASELINE"),
            "accepted": "1" if state.get("accepted") else "0",
            "rounds": str(state.get("round_idx", 0)),
            "llm_calls": str(state.get("llm_calls", 0)),
            "prompt_tokens": str(state.get("prompt_tokens", 0)),
            "completion_tokens": str(state.get("completion_tokens", 0)),
            "total_tokens": str(state.get("total_tokens", 0)),
            "elapsed_sec": f"{float(state.get('elapsed_sec', 0.0)):.2f}",
            "stop_reason": state.get("stop_reason", ""),
        }

    need_header = not os.path.isfile(csv_path) or os.path.getsize(csv_path) == 0
    if not need_header:
        with open(csv_path, encoding="utf-8") as fh:
            first_line = fh.readline().strip()
        if first_line != ",".join(fields):
            # Preserve old file if schema differs only if it has data rows; overwrite if header-only
            with open(csv_path, encoding="utf-8") as fh:
                all_lines = [ln for ln in fh.readlines() if ln.strip()]
            if len(all_lines) <= 1:
                need_header = True
                mode = "w"
            else:
                mode = "a"
        else:
            mode = "a"
    else:
        mode = "w"

    with open(csv_path, mode, encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        if need_header:
            writer.writeheader()
        writer.writerow(row)


def write_batch_summary(results: list[dict[str, Any]], out_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    is_full_sta = any(r.get("eval_mode") == "full_sta" for r in results)
    lines = [
        "# 批量 RTL 自动优化汇总报告",
        "",
        f"- **生成时间**：{ts}",
        f"- **用例数量**：{len(results)}",
        f"- **评测口径**：{'`full_sta`（含寄存器完整面积 + ABC Liberty 静态时序估算，INV_X1 / 10 fF / WireLoad=none）' if is_full_sta else '`demo`（历史简化口径）'}",
        "",
        "| 用例 | 模块 | 类型 | 完整面积 base→opt | 面积变化 | 寄存器(base→opt) | 延时 base→opt (ps) | 延时变化 | 等价 | 接受 | Tokens | 耗时(s) |"
        if is_full_sta
        else "| 用例 | 模块 | 类型 | 基线面积 | 最优面积 | 面积变化 | 基线深度 | 最优深度 | 等价 | 接受 | Tokens | 耗时(s) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    total_tokens = 0
    total_sec = 0.0
    accepted_cnt = 0
    area_deltas: list[float] = []
    delay_deltas: list[float] = []

    for r in results:
        ba = float(r.get("base_area", 0.0))
        oa = float(r.get("best_area", ba))
        bsa = float(r.get("base_seq_area", 0.0))
        osa = float(r.get("best_seq_area", bsa))
        bd = int(r.get("base_depth", 0))
        od = int(r.get("best_depth", bd))
        ad = _pct(ba, oa)
        area_deltas.append(ad)
        tok = int(r.get("total_tokens", 0))
        sec = float(r.get("elapsed_sec", 0.0))
        acc = bool(r.get("accepted", False))
        total_tokens += tok
        total_sec += sec
        if acc:
            accepted_cnt += 1
        if is_full_sta:
            bd_ps = float(r.get("base_delay_ps") or 0.0)
            od_ps = float(r.get("best_delay_ps") if r.get("best_delay_ps") is not None else bd_ps)
            dd_ps = _pct(bd_ps, od_ps)
            delay_deltas.append(dd_ps)
            lines.append(
                f"| {r.get('case_name', '')} | `{r.get('top', '')}` | {r.get('circuit_type', '')} "
                f"| {ba:.3f}→{oa:.3f} | {ad:+.2f}% | {bsa:.2f}→{osa:.2f} "
                f"| {bd_ps:.2f}→{od_ps:.2f} | {dd_ps:+.2f}% "
                f"| {r.get('best_equiv', '')} | {'PASS' if acc else 'FALLBACK'} | {tok} | {sec:.2f} |"
            )
        else:
            lines.append(
                f"| {r.get('case_name', '')} | `{r.get('top', '')}` | {r.get('circuit_type', '')} "
                f"| {ba:.3f} | {oa:.3f} | {ad:+.2f}% | {bd} | {od} "
                f"| {r.get('best_equiv', '')} | {'PASS' if acc else 'FALLBACK'} | {tok} | {sec:.2f} |"
            )

    avg_area = sum(area_deltas) / len(area_deltas) if area_deltas else 0.0
    summary_lines = [
        "",
        "## 汇总统计",
        f"- **正收益接受率**：{accepted_cnt}/{len(results)}",
        f"- **平均面积变化**：{avg_area:+.2f}%",
    ]
    if is_full_sta and delay_deltas:
        avg_delay = sum(delay_deltas) / len(delay_deltas)
        summary_lines.append(f"- **平均 ABC 静态延时变化 (ps)**：{avg_delay:+.2f}%")
    summary_lines.extend([
        f"- **总 Token 消耗**：{total_tokens}",
        f"- **总耗时**：{total_sec:.2f} s",
        "",
    ])
    lines.extend(summary_lines)
    content = "\n".join(lines)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return content
