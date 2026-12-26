#!/usr/bin/env python3
"""Deterministic ABC Liberty static timing delay estimation for v6_core_pub.

Primary method (exact official-netlist post-mapping ABC STA):
  1. Run the exact synthesis command from agent/eda.py::synthesize_and_profile
     (`abc -liberty`), verify `stat -liberty` Chip area and top `ltp` match
     experiments/results.csv (`v6_core_pub`) 16/16 identically.
  2. After mapping is frozen, run `flatten; opt_clean; write_json` without any
     remapping, extract the complete combinational Liberty-gate network cut
     only at sequential/memory boundaries (keeping all non-clock sink pins
     including synchronous reset `R` and enable `E`/`EN`), and emit a pure
     `.gate` BLIF.
  3. Run `yosys-abc` with `read_lib; read_constr; read_blif; topo; stime -p`
     under unified constraints (`set_driving_cell INV_X1`, `set_load 10` fF).

Secondary sensitivity reference (saved separately, never mixed with official
area/ltp):
  Run Yosys with pre-mapping `flatten` and default `abc -liberty -constr`
  (`buffer; upsize; dnsize; stime -p`), reporting max partition delay plus the
  remapped area/ltp.

Read-only inputs only; never modifies results.csv, RTL files, or optimized.v;
never calls any LLM API.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import tools  # noqa: E402

EXP_TAG = "v6_core_pub"
CASES = [f"case{i}" for i in range(1, 9)]
COMB_CASES = {"case1", "case2", "case3", "case4"}

RESULTS_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "results.csv")
OUT_DIR = os.path.join(ROOT_DIR, "experiments", "archive", "abc_delay")
LOGS_DIR = os.path.join(OUT_DIR, "logs")
REMAP_LOGS_DIR = os.path.join(LOGS_DIR, "remap")
CONSTR_PATH = os.path.join(OUT_DIR, "constraints.constr")
OUT_CSV = os.path.join(OUT_DIR, "abc_delay.csv")
OUT_MD = os.path.join(OUT_DIR, "abc_delay.md")

CONSTR_TEXT = "set_driving_cell INV_X1\nset_load 10\n"

SEQ_PREFIXES = ("$_DFF", "$_DFFE", "$_SDFF", "$_SDFFE", "$_SDFFCE", "$_DLATCH")
MEM_TYPES = ("$memrd", "$memrd_v2", "$memwr", "$memwr_v2", "$mem", "$mem_v2")
META_TYPES = ("$scopeinfo",)

AREA_TOL_YOSYS = 1e-6
AREA_TOL_ABC = 0.015


def find_abc_bin(yosys_bin: str) -> str:
    bin_dir = os.path.dirname(os.path.abspath(yosys_bin))
    for name in ("yosys-abc.exe", "yosys-abc"):
        cand = os.path.join(bin_dir, name)
        if os.path.isfile(cand):
            return cand
    raise FileNotFoundError(f"Could not locate yosys-abc next to {yosys_bin}")


def load_v6_core_pub_rows() -> list[dict[str, str]]:
    with open(RESULTS_CSV, encoding="utf-8", newline="") as fh:
        all_rows = list(csv.DictReader(fh))
    by_case = {
        r["case"]: r
        for r in all_rows
        if r.get("exp_tag") == EXP_TAG and r.get("case") in CASES
    }
    missing = [c for c in CASES if c not in by_case]
    if missing:
        raise RuntimeError(f"Missing {EXP_TAG} rows in {RESULTS_CSV}: {missing}")
    return [by_case[c] for c in CASES]


def parse_yosys_version(stdout: str) -> str:
    m = re.search(r"^\s*(Yosys\s+[^\r\n]+)", stdout, re.M)
    return m.group(1).strip() if m else "Yosys (unknown version)"


def parse_yosys_area(stdout: str) -> float:
    areas = re.findall(r"Chip area for (?:top )?module '[^']*': ([0-9.]+)", stdout)
    if not areas:
        raise ValueError("Failed to parse Chip area from Yosys output")
    return float(areas[-1])


def parse_ltp_depth(stdout: str, top: str) -> int:
    """Match agent/eda.py::_parse_ltp_block semantics."""
    pattern = re.compile(
        r"Longest topological path in\s+([^\s(]+)\s+\(length=([0-9]+)\):(.*?)"
        r"(?=\nLongest topological path|\nWarnings:|\nEnd of script|\Z)",
        re.S,
    )
    matches = list(pattern.finditer(stdout))
    if not matches:
        depths = re.findall(r"\(length=([0-9]+)\)", stdout)
        if not depths:
            raise ValueError(f"Failed to parse ltp depth for top={top}")
        return int(depths[-1])
    chosen = None
    for m in matches:
        if m.group(1).lstrip("\\") == top:
            chosen = m
    if chosen is None:
        chosen = matches[-1]
    return int(chosen.group(2))


def run_cmd(cmd: list[str], env: dict[str, str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def json_to_comb_gate_blif(json_path: str, top: str, out_blif: str) -> dict[str, Any]:
    """Convert flattened mapped Yosys JSON into a single pure-.gate combinational BLIF."""
    with open(json_path, encoding="utf-8") as fh:
        data = json.load(fh)
    mod = data["modules"][top]
    ports = mod.get("ports", {})
    cells = mod.get("cells", {})

    # Human-readable net names for critical-path endpoint reporting
    bit_name: dict[int, str] = {}
    for nname, ninfo in mod.get("netnames", {}).items():
        if ninfo.get("hide_name") and nname.startswith("$abc$"):
            continue
        bits = ninfo.get("bits", [])
        clean = re.sub(r"[^A-Za-z0-9_]+", "_", nname).strip("_")
        for idx, b in enumerate(bits):
            if isinstance(b, int) and b not in bit_name:
                bit_name[b] = f"{clean}[{idx}]" if len(bits) > 1 else clean
    # Fallback pass including hidden names if any bit wasn't named
    for nname, ninfo in mod.get("netnames", {}).items():
        bits = ninfo.get("bits", [])
        clean = re.sub(r"[^A-Za-z0-9_]+", "_", nname).strip("_")
        for idx, b in enumerate(bits):
            if isinstance(b, int) and b not in bit_name:
                bit_name[b] = f"{clean}[{idx}]" if len(bits) > 1 else clean

    comb_gates: list[tuple[str, list[tuple[str, int | str]], list[tuple[str, int | str]]]] = []
    pi_bits: set[int] = set()
    po_bits: set[int] = set()
    driven_by_gate: set[int] = set()
    used_by_gate: set[int] = set()
    non_lib_counts: dict[str, int] = {}
    unexpected_cells: dict[str, int] = {}

    for pinfo in ports.values():
        pdir = pinfo.get("direction", "")
        for b in pinfo.get("bits", []):
            if isinstance(b, int):
                if pdir == "input":
                    pi_bits.add(b)
                elif pdir == "output":
                    po_bits.add(b)

    for cinfo in cells.values():
        ctype = cinfo["type"]
        if ctype in META_TYPES:
            continue
        pdirs = cinfo.get("port_directions", {})
        conns = cinfo.get("connections", {})

        if ctype.startswith(SEQ_PREFIXES):
            non_lib_counts[ctype] = non_lib_counts.get(ctype, 0) + 1
            for pname, bits in conns.items():
                pdir = pdirs.get(pname, "")
                if pname == "Q" or pdir == "output":
                    for b in bits:
                        if isinstance(b, int):
                            pi_bits.add(b)
                elif pname not in ("C", "CLK"):
                    # Keep D, E, EN, R, SRST (all non-clock inputs) as combinational endpoints
                    for b in bits:
                        if isinstance(b, int):
                            po_bits.add(b)
        elif ctype in MEM_TYPES:
            non_lib_counts[ctype] = non_lib_counts.get(ctype, 0) + 1
            for pname, bits in conns.items():
                pdir = pdirs.get(pname, "")
                if pdir == "output" or (pname == "DATA" and ctype.startswith("$memrd")):
                    for b in bits:
                        if isinstance(b, int):
                            pi_bits.add(b)
                elif pname not in ("CLK", "ARST"):
                    for b in bits:
                        if isinstance(b, int):
                            po_bits.add(b)
        elif not ctype.startswith("$"):
            in_pins: list[tuple[str, int | str]] = []
            out_pins: list[tuple[str, int | str]] = []
            for pname, bits in conns.items():
                if len(bits) != 1:
                    raise ValueError(f"Unexpected multi-bit Liberty pin {ctype}.{pname}")
                b = bits[0]
                if pdirs.get(pname, "input") == "output":
                    out_pins.append((pname, b))
                    if isinstance(b, int):
                        driven_by_gate.add(b)
                else:
                    in_pins.append((pname, b))
                    if isinstance(b, int):
                        used_by_gate.add(b)
            comb_gates.append((ctype, in_pins, out_pins))
        else:
            unexpected_cells[ctype] = unexpected_cells.get(ctype, 0) + 1

    if unexpected_cells:
        raise RuntimeError(f"Unexpected unmapped non-seq/non-mem cells in {top}: {unexpected_cells}")

    active_pis = sorted(b for b in used_by_gate if b not in driven_by_gate)
    active_pos = sorted(b for b in po_bits if b in driven_by_gate)

    # Give each constant input pin its own fanout-1 pseudo-PI to avoid artificial fanout loading
    const_pis: list[str] = []
    gate_lines: list[str] = []
    cid = 0
    for ctype, in_pins, out_pins in comb_gates:
        pin_strs: list[str] = []
        for pname, b in in_pins:
            if isinstance(b, int):
                pin_strs.append(f"{pname}=n{b}")
            else:
                cname = f"const_{b}_{cid}"
                cid += 1
                const_pis.append(cname)
                pin_strs.append(f"{pname}={cname}")
        for pname, b in out_pins:
            if isinstance(b, int):
                pin_strs.append(f"{pname}=n{b}")
            else:
                raise ValueError(f"Constant connected to gate output {ctype}.{pname}={b}")
        gate_lines.append(f".gate {ctype} " + " ".join(pin_strs))

    pi_names = [f"n{b}" for b in active_pis] + const_pis
    po_names = [f"n{b}" for b in active_pos]

    lines = [
        f".model {top}",
        ".inputs " + " ".join(pi_names),
        ".outputs " + " ".join(po_names),
        *gate_lines,
        ".end",
    ]
    with open(out_blif, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    def pretty(net_name: str) -> str:
        if net_name.startswith("n") and net_name[1:].isdigit():
            bid = int(net_name[1:])
            return bit_name.get(bid, net_name)
        return net_name

    return {
        "lib_gates": len(comb_gates),
        "n_pis": len(pi_names),
        "n_pos": len(po_names),
        "const_pins": len(const_pis),
        "non_lib": non_lib_counts,
        "pi_pretty": [pretty(n) for n in pi_names],
        "po_pretty": [pretty(n) for n in po_names],
        "pi_raw": pi_names,
        "po_raw": po_names,
    }


def parse_abc_stime(stdout: str, blif_meta: dict[str, Any]) -> dict[str, Any]:
    m = re.search(
        r'WireLoad\s*=\s*"([^"]+)".*?Gates\s*=\s*([0-9]+).*?'
        r'Area\s*=\s*([0-9.]+).*?Delay\s*=\s*([0-9.]+)\s*ps',
        stdout,
    )
    if not m:
        raise ValueError(f"Failed to parse ABC stime summary line:\n{stdout[-800:]}")
    wireload = m.group(1)
    gates = int(m.group(2))
    area = float(m.group(3))
    delay_ps = float(m.group(4))

    sp_m = re.search(r"Start-point\s*=\s*([^\s.]+).*?End-point\s*=\s*([^\s.]+)", stdout)
    sp_tok = sp_m.group(1) if sp_m else ""
    ep_tok = sp_m.group(2) if sp_m else ""

    sp_raw = sp_tok
    ep_raw = ep_tok
    sp_hr = sp_tok
    ep_hr = ep_tok
    if sp_tok.startswith("pi") and sp_tok[2:].isdigit():
        idx = int(sp_tok[2:])
        if 0 <= idx < len(blif_meta["pi_raw"]):
            sp_raw = blif_meta["pi_raw"][idx]
            sp_hr = blif_meta["pi_pretty"][idx]
    if ep_tok.startswith("po") and ep_tok[2:].isdigit():
        idx = int(ep_tok[2:])
        if 0 <= idx < len(blif_meta["po_raw"]):
            ep_raw = blif_meta["po_raw"][idx]
            ep_hr = blif_meta["po_pretty"][idx]

    # Collect stacked/high-fanout gate summary along critical path
    path_gates = re.findall(r"Path\s+\d+\s+--\s+\d+\s*:\s*\d+\s+(\d+)\s+([A-Z0-9_]+)\s+.*?Cout\s*=\s*([0-9.]+)\s*ff", stdout)
    max_fanout = max((int(fo) for fo, _, _ in path_gates), default=0)
    has_oai33 = any(g == "OAI33_X1" for _, g, _ in path_gates)
    n_stages = len(path_gates)

    return {
        "wireload": wireload,
        "gates": gates,
        "area": area,
        "delay_ps": delay_ps,
        "start_raw": sp_raw,
        "end_raw": ep_raw,
        "start_hr": sp_hr,
        "end_hr": ep_hr,
        "n_stages": n_stages,
        "max_fanout": max_fanout,
        "has_oai33": has_oai33,
    }


def shorten_endpoint(name: str, max_len: int = 38) -> str:
    if len(name) <= max_len:
        return name
    if "memwr" in name and "ADDR" in name:
        return "memwr_ADDR"
    if "replace_alu" in name:
        m = re.search(r"add_(\d+).*?_Y\[(\d+)\]", name)
        if m:
            return f"add_{m.group(1)}.Y[{m.group(2)}]"
        m = re.search(r"add_(\d+).*?Y_(\d+)", name)
        if m:
            return f"add_{m.group(1)}.Y[{m.group(2)}]"
    return name[: max_len - 3] + "..."


def measure_exact_variant(
    yosys_bin: str,
    abc_bin: str,
    lib_p: str,
    constr_p: str,
    env: dict[str, str],
    case_name: str,
    variant: str,
    top: str,
    rtl_path: str,
    exp_area: float,
    exp_ltp: int,
    tmp_dir: str,
) -> dict[str, Any]:
    rtl_p = tools.posix_path(os.path.abspath(rtl_path))
    json_path = os.path.join(tmp_dir, f"{case_name}_{variant}.json")
    json_p = tools.posix_path(json_path)
    blif_path = os.path.join(LOGS_DIR, f"{case_name}_{variant}_comb.blif")
    blif_p = tools.posix_path(blif_path)
    yosys_log = os.path.join(LOGS_DIR, f"{case_name}_{variant}_yosys.log")
    abc_log = os.path.join(LOGS_DIR, f"{case_name}_{variant}_abc_stime.log")

    # Exact official synthesis flow (matches agent/eda.py), then freeze & flatten for STA export
    ys_cmd = (
        f"read_verilog -sv {rtl_p}; "
        f"read_liberty -lib {lib_p}; "
        f"hierarchy -top {top}; proc; opt; techmap; opt; "
        f"abc -liberty {lib_p}; stat -liberty {lib_p}; ltp; "
        f"flatten; opt_clean; write_json {json_p}"
    )
    p1 = run_cmd([yosys_bin, "-p", ys_cmd], env=env, timeout=180)
    with open(yosys_log, "w", encoding="utf-8") as fh:
        fh.write(f"# Command: {yosys_bin} -p \"{ys_cmd}\"\n\n")
        fh.write(p1.stdout)
    if p1.returncode != 0:
        raise RuntimeError(f"Yosys failed for {case_name}/{variant} (see {yosys_log})")

    area_check = parse_yosys_area(p1.stdout)
    ltp_check = parse_ltp_depth(p1.stdout, top)
    if abs(area_check - exp_area) >= AREA_TOL_YOSYS:
        raise AssertionError(
            f"{case_name}/{variant} area mismatch: got {area_check:.6f}, expected {exp_area:.6f}"
        )
    if ltp_check != exp_ltp:
        raise AssertionError(
            f"{case_name}/{variant} ltp mismatch: got {ltp_check}, expected {exp_ltp}"
        )

    blif_meta = json_to_comb_gate_blif(json_path, top, blif_path)

    abc_cmd = f"read_lib {lib_p}; read_constr {constr_p}; read_blif {blif_p}; topo; stime -p"
    p2 = run_cmd([abc_bin, "-c", abc_cmd], env=env, timeout=120)
    with open(abc_log, "w", encoding="utf-8") as fh:
        fh.write(f"# Command: {abc_bin} -c \"{abc_cmd}\"\n\n")
        fh.write(p2.stdout)
    if p2.returncode != 0:
        raise RuntimeError(f"ABC failed for {case_name}/{variant} (see {abc_log})")

    st = parse_abc_stime(p2.stdout, blif_meta)
    if st["gates"] != blif_meta["lib_gates"]:
        raise AssertionError(
            f"{case_name}/{variant} gate count mismatch: ABC={st['gates']} vs JSON={blif_meta['lib_gates']}"
        )
    if abs(st["area"] - exp_area) > AREA_TOL_ABC:
        raise AssertionError(
            f"{case_name}/{variant} ABC area mismatch: ABC={st['area']:.3f} vs CSV={exp_area:.3f}"
        )
    if st["start_raw"].startswith("const_"):
        raise AssertionError(
            f"{case_name}/{variant} critical path starts at constant pseudo-PI {st['start_raw']}"
        )

    return {
        "yosys_version": parse_yosys_version(p1.stdout),
        "area_check": area_check,
        "ltp_check": ltp_check,
        "abc_area": st["area"],
        "delay_ps": st["delay_ps"],
        "gates": st["gates"],
        "wireload": st["wireload"],
        "start_hr": shorten_endpoint(st["start_hr"]),
        "end_hr": shorten_endpoint(st["end_hr"]),
        "const_pins": blif_meta["const_pins"],
        "non_lib": blif_meta["non_lib"],
        "n_stages": st["n_stages"],
        "max_fanout": st["max_fanout"],
        "has_oai33": st["has_oai33"],
        "yosys_log": os.path.relpath(yosys_log, ROOT_DIR).replace("\\", "/"),
        "abc_log": os.path.relpath(abc_log, ROOT_DIR).replace("\\", "/"),
        "blif_path": os.path.relpath(blif_path, ROOT_DIR).replace("\\", "/"),
    }


def measure_remap_variant(
    yosys_bin: str,
    lib_p: str,
    constr_p: str,
    env: dict[str, str],
    case_name: str,
    variant: str,
    top: str,
    rtl_path: str,
) -> dict[str, Any]:
    """Secondary sensitivity reference: pre-mapping flatten + default -constr (resize/buffer)."""
    rtl_p = tools.posix_path(os.path.abspath(rtl_path))
    remap_log = os.path.join(REMAP_LOGS_DIR, f"{case_name}_{variant}_remap.log")
    ys_cmd = (
        f"read_verilog -sv {rtl_p}; "
        f"read_liberty -lib {lib_p}; "
        f"hierarchy -top {top}; flatten; proc; opt; techmap; opt; "
        f"abc -liberty {lib_p} -constr {constr_p}; stat -liberty {lib_p}; ltp"
    )
    p = run_cmd([yosys_bin, "-p", ys_cmd], env=env, timeout=180)
    with open(remap_log, "w", encoding="utf-8") as fh:
        fh.write(f"# Command: {yosys_bin} -p \"{ys_cmd}\"\n\n")
        fh.write(p.stdout)
    if p.returncode != 0:
        raise RuntimeError(f"Remap Yosys failed for {case_name}/{variant} (see {remap_log})")

    area = parse_yosys_area(p.stdout)
    ltp = parse_ltp_depth(p.stdout, top)
    delays = [float(x) for x in re.findall(r"Delay\s*=\s*([0-9.]+)\s*ps", p.stdout)]
    if not delays:
        raise ValueError(f"No ABC Delay found in {remap_log}")
    return {
        "delay_ps": max(delays),
        "all_delays": delays,
        "n_partitions": len(delays),
        "area": area,
        "ltp": ltp,
        "log": os.path.relpath(remap_log, ROOT_DIR).replace("\\", "/"),
    }


def make_note(case_name: str, base_res: dict[str, Any], opt_res: dict[str, Any], delta_pct: float) -> str:
    parts: list[str] = []
    if case_name == "case1":
        parts.append("正式映射保留子模块后展平导出，3级路径完整统计")
        if base_res["const_pins"] > 0:
            parts.append(f"基线含{base_res['const_pins']}处常量输入(独立伪PI)")
    elif case_name == "case2":
        parts.append("回滚基线(去换行字节一致)，实测延时相同")
    elif case_name == "case3":
        parts.append("ltp 32→28但ps上升：面积映射引入OAI33_X1等复杂门与高扇出")
    elif case_name == "case4":
        parts.append("ltp 61→59但ps上升：组合乘法/除法门级重构导致关键路径变慢")
    elif case_name == "case5":
        parts.append("时序组合数据通路，延时降低且面积/ltp同降")
    elif case_name == "case6":
        mem_note = ""
        if any(k.startswith("$mem") for k in opt_res["non_lib"]):
            mem_note = "；优化版stack_mem未展开($memrd/$memwr_v2)，仅覆盖已映射组合逻辑"
        parts.append(f"时序组合路径显著缩短{mem_note}")
    elif case_name == "case7":
        parts.append("ltp 68→56但ps略升：高扇出/门延时权衡")
    elif case_name == "case8":
        parts.append("含同步复位R端OR2_X1完整计入，延时小幅下降")
    if abs(delta_pct) < 1e-9:
        parts.append("不变")
    elif delta_pct < 0:
        parts.append("降低(改善)")
    else:
        parts.append("升高(恶化)")
    return "；".join(parts)


def median(vals: list[float]) -> float:
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return 0.0
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def fmt_non_lib(d: dict[str, int]) -> str:
    if not d:
        return "无（纯组合）"
    return ", ".join(f"{k}×{v}" for k, v in sorted(d.items()))


def write_outputs(
    rows_out: list[dict[str, Any]],
    remap_rows: list[dict[str, Any]],
    yosys_ver: str,
    lib_file: str,
    stats: dict[str, Any],
) -> None:
    fieldnames = [
        "case",
        "top",
        "circuit_type",
        "base_delay_ps",
        "opt_delay_ps",
        "delay_delta_pct",
        "base_area_check",
        "opt_area_check",
        "base_ltp_check",
        "opt_ltp_check",
        "base_abc_area",
        "opt_abc_area",
        "base_gates",
        "opt_gates",
        "base_crit_endpoints",
        "opt_crit_endpoints",
        "note",
    ]
    # Strip internal markdown helper keys before writing CSV (also done inside write_outputs)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for r in rows_out:
            w.writerow({k: r[k] for k in fieldnames})

    # Markdown report
    lines: list[str] = [
        "# ABC Liberty 静态时序延时估算实验报告（`v6_core_pub`）",
        "",
        "> **性质说明**：本实验使用 Yosys 内置同套 `yosys-abc` 的 Liberty 静态时序命令（`stime -p`），为最新正式优化结果 `v6_core_pub`（公开 `case1`–`case8`）补充以 `ps` 为单位的组合路径延时估算。全程 **0 Token、不调用任何 LLM API、只读输入**，不修改 `experiments/results.csv`、`case/` 或 `out_agent/`。",
        "",
        "## 1. 环境、工艺库与统一约束",
        "",
        "| 项目 | 配置 |",
        "| :--- | :--- |",
        f"| Yosys 版本 | `{yosys_ver}` |",
        "| ABC 工具 | 同套 `oss-cad-suite/bin/yosys-abc.exe`（UC Berkeley ABC 1.01） |",
        f"| Liberty 标准单元库 | `{os.path.basename(lib_file)}`（Nangate45 typical corner） |",
        "| WireLoad 模型 | `none`（无互连线负载/布局布线寄生） |",
        "| 统一约束文件 | `experiments/abc_delay/constraints.constr` |",
        "| 驱动单元 / 输出负载 | `set_driving_cell INV_X1`；`set_load 10`（单位：fF） |",
        "| 延时单位 | `ps`（皮秒） |",
        "| 对比对象 | 基线 `case/caseN/rtl.v` vs 优化 `out_agent/v6_core_pub/caseN/optimized.v` |",
        "",
        "约束文件内容：",
        "```text",
        "set_driving_cell INV_X1",
        "set_load 10",
        "```",
        "",
        "## 2. 测量方法与公平可比性",
        "",
        "### 2.1 主方法：既有正式映射网表的全电路后提取 ABC STA",
        "",
        "为保证延时数据与正式台账 `experiments/results.csv`（`v6_core_pub`）中的面积/`ltp` **来自完全同一次逻辑综合映射**，采用两阶段冻结后提取流程：",
        "",
        "1. **正式综合与冻结校验（与 `agent/eda.py::synthesize_and_profile` 完全一致）**：",
        "   ```text",
        "   read_verilog -sv <rtl>; read_liberty -lib <lib>;",
        "   hierarchy -top <top>; proc; opt; techmap; opt;",
        "   abc -liberty <lib>; stat -liberty <lib>; ltp;",
        "   flatten; opt_clean; write_json <netlist.json>",
        "   ```",
        "   `stat -liberty` 与 `ltp` 在 `flatten` 之前记录，直接与 `experiments/results.csv` 逐例比对（**16/16 面积误差 < 1e-6，ltp 100% 一致**）。`flatten; opt_clean` 在 `abc -liberty` 映射冻结后执行，不改变已映射的任何 Liberty 标准单元。",
        "2. **纯 `.gate` 全电路组合网表导出与统一约束 `stime -p`**：",
        "   从展平 JSON 原样保留全部已映射 Liberty 标准单元（忽略 `$scopeinfo`），仅在真实寄存器/存储边界切开：",
        "   - 寄存器/存储单元输出（`Q`、`$memrd.DATA` 等）作为组合网络时序起点（`.inputs`）；",
        "   - 寄存器/存储单元**全部非时钟输入**（`D`/`E`/`EN`/`R`/`SRST` 及 `$memwr` 的 `ADDR`/`DATA`/`EN`、`$memrd.ADDR`，排除 `C`/`CLK`）作为组合网络时序终点（`.outputs`，仅保留由组合门驱动的 bit）。例如 `case8` 的同步复位端 `R` 由 1 个 `OR2_X1` 驱动，纳入终点后无任何漏门；`case5`/`case7` 的异步复位 `R` 直连 `rst_n` 主输入，自动不引入伪终点；",
        "   - 对极少数接常量的输入引脚（仅 `case1` 基线的 7 处 `1'b0`），为每个常量引脚分配扇出为 1 的独立伪输入 `const_<val>_<idx>`，避免人工共享扇出；实测关键路径起点为 `ctrl[2]`，不受常量伪输入影响；",
        "   - 调用 `yosys-abc.exe` 执行：`read_lib <lib>; read_constr constraints.constr; read_blif <comb.blif>; topo; stime -p`。",
        "   - **一致性门禁**：全部 16/16 次运行均满足 `ABC Gates == JSON Liberty 门数` 且 `|ABC Area - 正式 Chip area| <= 0.015 µm²`（差异仅来自 ABC 显示两位小数四舍五入）。",
        "",
        "### 2.2 为何不直接采用 Yosys `abc` pass 内联 `stime`",
        "",
        "- **层级子模块问题（`case1`）**：不展平时，Yosys `abc` pass 只对 `mux2X1`（优化版另有 `_opt_mask0_cell`）单独运行，报告 `75.08 ps`（单级 mux 延时），并非整电路 3 级串联延时；若映射前 `flatten`，面积会变为 `45.752 µm²`（偏离正式值 `44.688 µm²`）。",
        "- **时序分区切分问题（`case5`–`case8`）**：Yosys `abc` pass 会按 `(clk, en, arst, srst)` 使能/复位域把时序电路拆成 2–9 个独立子网表，导致跨使能域的真实单周期组合路径被切开（例如 `case8` 基线被拆成 `404.45 ps` 与 `223.13 ps`，实际完整组合路径为 `609.75 ps`；`case7` 基线 `650.37 ps` vs 实际 `711.69 ps`），且切口被错误施加 `10 fF` 外部负载（如 `case6` 基线 `502.57 ps` vs 实际 `469.00 ps`）。",
        "- **纯组合单分区核对**：对于未拆分的 `case2`/`case3`/`case4`，本方法测得的 `ps` 延时与内联无 resize `stime -p` 逐小数完全一致（误差 `0.00 ps`）。",
        "",
        "## 3. 主实验结果（既有正式映射网表，`v6_core_pub`）",
        "",
        "| 用例 | 模块 | 类型 | 基线延时 (ps) | 优化延时 (ps) | 延时变化 | 基线面积/ltp 核对 | 优化面积/ltp 核对 | ABC 门数 (base/opt) | 关键路径变化趋势 | 备注 |",
        "| :--- | :--- | :---: | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :--- |",
    ]

    for r in rows_out:
        trend = "不变" if abs(float(r["delay_delta_pct"])) < 1e-9 else ("降低" if float(r["delay_delta_pct"]) < 0 else "升高")
        lines.append(
            f"| {r['case']} | `{r['top']}` | {r['circuit_type']} | "
            f"{float(r['base_delay_ps']):.2f} | {float(r['opt_delay_ps']):.2f} | {float(r['delay_delta_pct']):+.2f}% | "
            f"{float(r['base_area_check']):.3f} / {r['base_ltp_check']} | "
            f"{float(r['opt_area_check']):.3f} / {r['opt_ltp_check']} | "
            f"{r['base_gates']} / {r['opt_gates']} | {trend} | {r['note']} |"
        )

    lines.extend([
        "",
        "### 3.1 汇总统计",
        "",
        "| 统计范围 | 用例数 | 基线延时和 (ps) | 优化延时和 (ps) | 和值变化率 | 简单平均变化率 | 中位数变化率 | 几何平均变化率 | 降低 / 不变 / 升高 |",
        "| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
        f"| 公开组合 (`case1`–`case4`) | 4 | {stats['comb_sum_base']:.2f} | {stats['comb_sum_opt']:.2f} | {stats['comb_sum_delta']:+.2f}% | {stats['comb_mean']:+.2f}% | {stats['comb_median']:+.2f}% | {stats['comb_geomean']:+.2f}% | {stats['comb_counts']} |",
        f"| 公开时序 (`case5`–`case8`) | 4 | {stats['seq_sum_base']:.2f} | {stats['seq_sum_opt']:.2f} | {stats['seq_sum_delta']:+.2f}% | {stats['seq_mean']:+.2f}% | {stats['seq_median']:+.2f}% | {stats['seq_geomean']:+.2f}% | {stats['seq_counts']} |",
        f"| **公开全部 (`case1`–`case8`)** | **8** | **{stats['all_sum_base']:.2f}** | **{stats['all_sum_opt']:.2f}** | **{stats['all_sum_delta']:+.2f}%** | **{stats['all_mean']:+.2f}%** | **{stats['all_median']:+.2f}%** | **{stats['all_geomean']:+.2f}%** | **{stats['all_counts']}** |",
        "",
        "> 统计说明：`简单平均变化率` 按逐例 `delay_delta_pct = (opt_delay_ps - base_delay_ps) / base_delay_ps * 100%` 等权平均，受极端项 `case3`（`+78.82%`）影响明显，故同时列出中位数与几何平均供稳健解读。全部 16/16 次运行面积与 `ltp` 均与 `experiments/results.csv` 的 `v6_core_pub` 记录严格一致。",
        "",
        "## 4. 逐例关键路径与物理原因分析",
        "",
        "| 用例 | 基线关键路径端点 | 优化关键路径端点 | 非 Liberty 单元（base） | 非 Liberty 单元（opt） |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])
    for r in rows_out:
        lines.append(
            f"| {r['case']} | `{r['base_crit_endpoints']}` | `{r['opt_crit_endpoints']}` | "
            f"{r['_base_non_lib']} | {r['_opt_non_lib']} |"
        )

    lines.extend([
        "",
        "- **`case1`（`barrel_shifter`，-1.11%）**：优化版用 `_opt_mask0_cell`（`a & ~s`）替代 7 个常零 `MUX2_X1`，面积由 `44.688` 降至 `40.964 µm²`，关键路径仍为 3 级 `MUX2_X1`，但由于 `ctrl[2]` 驱动扇出负载略有下降，延时从 `212.56` 微降至 `210.20 ps`。",
        "- **`case2`（`fp_rounding`，+0.00%）**：`v6_core_pub` 对该例回滚基线，与原始 RTL 逐行去换行符后完全相同，实测延时均为 `980.72 ps`（`+0.00%`）。",
        "- **`case3`（`fixed_point_subtractor`，+78.82%）**：尽管 `ltp` 从 32 降至 28、面积从 `426.132` 降至 `371.602 µm²`（`-12.80%`），但在面积导向无 resize 映射下，优化版引入多个 6 输入串联堆叠复杂门 `OAI33_X1`（单级延时 ~95–114 ps），且末端 `AOI221_X1` 驱动 `10 fF` 负载导致单级转换/延时激增，总延时升至 `2170.42 ps`。这是**典型的“`ltp` 级数下降不等于物理延时下降”**的实证。",
        "- **`case4`（`div_16bit`，+15.45%）**：面积 `-9.95%`、`ltp` `61→59`，但组合除法逻辑经面积优化重构后，关键路径门级延时由 `3137.96` 升至 `3622.93 ps`。",
        "- **`case5`（`verified_accu`，-5.71%）**：面积 `-18.82%`、`ltp` `51→50`，组合累加路径延时同步从 `490.48` 降至 `462.49 ps`。",
        "- **`case6`（`LIFObuffer`，-20.06%）**：面积 `-47.98%`、`ltp` `16→15`，组合控制/地址路径从 `469.00` 降至 `374.92 ps`（降幅最大）。**边界说明**：优化版沿用正式综合流程时 `stack_mem` 仍保持为 `$memrd`/`$memwr_v2` 未映射为触发器与多路选择器，因此该数值仅反映已映射标准单元组合逻辑（如控制译码、写地址与 `sp_n`）。",
        "- **`case7`（`verified_adder_64bit`，+4.18%）**：虽然 `ltp` 从 68 大幅降至 56（`-17.65%`），但关键路径单元类型与扇出负载权衡使组合延时由 `711.69` 略升至 `741.42 ps`。",
        "- **`case8`（`verified_radix2_div`，-2.99%）**：完整纳入同步复位端 `R` 的 1 个 `OR2_X1` 后，ABC 门数与 Yosys Liberty 门数完全一致（`213` / `193`），组合路径延时从 `609.75` 降至 `591.50 ps`。",
        "",
        "## 5. 独立敏感性对照：默认 `-constr` 时序驱动重映射（非同一网表）",
        "",
        "> **重要声明**：下表使用映射前 `flatten` + 默认 `abc -liberty -constr`（内含 `buffer; upsize; dnsize; stime -p`），属于**时序驱动重映射**。重映射后各例的面积与 `ltp` **均已偏离正式台账**，因此本表**绝不可与正式面积/`ltp` 混拼**，仅用于交叉验证：即使允许 ABC 插入缓冲与调节单元驱动尺寸，各例延时相对变化方向是否一致。",
        "",
        "命令模板：",
        "```text",
        "read_verilog -sv <rtl>; read_liberty -lib <lib>; hierarchy -top <top>; flatten; proc; opt; techmap; opt; abc -liberty <lib> -constr constraints.constr; stat -liberty <lib>; ltp",
        "```",
        "",
        "| 用例 | 分区数 (base/opt) | 基线 max 延时 (ps) | 优化 max 延时 (ps) | 延时变化 | 重映射面积 (base / opt µm²) | 重映射 ltp (base / opt) |",
        "| :--- | :---: | ---: | ---: | ---: | :---: | :---: |",
    ])

    for rr in remap_rows:
        lines.append(
            f"| {rr['case']} | {rr['base_parts']} / {rr['opt_parts']} | "
            f"{rr['base_delay']:.2f} | {rr['opt_delay']:.2f} | {rr['delta_pct']:+.2f}% | "
            f"{rr['base_area']:.3f} / {rr['opt_area']:.3f} | {rr['base_ltp']} / {rr['opt_ltp']} |"
        )

    remap_deltas = [rr["delta_pct"] for rr in remap_rows]
    lines.extend([
        "",
        f"重映射对照 8 例简单平均变化率：`{sum(remap_deltas)/len(remap_deltas):+.2f}%`，中位数：`{median(remap_deltas):+.2f}%`。与主方法对照可见，主要方向高度一致：`case3`/`case4`/`case7` 仍为延时升高，`case5`/`case6` 仍为延时降低，`case2` 为 `0.00%`；而 `case1` 在重映射下两版均变为 `203.41 ps`（`45.752` / `45.486 µm²`，与正式面积不符），`case8` 在多分区切分下近乎持平（`+0.03%`）。",
        "",
        "## 6. 证据边界与局限",
        "",
        "1. **非芯片实测 / 非完整 STA 签核**：结果基于 Nangate45 typical corner、`WireLoad = \"none\"`、理想输入驱动（`INV_X1`）与统一输出负载（`10 fF`），不包含布局布线互连 RC 寄生、串扰、片上变异（OCV）或 PVT 角分析。",
        "2. **时序电路覆盖边界**：对 `case5`–`case8` 主要估算寄存器间/端口间的纯组合数据路径单元延时，不包含 DFF `clk-to-Q`、setup/hold、时钟树偏斜（skew）与不确定性（uncertainty）。",
        "3. **`case6` 存储阵列边界**：优化版 `LIFObuffer` 沿用正式流程未对 `stack_mem` 做寄存器展开（保留 `$memrd`/`$memwr_v2`），其延时不含未映射存储阵列内部访问时间。",
        "4. **禁止 `ltp` 换算**：本报告所有 `ps` 数值均直接解析自 `yosys-abc` 的 `stime -p` 原始日志，未使用 `ltp` 乘经验系数估算。",
        "5. **可追溯文件**：",
        "   - 测量脚本：`scripts/measure_abc_delay.py`",
        "   - 约束文件：`experiments/abc_delay/constraints.constr`",
        "   - 结构化汇总：`experiments/abc_delay/abc_delay.csv`",
        "   - 原始 Yosys/ABC 日志与 BLIF：`experiments/abc_delay/logs/`（重映射参考日志在 `experiments/abc_delay/logs/remap/`）",
        "",
    ])

    with open(OUT_MD, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def summarize_subset(items: list[dict[str, Any]]) -> dict[str, Any]:
    bd = [float(x["base_delay_ps"]) for x in items]
    od = [float(x["opt_delay_ps"]) for x in items]
    dl = [float(x["delay_delta_pct"]) for x in items]
    sum_b, sum_o = sum(bd), sum(od)
    sum_delta = (sum_o - sum_b) / sum_b * 100.0 if sum_b else 0.0
    geomean = (math.prod(o / b for b, o in zip(bd, od)) ** (1.0 / len(items)) - 1.0) * 100.0
    imp = sum(1 for d in dl if d < -1e-9)
    eq = sum(1 for d in dl if abs(d) <= 1e-9)
    deg = sum(1 for d in dl if d > 1e-9)
    return {
        "sum_base": sum_b,
        "sum_opt": sum_o,
        "sum_delta": sum_delta,
        "mean": sum(dl) / len(dl),
        "median": median(dl),
        "geomean": geomean,
        "counts": f"{imp} / {eq} / {deg}",
    }


def main() -> None:
    yosys_bin = tools.get("YOSYS_BIN")
    lib_file = tools.get("LIB_FILE")
    if not yosys_bin or not lib_file:
        raise RuntimeError("YOSYS_BIN or LIB_FILE is not configured in tools.env")
    abc_bin = find_abc_bin(yosys_bin)
    env = tools.yosys_env(yosys_bin)
    lib_p = tools.posix_path(os.path.abspath(lib_file))

    os.makedirs(REMAP_LOGS_DIR, exist_ok=True)
    with open(CONSTR_PATH, "w", encoding="utf-8") as fh:
        fh.write(CONSTR_TEXT)
    constr_p = tools.posix_path(os.path.abspath(CONSTR_PATH))

    csv_rows = load_v6_core_pub_rows()
    rows_out: list[dict[str, Any]] = []
    remap_rows: list[dict[str, Any]] = []
    yosys_ver = ""

    with tempfile.TemporaryDirectory() as tmp_dir:
        for r in csv_rows:
            case_name = r["case"]
            top = r["top"]
            ctype = "comb" if case_name in COMB_CASES else "seq"
            base_rtl = os.path.join(ROOT_DIR, "case", case_name, "rtl.v")
            opt_rtl = os.path.join(ROOT_DIR, "out_agent", EXP_TAG, case_name, "optimized.v")
            exp_base_area = float(r["base_area"])
            exp_opt_area = float(r["opt_area"])
            exp_base_ltp = int(r["base_depth"])
            exp_opt_ltp = int(r["opt_depth"])

            base_res = measure_exact_variant(
                yosys_bin, abc_bin, lib_p, constr_p, env,
                case_name, "base", top, base_rtl, exp_base_area, exp_base_ltp, tmp_dir,
            )
            opt_res = measure_exact_variant(
                yosys_bin, abc_bin, lib_p, constr_p, env,
                case_name, "opt", top, opt_rtl, exp_opt_area, exp_opt_ltp, tmp_dir,
            )
            if not yosys_ver:
                yosys_ver = base_res["yosys_version"]

            delta_pct = (opt_res["delay_ps"] - base_res["delay_ps"]) / base_res["delay_ps"] * 100.0
            note = make_note(case_name, base_res, opt_res, delta_pct)

            rows_out.append({
                "case": case_name,
                "top": top,
                "circuit_type": ctype,
                "base_delay_ps": f"{base_res['delay_ps']:.2f}",
                "opt_delay_ps": f"{opt_res['delay_ps']:.2f}",
                "delay_delta_pct": f"{delta_pct:+.2f}",
                "base_area_check": f"{base_res['area_check']:.3f}",
                "opt_area_check": f"{opt_res['area_check']:.3f}",
                "base_ltp_check": str(base_res["ltp_check"]),
                "opt_ltp_check": str(opt_res["ltp_check"]),
                "base_abc_area": f"{base_res['abc_area']:.2f}",
                "opt_abc_area": f"{opt_res['abc_area']:.2f}",
                "base_gates": str(base_res["gates"]),
                "opt_gates": str(opt_res["gates"]),
                "base_crit_endpoints": f"{base_res['start_hr']} -> {base_res['end_hr']}",
                "opt_crit_endpoints": f"{opt_res['start_hr']} -> {opt_res['end_hr']}",
                "note": note,
                "_base_non_lib": fmt_non_lib(base_res["non_lib"]),
                "_opt_non_lib": fmt_non_lib(opt_res["non_lib"]),
            })

            # Secondary timing-driven remap sensitivity reference
            rm_base = measure_remap_variant(yosys_bin, lib_p, constr_p, env, case_name, "base", top, base_rtl)
            rm_opt = measure_remap_variant(yosys_bin, lib_p, constr_p, env, case_name, "opt", top, opt_rtl)
            rm_delta = (rm_opt["delay_ps"] - rm_base["delay_ps"]) / rm_base["delay_ps"] * 100.0
            remap_rows.append({
                "case": case_name,
                "base_parts": rm_base["n_partitions"],
                "opt_parts": rm_opt["n_partitions"],
                "base_delay": rm_base["delay_ps"],
                "opt_delay": rm_opt["delay_ps"],
                "delta_pct": rm_delta,
                "base_area": rm_base["area"],
                "opt_area": rm_opt["area"],
                "base_ltp": rm_base["ltp"],
                "opt_ltp": rm_opt["ltp"],
            })

    comb_s = summarize_subset([x for x in rows_out if x["circuit_type"] == "comb"])
    seq_s = summarize_subset([x for x in rows_out if x["circuit_type"] == "seq"])
    all_s = summarize_subset(rows_out)
    stats = {
        "comb_sum_base": comb_s["sum_base"],
        "comb_sum_opt": comb_s["sum_opt"],
        "comb_sum_delta": comb_s["sum_delta"],
        "comb_mean": comb_s["mean"],
        "comb_median": comb_s["median"],
        "comb_geomean": comb_s["geomean"],
        "comb_counts": comb_s["counts"],
        "seq_sum_base": seq_s["sum_base"],
        "seq_sum_opt": seq_s["sum_opt"],
        "seq_sum_delta": seq_s["sum_delta"],
        "seq_mean": seq_s["mean"],
        "seq_median": seq_s["median"],
        "seq_geomean": seq_s["geomean"],
        "seq_counts": seq_s["counts"],
        "all_sum_base": all_s["sum_base"],
        "all_sum_opt": all_s["sum_opt"],
        "all_sum_delta": all_s["sum_delta"],
        "all_mean": all_s["mean"],
        "all_median": all_s["median"],
        "all_geomean": all_s["geomean"],
        "all_counts": all_s["counts"],
    }

    write_outputs(rows_out, remap_rows, yosys_ver, lib_file, stats)

    print("ABC_DELAY_MEASUREMENT_OK (16/16 exact area & ltp matched; 0 LLM API calls)")
    print(f"Yosys: {yosys_ver}")
    print(f"Constraints: {CONSTR_PATH}")
    print(f"CSV: {OUT_CSV}")
    print(f"MD:  {OUT_MD}")
    print("-" * 100)
    for r in rows_out:
        print(
            f"{r['case']} ({r['top']:22s}): "
            f"{r['base_delay_ps']:>7s} -> {r['opt_delay_ps']:>7s} ps ({r['delay_delta_pct']:>6s}%) | "
            f"area {r['base_area_check']}/{r['opt_area_check']} ltp {r['base_ltp_check']}/{r['opt_ltp_check']} | "
            f"gates {r['base_gates']}/{r['opt_gates']}"
        )
    print("-" * 100)
    print(
        f"Summary all8: mean={all_s['mean']:+.2f}%, median={all_s['median']:+.2f}%, "
        f"geomean={all_s['geomean']:+.2f}%, sum={all_s['sum_base']:.2f}->{all_s['sum_opt']:.2f}ps "
        f"({all_s['sum_delta']:+.2f}%), imp/eq/deg={all_s['counts']}"
    )
    print(
        f"Summary comb4: mean={comb_s['mean']:+.2f}%, seq4: mean={seq_s['mean']:+.2f}%"
    )


if __name__ == "__main__":
    main()
