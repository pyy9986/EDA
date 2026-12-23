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
        if re.match(r"^\s*[0-9]+\s+[0-9.]+\s+cells\s*$", line):
            in_cells = True
            continue
        if in_cells:
            if re.match(r"^\s*[0-9]+\s+[0-9.-]+\s+submodules\s*$", line) or "Chip area" in line:
                break
            m = re.match(r"^\s*([0-9]+)\s+([0-9.]+)\s+([A-Za-z0-9_$\[\]]+)\s*$", line)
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
) -> dict[str, Any]:
    """Run Yosys + ABC + Nangate45 synthesis (identical command to run_demo.py) and parse profile."""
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
    ys_cmd = (
        f"read_verilog -sv {rtl_p}; "
        f"read_liberty -lib {lib_p}; "
        f"hierarchy -top {top}; proc; opt; techmap; opt; "
        f"abc -liberty {lib_p}; stat -liberty {lib_p}; ltp"
    )
    log_path = os.path.join(work_dir, f"score_{tag}.log")
    try:
        proc = subprocess.run(
            [yosys_bin, "-p", ys_cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tools.yosys_env(yosys_bin),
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

    area = float(areas[-1])
    seq_area = float(seq_matches[-1][0]) if seq_matches else 0.0
    seq_pct = (seq_area / area * 100.0) if area > 0 else 0.0
    comb_area = max(0.0, area - seq_area)

    rtl_source = open(rtl_file, encoding="utf-8", errors="replace").read()
    circuit_type = _detect_circuit_type(rtl_source, seq_area)
    top_cells = _parse_stat_cells(proc.stdout)

    # Compact, high-signal summary for LLM prompt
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
    if top_cells:
        top_str = ", ".join(
            f"{name} x{cnt} ({ca:.1f}µm²)" for name, cnt, ca in top_cells[:8]
        )
        summary_lines.append(f"- 面积占比最高的标准单元 (Top-{min(8, len(top_cells))}): {top_str}")
    if ltp_steps:
        if len(ltp_steps) <= 6:
            path_preview = " -> ".join(ltp_steps)
        else:
            path_preview = " -> ".join(ltp_steps[:3] + ["..."] + ltp_steps[-2:])
        summary_lines.append(f"- 关键路径端点预览: {path_preview}")

    return {
        "ok": True,
        "area": area,
        "seq_area": seq_area,
        "seq_pct": seq_pct,
        "depth": depth,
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


def is_better_candidate(
    cand_area: float,
    cand_depth: int,
    best_area: float,
    best_depth: int,
    base_depth: int,
    base_area: float | None = None,
) -> tuple[bool, str]:
    """Check whether a verified candidate beats the current best while obeying depth guardrail.

    When base_area is supplied, a candidate must stay strictly below the original
    baseline area.  Once the current best is already a legal improvement, an area
    gain that regresses depth is accepted only when its relative area drop
    outweighs the relative depth increase with the course weight ratio
    (0.5 area / 0.3 delay -> area_drop_pct > 0.6 * depth_inc_pct).
    """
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
) -> tuple[bool, str]:
    """Check whether a verified candidate merits Pareto caching for targeted depth_fix."""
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
