"""EDA toolchain wrappers: Yosys synthesis profiling & equivalence verification."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import tools  # noqa: E402

DEFAULT_CONSTR_PATH = os.path.join(ROOT_DIR, "experiments", "abc_delay", "constraints.constr")
DEFAULT_CONSTR_CONTENT = "set_driving_cell INV_X1\nset_load 10\n"
_SLOW_GATE_BASES = (
    "OAI33", "AOI33", "AOI222", "OAI222", "AOI221", "OAI221",
    "OAI211", "AOI211", "NOR4", "NAND4", "FA", "HA",
)
# Nangate45 typical single-stage gate delay stays well below 250 ps; a larger
# arrival-time jump between adjacent ABC `stime -p` lines indicates a side-branch
# convergence point where another input arrives much later, not that gate's own delay.
_MAX_SINGLE_GATE_DELAY_PS = 250.0
# Backwards-compatible alias (legacy code may reference this name).
_SLOW_GATE_NAMES = _SLOW_GATE_BASES

_STIME_SUMMARY_RE = re.compile(
    r'WireLoad\s*=\s*"([^"]+)".*?Gates\s*=\s*([0-9]+).*?'
    r'Area\s*=\s*([0-9.]+).*?Delay\s*=\s*([0-9.]+)\s*ps'
)
_STIME_PATH_RE = re.compile(
    r'Path\s+(\d+)\s+--\s+(\d+)\s*:\s*(\d+)\s+(\d+)\s+(\S+)\s+'
    r'A\s*=\s*([0-9.]+)\s+Df\s*=\s*([0-9.]+)\s+.*?ps\s+'
    r'S\s*=\s*([0-9.]+)\s+ps\s+Cin\s*=\s*([0-9.]+)\s*ff\s+'
    r'Cout\s*=\s*([0-9.]+)\s*ff\s+Cmax\s*=\s*([0-9.]+)\s*ff\s+G\s*=\s*(-?[0-9]+)'
)
# Fallback for older ABC outputs without the full stime column set.
_STIME_PATH_SIMPLE_RE = re.compile(
    r'Path\s+\d+\s+--\s+\d+\s*:\s*\d+\s+(\d+)\s+([A-Z0-9_]+)\s+.*?Cout\s*=\s*([0-9.]+)\s*ff'
)


def ensure_constr_file(constr_path: str = "") -> str:
    """Return an existing Liberty timing constraint file, creating the default if missing."""
    if constr_path:
        abs_p = os.path.abspath(constr_path)
        if os.path.isfile(abs_p):
            return abs_p
    os.makedirs(os.path.dirname(DEFAULT_CONSTR_PATH), exist_ok=True)
    if not os.path.isfile(DEFAULT_CONSTR_PATH):
        with open(DEFAULT_CONSTR_PATH, "w", encoding="utf-8") as fh:
            fh.write(DEFAULT_CONSTR_CONTENT)
    return DEFAULT_CONSTR_PATH


def _gate_base(cell: str) -> str:
    return str(cell or "").split("_", 1)[0].upper()


def _is_slow_gate(cell: str) -> bool:
    return _gate_base(cell) in _SLOW_GATE_BASES


def _is_seq_cell(cell: str) -> bool:
    base = _gate_base(cell)
    return base.startswith("DFF") or base in ("DLH", "DLL", "TLAT", "SDFF")


def _cell_tags(cell: str) -> str:
    tags: list[str] = []
    if _is_seq_cell(cell):
        tags.append("DFF/寄存器")
    if _is_slow_gate(cell):
        tags.append("慢复合门")
    return ("[" + "+".join(tags) + "]") if tags else ""


def _signal_name_from_endpoint(endpoint: str) -> str:
    """Extract the RTL-visible signal from an ABC stime endpoint like 'pi3 (\\a [1])'."""
    m = re.search(r"\((.+)\)", endpoint or "")
    raw = (m.group(1) if m else endpoint or "").strip()
    raw = raw.strip("\\").strip()
    # Drop a trailing bit-select / range, then take the first dotted component.
    raw = re.sub(r"\s*\[[^\]]*\]\s*$", "", raw).strip()
    if not raw or raw.startswith("$"):
        return ""
    return raw.split(".", 1)[0].strip()


def _trace_signal_line_nums(rtl_source: str, endpoint: str, max_lines: int = 3) -> list[int]:
    """Best-effort RTL source-line lookup for an ABC critical-path endpoint signal."""
    name = _signal_name_from_endpoint(endpoint)
    if not rtl_source or not name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        return []
    # Keep line numbers stable while blanking comments.
    clean = re.sub(
        r"/\*.*?\*/",
        lambda mm: "\n" * mm.group(0).count("\n"),
        rtl_source,
        flags=re.S,
    )
    clean = re.sub(r"//[^\n]*", "", clean)
    pat = re.compile(r"(?<![A-Za-z0-9_$])" + re.escape(name) + r"(?![A-Za-z0-9_$])")
    lines: list[int] = []
    for idx, line in enumerate(clean.splitlines(), start=1):
        if pat.search(line):
            lines.append(idx)
            if len(lines) >= max_lines:
                break
    return lines


def _format_endpoint_trace(rtl_source: str, endpoint: str) -> str:
    name = _signal_name_from_endpoint(endpoint)
    if not name:
        return "综合生成名（无 RTL 标识符）"
    lines = _trace_signal_line_nums(rtl_source, endpoint)
    if lines:
        return f"{name}@L" + ",L".join(str(x) for x in lines)
    return f"{name}@未直接命中源码"


def _empty_timing() -> dict[str, Any]:
    return {
        "delay_ps": None,
        "n_timing_partitions": 0,
        "wireload": "",
        "crit_path_summary": "",
        "crit_start": "",
        "crit_end": "",
        "unknown_cells": [],
        "crit_stages": 0,
        "crit_max_fanout": 0,
        "crit_max_fanout_gate": "",
        "crit_slow_gates": {},
        "crit_path_gate_top": [],
        "crit_delay_hotspots": [],
        "crit_branch_jumps": [],
        "crit_start_lines": [],
        "crit_end_lines": [],
    }


def _parse_abc_timing(stdout: str, rtl_source: str = "") -> dict[str, Any]:
    """Parse ABC `stime -p` summary and the worst critical path into compact diagnostics."""
    lines = stdout.splitlines()
    entries: list[tuple[int, str, int, float, float]] = []
    for idx, ln in enumerate(lines):
        m = _STIME_SUMMARY_RE.search(ln)
        if m:
            entries.append((idx, m.group(1), int(m.group(2)), float(m.group(3)), float(m.group(4))))

    unknown_cells = sorted({
        c for c in re.findall(r"Area for cell type (\S+) is unknown!", stdout)
        if c != "$scopeinfo"
    })
    if not entries:
        out = _empty_timing()
        out["unknown_cells"] = unknown_cells
        return out

    worst_idx, wireload, _gates, _area, delay_ps = max(entries, key=lambda x: x[4])
    # Collect lines belonging to the worst stime block up to the next summary or non-ABC line.
    end_idx = len(lines)
    for j in range(worst_idx + 1, len(lines)):
        if _STIME_SUMMARY_RE.search(lines[j]) or "Executing " in lines[j] or "ABC RESULTS:" in lines[j]:
            end_idx = j
            break
    block = lines[worst_idx:end_idx]
    block_text = "\n".join(block)

    # Prefer the rich parser; fall back to the earlier minimal columns if needed.
    all_steps: list[dict[str, Any]] = []
    for ln in block:
        pm = _STIME_PATH_RE.search(ln)
        if pm:
            all_steps.append({
                "path": int(pm.group(1)),
                "node": int(pm.group(2)),
                "fanin": int(pm.group(3)),
                "fanout": int(pm.group(4)),
                "gate": pm.group(5),
                "df": float(pm.group(7)),
            })
    if not all_steps:
        for ln in block:
            pm = _STIME_PATH_SIMPLE_RE.search(ln)
            if pm:
                all_steps.append({
                    "path": len(all_steps) + 1,
                    "node": 0,
                    "fanin": 0,
                    "fanout": int(pm.group(1)),
                    "gate": pm.group(2),
                    "df": None,
                })

    gate_steps = [s for s in all_steps if str(s["gate"]).lower() not in ("pi", "po")]
    stages = len(gate_steps)
    max_fanout = 0
    max_fanout_gate = ""
    gate_counts: dict[str, int] = {}
    slow_counts: dict[str, int] = {}
    delay_by_gate: dict[str, list[float]] = {}
    branch_jumps: list[dict[str, Any]] = []
    prev_df: float | None = None
    for step in all_steps:
        gate = str(step["gate"])
        df = step.get("df")
        if gate.lower() in ("pi", "po"):
            prev_df = float(df) if df is not None else prev_df
            continue
        fo = int(step.get("fanout") or 0)
        if fo > max_fanout:
            max_fanout = fo
            max_fanout_gate = gate
        gate_counts[gate] = gate_counts.get(gate, 0) + 1
        if _is_slow_gate(gate):
            slow_counts[gate] = slow_counts.get(gate, 0) + 1
        if df is not None:
            base_df = float(prev_df) if prev_df is not None else 0.0
            inc = max(0.0, float(df) - base_df)
            if inc > _MAX_SINGLE_GATE_DELAY_PS:
                branch_jumps.append({
                    "path": int(step.get("path") or 0),
                    "gate": gate,
                    "prev_df_ps": round(base_df, 2),
                    "df_ps": round(float(df), 2),
                    "jump_ps": round(inc, 2),
                })
            else:
                bucket = delay_by_gate.setdefault(gate, [0.0, 0.0])
                bucket[0] += inc
                bucket[1] += 1.0
            prev_df = float(df)

    crit_start = ""
    crit_end = ""
    ep_m = re.search(r"Start-point\s*=\s*([^\n]+?)\.\s+End-point\s*=\s*([^\n]+?)\.\s*$", block_text, re.M)
    if ep_m:
        crit_start = ep_m.group(1).strip()
        crit_end = ep_m.group(2).strip()

    gate_top = sorted(gate_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    slow_hot = sorted(slow_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    delay_hot = sorted(delay_by_gate.items(), key=lambda kv: (-kv[1][0], kv[0]))[:3]
    delay_hot_list = [
        {"gate": g, "delay_ps": round(v[0], 2), "stages": int(v[1])}
        for g, v in delay_hot
    ]

    parts: list[str] = [f"关键路径 delay_ps={delay_ps:.2f} ps"]
    if stages:
        parts.append(f"{stages} 级门")
    if max_fanout:
        fan_txt = f"最大扇出 {max_fanout}"
        if max_fanout_gate:
            fan_txt += f"（{max_fanout_gate}）"
        parts.append(fan_txt)
    lines_out: list[str] = ["，".join(parts)]

    if gate_top:
        gate_txt = ", ".join(f"{g}×{n}" for g, n in gate_top)
        slow_txt = (
            ", ".join(f"{g}×{n}" for g, n in slow_hot)
            if slow_hot else "未命中 OAI33/AOI222/FA/HA 等慢复合门"
        )
        lines_out.append(f"路径主门型: {gate_txt}；慢门热点: {slow_txt}")
    if delay_hot_list:
        dh_txt = ", ".join(
            f"{d['gate']} +{d['delay_ps']:.1f} ps×{d['stages']}" for d in delay_hot_list
        )
        lines_out.append(f"延迟增量热点: {dh_txt}")
    if branch_jumps:
        bj_txt = ", ".join(
            f"Path#{b['path']} {b['gate']} +{b['jump_ps']:.1f} ps({b['prev_df_ps']:.1f}->{b['df_ps']:.1f})"
            for b in branch_jumps[:2]
        )
        lines_out.append(f"合流支路跳变（另一输入迟到，非单门延迟）: {bj_txt}")
    if crit_start or crit_end:
        lines_out.append(f"端点: {crit_start or '?'} -> {crit_end or '?'}")

    start_lines = _trace_signal_line_nums(rtl_source, crit_start) if rtl_source and crit_start else []
    end_lines = _trace_signal_line_nums(rtl_source, crit_end) if rtl_source and crit_end else []
    if rtl_source and (crit_start or crit_end):
        src_txt = (
            f"源码定位: 起点 {_format_endpoint_trace(rtl_source, crit_start)}；"
            f"终点 {_format_endpoint_trace(rtl_source, crit_end)}"
        )
        lines_out.append(src_txt)

    return {
        "delay_ps": delay_ps,
        "n_timing_partitions": len(entries),
        "wireload": wireload,
        "crit_path_summary": "\n".join(lines_out),
        "crit_start": crit_start,
        "crit_end": crit_end,
        "unknown_cells": unknown_cells,
        "crit_stages": stages,
        "crit_max_fanout": max_fanout,
        "crit_max_fanout_gate": max_fanout_gate,
        "crit_slow_gates": slow_counts,
        "crit_path_gate_top": [[g, n] for g, n in gate_top],
        "crit_delay_hotspots": delay_hot_list,
        "crit_branch_jumps": branch_jumps,
        "crit_start_lines": start_lines,
        "crit_end_lines": end_lines,
    }


def detect_top(rtl_path: str) -> str:
    text = open(rtl_path, encoding="utf-8", errors="replace").read()
    m = re.search(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M)
    return m.group(1) if m else ""


def resolve_tb_file(baseline_path: str) -> str:
    d = os.path.dirname(os.path.abspath(baseline_path))
    name = os.path.basename(d)
    for c in (
        os.path.join(ROOT_DIR, "case", "tb", f"{name}_tb.v"),
        os.path.join(d, f"{name}_tb.v"),
    ):
        if os.path.isfile(c):
            return c
    return ""


def _extract_yosys_error(stdout: str, max_chars: int = 900) -> str:
    lines = stdout.splitlines()
    hit_indices = [
        i for i, ln in enumerate(lines)
        if re.search(r"\bERROR\b|syntax error|Parser error|Failed", ln, re.I)
    ]
    if hit_indices:
        picked: list[str] = []
        seen: set[int] = set()
        for idx in hit_indices[:4]:
            for j in range(max(0, idx - 2), min(len(lines), idx + 3)):
                if j not in seen:
                    seen.add(j)
                    picked.append(lines[j])
        text = "\n".join(picked)
    else:
        text = "\n".join(lines[-20:])
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... (truncated)"
    return text.strip()


def _parse_stat_cells(stdout: str) -> list[tuple[str, int, float]]:
    """Parse cell counts & areas from the final Yosys stat block."""
    # Prefer the "=== design hierarchy ===" block if present, else last "=== ... ===" block
    marker = "=== design hierarchy ==="
    if marker in stdout:
        block = stdout.split(marker)[-1]
    else:
        parts = re.split(r"=== .+ ===", stdout)
        block = parts[-1] if parts else stdout

    # Cut off at LTP section so we only parse stat lines
    if "Executing LTP pass" in block:
        block = block.split("Executing LTP pass")[0]

    cells: list[tuple[str, int, float]] = []
    in_cells = False
    for line in block.splitlines():
        if re.match(r"^\s*[0-9]+\s+[0-9][0-9.eE+-]*\s+cells\s*$", line):
            in_cells = True
            continue
        if in_cells:
            if re.match(r"^\s*[0-9]+\s+[0-9][0-9.eE+-]*\s+submodules\s*$", line) or "Chip area" in line:
                break
            m = re.match(r"^\s*([0-9]+)\s+([0-9][0-9.eE+-]*)\s+([A-Za-z0-9_$\[\]]+)\s*$", line)
            if m:
                cnt = int(m.group(1))
                area = float(m.group(2))
                name = m.group(3)
                cells.append((name, cnt, area))
    cells.sort(key=lambda x: x[2], reverse=True)
    return cells


def _parse_ltp_block(stdout: str, top: str) -> tuple[int | None, list[str]]:
    pattern = re.compile(
        r"Longest topological path in\s+([^\s(]+)\s+\(length=([0-9]+)\):(.*?)(?=\nLongest topological path|\nWarnings:|\nEnd of script|\Z)",
        re.S,
    )
    matches = list(pattern.finditer(stdout))
    if not matches:
        depths = re.findall(r"\(length=([0-9]+)\)", stdout)
        return (int(depths[-1]) if depths else None), []

    chosen = None
    for m in matches:
        if m.group(1).lstrip("\\") == top:
            chosen = m
    if chosen is None:
        chosen = matches[-1]

    depth = int(chosen.group(2))
    steps = [ln.strip() for ln in chosen.group(3).splitlines() if ln.strip()]
    return depth, steps


def _detect_circuit_type(rtl_source: str, seq_area: float) -> str:
    if seq_area > 0.0:
        return "seq"
    if re.search(r"always(?:_ff)?\s*@\s*\([^)]*(?:posedge|negedge)", rtl_source, re.I):
        return "seq"
    return "comb"


def synthesize_and_profile(
    rtl_file: str,
    top: str,
    work_dir: str,
    tag: str,
    timeout: int = 120,
    eval_mode: str = "demo",
    constr_path: str = "",
) -> dict[str, Any]:
    """Run Yosys + ABC + Nangate45 synthesis and parse profile (`full_sta` or legacy `demo`)."""
    yosys_bin = tools.get("YOSYS_BIN")
    lib_file = tools.get("LIB_FILE")
    if not yosys_bin or not lib_file:
        return {
            "ok": False,
            "error": "YOSYS_BIN or LIB_FILE is not configured in tools.env",
            "log_path": "",
        }

    os.makedirs(work_dir, exist_ok=True)
    rtl_p = tools.posix_path(os.path.abspath(rtl_file))
    lib_p = tools.posix_path(os.path.abspath(lib_file))
    is_full_sta = str(eval_mode or "demo") == "full_sta"

    if is_full_sta:
        resolved_constr = ensure_constr_file(constr_path)
        constr_p = tools.posix_path(resolved_constr)
        ys_cmd = (
            f"read_verilog -sv {rtl_p}; "
            f"read_liberty -lib {lib_p}; "
            f"synth -top {top} -flatten; "
            f"dfflibmap -liberty {lib_p}; "
            f"abc -liberty {lib_p} -constr {constr_p}; "
            f"opt_clean; stat -liberty {lib_p}; ltp"
        )
    else:
        ys_cmd = (
            f"read_verilog -sv {rtl_p}; "
            f"read_liberty -lib {lib_p}; "
            f"hierarchy -top {top}; proc; opt; techmap; opt; "
            f"abc -liberty {lib_p}; stat -liberty {lib_p}; ltp"
        )
    log_path = os.path.join(work_dir, f"score_{tag}.log")
    # ABC writes transient scripts/blif files under TEMP/TMP.  Concurrent
    # processes sharing the system-wide directory can observe each other's
    # half-written state ("Directive outside a model"), so every profiling
    # invocation gets a private directory under its own run work_dir.
    safe_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag or "run"))
    yosys_tmp = os.path.abspath(os.path.join(work_dir, f"_yosys_tmp_{safe_tag}"))
    child_env = tools.yosys_env(yosys_bin, tmp_dir=yosys_tmp)
    try:
        proc = subprocess.run(
            [yosys_bin, "-p", ys_cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"Yosys synthesis timed out after {timeout}s",
            "log_path": log_path,
        }

    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)

    if proc.returncode != 0:
        return {
            "ok": False,
            "error": _extract_yosys_error(proc.stdout),
            "log_path": log_path,
        }

    areas = re.findall(r"Chip area for (?:top )?module '[^']*': ([0-9.]+)", proc.stdout)
    seq_matches = re.findall(
        r"of which used for sequential elements:\s*([0-9.]+)\s*\(([0-9.naN]+)%\)",
        proc.stdout,
    )
    depth, ltp_steps = _parse_ltp_block(proc.stdout, top)

    if not areas or depth is None:
        return {
            "ok": False,
            "error": f"Yosys succeeded but failed to parse area/depth from {log_path}",
            "log_path": log_path,
        }

    rtl_source = open(rtl_file, encoding="utf-8", errors="replace").read()
    timing = _parse_abc_timing(proc.stdout, rtl_source=rtl_source) if is_full_sta else _empty_timing()
    if is_full_sta and timing["delay_ps"] is None:
        return {
            "ok": False,
            "error": f"full_sta synthesis succeeded but failed to parse ABC Delay (ps) from {log_path}",
            "log_path": log_path,
        }

    area = float(areas[-1])
    seq_area = float(seq_matches[-1][0]) if seq_matches else 0.0
    seq_pct = (seq_area / area * 100.0) if area > 0 else 0.0
    comb_area = max(0.0, area - seq_area)

    circuit_type = _detect_circuit_type(rtl_source, seq_area)
    top_cells = _parse_stat_cells(proc.stdout)

    # Compact, high-signal summary for LLM prompt
    if is_full_sta:
        if seq_area > 0.0:
            area_line = (
                f"- 完整芯片面积 (Chip area, 含 dfflibmap 寄存器): {area:.3f} µm²"
                f"（组合 {comb_area:.3f} µm²，寄存器 {seq_area:.3f} µm² / seq_area={seq_pct:.1f}%）"
            )
        else:
            area_line = (
                f"- 完整芯片面积 (Chip area, 含 dfflibmap 寄存器): {area:.3f} µm²"
                f"（纯组合，seq_area=0.000 µm² / 0.0%）"
            )
        summary_lines = [
            area_line,
            (
                f"- ABC Liberty 静态时序 delay_ps: {float(timing['delay_ps']):.2f} ps"
                f"（硬护栏 <= 基线；驱动/负载 INV_X1 / 10 fF / WireLoad={timing['wireload'] or 'none'}；"
                f"分区数={timing['n_timing_partitions']}）"
            ),
            f"- 最长拓扑路径 ltp: {depth}（仅作级数参考，不作时序护栏）",
        ]
        if top_cells:
            top_parts: list[str] = []
            for name, cnt, ca in top_cells[:5]:
                share = (ca / area * 100.0) if area > 0 else 0.0
                tag = _cell_tags(name)
                top_parts.append(f"{name}×{cnt} {ca:.2f}µm²({share:.1f}%){tag}")
            summary_lines.append(
                f"- 面积 Top-{min(5, len(top_cells))} 标准单元（[慢复合门]/[DFF/寄存器]标注）: "
                + ", ".join(top_parts)
            )
        if timing["crit_path_summary"]:
            summary_lines.append("- ABC stime -p 关键路径画像:")
            summary_lines.extend("  " + ln for ln in timing["crit_path_summary"].splitlines())
    else:
        if seq_area > 0.0:
            area_line = (
                f"- 总芯片面积 (Chip area): {area:.3f} µm²"
                f"（组合逻辑: {comb_area:.3f} µm², 时序寄存器: {seq_area:.3f} µm² / {seq_pct:.1f}%）"
            )
        elif circuit_type == "seq":
            area_line = (
                f"- 总芯片面积 (Chip area): {area:.3f} µm²"
                f"（标准单元映射面积；未做 dfflibmap，主要反映组合数据通路与控制/译码逻辑面积）"
            )
        else:
            area_line = f"- 总芯片面积 (Chip area): {area:.3f} µm²（纯组合逻辑标准单元面积）"
        summary_lines = [
            area_line,
            f"- 最长拓扑路径深度 (ltp): {depth}",
        ]

    if top_cells and not is_full_sta:
        top_str = ", ".join(
            f"{name} x{cnt} ({ca:.1f}µm²)" for name, cnt, ca in top_cells[:8]
        )
        summary_lines.append(f"- 面积占比最高的标准单元 (Top-{min(8, len(top_cells))}): {top_str}")
    if ltp_steps and not is_full_sta:
        if len(ltp_steps) <= 6:
            path_preview = " -> ".join(ltp_steps)
        else:
            path_preview = " -> ".join(ltp_steps[:3] + ["..."] + ltp_steps[-2:])
        summary_lines.append(f"- 关键路径端点预览: {path_preview}")

    return {
        "ok": True,
        "eval_mode": "full_sta" if is_full_sta else "demo",
        "area": area,
        "seq_area": seq_area,
        "seq_pct": seq_pct,
        "depth": depth,
        "delay_ps": timing["delay_ps"],
        "n_timing_partitions": timing["n_timing_partitions"],
        "wireload": timing["wireload"],
        "crit_path_summary": timing["crit_path_summary"],
        "crit_start": timing["crit_start"],
        "crit_end": timing["crit_end"],
        "unknown_cells": timing["unknown_cells"],
        "crit_stages": timing.get("crit_stages", 0),
        "crit_max_fanout": timing.get("crit_max_fanout", 0),
        "crit_max_fanout_gate": timing.get("crit_max_fanout_gate", ""),
        "crit_slow_gates": timing.get("crit_slow_gates", {}),
        "crit_path_gate_top": timing.get("crit_path_gate_top", []),
        "crit_delay_hotspots": timing.get("crit_delay_hotspots", []),
        "crit_start_lines": timing.get("crit_start_lines", []),
        "crit_end_lines": timing.get("crit_end_lines", []),
        "circuit_type": circuit_type,
        "top_cells": top_cells[:10],
        "all_cells": top_cells,
        "ltp_steps": ltp_steps,
        "summary": "\n".join(summary_lines),
        "log_path": log_path,
    }


def check_equivalence(
    gold_rtl: str,
    opt_rtl: str,
    top: str,
    equiv_dir: str,
    tb_file: str = "",
    equiv_tb_mode: str = "file",
    env_file: str = ".env",
    timeout: int = 120,
    circuit_type: str = "auto",
    enable_formal: bool = True,
    formal_timeout: int = 12,
    smt_bmc: bool = False,
) -> dict[str, Any]:
    """Run layered equiv_agent.py (L0/L1/L2) and return structured status + summary."""
    os.makedirs(equiv_dir, exist_ok=True)
    eq_log = os.path.join(equiv_dir, "equiv.log")

    if equiv_tb_mode == "skip":
        return {
            "ok": True,
            "status": "SKIP",
            "summary": "equivalence check skipped",
            "log_path": eq_log,
            "tb_source": "skip",
            "evidence": "SKIP",
        }

    iverilog_bin = tools.get("IVERILOG_BIN", "iverilog")
    vvp_bin = tools.get("VVP_BIN", "vvp")
    child_env = os.environ.copy()
    child_env["IVERILOG_BIN"] = iverilog_bin
    child_env["VVP_BIN"] = vvp_bin
    # The equivalence child can invoke Yosys/ABC itself.  Isolate its
    # TEMP/TMP as well so concurrent verifications cannot contaminate one
    # another through the shared system temporary directory.
    equiv_tmp = os.path.abspath(os.path.join(equiv_dir, "_yosys_tmp"))
    os.makedirs(equiv_tmp, exist_ok=True)
    child_env["TEMP"] = equiv_tmp
    child_env["TMP"] = equiv_tmp

    cmd = [
        sys.executable,
        os.path.join(ROOT_DIR, "equiv_agent.py"),
        "--gold", os.path.abspath(gold_rtl),
        "--opt", os.path.abspath(opt_rtl),
        "--top", top,
        "--outdir", os.path.abspath(equiv_dir),
        "--prompt", os.path.join(ROOT_DIR, "prompts", "equiv_tb.md"),
        "--env-file", os.path.abspath(env_file),
        "--circuit-type", circuit_type or "auto",
        "--formal-timeout", str(int(formal_timeout)),
    ]
    if not enable_formal:
        cmd.append("--no-formal")
    if smt_bmc:
        cmd.append("--smt-bmc")
    effective_mode = equiv_tb_mode
    if equiv_tb_mode == "file" and tb_file and os.path.isfile(tb_file):
        cmd.extend(["--tb-file", os.path.abspath(tb_file)])
    elif equiv_tb_mode == "file":
        # No preset tb available -> fall back to deterministic auto tb
        effective_mode = "auto"
        cmd.append("--no-llm")
    elif equiv_tb_mode == "auto":
        cmd.append("--no-llm")

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "status": "ERROR",
            "summary": f"Equivalence verification timed out after {timeout}s",
            "log_path": eq_log,
            "tb_source": effective_mode,
            "evidence": "ERROR-TIMEOUT",
        }

    log_text = ""
    if os.path.isfile(eq_log):
        log_text = open(eq_log, encoding="utf-8", errors="replace").read()
    else:
        log_text = proc.stdout

    tb_source = effective_mode
    m_src = re.search(r"激励来源[：:]\s*([^\s]+)", log_text)
    if m_src:
        tb_source = m_src.group(1)
    m_ev = re.search(r"验证证据(?:等级)?\**\s*[：:]\s*\**\s*([^\s*]+)", log_text)
    evidence = m_ev.group(1) if m_ev else ""
    if not evidence:
        if tb_source in ("formal-equiv_simple", "formal-sat", "formal-abc-sat"):
            evidence = "VERIFIED-SAT"
        elif tb_source == "formal-equiv_induct":
            evidence = "VERIFIED-INDUCT"
        elif tb_source in ("file", "llm"):
            evidence = "SIM-TB"
        elif tb_source == "auto":
            evidence = "SIM-AUTO"
        else:
            evidence = "UNKNOWN"

    if proc.returncode == 0:
        return {
            "ok": True,
            "status": "PASS",
            "summary": "PASS",
            "log_path": eq_log,
            "tb_source": tb_source,
            "evidence": evidence,
        }

    status = "FAIL" if proc.returncode == 2 else "ERROR"
    concise = log_text.strip()
    if len(concise) > 900:
        concise = concise[:900] + "\n... (truncated)"
    return {
        "ok": False,
        "status": status,
        "summary": concise or proc.stdout[-600:].strip(),
        "log_path": eq_log,
        "tb_source": tb_source,
        "evidence": evidence,
    }


NEAR_BEST_DEPTH_MARGIN = 6
WEIGHTED_MAX_REGRESSION = 0.15


def ppa_weighted_score(
    area: float,
    delay_ps: float | None,
    base_area: float,
    base_delay_ps: float | None,
    *,
    depth: int | None = None,
    base_depth: int | None = None,
    eval_mode: str = "full_sta",
) -> float:
    """Course-aligned composite PPA gain: 0.5 * area_gain + 0.3 * timing_gain."""
    area_gain = (base_area - area) / base_area if base_area > 0 else 0.0
    if eval_mode == "full_sta" and delay_ps is not None and base_delay_ps is not None and base_delay_ps > 0:
        timing_gain = (base_delay_ps - delay_ps) / base_delay_ps
    elif depth is not None and base_depth is not None and base_depth > 0:
        timing_gain = (base_depth - depth) / base_depth
    else:
        timing_gain = 0.0
    return 0.5 * area_gain + 0.3 * timing_gain


def is_better_candidate(
    cand_area: float,
    cand_depth: int,
    best_area: float,
    best_depth: int,
    base_depth: int,
    base_area: float | None = None,
    *,
    eval_mode: str = "demo",
    cand_delay_ps: float | None = None,
    best_delay_ps: float | None = None,
    base_delay_ps: float | None = None,
    score_mode: str = "strict",
) -> tuple[bool, str]:
    """Check whether a verified candidate beats the current best.

    In `score_mode="weighted"` under `full_sta`, maximizes the course-aligned
    composite score `0.5 * area_gain + 0.3 * delay_gain` over baseline (accepting
    strictly positive score improvements within a bounded +-15% single-metric
    regression rail).
    In `score_mode="strict"` (legacy default), enforces hard `delay_ps <= base_delay_ps`
    and `area < base_area` guardrails with a 0.5/0.3 area-vs-delay trade rule.
    """
    if (
        score_mode == "weighted"
        and eval_mode == "full_sta"
        and cand_delay_ps is not None
        and base_delay_ps is not None
        and base_area is not None
        and base_area > 0
        and base_delay_ps > 0
    ):
        if cand_area > base_area * (1.0 + WEIGHTED_MAX_REGRESSION) + 1e-6:
            return False, f"area_exceeds_weighted_rail ({cand_area:.3f} > {base_area * (1.0 + WEIGHTED_MAX_REGRESSION):.3f})"
        if cand_delay_ps > base_delay_ps * (1.0 + WEIGHTED_MAX_REGRESSION) + 1e-6:
            return False, f"delay_exceeds_weighted_rail ({cand_delay_ps:.2f} > {base_delay_ps * (1.0 + WEIGHTED_MAX_REGRESSION):.2f} ps)"
        cand_score = ppa_weighted_score(
            cand_area, cand_delay_ps, base_area, base_delay_ps, eval_mode="full_sta"
        )
        ref_delay = best_delay_ps if best_delay_ps is not None else base_delay_ps
        best_score = ppa_weighted_score(
            best_area, ref_delay, base_area, base_delay_ps, eval_mode="full_sta"
        )
        if cand_score <= 1e-6:
            return False, f"weighted_score_not_positive ({cand_score * 100:+.2f})"
        if cand_score > max(0.0, best_score) + 1e-6:
            return True, f"weighted_score_improved ({best_score * 100:+.2f}->{cand_score * 100:+.2f})"
        return False, f"weighted_score_no_gain ({cand_score * 100:+.2f} <= {best_score * 100:+.2f})"

    if eval_mode == "full_sta" and cand_delay_ps is not None and base_delay_ps is not None:
        if cand_delay_ps > base_delay_ps + 1e-6:
            return False, f"delay_exceeds_baseline ({cand_delay_ps:.2f} > {base_delay_ps:.2f} ps)"
        if base_area is not None and not (cand_area < base_area - 1e-6):
            return False, "area_not_below_baseline"
        if cand_area < best_area - 1e-6:
            if base_area is not None and best_delay_ps is not None:
                best_already_improved = not (
                    best_area >= base_area - 1e-6 and best_delay_ps >= base_delay_ps - 1e-6
                )
                if best_already_improved and best_delay_ps + 1e-6 < cand_delay_ps <= base_delay_ps + 1e-6:
                    area_drop_pct = (best_area - cand_area) / base_area if base_area > 0 else 0.0
                    delay_inc_pct = (cand_delay_ps - best_delay_ps) / max(1.0, base_delay_ps)
                    if not (area_drop_pct > 0.6 * delay_inc_pct):
                        return False, "delay_regression_outweighs_area_gain"
            return True, "area_improved"
        if (
            cand_area <= best_area * 1.005
            and (base_area is None or cand_area < base_area - 1e-6)
            and best_delay_ps is not None
            and cand_delay_ps < best_delay_ps - 0.05
        ):
            return True, "delay_improved"
        return False, "no_improvement"

    if cand_depth > base_depth:
        return False, f"depth_exceeds_baseline ({cand_depth} > {base_depth})"
    if base_area is not None and not (cand_area < base_area):
        return False, "area_not_below_baseline"
    if cand_area < best_area - 1e-6:
        if base_area is not None:
            best_already_improved = not (
                best_area >= base_area - 1e-6 and best_depth >= base_depth
            )
            if best_already_improved and best_depth < cand_depth <= base_depth:
                area_drop_pct = (best_area - cand_area) / best_area if best_area > 0 else 0.0
                depth_inc_pct = (cand_depth - best_depth) / max(1, best_depth)
                if not (area_drop_pct > 0.6 * depth_inc_pct):
                    return False, "depth_regression_outweighs_area_gain"
        return True, "area_improved"
    if cand_area <= best_area * 1.005 and cand_depth < best_depth:
        return True, "depth_improved"
    return False, "no_improvement"


def is_near_best_candidate(
    cand_area: float,
    cand_depth: int,
    best_area: float,
    base_depth: int,
    near_best_area: float | None,
    near_best_depth: int | None,
    depth_margin: int = NEAR_BEST_DEPTH_MARGIN,
    *,
    eval_mode: str = "demo",
    cand_delay_ps: float | None = None,
    base_delay_ps: float | None = None,
    near_best_delay_ps: float | None = None,
    delay_margin_ratio: float = 0.20,
    score_mode: str = "strict",
) -> tuple[bool, str]:
    """Check whether a verified candidate merits Pareto caching for targeted timing/depth fix."""
    if eval_mode == "full_sta" and cand_delay_ps is not None and base_delay_ps is not None:
        eff_margin = delay_margin_ratio
        if cand_area <= best_area * 0.97:
            eff_margin = max(eff_margin, 0.30)
        if score_mode == "weighted":
            eff_margin = max(eff_margin, 0.35)
            min_over = base_delay_ps * (1.0 + WEIGHTED_MAX_REGRESSION)
            if cand_delay_ps <= min_over + 1e-6 or cand_delay_ps > base_delay_ps * (1.0 + eff_margin):
                return False, "delay_out_of_near_window"
        else:
            if cand_delay_ps <= base_delay_ps + 1e-6 or cand_delay_ps > base_delay_ps * (1.0 + eff_margin):
                return False, "delay_out_of_near_window"
        if cand_area >= best_area * 0.995:
            return False, "area_not_better_enough"
        if near_best_area is None or near_best_delay_ps is None:
            return True, "first_near_best"
        if cand_delay_ps < near_best_delay_ps - 0.05 and cand_area <= near_best_area * 1.03:
            return True, "near_delay_improved"
        if cand_area < near_best_area - 1e-6 and cand_delay_ps <= near_best_delay_ps + 1e-6:
            return True, "near_area_improved"
        if cand_area < near_best_area * 0.95:
            return True, "near_area_breakthrough"
        return False, "near_no_improvement"

    if cand_depth <= base_depth or cand_depth > base_depth + depth_margin:
        return False, "depth_out_of_near_window"
    if cand_area >= best_area * 0.995:
        return False, "area_not_better_enough"
    if near_best_area is None or near_best_depth is None:
        return True, "first_near_best"
    if cand_depth < near_best_depth and cand_area <= near_best_area * 1.03:
        return True, "near_depth_improved"
    if cand_area < near_best_area - 1e-6 and cand_depth <= near_best_depth:
        return True, "near_area_improved"
    if cand_area < near_best_area * 0.95:
        return True, "near_area_breakthrough"
    return False, "near_no_improvement"


def quick_syntax_check(rtl_file: str, timeout: int = 15) -> tuple[bool, str]:
    """Fast (~50ms) `iverilog -g2012 -t null` syntax probe to fail fast before Yosys."""
    iverilog_bin = tools.get("IVERILOG_BIN", "iverilog")
    try:
        proc = subprocess.run(
            [iverilog_bin, "-g2012", "-t", "null", os.path.abspath(rtl_file)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        return True, ""
    except subprocess.TimeoutExpired:
        return False, f"iverilog syntax check timed out after {timeout}s"
    if proc.returncode != 0:
        err = (proc.stdout + "\n" + proc.stderr).strip()
        return False, err[:700]
    return True, ""


def summarize_error_note(stage: str, err: str, max_chars: int = 240) -> str:
    """Extract the highest-signal 1-2 lines from synthesis/equivalence failures."""
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()]
    if not lines:
        return stage or "error"
    if stage == "equiv":
        priority = [
            ln for ln in lines
            if re.match(r"^(?:L2 诊断摘要|首失配端口|差异特征)", ln)
        ]
        concrete = [
            ln for ln in lines
            if re.search(r"首次差异|反例输入|SAT反例|BMC 反例|gold=|opt=|trigger", ln, re.I)
        ]
        hits = [
            ln for ln in lines
            if re.search(
                r"L2 诊断|端口通过率|首失配|差异特征|首次差异|反例|Counterexample|缺失|FAIL|ERROR|trigger",
                ln, re.I,
            )
        ]
        picked: list[str] = []
        for group in (priority, concrete, hits):
            for ln in group:
                if ln not in picked:
                    picked.append(ln)
        if not picked:
            picked = lines[:2]
        text = " | ".join(picked)
    elif stage == "synthesis":
        hits = [ln for ln in lines if re.search(r"\bERROR\b|syntax error|Parser error|Failed", ln, re.I)]
        text = hits[0] if hits else lines[0]
    else:
        text = lines[0]
    if len(text) > max_chars:
        text = text[:max_chars - 3] + "..."
    return text
