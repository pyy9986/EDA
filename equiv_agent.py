#!/usr/bin/env python3
"""
equiv_agent.py —— 分层等价性验证引擎（v3：L0 结构 + L1 形式化 + L2 增强仿真）

验证层级：
  L0 结构检查：Yosys 提取顶层端口，严格校验模块名、端口名、方向与位宽一致；
L1 形式化快速通道（带超时保护，未决/超时自动无感回退 L2）：
     - 纯组合电路：先跑 `equiv_make + equiv_simple`（短超时）；未决则优先用
                   `yosys-abc` 对 Miter AIGER 做 FRAIG-SAT 无界证明；
                   ABC 不可用/未决时回退 `miter + sat -verify`；
                   若 SAT 给出反例则判定 FAIL 并输出反例摘要，杜绝仿真漏检溢出/边界 Bug。
     - 时序电路：尝试轻量 `equiv_induct`；通过则直接 PASS，否则无缝回退 L2。
  L2 增强仿真比对（Icarus Verilog + VCD）：
     - 预置 `--tb-file` > LLM 生成（可选） > 增强版确定性自动 TB（`--no-llm`）。
     - 自动识别时钟、复位信号、复位极性（高/低有效）与使能信号，
       覆盖复位保持、复位释放、边界/符号/等值/互补向量、二次复位脉冲、低使能保持与多周期随机激励。

退出码：0=等价(PASS)，2=不等价(FAIL)，3=无法判定(ERROR)。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from llm_agent import resolve_config, call_llm  # noqa: E402
import ui_text as ui  # noqa: E402
import tools  # noqa: E402

_EP = ui.get("prefix.equiv")
_EEP = ui.get("prefix.equiv_err")


def _tag() -> str:
    return f"{ui.loc(3)} > " if ui.VERBOSE else ""


def log(msg: str, **kw) -> None:
    print(f"{_EP} {_tag()}{ui.fill(msg, **kw)}", file=sys.stderr)


def fail(msg: str, **kw) -> None:
    print(f"{_EEP} {_tag()}{ui.fill(msg, **kw)}", file=sys.stderr)
    sys.exit(3)


YOSYS_BIN = tools.get("YOSYS_BIN")
IVERILOG_BIN = tools.get("IVERILOG_BIN", "iverilog")
VVP_BIN = tools.get("VVP_BIN", "vvp")

AUTO_COMB_RAND_STEPS = 400
AUTO_SEQ_RAND_STEPS = 360
AUTO_STIM_SEED = 0xDEADBEEF


def _strip_comments(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//.*", "", code)
    return code


def _detect_circuit_type(rtl_src: str) -> str:
    clean = _strip_comments(rtl_src)
    if re.search(r"\balways(?:_ff)?\s*@\s*\([^)]*(?:posedge|negedge)", clean, re.I):
        return "seq"
    return "comb"


# ---------------------------------------------------------------------------
# L0) 端口提取与结构检查
# ---------------------------------------------------------------------------
def yosys_ports(rtl: str, top: str, yosys_bin: str = YOSYS_BIN) -> dict:
    """用 yosys write_json 提取顶层端口 -> {name: (direction, width)}。"""
    with tempfile.TemporaryDirectory() as td:
        jf = os.path.join(td, "netlist.json")
        rtl_ys = os.path.abspath(rtl).replace("\\", "/")
        jf_ys = jf.replace("\\", "/")
        script = (
            f"read_verilog -sv {rtl_ys}; hierarchy -top {top}; proc; "
            f"write_json {jf_ys}"
        )
        p = subprocess.run(
            [yosys_bin, "-q", "-p", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tools.yosys_env(yosys_bin, tmp_dir=os.path.join(td, "_tmp")),
        )
        if p.returncode != 0 or not os.path.isfile(jf):
            fail(ui.get("equiv.err_yosys_ports"), err=p.stderr[-400:])
        data = json.load(open(jf, encoding="utf-8"))
    mod = data.get("modules", {}).get(top)
    if not mod:
        fail(ui.get("equiv.err_no_top"), top=top)
    ports = {}
    for name, info in mod.get("ports", {}).items():
        ports[name] = (info["direction"], len(info["bits"]))
    return ports


def check_ports(gold: dict, opt: dict) -> list:
    """返回结构不一致的描述列表（空表示一致）。"""
    problems = []
    if set(gold) != set(opt):
        only_g = sorted(set(gold) - set(opt))
        only_o = sorted(set(opt) - set(gold))
        if only_g:
            problems.append(ui.fill(ui.get("equiv.port_missing"), names=only_g))
        if only_o:
            problems.append(ui.fill(ui.get("equiv.port_extra"), names=only_o))
    for name in sorted(set(gold) & set(opt)):
        gd, gw = gold[name]
        od, ow = opt[name]
        if gd != od:
            problems.append(ui.fill(ui.get("equiv.port_dir"), name=name, gold=gd, opt=od))
        if gw != ow:
            problems.append(ui.fill(ui.get("equiv.port_width"), name=name, gold=gw, opt=ow))
    return problems


# ---------------------------------------------------------------------------
# L1) Yosys 形式化快速通道（comb: equiv_simple + sat; seq: equiv_induct）
# ---------------------------------------------------------------------------
def _parse_sat_counterexample(output: str, out_names: list[str]) -> list[str]:
    """Extract concise input/output assignments from a Yosys SAT FAIL table."""
    lines = output.splitlines()
    start_idx = None
    for i, ln in enumerate(lines):
        if "SAT proof finished - model found: FAIL!" in ln:
            start_idx = i
            break
    if start_idx is None:
        return ["SAT 发现反例，但未能解析信号表"]

    rows: list[tuple[str, str, str, str]] = []
    row_re = re.compile(r"^\s*\\?(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$")
    for ln in lines[start_idx + 1:]:
        if ln.startswith("ERROR:") or ln.startswith("Warnings:") or ln.startswith("End of script"):
            break
        if "Signal Name" in ln or set(ln.strip()) <= {"-", " "}:
            continue
        m = row_re.match(ln)
        if m:
            sig, dec_v, hex_v, bin_v = m.group(1), m.group(2), m.group(3), m.group(4)
            rows.append((sig, dec_v, hex_v, bin_v))

    details: list[str] = []
    gold_map: dict[str, tuple[str, str]] = {}
    gate_map: dict[str, tuple[str, str]] = {}
    in_items: list[str] = []

    for sig, dec_v, hex_v, bin_v in rows:
        if sig == "trigger":
            continue
        if sig.startswith("gold_"):
            gold_map[sig[5:]] = (hex_v, bin_v)
        elif sig.startswith("gate_"):
            gate_map[sig[5:]] = (hex_v, bin_v)
        elif sig.startswith("in_"):
            in_items.append(f"{sig[3:]}=0x{hex_v}")

    if in_items:
        details.append("反例输入: " + ", ".join(in_items[:8]))

    mismatch_found = False
    for name in out_names:
        g_val = gold_map.get(name)
        o_val = gate_map.get(name)
        if g_val and o_val and g_val != o_val:
            mismatch_found = True
            details.append(f"端口 {name}: 首次差异 (SAT反例) gold=0x{g_val[0]} opt=0x{o_val[0]}")
    if not mismatch_found:
        for name in sorted(set(gold_map) & set(gate_map)):
            if gold_map[name] != gate_map[name]:
                mismatch_found = True
                details.append(
                    f"端口 {name}: 首次差异 (SAT反例) gold=0x{gold_map[name][0]} opt=0x{gate_map[name][0]}"
                )
    if not details:
        details.append("SAT 反例: trigger=1（存在输入组合使 gold 与 opt 输出不一致）")
    return details


def _parse_bmc_counterexample(output: str, out_names: list[str], bound: int) -> list[str]:
    """Extract the first failing cycle and its input/output assignments from `sat -seq`."""
    by_time: dict[int, dict[str, tuple[str, str, str]]] = {}
    row_re = re.compile(r"^\s*(\d+)\s+\\?(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$")
    for line in output.splitlines():
        m = row_re.match(line)
        if not m:
            continue
        step, sig, dec_v, hex_v, bin_v = int(m.group(1)), m.group(2), m.group(3), m.group(4), m.group(5)
        if sig.startswith(("in_", "gold_", "gate_", "cmp_")) or sig == "trigger":
            by_time.setdefault(step, {})[sig] = (dec_v, hex_v, bin_v)
    fail_times = [
        step for step in sorted(by_time)
        if by_time[step].get("trigger", ("0", "", ""))[0].lower() not in ("0", "0'b0", "00")
    ]
    if not fail_times:
        return [f"L1c BMC (K={bound}) 发现反例，但未能解析 trigger 周期"]
    step = fail_times[0]
    rows = by_time[step]
    details = [f"L1c BMC 反例: 首次失配周期 t={step}（展开 K={bound}，trigger=1）"]
    input_items = [
        f"{sig[3:]}=0x{val[1]}" for sig, val in sorted(rows.items()) if sig.startswith("in_")
    ]
    if input_items:
        details.append("反例激励: " + ", ".join(input_items[:12]))

    gold_map = {sig[5:]: val for sig, val in rows.items() if sig.startswith("gold_")}
    gate_map = {sig[5:]: val for sig, val in rows.items() if sig.startswith("gate_")}
    mismatches = 0
    for name in out_names:
        gv = gold_map.get(name)
        ov = gate_map.get(name)
        if gv is not None and ov is not None and gv[0] != ov[0]:
            mismatches += 1
            details.append(f"端口 {name} @t={step}: gold=0x{gv[1]} opt=0x{ov[1]}")
    if mismatches == 0:
        for name in sorted(set(gold_map) & set(gate_map)):
            gv, ov = gold_map[name], gate_map[name]
            if gv[0] != ov[0]:
                details.append(f"端口 {name} @t={step}: gold=0x{gv[1]} opt=0x{ov[1]}")
    return details


def _run_yosys_script(script: str, timeout: int, yosys_bin: str = YOSYS_BIN) -> tuple[bool, int, str]:
    try:
        with tempfile.TemporaryDirectory(prefix="equiv_ys_tmp_") as td:
            p = subprocess.run(
                [yosys_bin, "-p", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=tools.yosys_env(yosys_bin, tmp_dir=td),
                timeout=timeout,
            )
            return True, p.returncode, p.stdout + "\n" + p.stderr
    except subprocess.TimeoutExpired:
        return False, -1, f"TIMEOUT after {timeout}s"


def _formal_sibling_tool(yosys_bin: str, tool_name: str) -> str | None:
    """Locate an OSS CAD Suite sibling binary next to yosys (never a new dependency)."""
    if not yosys_bin:
        return None
    base = os.path.dirname(os.path.abspath(yosys_bin))
    suffixes = (".exe", "") if os.name == "nt" else ("", ".exe")
    for suffix in suffixes:
        path = os.path.join(base, tool_name + suffix)
        if os.path.isfile(path):
            return path
    return None


def _comb_gold_may_output_x(
    gold_rtl: str, top: str, yosys_bin: str, timeout: int = 4
) -> bool:
    """Conservative JSON taint check: can an explicit/implicit X/Z reach a gold output?

    AIGER is strictly two-state.  Only when the elaborated gold outputs are free
    of X/Z taint is the no-don't-care ABC miter semantically sufficient; any
    tainted output keeps the original four-state Yosys SAT path instead.
    """
    with tempfile.TemporaryDirectory(prefix="equiv_xcheck_") as td:
        gold_ys = os.path.abspath(gold_rtl).replace("\\", "/")
        jf = os.path.join(td, "gold.json")
        jf_ys = jf.replace("\\", "/")
        script = (
            f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"write_json {jf_ys}"
        )
        finished, rc, _ = _run_yosys_script(script, timeout=max(1, int(timeout)), yosys_bin=yosys_bin)
        if not finished or rc != 0 or not os.path.isfile(jf):
            return True
        try:
            with open(jf, encoding="utf-8") as fh_json:
                data = json.load(fh_json)
            mod = (data.get("modules") or {}).get(top)
            if not mod:
                return True
        except Exception:
            return True

        tainted: set[int] = set()
        changed = True
        while changed:
            changed = False
            for cell in (mod.get("cells") or {}).values():
                dirs = cell.get("port_directions") or {}
                ins: list = []
                outs: list[int] = []
                for port, bits in (cell.get("connections") or {}).items():
                    if dirs.get(port) == "output":
                        outs.extend(b for b in bits if isinstance(b, int))
                    else:
                        ins.extend(bits)
                has_xz_param = any(
                    isinstance(v, str) and any(ch in v.lower() for ch in ("x", "z"))
                    for v in (cell.get("parameters") or {}).values()
                )
                ctype = str(cell.get("type", ""))
                has_unknown_source = ctype.startswith(("$any", "$all", "$mem"))
                has_xz_in = any(
                    (isinstance(b, str) and b in ("x", "z")) or (isinstance(b, int) and b in tainted)
                    for b in ins
                )
                if has_xz_param or has_xz_in or has_unknown_source:
                    for ob in outs:
                        if ob not in tainted:
                            tainted.add(ob)
                            changed = True
        for pinfo in (mod.get("ports") or {}).values():
            if pinfo.get("direction") not in ("output", "inout"):
                continue
            for b in pinfo.get("bits", []):
                if (isinstance(b, str) and b in ("x", "z")) or (isinstance(b, int) and b in tainted):
                    return True
        return False


def _run_abc_comb_equiv(
    gold_rtl: str,
    opt_rtl: str,
    top: str,
    out_names: list[str],
    env_timeout: int,
    yosys_bin: str,
) -> tuple[str, str, list[str]] | None:
    """L1b-ABC: prove a two-state combinational miter UNSAT via yosys-abc FRAIG-SAT.

    On an explicit SAT verdict the original Yosys `sat -verify` is called (max
    5 s) to extract a readable input/output counterexample; even if extraction
    times out the FAIL verdict is preserved.
    """
    abc_bin = _formal_sibling_tool(yosys_bin, "yosys-abc")
    if not abc_bin:
        return None
    gold_ys = os.path.abspath(gold_rtl).replace("\\", "/")
    opt_ys = os.path.abspath(opt_rtl).replace("\\", "/")
    with tempfile.TemporaryDirectory(prefix="equiv_abc_") as td:
        miter_aig = os.path.join(td, "miter.aig")
        aig_ys = miter_aig.replace("\\", "/")
        # NOTE: no `-ignore_gold_x` here.  On Yosys 0.71 it injects four-state
        # `$eqx` cells that AIGER cannot encode safely (techmap/opt can fold the
        # trigger to a false constant UNSAT).  This path is only invoked when
        # _comb_gold_may_output_x() proved the gold outputs X-free; X-bearing
        # designs keep the original four-state Yosys SAT fallback below.
        sc_miter = (
            f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gold; design -stash gd; design -reset; "
            f"read_verilog -sv {opt_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gate; design -copy-from gd -as gold gold; "
            f"miter -equiv -flatten gold gate miter; hierarchy -top miter; "
            f"opt; techmap; opt; abc -g aig; opt_clean; aigmap; write_aiger {aig_ys}"
        )
        finished, rc, _ = _run_yosys_script(
            sc_miter, timeout=min(6, max(1, env_timeout)), yosys_bin=yosys_bin
        )
        if not finished or rc != 0 or not os.path.isfile(miter_aig):
            return None

        abc_cmd = f"read_aiger {aig_ys}; &get; &fraig; &put; sat -v"
        try:
            proc = subprocess.run(
                [abc_bin, "-c", abc_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=tools.yosys_env(yosys_bin, tmp_dir=os.path.join(td, "_abc_tmp")),
                timeout=min(6, max(1, env_timeout)),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        abc_out = (proc.stdout or "").upper()
        if proc.returncode == 0 and re.search(r"\bUNSATISFIABLE\b", abc_out):
            return (
                "PASS",
                "formal-abc-sat",
                [
                    f"全部输出端口 {out_names} 已通过 yosys-abc Miter FRAIG-SAT "
                    "数学无界等价证明（UNSATISFIABLE）。"
                ],
            )
        if re.search(r"\bSATISFIABLE\b", abc_out):
            # A real counterexample exists (this path is gated to X-free gold).
            # Reuse the original Yosys sat proof for a readable model table.
            sc_sat = (
                f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; "
                f"rename {top} gold; design -stash gold_d; design -reset; "
                f"read_verilog -sv {opt_ys}; hierarchy -top {top}; proc; flatten; opt; "
                f"rename {top} gate; design -copy-from gold_d -as gold gold; "
                f"miter -equiv -flatten -ignore_gold_x -make_outputs -make_outcmp gold gate miter; "
                f"sat -verify -set-def-inputs -prove trigger 0 -show-inputs -show-outputs miter"
            )
            details: list[str] = []
            got_model, sat_rc, model_out = _run_yosys_script(
                sc_sat, timeout=min(5, max(1, env_timeout)), yosys_bin=yosys_bin
            )
            if (
                got_model
                and sat_rc == 0
                and "SAT proof finished - no model found: SUCCESS!" in model_out
            ):
                # Defensive contradiction check: the four-state Yosys prover
                # proved equivalence (e.g. a gold-X don't-care completion).  Do
                # not emit a false FAIL from the stricter two-state miter.
                return (
                    "PASS",
                    "formal-sat",
                    [
                        f"全部输出端口 {out_names} 已通过 Yosys `miter + sat -verify` "
                        "四态等价证明（ABC 二态反例经四态语义复核不成立）。"
                    ],
                )
            if got_model and "SAT proof finished - model found: FAIL!" in model_out:
                parsed = _parse_sat_counterexample(model_out, out_names)
                if parsed and not (len(parsed) == 1 and "未能解析" in parsed[0]):
                    details = parsed
            if not details:
                details = ["ABC FRAIG-SAT 发现组合反例（存在输入使 gold 与 opt 输出不等）"]
            return "FAIL", "formal-abc-sat", details
        return None


def _has_explicit_unknown_constant(rtl_src: str) -> bool:
    """Detect explicit x/z/? literals or a default-x branch before 2-state BMC."""
    clean = _strip_comments(rtl_src or "")
    pattern = re.compile(
        r"(?:\d+\s*)?'[bdhBDH][0-9a-fA-F_xXzZ?]*[xXzZ?][0-9a-fA-F_xXzZ?]*(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])'[xXzZ?](?![A-Za-z0-9_])"
        r"|\bdefault\s*:\s*[^;\n]*\b[xXzZ?]\b"
    )
    return bool(pattern.search(clean))


def _clocked_always_blocks(clean: str) -> list[str]:
    """Return balanced bodies of clocked always blocks for conservative gate analysis."""
    blocks: list[str] = []
    header_re = re.compile(r"\balways(?:_ff)?\s*@\s*\([^)]*(?:posedge|negedge)[^)]*\)", re.I)
    token_re = re.compile(r"\b(begin|end)\b")
    for match in header_re.finditer(clean):
        pos = match.end()
        while pos < len(clean) and clean[pos].isspace():
            pos += 1
        if clean[pos:pos + 5] == "begin":
            depth = 0
            end_pos = len(clean)
            for tok in token_re.finditer(clean, pos):
                depth += 1 if tok.group(1) == "begin" else -1
                if depth == 0:
                    end_pos = tok.end()
                    break
            blocks.append(clean[pos:end_pos])
        else:
            semi = clean.find(";", pos)
            if semi != -1:
                blocks.append(clean[pos:semi + 1])
    return blocks


def _statement_range(block: str, pos: int) -> tuple[int, int] | None:
    while pos < len(block) and block[pos].isspace():
        pos += 1
    if block[pos:pos + 5] != "begin":
        return None
    depth = 0
    for tok in re.finditer(r"\b(begin|end)\b", block[pos:]):
        depth += 1 if tok.group(1) == "begin" else -1
        if depth == 0:
            return pos, pos + tok.end()
    return None


def _if_branches(block: str) -> list[tuple[str, int, tuple[int, int] | None, tuple[int, int] | None]]:
    rows: list[tuple[str, int, tuple[int, int] | None, tuple[int, int] | None]] = []
    for header in re.finditer(r"\bif\s*\(([^()]*)\)", block, re.I):
        true_span = _statement_range(block, header.end())
        if true_span is None:
            continue
        after = true_span[1]
        while after < len(block) and block[after].isspace():
            after += 1
        else_span = None
        if block[after:after + 4] == "else":
            else_span = _statement_range(block, after + 4)
        rows.append((header.group(1).strip(), header.end(), true_span, else_span))
    return rows


def _reset_enable_gate(gold_src: str, reset: str, enables: list[str]) -> str:
    """Return the sole confirmed active-high enable gating a reset branch, else ''.

    Conservative by design: if a reset branch is ungated/ambiguous or multiple
    enables could control it, no enable is forced at BMC step 1.
    """
    candidates = [
        en for en in (enables or [])
        if en and en != reset and not re.search(r"(?i)(?:_n|_b|_l)$", en)
    ]
    if not candidates:
        return ""
    clean = _strip_comments(gold_src or "")
    confirmed: set[str] = set()
    saw_reset_branch = False
    reset_word = re.compile(rf"\b{re.escape(reset)}\b")
    for block in _clocked_always_blocks(clean):
        branches = _if_branches(block)
        for cond, _header_end, _true_span, _else_span in branches:
            if not reset_word.search(cond):
                continue
            # Header positions are not retained for branch rows; locate each reset
            # if directly to compare it with enclosing enable branches.
            for header in re.finditer(r"\bif\s*\(([^()]*)\)", block, re.I):
                if not reset_word.search(header.group(1)):
                    continue
                reset_pos = header.end()
                saw_reset_branch = True
                gates: set[str] = set()
                for en in candidates:
                    quoted = re.escape(en)
                    for e_cond, _eh, e_true, e_else in branches:
                        compact = re.sub(r"\s+", " ", e_cond).strip()
                        positive = bool(re.fullmatch(
                            rf"{quoted}|{quoted} == (?:1'b1|1|'d1)", compact, re.I
                        ))
                        disabled = bool(re.fullmatch(
                            rf"!\s*{quoted}|~\s*{quoted}|{quoted} == (?:1'b0|0|'d0)",
                            compact, re.I,
                        ))
                        if positive and e_true and e_true[0] <= reset_pos <= e_true[1]:
                            gates.add(en)
                        if disabled and e_else and e_else[0] <= reset_pos <= e_else[1]:
                            gates.add(en)
                if len(gates) == 1:
                    confirmed.update(gates)
                else:
                    return ""
    if not saw_reset_branch or len(confirmed) != 1:
        return ""
    return next(iter(confirmed))


def _run_seq_bmc(
    gold_rtl: str,
    opt_rtl: str,
    top: str,
    out_names: list[str],
    ports: dict,
    gold_src: str,
    timeout: int,
    yosys_bin: str,
    smt_bmc: bool = False,
) -> tuple[str, str, list[str]]:
    """L1c: bounded sequential SAT after reset assertion.

    The miter deliberately does not use `-ignore_gold_x`: on Yosys 0.71+211 that
    option can mask a low output in a 2-state `sat -seq` model. Explicit x/z
    don't-care designs therefore skip BMC and rely on the L2 backstop. Both
    machines start from zero state; step 1 constrains only reset plus a single
    statically confirmed active-high reset-enable gate (if one exists).
    """
    if _has_explicit_unknown_constant(gold_src):
        return "INCONCLUSIVE", "formal-bmc-skip-explicit-x", [
            "L1c BMC 跳过：gold RTL 含显式 x/z/? 未知态常量或 default-x，避免 2 态 SAT 误杀；回退 L2"
        ]
    try:
        sig = analyze_rtl_signals(ports, gold_src)
    except Exception:
        return "INCONCLUSIVE", "formal-bmc-unavailable", ["BMC 未运行：时钟/复位静态识别失败"]
    clock = sig.get("clk")
    resets = sig.get("resets") or []
    if not clock or len(resets) != 1:
        return "INCONCLUSIVE", "formal-bmc-unavailable", [
            "BMC 未运行：仅支持单时钟且静态识别到唯一复位端口的时序电路"
        ]
    input_bits = sum(w for d, w in ports.values() if d in ("input", "inout"))
    bound = 8 if input_bits <= 16 else 6
    reset, active_low = resets[0]
    active_val = 0 if active_low else 1
    inactive_val = 1 - active_val
    reset_gate = _reset_enable_gate(gold_src, reset, list(sig.get("enables") or []))
    set_args = [f"-set-at 1 in_{reset} {active_val}"]
    if reset_gate:
        set_args.append(f"-set-at 1 in_{reset_gate} 1")
    set_args.extend(f"-set-at {step} in_{reset} {inactive_val}" for step in range(2, bound + 1))
    gold_ys = os.path.abspath(gold_rtl).replace("\\", "/")
    opt_ys = os.path.abspath(opt_rtl).replace("\\", "/")
    prep = (
        "read_verilog -sv {path}; hierarchy -top {top}; proc; flatten; opt; async2sync; "
        "rename {top} {name};"
    )
    script = (
        prep.format(path=gold_ys, top=top, name="gold") + " design -stash gold_d; design -reset; "
        + prep.format(path=opt_ys, top=top, name="gate")
        + " design -copy-from gold_d -as gold gold; "
        + "miter -equiv -flatten -make_outputs -make_outcmp gold gate miter; "
        + "hierarchy -top miter; opt_clean; "
        + f"sat -seq {bound} -set-init-zero -prove trigger 0 "
        + " ".join(set_args)
        + " -show-inputs -show-outputs miter"
    )
    finished, rc, out = _run_yosys_script(script, timeout=min(4, max(1, timeout)), yosys_bin=yosys_bin)
    if not finished:
        if smt_bmc:
            smt_result = _run_smtbmc_seq_bmc(
                gold_rtl,
                opt_rtl,
                top,
                out_names,
                ports,
                gold_src,
                clock,
                reset,
                active_val,
                inactive_val,
                reset_gate,
                bound,
                timeout,
                yosys_bin,
            )
            if smt_result is not None:
                return smt_result
        return "INCONCLUSIVE", "formal-bmc-timeout", [
            f"L1c BMC K={bound} 达到硬超时 {min(4, max(1, timeout))}s，未发现反例；回退 L2（不记 BOUNDED）"
        ]
    if "SAT proof finished - model found: FAIL!" in out:
        return "FAIL", f"formal-bmc-{bound}", _parse_bmc_counterexample(out, out_names, bound)
    if "SAT proof finished - no model found: SUCCESS!" in out:
        return "INCONCLUSIVE", f"formal-bmc-{bound}-ok", [
            f"L1c BMC K={bound} 在复位断言→释放约束下未发现反例；证据=BOUNDED-{bound}（非无界证明，继续 L2）"
        ]
    return "INCONCLUSIVE", "formal-bmc-unavailable", [
        f"L1c BMC K={bound} 未能给出结论 (rc={rc})；回退 L2"
    ]


def _run_smtbmc_seq_bmc(
    gold_rtl: str,
    opt_rtl: str,
    top: str,
    out_names: list[str],
    ports: dict,
    gold_src: str,
    clock: str,
    reset: str,
    active_val: int,
    inactive_val: int,
    reset_gate: str,
    bound: int,
    timeout: int,
    yosys_bin: str,
) -> tuple[str, str, list[str]] | None:
    """Optional L1c-SMTBMC backend using OSS CAD Suite yosys-smtbmc + bitwuzla.

    Mirrors the native `sat -seq` setup: both machines start from all-zero
    state, step 1 asserts the reset (and a single confirmed active-high reset
    enable), steps 2..bound release reset.  Returns None on any setup/tool
    failure so `_run_seq_bmc` keeps its original timeout fallback untouched.
    """
    smtbmc_bin = _formal_sibling_tool(yosys_bin, "yosys-smtbmc")
    bitwuzla_bin = _formal_sibling_tool(yosys_bin, "bitwuzla")
    if not smtbmc_bin or not bitwuzla_bin:
        return None
    input_ports = {n: w for n, (d, w) in ports.items() if d in ("input", "inout")}
    if clock not in input_ports or reset not in input_ports:
        return None
    if reset_gate and reset_gate not in input_ports:
        return None

    with tempfile.TemporaryDirectory(prefix="equiv_smtbmc_") as td:
        wrapper = os.path.join(td, "smt_wrapper.v")
        smt_file = os.path.join(td, "model.smt2")
        wrapper_ys = wrapper.replace("\\", "/")
        smt_ys = smt_file.replace("\\", "/")
        gold_ys = os.path.abspath(gold_rtl).replace("\\", "/")
        opt_ys = os.path.abspath(opt_rtl).replace("\\", "/")

        port_names = list(input_ports)
        wl = [f"module equiv_smt_top({', '.join(f'in_{n}' for n in port_names)}, trigger);"]
        for n in port_names:
            w = input_ports[n]
            wl.append(f"  input [{w-1}:0] in_{n};" if w > 1 else f"  input in_{n};")
        wl.append("  output trigger;")
        wl.append("  wire trigger_w;")
        conns = ", ".join(f".in_{n}(in_{n})" for n in port_names) + ", .trigger(trigger_w)"
        wl.append(f"  miter u_miter({conns});")
        wl.append("  assign trigger = trigger_w;")
        wl.append("  reg [7:0] step_cnt = 8'd0;")
        wl.append(f"  always @(posedge in_{clock}) step_cnt <= step_cnt + 8'd1;")
        wl.append("  always @* begin")
        wl.append("    if (step_cnt == 8'd0) begin")
        wl.append(f"      assume (in_{reset} == 1'b{active_val});")
        if reset_gate:
            wl.append(f"      assume (in_{reset_gate} == 1'b1);")
        wl.append("    end else begin")
        wl.append(f"      assume (in_{reset} == 1'b{inactive_val});")
        wl.append("    end")
        wl.append("    assert (!trigger_w);")
        wl.append("  end")
        wl.append("endmodule")
        with open(wrapper, "w", encoding="utf-8") as fh_w:
            fh_w.write("\n".join(wl) + "\n")

        prep = (
            "read_verilog -sv {path}; hierarchy -top {top}; proc; flatten; opt; async2sync; "
            "rename {top} {name};"
        )
        yosys_script = (
            prep.format(path=gold_ys, top=top, name="gold") + " design -stash gold_d; design -reset; "
            + prep.format(path=opt_ys, top=top, name="gate")
            + " design -copy-from gold_d -as gold gold; "
            + "miter -equiv -flatten -make_outputs -make_outcmp gold gate miter; "
            + "hierarchy -top miter; opt_clean; "
            + f"read_verilog -formal -sv {wrapper_ys}; hierarchy -top equiv_smt_top; proc; flatten; "
            + "async2sync; opt; dffunmap; "
            + "select -set ffw t:$dff %x:+[Q]; setattr -set init 0 @ffw; "
            + f"write_smt2 -wires {smt_ys}"
        )
        built, build_rc, _ = _run_yosys_script(
            yosys_script, timeout=min(5, max(1, timeout)), yosys_bin=yosys_bin
        )
        if not built or build_rc != 0 or not os.path.isfile(smt_file):
            return None
        # Safety: every `$dff` state register must be constrained to zero in the
        # initial-state predicate, matching native `sat -seq -set-init-zero`.
        with open(smt_file, encoding="utf-8", errors="replace") as fh_smt:
            smt_text = fh_smt.read()
        reg_names = re.findall(r";\s*yosys-smt2-register\s+(\S+)\s+\d+", smt_text)
        init_match = re.search(
            r"\(define-fun \|equiv_smt_top_i\|.*?\n\)\)?\n", smt_text, flags=re.S
        )
        init_text = init_match.group(0) if init_match else ""
        if not init_match or any(f"; {name}" not in init_text for name in reg_names):
            return None

        try:
            proc = subprocess.run(
                [smtbmc_bin, "-s", "bitwuzla", "-t", str(bound), smt_ys],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=tools.yosys_env(yosys_bin),
                timeout=min(5, max(1, timeout)),
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if proc.returncode == 0 and "Status: PASSED" in out:
            return (
                "INCONCLUSIVE",
                f"formal-bmc-{bound}-ok",
                [
                    f"L1c SMTBMC(bitwuzla) K={bound} 在复位断言→释放约束下未发现反例；"
                    f"证据=BOUNDED-{bound}（非无界证明，继续 L2；触发原因为 Yosys 原生 sat 超时）"
                ],
            )
        if "Status: FAILED" in out or "BMC failed!" in out:
            steps = [int(m.group(1)) for m in re.finditer(r"Checking assertions in step (\d+)", out)]
            # yosys-smtbmc step 0 == native `sat -seq` timestep 1.
            native_step = (max(steps) + 1) if steps else "?"
            return (
                "FAIL",
                f"formal-bmc-{bound}",
                [
                    f"L1c BMC (bitwuzla SMT) 反例: 首次失配周期 t={native_step}"
                    f"（展开 K={bound}，trigger=1；由 Yosys 原生 sat 超时后的 SMTBMC 查得）",
                    "该反例满足与原生 BMC 相同的 t=1 复位断言/t>=2 复位释放约束；"
                    "对应输出见 SMTBMC 生成的断言失败报告。",
                ],
            )
        return None


def run_formal_equiv(
    gold_rtl: str,
    opt_rtl: str,
    top: str,
    circuit_type: str,
    out_names: list[str],
    formal_timeout: int = 12,
    yosys_bin: str = YOSYS_BIN,
    ports: dict | None = None,
    gold_src: str = "",
    smt_bmc: bool = False,
) -> tuple[str, str, list[str]]:
    """Run L1 Yosys formal check.

    Returns (verdict, source, details) where verdict in {"PASS", "FAIL", "INCONCLUSIVE"}.
    """
    gold_ys = os.path.abspath(gold_rtl).replace("\\", "/")
    opt_ys = os.path.abspath(opt_rtl).replace("\\", "/")
    env_timeout = max(3, int(formal_timeout))
    if not gold_src:
        try:
            gold_src = open(gold_rtl, encoding="utf-8", errors="replace").read()
        except Exception:
            gold_src = ""
    opt_src = ""
    try:
        opt_src = open(opt_rtl, encoding="utf-8", errors="replace").read()
    except Exception:
        opt_src = ""

    if circuit_type == "comb":
        # L1a: Fast structural equivalence proof (equiv_simple)
        sc_simple = (
            f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gold; design -stash gold_d; design -reset; "
            f"read_verilog -sv {opt_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gate; design -copy-from gold_d -as gold gold; "
            f"equiv_make gold gate equiv; prep -top equiv; equiv_simple -short 10; "
            f"equiv_status -assert"
        )
        finished, rc, out = _run_yosys_script(sc_simple, timeout=min(3, env_timeout), yosys_bin=yosys_bin)
        if finished and rc == 0:
            return (
                "PASS",
                "formal-equiv_simple",
                [f"全部输出端口 {out_names} 已通过 Yosys `equiv_simple` 形式化等价证明（零漏检）。"],
            )

        # L1b-ABC (main path): two-state FRAIG-SAT proof on a single-output AIGER miter.
        # X/Z-tainted gold or opt designs are excluded here and keep the four-state
        # Yosys SAT below, so no don't-care semantics are ever weakened or fabricated.
        if (
            not _has_explicit_unknown_constant(gold_src)
            and not _has_explicit_unknown_constant(opt_src)
            and not _comb_gold_may_output_x(gold_rtl, top, yosys_bin, timeout=min(4, env_timeout))
        ):
            abc_result = _run_abc_comb_equiv(
                gold_rtl, opt_rtl, top, out_names, env_timeout, yosys_bin
            )
            if abc_result is not None:
                return abc_result

        # L1b-Yosys (fallback): Full SAT equivalence check with -ignore_gold_x
        # (handles don't-care default: x, and is also the cross-env fallback when
        # yosys-abc is missing or gives no definitive answer).
        sc_sat = (
            f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gold; design -stash gold_d; design -reset; "
            f"read_verilog -sv {opt_ys}; hierarchy -top {top}; proc; flatten; opt; "
            f"rename {top} gate; design -copy-from gold_d -as gold gold; "
            f"miter -equiv -flatten -ignore_gold_x -make_outputs -make_outcmp gold gate miter; "
            f"sat -verify -set-def-inputs -prove trigger 0 -show-inputs -show-outputs miter"
        )
        finished, rc, out = _run_yosys_script(sc_sat, timeout=env_timeout, yosys_bin=yosys_bin)
        if not finished:
            return "INCONCLUSIVE", "formal-sat-timeout", [out]
        if rc == 0 and "SAT proof finished - no model found: SUCCESS!" in out:
            return (
                "PASS",
                "formal-sat",
                [f"全部输出端口 {out_names} 已通过 Yosys `miter + sat -verify` 数学级等价证明（100% 穷举）。"],
            )
        if "SAT proof finished - model found: FAIL!" in out:
            details = _parse_sat_counterexample(out, out_names)
            return "FAIL", "formal-sat", details
        return "INCONCLUSIVE", "formal-sat-err", [f"SAT 未决 (rc={rc})，自动回退 L2 仿真"]

    # Sequential lightweight induction check (PASS only; any non-zero/timeout falls back to L2)
    sc_induct = (
        f"read_verilog -sv {gold_ys}; hierarchy -top {top}; proc; flatten; opt; async2sync; "
        f"rename {top} gold; design -stash gold_d; design -reset; "
        f"read_verilog -sv {opt_ys}; hierarchy -top {top}; proc; flatten; opt; async2sync; "
        f"rename {top} gate; design -copy-from gold_d -as gold gold; "
        f"equiv_make gold gate equiv; prep -top equiv; equiv_simple -short 5; "
        f"equiv_induct -seq 10; equiv_status -assert"
    )
    finished, rc, out = _run_yosys_script(sc_induct, timeout=min(8, env_timeout), yosys_bin=yosys_bin)
    if finished and rc == 0:
        return (
            "PASS",
            "formal-equiv_induct",
            [f"全部输出端口 {out_names} 已通过 Yosys `equiv_induct` 时序归纳等价证明。"],
        )
    reason = "超时" if not finished else f"未决 (rc={rc})"
    if ports is None:
        try:
            ports = yosys_ports(gold_rtl, top, yosys_bin)
        except Exception:
            ports = {}
    if not gold_src:
        try:
            gold_src = open(gold_rtl, encoding="utf-8", errors="replace").read()
        except Exception:
            gold_src = ""
    if ports and os.environ.get("EQUIV_NO_BMC", "0") != "1":
        bmc_verdict, bmc_src, bmc_details = _run_seq_bmc(
            gold_rtl, opt_rtl, top, out_names, ports, gold_src, env_timeout, yosys_bin,
            smt_bmc=smt_bmc,
        )
        if bmc_verdict == "FAIL":
            return bmc_verdict, bmc_src, bmc_details
        if bmc_src.endswith("-ok") or bmc_src == "formal-bmc-timeout":
            return "INCONCLUSIVE", bmc_src, [
                f"时序归纳 {reason}；" + bmc_details[0]
            ]
    return "INCONCLUSIVE", "formal-induct-fallback", [f"时序形式化 {reason}，自动回退 L2 增强仿真"]


# ---------------------------------------------------------------------------
# L2) 预置 testbench 载入 + 仿真
# ---------------------------------------------------------------------------
def load_preset_tb(path: str) -> str:
    text = open(path, encoding="utf-8").read()
    text = text.replace('"__VCD__"', "`VCD_PATH")
    text = text.replace("__VCD__", "`VCD_PATH")
    text = text.replace("__SEED__", f"32'h{AUTO_STIM_SEED:08X}")
    return text


def extract_code_block(text: str) -> str:
    blocks = re.findall(r"```(?:verilog|systemverilog|v)?\s*\n(.*?)```", text, re.S)
    return (blocks[-1] if blocks else text).strip()


def run_sim(tb: str, rtl: str, vcd: str, workdir: str, label: str, sim_timeout: int = 30):
    vvp = os.path.join(workdir, f"sim_{label}.vvp")
    inc = os.path.join(workdir, f"inc_{label}.log")
    vcd_arg = vcd.replace("\\", "/")
    cmd_cc = [IVERILOG_BIN, "-g2012", f'-DVCD_PATH="{vcd_arg}"', "-o", vvp, tb, rtl]
    try:
        p1 = subprocess.run(
            cmd_cc, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=sim_timeout,
        )
    except subprocess.TimeoutExpired:
        return False, vcd, f"iverilog compile timed out after {sim_timeout}s"
    sim_log = p1.stdout + p1.stderr
    if p1.returncode != 0:
        return False, vcd, ui.fill(ui.get("equiv.err_compile"), log=sim_log[-600:])
    try:
        p2 = subprocess.run(
            [VVP_BIN, vvp],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=workdir,
            timeout=sim_timeout,
        )
    except subprocess.TimeoutExpired:
        return False, vcd, f"vvp simulation timed out after {sim_timeout}s (possible combinational loop)"
    sim_log += p2.stdout + p2.stderr
    with open(inc, "w", encoding="utf-8") as fh_inc:
        fh_inc.write(sim_log)
    if p2.returncode != 0:
        return False, vcd, ui.fill(ui.get("equiv.err_vvp"), log=sim_log[-600:])
    if not os.path.isfile(vcd):
        return False, vcd, ui.get("equiv.err_no_vcd")
    return True, vcd, sim_log


# ---------------------------------------------------------------------------
# VCD 解析与波形比对
# ---------------------------------------------------------------------------
def parse_vcd(path: str) -> dict:
    decl = {}
    events = {}
    scope = []
    t = 0
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if line.startswith("$scope"):
                parts = line.split()
                scope.append(parts[2] if len(parts) > 2 else "")
            elif line.startswith("$upscope"):
                if scope:
                    scope.pop()
            elif line.startswith("$var"):
                parts = line.split()
                if len(parts) >= 5:
                    in_dut = bool(scope) and "dut" in scope[-1].lower()
                    decl.setdefault(parts[3], (parts[4], int(parts[2]), in_dut))
            elif line.startswith("$enddefinitions"):
                pass
            elif line.startswith("#"):
                try:
                    t = int(line[1:])
                except ValueError:
                    pass
            else:
                c = line[0]
                if c in "bB":
                    sp = line.find(" ")
                    if sp > 0:
                        code = line[sp + 1:].strip()
                        events.setdefault(code, []).append((t, _norm(line[1:sp], None)))
                elif c in "01xzXZ":
                    code = line[1:].strip()
                    events.setdefault(code, []).append((t, _norm(c, None)))
    out, fallback = {}, {}
    for code, (name, _w, in_dut) in decl.items():
        if code in events:
            (out if in_dut else fallback).setdefault(name, events[code])
    for name, ev in fallback.items():
        out.setdefault(name, ev)
    return out


def _norm(val: str, meta) -> str:
    del meta
    v = val.lower()
    if len(v) == 1 and v in "01xz":
        return v
    bits = v[1:] if v[:1] == "b" else v
    return bits.lstrip("0") or "0"


def _canonicalize_events(ev: list) -> list:
    if not ev:
        return ev
    by_time = []
    for t, val in ev:
        if by_time and by_time[-1][0] == t:
            by_time[-1] = (t, val)
        else:
            by_time.append((t, val))
    dedup = []
    for t, val in by_time:
        if not dedup or dedup[-1][1] != val:
            dedup.append((t, val))
    return dedup


def compare_vcd(gold: dict, opt: dict, out_names: list):
    details = []
    ok = True
    passed_ports: list[str] = []
    first_diff: dict | None = None
    for name in out_names:
        ge_raw = gold.get(name)
        oe_raw = opt.get(name)
        ge = _canonicalize_events(ge_raw) if ge_raw is not None else None
        oe = _canonicalize_events(oe_raw) if oe_raw is not None else None
        if ge is None or oe is None:
            ok = False
            details.append(ui.fill(ui.get("equiv.detail_missing"), name=name,
                                   g=ui.get("equiv.has") if ge else ui.get("equiv.none"),
                                   o=ui.get("equiv.has") if oe else ui.get("equiv.none")))
            if first_diff is None:
                first_diff = {
                    "name": name, "prefix": 0, "total": 0, "time": "?",
                    "g": None, "o": None, "missing": True, "events": [],
                }
            continue
        if ge == oe:
            details.append(ui.fill(ui.get("equiv.detail_match"), name=name, n=len(ge)))
            passed_ports.append(name)
            continue
        ok = False
        first_idx = 0
        while first_idx < min(len(ge), len(oe)) and ge[first_idx] == oe[first_idx]:
            first_idx += 1
        g_ev = ge[first_idx] if first_idx < len(ge) else None
        o_ev = oe[first_idx] if first_idx < len(oe) else None
        mismatch_t = g_ev[0] if g_ev is not None else (o_ev[0] if o_ev is not None else "?")
        details.append(ui.fill(ui.get("equiv.detail_diff"), name=name,
                               t=mismatch_t, g=g_ev, o=o_ev))
        if first_diff is None:
            first_diff = {
                "name": name, "prefix": first_idx,
                "total": max(len(ge), len(oe)), "time": mismatch_t,
                "g": g_ev, "o": o_ev, "missing": False, "events": list(ge) + list(oe),
            }
    if not ok:
        diag = [
            f"L2 诊断摘要: 端口通过率 {len(passed_ports)}/{len(out_names)} 100%波形一致; "
            f"一致端口: {', '.join(passed_ports) if passed_ports else '无'}"
        ]
        if first_diff is not None:
            if first_diff.get("missing"):
                diag.append(
                    f"首失配端口 {first_diff['name']}: 端口缺失或未捕获到事件"
                    "（首失配前连续一致 0/0 事件）"
                )
                features = ["端口缺失/未捕获"]
            else:
                prefix = int(first_diff["prefix"])
                total = int(first_diff["total"])
                rate = (prefix / total * 100.0) if total > 0 else 0.0
                diag.append(
                    f"首失配端口 {first_diff['name']}: 首失配前连续一致 {prefix}/{total} 事件 "
                    f"({rate:.1f}% 一致); 首失配 t={first_diff['time']}"
                )
                features = []
                vals = []
                for ev in (first_diff.get("g"), first_diff.get("o")):
                    if ev is not None:
                        vals.append(str(ev[1]).lower())
                if any(("x" in v or "z" in v) for v in vals):
                    features.append("涉及 x/z 四态不匹配")
                times = [t for t, _v in (first_diff.get("events") or []) if isinstance(t, (int, float))]
                if prefix == 0:
                    features.append("首事件即差异（疑似复位/初始阶段）")
                elif times and max(times) > min(times):
                    t0, t1 = min(times), max(times)
                    if (first_diff["time"] - t0) <= max(1.0, 0.05 * (t1 - t0)):
                        features.append("发生在仿真极早期/疑似复位阶段")
                if not features:
                    features.append("普通二态数值差异（非 x/z）")
                diag.append("差异特征: " + "; ".join(features))
        details = diag[:4] + details
    return ok, details


# ---------------------------------------------------------------------------
# L2 增强版确定性激励生成器（自动识别时钟、复位极性、使能与边界向量）
# ---------------------------------------------------------------------------
def analyze_rtl_signals(ports: dict, gold_src: str = "") -> dict:
    """Statically detect clock, reset signals (with active-low/high polarity), and enables."""
    clean = _strip_comments(gold_src) if gold_src else ""
    ins = [(n, w) for n, (d, w) in ports.items() if d in ("input", "inout")]
    in_map = {n: w for n, w in ins}

    sens_edges: list[tuple[str, str]] = []
    for m in re.finditer(r"\balways(?:_ff)?\s*@\s*\(([^)]*)\)", clean, re.I):
        for em in re.finditer(r"\b(posedge|negedge)\s+([A-Za-z_][A-Za-z0-9_]*)", m.group(1), re.I):
            sens_edges.append((em.group(1).lower(), em.group(2)))

    # 1. Reset signal detection
    rst_names: list[str] = []
    rst_re = re.compile(r"^(?:i_)?(?:a|s)?(?:rst|reset)(?:_?n|_?b|_?l|_?i)?$|_(?:rst|reset)(?:_?n|_?b|_?l)?$", re.I)
    for n, w in ins:
        if w == 1 and rst_re.search(n):
            rst_names.append(n)
    if not rst_names:
        # Check second edge signal in sensitivity list
        uniq_edges = []
        for _edge, sig in sens_edges:
            if sig not in uniq_edges and in_map.get(sig) == 1:
                uniq_edges.append(sig)
        if len(uniq_edges) >= 2:
            rst_names.append(uniq_edges[1])

    # 2. Clock detection (prefer edge signal not classified as reset)
    clk = None
    for _edge, sig in sens_edges:
        if sig in in_map and in_map[sig] == 1 and sig not in rst_names:
            clk = sig
            break
    if not clk:
        clk_re = re.compile(r"^(?:i_)?(?:clk|clock|pclk|aclk|hclk|sys_clk)(?:_?i)?$", re.I)
        for n, w in ins:
            if w == 1 and clk_re.search(n) and n not in rst_names:
                clk = n
                break

    # 3. Reset polarity detection: True => active-low, False => active-high
    rst_info: list[tuple[str, bool]] = []
    for rn in rst_names:
        active_low: bool | None = None
        # Priority 1: sensitivity edge
        for edge, sig in sens_edges:
            if sig == rn:
                active_low = (edge == "negedge")
                break
        # Priority 2: conditional checks in RTL body
        if active_low is None and clean:
            rn_esc = re.escape(rn)
            low_hits = len(re.findall(rf"\bif\s*\(\s*[!~]\s*{rn_esc}\b", clean))
            low_hits += len(re.findall(rf"\bif\s*\(\s*{rn_esc}\s*==\s*(?:\d+'[bdh])?0+\b", clean))
            low_hits += len(re.findall(rf"[!~]\s*{rn_esc}\s*\?", clean))
            high_hits = len(re.findall(rf"\bif\s*\(\s*{rn_esc}\s*\)", clean))
            high_hits += len(re.findall(rf"\bif\s*\(\s*{rn_esc}\s*==\s*(?:\d+'[bdh])?0*1\b", clean))
            high_hits += len(re.findall(rf"(?:^|[;:\s\(\&\|]){rn_esc}\s*\?", clean))
            if low_hits > high_hits:
                active_low = True
            elif high_hits > low_hits:
                active_low = False
        # Priority 3: port naming convention
        if active_low is None:
            active_low = bool(re.search(r"(?i)(?:_n|_b|_l|rstn|resetn)$", rn))
        rst_info.append((rn, active_low))

    # 4. Enable / handshake signals
    en_re = re.compile(r"^(?:i_)?(?:en|ena|enable|ce|clk_en|wr_en|rd_en|we|re)(?:_?i)?$", re.I)
    hs_re = re.compile(r"(?i)(?:valid|ready|start|go|req|ack|push|pop|load|clr|clear|rw)")
    en_sigs = [n for n, w in ins if w == 1 and n != clk and n not in rst_names and en_re.search(n)]
    hs_sigs = [
        n for n, w in ins
        if w == 1 and n != clk and n not in rst_names and n not in en_sigs and hs_re.search(n)
    ]

    return {
        "clk": clk,
        "resets": rst_info,         # [(name, active_low)]
        "enables": en_sigs,         # pure gating enables (forced 1 during reset)
        "handshakes": hs_sigs,      # valid/ready/start/rw controls
    }


def _corner_literal(width: int, idx: int) -> str:
    """Return a Verilog literal exercising classic boundary patterns for a given width."""
    if width <= 0:
        return "1'b0"
    if width == 1:
        return "1'b0" if (idx % 2 == 0) else "1'b1"
    all_ones = (1 << width) - 1
    msb_only = 1 << (width - 1)
    max_pos = msb_only - 1
    alt_55 = int(("01" * ((width + 1) // 2))[-width:], 2)
    alt_aa = int(("10" * ((width + 1) // 2))[-width:], 2)
    vals = [
        0,
        all_ones,
        1,
        2 if width >= 2 else 1,
        msb_only,
        max_pos,
        alt_55,
        alt_aa,
        all_ones - 1,
        msb_only | 1,
        max_pos ^ 1,
        (1 << (width // 2)),
    ]
    v = vals[idx % len(vals)] & all_ones
    return f"{width}'h{v:X}"


def gen_auto_tb(ports: dict, top: str, gold_src: str = "") -> str:
    """Enhanced deterministic testbench with reset-polarity, enable, and corner-case coverage."""
    ins = [(n, w) for n, (d, w) in ports.items() if d in ("input", "inout")]
    outs = [n for n, (d, _w) in ports.items() if d in ("output", "inout")]
    if not outs:
        fail(ui.get("equiv.err_no_output"))

    sig = analyze_rtl_signals(ports, gold_src)
    clk = sig["clk"]
    resets: list[tuple[str, bool]] = sig["resets"]
    rst_names = {r for r, _ in resets}
    en_sigs: list[str] = sig["enables"]
    hs_sigs: list[str] = sig["handshakes"]
    data_ins = [(n, w) for n, w in ins if n != clk and n not in rst_names and n not in en_sigs and n not in hs_sigs]
    stim_ins = [(n, w) for n, w in ins if n != clk and n not in rst_names]

    L = ["`timescale 1ps/1ps", "module tb;"]
    for n, w in ins:
        L.append(f"  reg [{w-1}:0] {n};")
    for n in outs:
        L.append(f"  wire [{ports[n][1]-1}:0] _o_{n};")
    conn = ", ".join(
        [f".{n}({n})" for n, _w in ins] + [f".{n}(_o_{n})" for n in outs]
    )
    L.append(f"  {top} dut_i({conn});")
    L.append("  integer k; reg [31:0] rnd;")
    L.append("  reg [63:0] wide_rnd;")

    def _next_rand_lines(var_name: str, width: int) -> list[str]:
        out_l = []
        xorshift = (
            "      rnd = rnd ^ (rnd << 13); "
            "rnd = rnd ^ (rnd >> 17); "
            "rnd = rnd ^ (rnd << 5);"
        )
        if width <= 32:
            out_l.append(xorshift)
            out_l.append(f"      {var_name} = rnd[{width-1}:0];")
        else:
            out_l.append(xorshift)
            out_l.append("      wide_rnd[31:0] = rnd;")
            out_l.append(xorshift)
            out_l.append("      wide_rnd[63:32] = rnd;")
            chunks = (width + 63) // 64
            if chunks == 1:
                out_l.append(f"      {var_name} = wide_rnd[{width-1}:0];")
            else:
                parts = ["wide_rnd"] * chunks
                out_l.append(f"      {var_name} = {{{', '.join(parts)}}};")
        return out_l

    L.append("  initial begin")
    L.append("    $dumpfile(`VCD_PATH);")
    L.append(f"    rnd = 32'h{AUTO_STIM_SEED:08X};")
    L.append("    wide_rnd = 64'd0;")

    if not clk:
        # ---- Combinational enhanced stimulus ----
        for n, _w in ins:
            L.append(f"    {n} = 0;")
        L.append("    $dumpvars(1, dut_i);")
        L.append("    #5;")

        # Phase 1: 12 classic corner sweeps across all inputs
        for idx in range(12):
            for n, w in stim_ins:
                L.append(f"    {n} = {_corner_literal(w, idx)};")
            L.append("    #10;")

        # Phase 2: Staggered cross-port corners (a == b, opp-sign equal-mag, a == b+1, wraparound)
        for idx in range(16):
            for j, (n, w) in enumerate(stim_ins):
                if j >= 1 and w == stim_ins[0][1] and w >= 4:
                    p0 = stim_ins[0][0]
                    if idx % 5 == 0:
                        L.append(f"    {n} = {p0};")
                    elif idx % 5 == 1:
                        L.append(f"    {n} = {{~{p0}[{w-1}], {p0}[{w-2}:0]}};")
                    elif idx % 5 == 2:
                        L.append(f"    {n} = {p0} + 1;")
                    elif idx % 5 == 3:
                        L.append(f"    {n} = ~{p0} + 1;")
                    else:
                        L.append(f"    {n} = {_corner_literal(w, idx + j * 3)};")
                else:
                    L.append(f"    {n} = {_corner_literal(w, idx + j * 3)};")
            L.append("    #10;")

        # Phase 3: Deterministic random sweep with 15% boundary bias
        L.append(f"    for (k = 0; k < {AUTO_COMB_RAND_STEPS}; k = k + 1) begin")
        for n, w in stim_ins:
            L.extend(_next_rand_lines(n, w))
            if w >= 4:
                L.append("      if ((k % 17) == 0) " + f"{n} = '0;")
                L.append("      else if ((k % 17) == 1) " + f"{n} = {{{w}{{1'b1}}}};")
        L.append("      #10;")
        L.append("    end")
        L.append("    $finish;")
        L.append("  end")
    else:
        # ---- Sequential enhanced stimulus ----
        L.append(f"    {clk} = 0;")
        for n, _w in stim_ins:
            L.append(f"    {n} = 0;")
        # Assert all enables during reset so gated synchronous resets fire reliably
        for n in en_sigs:
            L.append(f"    {n} = 1'b1;")
        # Assert resets with exact detected polarity
        for rn, active_low in resets:
            L.append(f"    {rn} = {'1\'b0' if active_low else '1\'b1'};")

        # Let initial reset settle, then enable VCD dump BEFORE releasing reset
        # (catches missing/extra reset bugs such as wrongly resetting a held register)
        L.append(f"    @(negedge {clk});")
        L.append("    $dumpvars(1, dut_i);")
        L.append(f"    @(negedge {clk});")
        L.append(f"    @(negedge {clk});")
        for rn, active_low in resets:
            L.append(f"    {rn} = {'1\'b1' if active_low else '1\'b0'};")

        # Phase 1: Corner-case burst with enables & handshakes active
        for n in en_sigs + hs_sigs:
            L.append(f"    {n} = 1'b1;")
        for idx in range(8):
            for j, (n, w) in enumerate(data_ins):
                L.append(f"    {n} = {_corner_literal(w, idx + j * 2)};")
            # Keep handshake / direction alternating across bursts
            for h_idx, hn in enumerate(hs_sigs):
                if re.search(r"(?i)(rw|pop|sub)", hn):
                    L.append(f"    {hn} = {'1\'b1' if idx >= 4 else '1\'b0'};")
                else:
                    L.append(f"    {hn} = 1'b1;")
            L.append(f"    repeat (4) @(negedge {clk});")

        # Phase 2: Let multi-cycle iterative datapaths flush completely
        for hn in hs_sigs:
            if re.search(r"(?i)(ready)", hn):
                L.append(f"    {hn} = 1'b1;")
            elif re.search(r"(?i)(valid|start|go)", hn):
                L.append(f"    {hn} = 1'b0;")
        L.append(f"    repeat (14) @(negedge {clk});")

        # Phase 3: Mid-simulation reset pulse (verify sync/async reset recovery)
        for n in en_sigs:
            L.append(f"    {n} = 1'b1;")
        for rn, active_low in resets:
            L.append(f"    {rn} = {'1\'b0' if active_low else '1\'b1'};")
        L.append(f"    repeat (2) @(negedge {clk});")
        for rn, active_low in resets:
            L.append(f"    {rn} = {'1\'b1' if active_low else '1\'b0'};")

        # Phase 4: Enable-low hold test (inputs toggle while enables deasserted)
        for n in en_sigs:
            L.append(f"    {n} = 1'b0;")
        for idx in range(4):
            for j, (n, w) in enumerate(data_ins):
                L.append(f"    {n} = {_corner_literal(w, idx + j + 5)};")
            L.append(f"    @(negedge {clk});")

        # Phase 5: Multi-cycle random stimulus with high-enable bias (75%)
        L.append(f"    for (k = 0; k < {AUTO_SEQ_RAND_STEPS}; k = k + 1) begin")
        for n, w in data_ins:
            L.extend(_next_rand_lines(n, w))
            if w >= 4:
                L.append("      if ((k % 23) == 0) " + f"{n} = '0;")
                L.append("      else if ((k % 23) == 1) " + f"{n} = {{{w}{{1'b1}}}};")
        for n in en_sigs:
            L.append("      rnd = rnd ^ (rnd << 13); rnd = rnd ^ (rnd >> 17); rnd = rnd ^ (rnd << 5);")
            L.append(f"      {n} = (rnd[1:0] != 2'b00);")
        for hn in hs_sigs:
            L.append("      rnd = rnd ^ (rnd << 13); rnd = rnd ^ (rnd >> 17); rnd = rnd ^ (rnd << 5);")
            if re.search(r"(?i)(ready)", hn):
                L.append(f"      {hn} = (rnd[1:0] != 2'b00);")
            elif re.search(r"(?i)(rw)", hn):
                L.append(f"      {hn} = rnd[0];")
            else:
                L.append(f"      {hn} = (rnd[2:0] < 3'd5);")
        L.append(f"      @(negedge {clk});")
        L.append("    end")

        # Final drain so any in-flight pipeline/iterative op completes
        L.append(f"    repeat (12) @(negedge {clk});")
        L.append("    $finish;")
        L.append("  end")
        L.append(f"  always #5 {clk} = ~{clk};")

    L.append("endmodule")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# LLM 生成激励 testbench（可选回退）
# ---------------------------------------------------------------------------
def build_equiv_prompt(template: str, top: str, ports: dict,
                       gold_src: str, opt_src: str) -> str:
    plist = "\n".join(
        f"- {n}: {d}, width={w}" for n, (d, w) in sorted(ports.items())
    )
    rep = {
        "{{TOP}}": top,
        "{{PORTS}}": plist,
        "{{GOLD_RTL}}": gold_src,
        "{{OPT_RTL}}": opt_src,
    }
    for k, v in rep.items():
        template = template.replace(k, v)
    return template


def _write_report(outdir: str, title: str, top: str, nport: int, out_names: list,
                  src: str, verdict: str, details: list[str], evidence: str = "") -> None:
    report = [
        title,
        "",
        ui.fill(ui.get("equiv.report_top"), top=top, nport=nport, outs=out_names),
        ui.fill(ui.get("equiv.report_source"), src=src),
        f"- **验证证据等级**：{evidence}" if evidence else "",
        ui.fill(ui.get("equiv.report_verdict"), verdict=verdict),
        "",
        ui.get("equiv.report_section"),
    ] + [f"- {d}" for d in details]
    text = "\n".join(report) + "\n"
    open(os.path.join(outdir, "equiv.log"), "w", encoding="utf-8").write(text)
    print(text, end="")


def main():
    ap = argparse.ArgumentParser(description=ui.get("equiv.cli.description"))
    ap.add_argument("--gold", required=True, help=ui.get("equiv.cli.gold"))
    ap.add_argument("--opt", required=True, help=ui.get("equiv.cli.opt"))
    ap.add_argument("--top", required=True, help=ui.get("equiv.cli.top"))
    ap.add_argument("--outdir", required=True, help=ui.get("equiv.cli.outdir"))
    ap.add_argument("--prompt", default="prompts/equiv_tb.md", help=ui.get("equiv.cli.prompt"))
    ap.add_argument("--env-file", default=".env")
    ap.add_argument("--raw", help=ui.get("equiv.cli.raw"))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--no-llm", action="store_true", help=ui.get("equiv.cli.no_llm"))
    ap.add_argument("--tb-file", help=ui.get("equiv.cli.tb_file"))
    ap.add_argument("--circuit-type", default="auto", choices=["auto", "comb", "seq"],
                    help="电路类型（默认 auto 自动探测）")
    ap.add_argument("--no-formal", action="store_true", help="跳过 L1 形式化检查，直接执行 L2 仿真")
    ap.add_argument("--formal-timeout", type=int, default=12, help="L1 形式化检查超时秒数（默认 12）")
    ap.add_argument("--smt-bmc", action="store_true",
                    help="可选 L1c-SMTBMC：Yosys 原生 sat 超时后尝试 smtbmc+bitwuzla（默认关闭）")
    args = ap.parse_args()
    args.outdir = os.path.abspath(args.outdir)

    if not YOSYS_BIN:
        fail(ui.get("tools.unset"), key="YOSYS_BIN")

    os.makedirs(args.outdir, exist_ok=True)
    gold_src = open(args.gold, encoding="utf-8", errors="replace").read()
    opt_src = open(args.opt, encoding="utf-8", errors="replace").read()
    ctype = _detect_circuit_type(gold_src) if args.circuit_type == "auto" else args.circuit_type

    # --- L0: 结构一致性 ---
    gp = yosys_ports(args.gold, args.top)
    op = yosys_ports(args.opt, args.top)
    problems = check_ports(gp, op)
    if problems:
        log(ui.get("equiv.struct_mismatch"))
        for x in problems:
            print("  - " + x, file=sys.stderr)
        open(os.path.join(args.outdir, "equiv.log"), "w", encoding="utf-8").write(
            ui.get("equiv.struct_check_failed") + "\n" + "\n".join(problems) + "\n"
        )
        sys.exit(3)
    log(ui.get("equiv.struct_ok"), n=len(gp))
    out_names = [n for n, (d, _w) in gp.items() if d in ("output", "inout")]

    # --- L1: 形式化快速通道 ---
    if not args.no_formal:
        verdict, f_src, f_details = run_formal_equiv(
            args.gold,
            args.opt,
            args.top,
            ctype,
            out_names,
            formal_timeout=args.formal_timeout,
            ports=gp,
            gold_src=gold_src,
            smt_bmc=bool(args.smt_bmc),
        )
        if verdict in ("PASS", "FAIL"):
            log(f"L1 形式化判定完成: {verdict} ({f_src})")
            if verdict == "PASS":
                if f_src == "formal-equiv_induct":
                    evidence = "VERIFIED-INDUCT"
                elif f_src in ("formal-equiv_simple", "formal-sat", "formal-abc-sat"):
                    evidence = "VERIFIED-SAT"
                else:
                    evidence = "VERIFIED-SAT"
            else:
                evidence = "COUNTEREXAMPLE-BMC" if "bmc" in f_src else "COUNTEREXAMPLE-SAT"
            _write_report(
                args.outdir,
                "# 等价性验证报告（L1 形式化证明）",
                args.top,
                len(gp),
                out_names,
                f_src,
                verdict,
                f_details,
                evidence=evidence,
            )
            sys.exit(0 if verdict == "PASS" else 2)
        log(f"L1 形式化未决 ({f_src}) -> 回退 L2 仿真")
    else:
        f_src = ""

    bmc_bound = 0
    m_bmc = re.match(r"formal-bmc-(\d+)-ok$", f_src or "")
    if m_bmc:
        bmc_bound = int(m_bmc.group(1))

    # --- L2: 仿真比对 ---
    def attempt(tb: str, tag: str):
        tbf = os.path.join(args.outdir, f"tb_{tag}.v")
        open(tbf, "w", encoding="utf-8").write(tb + "\n")
        vcd_g = os.path.join(args.outdir, f"gold_{tag}.vcd")
        vcd_o = os.path.join(args.outdir, f"opt_{tag}.vcd")
        okg, _, lg = run_sim(tbf, args.gold, vcd_g, args.outdir, f"gold_{tag}")
        oko, _, lo = run_sim(tbf, args.opt, vcd_o, args.outdir, f"opt_{tag}")
        if not okg or not oko:
            return None, None, f"gold: {lg if not okg else 'ok'}\nopt: {lo if not oko else 'ok'}"
        return parse_vcd(vcd_g), parse_vcd(vcd_o), "ok"

    candidates = []
    if args.tb_file:
        candidates.append(("file", load_preset_tb(args.tb_file)))
    elif not args.no_llm:
        try:
            cfg = resolve_config(args.env_file)
            cfg["timeout"] = args.timeout
            log(ui.get("equiv.llm_call"), model=cfg["model"] or "-")
            template = open(args.prompt, encoding="utf-8").read()
            prompt = build_equiv_prompt(template, args.top, gp, gold_src, opt_src)
            response = call_llm(prompt, cfg)
            if args.raw:
                open(args.raw, "w", encoding="utf-8").write(response)
            candidates.append(("llm", extract_code_block(response)))
        except SystemExit as e:
            log(ui.get("equiv.llm_fail"), err=e)
        except Exception as e:  # noqa: BLE001
            log(ui.get("equiv.llm_exc"), err=e)
    candidates.append(("auto", None))

    gv, ov, tb_source, err = None, None, "auto", "无可用 testbench"
    for tag, tb in candidates:
        tb = tb if tb is not None else gen_auto_tb(gp, args.top, gold_src=gold_src)
        if "module " not in tb:
            err = ui.fill(ui.get("equiv.no_module"), tag=tag)
            log(ui.get("equiv.try_next"), err=err)
            continue
        gv, ov, err = attempt(tb, tag)
        if gv is None:
            log(ui.get("equiv.sim_fail"), tag=tag, err=err)
            gv = None
            continue
        missing = [n for n in out_names if n not in gv or n not in ov]
        if missing:
            log(ui.get("equiv.missing_ports"), tag=tag, ports=missing)
            gv = None
            continue
        tb_source = tag
        break
    if gv is None:
        log(ui.get("equiv.all_failed"), err=err)
        open(os.path.join(args.outdir, "equiv.log"), "w", encoding="utf-8").write(err + "\n")
        sys.exit(3)

    ok, details = compare_vcd(gv, ov, out_names)
    verdict = "PASS" if ok else "FAIL"
    tb_grade = "TB" if tb_source in ("file", "llm") else "AUTO"
    evidence = f"SIM-{tb_grade}" if ok else f"FAIL-SIM-{tb_grade}"
    if bmc_bound and ok:
        evidence = f"BOUNDED-{bmc_bound}+SIM-{tb_grade}"
    elif bmc_bound:
        evidence = f"BOUNDED-{bmc_bound}+FAIL-SIM-{tb_grade}"
    _write_report(
        args.outdir,
        ui.get("equiv.report_title"),
        args.top,
        len(gp),
        out_names,
        tb_source,
        verdict,
        details,
        evidence=evidence,
    )
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    main()
