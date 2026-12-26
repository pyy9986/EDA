"""Zero-token cross-layer deterministic RTL optimizer (Phase 1-4).

Design-agnostic, zero hardcoded module/benchmark names:
  - Phase 1: Generic source-level microarchitecture rewrites (preserving hierarchy
             and interface signatures).
  - Phase 2 & 3: Yosys JSON RTLIL word-level arithmetic graph transforms
                 (controlled add/sub sharing, hybrid/Sklansky borrow-subtractors,
                 Sklansky parallel-prefix adders & incrementers).
  - Phase 4: 4-state taint-isolated ABC gate-level refinement emitted back as a
             clean single-module Verilog file compatible with standard scoring.

Also provides `rescue_near_best_with_abc()` to recover depth-violating LLM
candidates (`near_best`) via zero-token ABC level/balance recipes.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from itertools import count
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import tools  # noqa: E402
from agent import classifier, eda  # noqa: E402

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
SEQ_CELL_RE = re.compile(r"\$(?:a?ldff|[as]?dff|dlatch|ff|sr|mem)\w*")
_KEEP_UNDEFINED = "opt_expr -keepdc\nopt_merge\nopt_clean"
# Remove the unreachable proc_mux default-x inputs generated for complete
# two-state always blocks without enabling four-state don't-care preservation.
_DROP_UNDEFINED = "opt_expr -mux_undef\nopt_merge\nopt_clean"


def _strip_comments(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//.*", "", code)
    return code


def _run_yosys(script: str, work_dir: str, name: str = "step", timeout: int = 45) -> tuple[bool, str]:
    yosys_bin = tools.get("YOSYS_BIN")
    if not yosys_bin:
        return False, "YOSYS_BIN not configured"
    os.makedirs(work_dir, exist_ok=True)
    ys_file = os.path.join(work_dir, f"{name}.ys")
    with open(ys_file, "w", encoding="utf-8") as fh:
        fh.write(script + "\n")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "step"))
    yosys_tmp = os.path.join(work_dir, f"_ys_tmp_{safe_name}")
    try:
        p = subprocess.run(
            [yosys_bin, "-q", "-s", ys_file],
            cwd=work_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tools.yosys_env(yosys_bin, tmp_dir=yosys_tmp),
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"yosys {name} timed out after {timeout}s"
    if p.returncode != 0:
        return False, (p.stdout + "\n" + p.stderr)[-600:]
    return True, p.stdout


def _extract_param_header(source: str, top: str) -> tuple[str, str]:
    """Return (param_block_text, port_decls_text) for parameterized top modules."""
    clean = _strip_comments(source)
    m = re.search(rf"\bmodule\s+{re.escape(top)}\s*#\s*\(", clean)
    if not m:
        return "", ""
    # Balanced paren scan for #(...)
    depth = 0
    end_idx = m.end() - 1
    for i in range(m.end() - 1, len(clean)):
        if clean[i] == "(":
            depth += 1
        elif clean[i] == ")":
            depth -= 1
            if depth == 0:
                end_idx = i
                break
    return clean[m.start() : end_idx + 1], ""


def _parse_orig_port_shapes(source: str, top: str) -> dict[str, tuple[str, str, bool]]:
    """Extract {port_name: (direction, width_expr, is_signed)} from top module header/body."""
    clean = _strip_comments(source)
    m = re.search(rf"\bmodule\s+{re.escape(top)}\b.*?\bendmodule\b", clean, re.S)
    if not m:
        return {}
    body = m.group(0)
    # Grab module header port list
    hm = re.search(rf"\bmodule\s+{re.escape(top)}\s*(?:#\s*\((?:[^()]|\([^()]*\))*\)\s*)?\((.*?)\)\s*;", body, re.S)
    ports: dict[str, tuple[str, str, bool]] = {}
    if hm:
        plist = hm.group(1)
        # ANSI declarations
        ansi_re = re.compile(
            rf"\b(input|output|inout)\b\s*(?:wire|reg|logic)?\s*(signed)?\s*(\[[^\]]+\])?\s*({IDENT})",
        )
        last_dir = ""
        last_shape = ""
        last_signed = False
        for item in plist.split(","):
            it = item.strip()
            if not it:
                continue
            am = ansi_re.search(it)
            if am:
                last_dir = am.group(1)
                last_signed = bool(am.group(2))
                last_shape = am.group(3) or ""
                ports[am.group(4)] = (last_dir, last_shape, last_signed)
            elif last_dir and re.fullmatch(IDENT, it):
                ports[it] = (last_dir, last_shape, last_signed)
    # Non-ANSI declarations override/complete
    decl_re = re.compile(
        rf"(?m)^\s*(input|output|inout)\b\s*(?:wire|reg|logic)?\s*(signed)?\s*(\[[^\]]+\])?\s*([^;]+);",
    )
    for dm in decl_re.finditer(body):
        direction, sig_kw, shape, names = dm.group(1), dm.group(2), dm.group(3) or "", dm.group(4)
        for part in names.split(","):
            nm = part.strip().split("=")[0].strip()
            if re.fullmatch(IDENT, nm):
                ports[nm] = (direction, shape, bool(sig_kw))
    return ports


def emit_single_module_verilog(orig_source: str, top: str, netlist_verilog: str) -> str:
    """Restore top module name and original #(parameter ...) header on a Yosys netlist."""
    # Remove any residual (* ... *) attributes
    text = re.sub(r"\(\*.*?\*\)\s*", "", netlist_verilog, flags=re.S)
    # Extract parameter block from original source if present
    param_head, _ = _extract_param_header(orig_source, top)
    if param_head:
        # Replace `module <top>(` with `module <top> #(...) (`
        text = re.sub(
            rf"\bmodule\s+{re.escape(top)}\s*\(",
            f"{param_head} (",
            text,
            count=1,
        )
        # Preserve original symbolic widths only when they appear in port declarations
        orig_ports = _parse_orig_port_shapes(orig_source, top)
        if orig_ports:
            def _fix_decl(m: re.Match[str]) -> str:
                direction, nm = m.group(1), m.group(2)
                if nm in orig_ports:
                    od, shape, is_sig = orig_ports[nm]
                    s_kw = "signed " if is_sig else ""
                    sh = f"{shape} " if shape else ""
                    return f"  {od} {s_kw}{sh}{nm};"
                return m.group(0)

            text = re.sub(
                rf"(?m)^\s*(input|output|inout)\s+(?:signed\s+)?(?:\[[^\]]+\]\s+)?({IDENT})\s*;",
                _fix_decl,
                text,
            )
    return text.strip() + "\n"


# ---------------------------------------------------------------------------
# Phase 1) Generic source-level microarchitecture rewrites (0 Token)
# ---------------------------------------------------------------------------
def specialize_const_mux_submod(source: str, top: str) -> str:
    """Specialize 3-input 2:1 mux submodules when a data input is tied to constant 1'b0/1'b1.

    Preserves submodule hierarchy (no flattening), avoiding constant-propagation
    blockage across module boundaries while keeping topological depth unchanged.
    """
    del top
    code = _strip_comments(source)
    mod_re = re.compile(
        rf"\bmodule\s+({IDENT})\s*\(([^)]*)\)\s*;(.*?)\bendmodule\b",
        re.S,
    )
    # Detect simple 3-in, 1-out ternary mux submodules: assign out = sel ? in1 : in0;
    mux_mod: tuple[str, str, str, str, str] | None = None
    for mm in mod_re.finditer(code):
        mname, _plist, body = mm.group(1), mm.group(2), mm.group(3)
        am = re.search(
            rf"\bassign\s+({IDENT})\s*=\s*\(?\s*({IDENT})\s*\)?\s*\?\s*({IDENT})\s*:\s*({IDENT})\s*;",
            body,
        )
        if not am:
            continue
        out_p, sel_p, in1_p, in0_p = am.groups()
        # Confirm 3 scalar inputs & 1 scalar output (no brackets)
        if "[" in body:
            continue
        ins = re.findall(rf"\binput\s+([^;]+);", body)
        outs = re.findall(rf"\boutput\s+([^;]+);", body)
        in_names = {x.strip() for grp in ins for x in grp.split(",") if x.strip()}
        out_names = {x.strip() for grp in outs for x in grp.split(",") if x.strip()}
        if in_names == {in0_p, in1_p, sel_p} and out_names == {out_p}:
            mux_mod = (mname, in0_p, in1_p, sel_p, out_p)
            break
    if not mux_mod:
        return code

    mname, in0_p, in1_p, sel_p, out_p = mux_mod
    inst_re = re.compile(
        rf"(?m)^(\s*){re.escape(mname)}(\s+{IDENT}\s*\()([^;]+)(\)\s*;)"
    )
    needed_helpers: set[str] = set()

    def _parse_named_ports(pstr: str) -> dict[str, str] | None:
        ports: dict[str, str] = {}
        for item in pstr.split(","):
            pm = re.fullmatch(rf"\s*\.({IDENT})\s*\(\s*([^)]+?)\s*\)\s*", item)
            if not pm:
                return None
            ports[pm.group(1)] = pm.group(2).strip()
        return ports

    def _replace_inst(m: re.Match[str]) -> str:
        indent, inst_hdr, pstr, tail = m.groups()
        pmap = _parse_named_ports(pstr)
        if not pmap or not {in0_p, in1_p, sel_p, out_p} <= set(pmap):
            return m.group(0)
        v0, v1, vs, vo = pmap[in0_p], pmap[in1_p], pmap[sel_p], pmap[out_p]
        if v1 in ("1'b0", "0"):
            needed_helpers.add("_opt_mask0_cell")
            return f"{indent}_opt_mask0_cell{inst_hdr}.a({v0}), .s({vs}), .y({vo}){tail}"
        if v1 in ("1'b1", "1"):
            needed_helpers.add("_opt_set1_cell")
            return f"{indent}_opt_set1_cell{inst_hdr}.a({v0}), .s({vs}), .y({vo}){tail}"
        if v0 in ("1'b0", "0"):
            needed_helpers.add("_opt_and_cell")
            return f"{indent}_opt_and_cell{inst_hdr}.a({v1}), .s({vs}), .y({vo}){tail}"
        if v0 in ("1'b1", "1"):
            needed_helpers.add("_opt_orn_cell")
            return f"{indent}_opt_orn_cell{inst_hdr}.a({v1}), .s({vs}), .y({vo}){tail}"
        return m.group(0)

    rewritten = inst_re.sub(_replace_inst, code)
    if not needed_helpers:
        return code

    helper_defs = {
        "_opt_mask0_cell": "module _opt_mask0_cell(input a, input s, output y); assign y = a & ~s; endmodule",
        "_opt_set1_cell":  "module _opt_set1_cell(input a, input s, output y); assign y = a | s; endmodule",
        "_opt_and_cell":   "module _opt_and_cell(input a, input s, output y); assign y = a & s; endmodule",
        "_opt_orn_cell":   "module _opt_orn_cell(input a, input s, output y); assign y = a | ~s; endmodule",
    }
    return rewritten.rstrip() + "\n\n" + "\n".join(helper_defs[h] for h in sorted(needed_helpers)) + "\n"


def _inline_or_prefix_expr(word: str, w: int) -> str:
    """Build a compact inline `{|word[w-2:0], ..., word[0], 1'b0}` OR-prefix expression."""
    terms: list[str] = []
    for k in range(w - 2, 0, -1):
        terms.append(f"(|{word}[{k}:0])")
    terms.append(f"{word}[0]")
    terms.append("1'b0")
    return "{" + ", ".join(terms) + "}"


def conditional_negate_chain(source: str, top: str) -> str:
    """Replace `cond ? ~x + 1 : x` (and reverse polarity) with mux-free OR-prefix XOR."""
    clean = _strip_comments(source)
    orig_ports = _parse_orig_port_shapes(clean, top)
    known_widths: dict[str, int] = {}
    for pname, (_d, shape, _s) in orig_ports.items():
        m = re.fullmatch(r"\[(\d+):0\]", shape)
        if m:
            known_widths[pname] = int(m.group(1)) + 1
    for shape, decl_names in re.findall(
        r"\b(?:wire|reg|logic)\s+(?:signed\s+)?\[(\d+):0\]\s+([^;]+);", clean
    ):
        w_val = int(shape) + 1
        for item in decl_names.split(","):
            nm = item.strip()
            if re.fullmatch(IDENT, nm):
                known_widths[nm] = w_val

    one_lit = r"(?:\d+'[bdh]0*1|'d1|'b1|1)"
    # 1) Continuous assign, forward polarity: `assign dst = cond ? ~x + 1 : x;`
    pat_fwd = re.compile(
        rf"\bassign\s+({IDENT})\s*=\s*([^;?]+?)\s*\?\s*~\s*({IDENT})\s*\+\s*{one_lit}\s*:\s*\3\s*;"
    )

    def _rw_fwd(m: re.Match[str]) -> str:
        dst, cond, word = m.group(1), m.group(2).strip(), m.group(3)
        if word not in known_widths or known_widths[word] < 2:
            return m.group(0)
        w = known_widths[word]
        orp = f"_opt_orp_{dst}"
        return (
            f"wire [{w - 1}:0] {orp};\n"
            f"assign {orp}[0] = 1'b0;\n"
            f"assign {orp}[{w - 1}:1] = {orp}[{w - 2}:0] | {word}[{w - 2}:0];\n"
            f"assign {dst} = {word} ^ ({{{w}{{({cond})}}}} & {orp});"
        )

    out = pat_fwd.sub(_rw_fwd, clean)

    # 2) Continuous assign, reverse polarity: `assign dst = cond ? x : ~x + 1;`
    pat_rev = re.compile(
        rf"\bassign\s+({IDENT})\s*=\s*([^;?]+?)\s*\?\s*({IDENT})\s*:\s*\(?\s*~\s*\3\s*\+\s*{one_lit}\s*\)?\s*;"
    )

    def _rw_rev(m: re.Match[str]) -> str:
        dst, cond, word = m.group(1), m.group(2).strip(), m.group(3)
        if word not in known_widths or known_widths[word] < 2:
            return m.group(0)
        w = known_widths[word]
        orp = f"_opt_orp_{dst}"
        return (
            f"wire [{w - 1}:0] {orp};\n"
            f"assign {orp}[0] = 1'b0;\n"
            f"assign {orp}[{w - 1}:1] = {orp}[{w - 2}:0] | {word}[{w - 2}:0];\n"
            f"assign {dst} = {word} ^ ({{{w}{{~({cond})}}}} & {orp});"
        )

    out = pat_rev.sub(_rw_rev, out)
    return out


def conditional_negate_nba_rev(source: str, top: str) -> str:
    """Replace clocked NBA `dst <= (cond) ? x : (~x + 1);` with inline OR-prefix XOR."""
    clean = _strip_comments(source)
    orig_ports = _parse_orig_port_shapes(clean, top)
    known_widths: dict[str, int] = {}
    for pname, (_d, shape, _s) in orig_ports.items():
        m = re.fullmatch(r"\[(\d+):0\]", shape)
        if m:
            known_widths[pname] = int(m.group(1)) + 1
    for shape, decl_names in re.findall(
        r"\b(?:wire|reg|logic)\s+(?:signed\s+)?\[(\d+):0\]\s+([^;]+);", clean
    ):
        w_val = int(shape) + 1
        for item in decl_names.split(","):
            nm = item.strip()
            if re.fullmatch(IDENT, nm):
                known_widths[nm] = w_val

    one_lit = r"(?:\d+'[bdh]0*1|'d1|'b1|1)"
    pat_nba_rev = re.compile(
        rf"\b({IDENT})\s*<=\s*\(?\s*([^;?]+?)\s*\)?\s*\?\s*({IDENT})\s*:\s*\(?\s*~\s*\3\s*\+\s*{one_lit}\s*\)?\s*;"
    )

    def _rw_nba_rev(m: re.Match[str]) -> str:
        dst, cond, word = m.group(1), m.group(2).strip(), m.group(3)
        if word not in known_widths or known_widths[word] < 2 or known_widths[word] > 16:
            return m.group(0)
        if dst in known_widths and known_widths[dst] != known_widths[word]:
            return m.group(0)
        w = known_widths[word]
        orp_expr = _inline_or_prefix_expr(word, w)
        return f"{dst} <= {word} ^ ({{{w}{{~({cond})}}}} & {orp_expr});"

    return pat_nba_rev.sub(_rw_nba_rev, clean)


def natural_counter_wrap(source: str, top: str) -> str:
    """Eliminate redundant clear-to-0 branches on power-of-2 wrapping counters."""
    del top
    code = _strip_comments(source)
    pattern = re.compile(
        rf"else\s+if\s*\([^()]*\)\s*begin\s*({IDENT})\s*<=\s*(?:0|\d+'[bdh]0+)\s*;\s*end\s*"
        rf"(else\s+if\s*\([^()]*\)\s*begin\s*\1\s*<=\s*\1\s*\+\s*(?:1|\d+'[bdh]0*1)\s*;\s*end)"
    )
    return pattern.sub(r"\2", code)


def factor_common_enable(source: str, top: str) -> str:
    """Factor shared clock-enable branches into one enable with a result mux.

    Generic rewrite for any sequential block of the form
        else if (en && cond) r <= a;
        else if (en)         r <= b;
    which becomes
        else if (en) r <= cond ? a : b;
    """
    del top
    code = _strip_comments(source)
    pat = re.compile(
        rf"else\s+if\s*\(\s*({IDENT})\s*&&\s*([^()]+?)\s*\)"
        rf"\s*begin\s*({IDENT})\s*<=\s*([^;]+?)\s*;\s*end\s+else\s+if\s*"
        rf"\(\s*\1\s*\)\s*begin\s*\3\s*<=\s*([^;]+?)\s*;\s*end",
        re.S,
    )
    return pat.sub(
        lambda m: (
            f"else if ({m[1]}) begin\n"
            f"    {m[3]} <= ({m[2].strip()}) ? ({m[4].strip()}) : ({m[5].strip()});\n"
            f"end"
        ),
        code,
    )


def gate_accumulator_input(source: str, top: str) -> str:
    """Replace accumulator load MUX `if (en && cnt==0) acc<=d; else if (en) acc<=acc+d;` with operand gating."""
    del top
    code = _strip_comments(source)
    pat = re.compile(
        rf"else\s+if\s*\(\s*({IDENT})\s*&&\s*({IDENT}\s*==\s*(?:0|\d+'[bdh]0+))\s*\)"
        rf"\s*begin\s*({IDENT})\s*<=\s*({IDENT})\s*;\s*end\s*else\s+if\s*"
        rf"\(\s*\1\s*\)\s*begin\s*\3\s*<=\s*\3\s*\+\s*\4\s*;\s*end",
        re.S,
    )
    return pat.sub(
        lambda m: f"else if ({m[1]}) begin\n    {m[3]} <= ({m[2]} ? '0 : {m[3]}) + {m[4]};\nend",
        code,
    )


def shrink_single_bit_wide_regs(source: str, top: str) -> str:
    """Shrink wide internal registers that are only ever read at a single constant bit index."""
    del top
    code = _strip_comments(source)
    targets = classifier._detect_single_bit_wide_regs(code)
    if not targets:
        return code

    out = code
    changed = False
    for name in targets:
        # Find the unique bit index read for `name`
        bits_read = set(re.findall(rf"\b{re.escape(name)}\s*\[\s*(\d+)\s*\]", out))
        if len(bits_read) != 1:
            continue
        bit_idx = next(iter(bits_read))
        # Ensure `name` is not an output/input port
        if re.search(rf"\b(?:input|output|inout)\b[^;]*\b{re.escape(name)}\b", out):
            continue
        # Only rewrite clean declarations `reg [H:0] name;` or multi-name lines
        decl_pat = re.compile(
            rf"(?m)^(\s*)(?:reg|logic)\s*\[(\d+):0\]\s*([^;]*\b{re.escape(name)}\b[^;]*);"
        )
        m = decl_pat.search(out)
        if not m:
            continue
        indent, msb, names_str = m.group(1), int(m.group(2)), m.group(3)
        if int(bit_idx) > msb:
            continue
        parts = [p.strip() for p in names_str.split(",") if p.strip()]
        others = [p for p in parts if p != name]
        new_decl = f"{indent}reg {name};"
        if others:
            new_decl = f"{indent}reg [{msb}:0] {', '.join(others)};\n" + new_decl
        out = out[: m.start()] + new_decl + out[m.end() :]
        # Rewrite assignments: `name <= expr;` -> `name <= (expr) >> bit_idx;`
        def _rw_assign(am: re.Match[str]) -> str:
            rhs = am.group(1).strip()
            if re.fullmatch(r"(?:0|\d+'[bdh]0+)", rhs):
                return f"{name} <= 1'b0;"
            return f"{name} <= ({rhs}) >> {bit_idx};"

        out = re.sub(rf"\b{re.escape(name)}\s*<=\s*([^;]+);", _rw_assign, out)
        # Rewrite reads: `name[bit_idx]` -> `name`
        out = re.sub(rf"\b{re.escape(name)}\s*\[\s*{bit_idx}\s*\]", name, out)
        changed = True
    return out if changed else code


def merge_opposite_case_arms(source: str, top: str) -> str:
    """Factor adjacent case arms whose output differs only by one selector bit polarity."""
    del top
    code = _strip_comments(source)
    constants = {
        name: int(bits, 2)
        for name, bits in re.findall(rf"\blocalparam\s+({IDENT})\s*=\s*\d+'b([01]+)\s*;", code)
    }
    pair = re.compile(
        rf"\b({IDENT})\s*:\s*({IDENT})\s*=\s*(\([^;]*?\))\s*&\s*({IDENT})\s*;\s*"
        rf"({IDENT})\s*:\s*\2\s*=\s*(\([^;]*?\))\s*&\s*~\s*\4\s*;"
    )

    def _rewrite(m: re.Match[str]) -> str:
        a, dest, common, bit, b, other = m.groups()
        if a not in constants or b not in constants or common.split() != other.split():
            return m.group(0)
        delta = constants[a] ^ constants[b]
        stack = []
        for token in re.finditer(rf"\bcase\s*\(\s*({IDENT})\s*\)|\bendcase\b", code[: m.start()]):
            if token[1]:
                stack.append(token[1])
            elif stack:
                stack.pop()
        if not delta or (delta & (delta - 1)) or not stack:
            return m.group(0)
        pos = delta.bit_length() - 1
        op = "~^" if constants[a] & delta else "^"
        return f"{a}, {b}: {dest} = {common} & ({bit} {op} {stack[-1]}[{pos}]);"

    return pair.sub(_rewrite, code)


def drop_redundant_or_flag(source: str, top: str) -> str:
    """Replace a 1-bit busy flag that mirrors `|cnt` throughout reset/load/clear transitions.

    Matches generic clocked blocks where a non-port 1-bit register `f` and a
    non-port multi-bit counter `c` are strictly synchronized:
      - reset:  `c <= 0;` and `f <= 0;`
      - start:  `c <= 1;` and `f <= 1;`
      - finish: `c <= 0;` and `f <= 0;` (under an `else if (f)` branch)
    with no other assignments to `f` anywhere in the module.
    """
    code = _strip_comments(source)
    ports = set(_parse_orig_port_shapes(code, top))

    # Collect non-port 1-bit regs and non-port multi-bit regs.
    bit1_regs: set[str] = set()
    for m in re.finditer(r"(?m)^\s*(?:reg|logic)\s+([^;\[]+);", code):
        for item in m.group(1).split(","):
            nm = item.strip()
            if re.fullmatch(IDENT, nm) and nm not in ports:
                bit1_regs.add(nm)
    vec_regs: dict[str, int] = {}
    for m in re.finditer(r"(?m)^\s*(?:reg|logic)\s*\[\s*(\d+)\s*:\s*0\s*\]\s*([^;]+);", code):
        w = int(m.group(1)) + 1
        if w < 2:
            continue
        for item in m.group(2).split(","):
            nm = item.strip()
            if re.fullmatch(IDENT, nm) and nm not in ports:
                vec_regs[nm] = w

    if not bit1_regs or not vec_regs:
        return code

    zero_lit = r"(?:0|\d+'[bdh]0+)"
    one_lit = r"(?:1|\d+'[bdh]0*1)"

    out = code
    for flag in sorted(bit1_regs):
        assigns = re.findall(rf"\b{re.escape(flag)}\s*(<=|=)\s*([^;]+);", out)
        if len(assigns) != 3:
            continue
        # Must be strictly non-blocking: 0 (reset), 1 (start), 0 (finish).
        if any(op != "<=" for op, _rhs in assigns):
            continue
        rhs_vals = [rhs.strip() for _op, rhs in assigns]
        if not (
            re.fullmatch(zero_lit, rhs_vals[0])
            and re.fullmatch(one_lit, rhs_vals[1])
            and re.fullmatch(zero_lit, rhs_vals[2])
        ):
            continue
        # Ensure `flag` is not assigned inside a standalone continuous assign.
        if re.search(rf"\bassign\s+{re.escape(flag)}\b", out):
            continue

        matched_cnt: str | None = None
        for cnt in sorted(vec_regs):
            cnt_assigns = re.findall(rf"\b{re.escape(cnt)}\s*(<=|=)\s*([^;]+);", out)
            if len(cnt_assigns) != 4:
                continue
            if any(op != "<=" for op, _rhs in cnt_assigns):
                continue
            crhs = [r.strip() for _op, r in cnt_assigns]
            if not (
                re.fullmatch(zero_lit, crhs[0])
                and re.fullmatch(one_lit, crhs[1])
                and re.fullmatch(zero_lit, crhs[2])
                and re.fullmatch(rf"{re.escape(cnt)}\s*\+\s*{one_lit}", crhs[3])
            ):
                continue
            # Check structural proximity: each `flag <= ...` shares its exact branch with `cnt <= ...`.
            pat_block = re.compile(
                rf"\bif\s*\([^)]+\)\s*begin\b((?:(?!\bend\b).)*?)\bend\s*"
                rf"else\s+if\s*\(\s*~\s*{re.escape(flag)}\b[^)]*\)\s*begin\b((?:(?!\bend\b).)*?)\bend\s*"
                rf"else\s+if\s*\(\s*{re.escape(flag)}\s*\)\s*begin\s*"
                rf"if\s*\([^)]+\)\s*begin\b((?:(?!\bend\b).)*?)\bend\s*"
                rf"else\s*begin\b((?:(?!\bend\b).)*?)\bend\s*end",
                re.S,
            )
            mb = pat_block.search(out)
            if not mb:
                continue
            b_rst, b_start, b_fin, b_inc = mb.groups()
            ok_rst = bool(
                re.search(rf"\b{re.escape(cnt)}\s*<=\s*{zero_lit}\s*;", b_rst)
                and re.search(rf"\b{re.escape(flag)}\s*<=\s*{zero_lit}\s*;", b_rst)
            )
            ok_start = bool(
                re.search(rf"\b{re.escape(cnt)}\s*<=\s*{one_lit}\s*;", b_start)
                and re.search(rf"\b{re.escape(flag)}\s*<=\s*{one_lit}\s*;", b_start)
            )
            ok_fin = bool(
                re.search(rf"\b{re.escape(cnt)}\s*<=\s*{zero_lit}\s*;", b_fin)
                and re.search(rf"\b{re.escape(flag)}\s*<=\s*{zero_lit}\s*;", b_fin)
            )
            ok_inc = bool(
                re.search(rf"\b{re.escape(cnt)}\s*<=\s*{re.escape(cnt)}\s*\+\s*{one_lit}\s*;", b_inc)
                and not re.search(rf"\b{re.escape(flag)}\s*<=", b_inc)
            )
            if ok_rst and ok_start and ok_fin and ok_inc:
                matched_cnt = cnt
                break

        if matched_cnt is None:
            continue

        # Replace declaration `reg flag;` (handles single or comma-separated list).
        decl_pat = re.compile(rf"(?m)^(\s*)(?:reg|logic)\s+([^;\[]*\b{re.escape(flag)}\b[^;\[]*);")
        dm = decl_pat.search(out)
        if not dm:
            continue
        indent, names_str = dm.group(1), dm.group(2)
        parts = [p.strip() for p in names_str.split(",") if p.strip()]
        others = [p for p in parts if p != flag]
        rep_decl = f"{indent}wire {flag} = |{matched_cnt};"
        if others:
            rep_decl = f"{indent}reg {', '.join(others)};\n" + rep_decl
        out = out[: dm.start()] + rep_decl + out[dm.end() :]
        # Remove the three redundant `flag <= ...;` statements.
        out = re.sub(
            rf"(?m)^[ \t]*{re.escape(flag)}\s*<=\s*(?:{zero_lit}|{one_lit})\s*;\s*\r?\n?",
            "",
            out,
        )
    return out


def drop_neg_sign_ext_msb(source: str, top: str) -> str:
    """Eliminate redundant `-abs(x)` double negation and sign-extension MSB FFs.

    Mathematical identities for any W-bit vector `x`:
      1) If `cond` implies `x[W-1] == 1` (e.g. `sign & x[W-1]`), then
         `~{1'b0, (cond ? ~x + 1 : x)} + 1` == `cond ? {1'b1, x} : ~{1'b0, x} + 1`
         for every 2^W input value.
      2) For `r` of width (W+1) only ever cleared to 0 or loaded with
         `cond ? {1'b1, x} : ~{1'b0, x} + 1` (or `~{1'b0, y} + 1`),
         MSB `r[W]` is always `|r[W-1:0]`, saving 1 flip-flop.
    """
    code = _strip_comments(source)
    ports = set(_parse_orig_port_shapes(code, top))
    one_lit = r"(?:1|\d+'[bdh]0*1)"
    zero_lit = r"(?:0|\d+'[bdh]0+|'0)"
    out = code

    # 1) Double-negation elimination on wires: `neg = ~{1'b0, abs_x} + 1`.
    abs_wires: dict[str, tuple[int, str, str]] = {}
    for m in re.finditer(
        rf"\bwire\s*\[\s*(\d+)\s*:\s*0\s*\]\s*({IDENT})\s*=\s*\(?\s*([^;?]+?)\s*\)?\s*\?\s*"
        rf"\(?\s*~\s*({IDENT})\s*\+\s*{one_lit}\s*\)?\s*:\s*\4\s*;",
        out,
    ):
        w_hi, aname, cond, xname = int(m.group(1)), m.group(2), m.group(3).strip(), m.group(4)
        if re.search(rf"\b{re.escape(xname)}\s*\[\s*{w_hi}\s*\]", cond) and "||" not in cond and "|" not in cond:
            abs_wires[aname] = (w_hi + 1, cond, xname)

    if abs_wires:
        def _elim_dneg(m: re.Match[str]) -> str:
            w_hi, nname, aname = int(m.group(1)), m.group(2), m.group(3)
            info = abs_wires.get(aname)
            if not info or info[0] != w_hi:
                return m.group(0)
            _w, cond, xname = info
            return (
                f"wire [{w_hi}:0] {nname} = ({cond}) ? {{1'b1, {xname}}} "
                f": (~{{1'b0, {xname}}} + {w_hi + 1}'d1);"
            )

        out = re.sub(
            rf"\bwire\s*\[\s*(\d+)\s*:\s*0\s*\]\s*({IDENT})\s*=\s*~\s*\{{\s*1'b0\s*,\s*({IDENT})\s*\}}\s*\+\s*{one_lit}\s*;",
            _elim_dneg,
            out,
        )

    # 2) Narrow (W+1)-bit non-port negation registers whose MSB equals `|lo`.
    # Collect continuous wire definitions that compute a negated (W+1)-bit value.
    neg_wire_defs: dict[str, int] = {}
    for m in re.finditer(
        rf"\bwire\s*\[\s*(\d+)\s*:\s*0\s*\]\s*({IDENT})\s*=\s*"
        rf"(?:\([^;]*?\)\s*\?\s*\{{\s*1'b1\s*,\s*{IDENT}\s*\}}\s*:\s*)?"
        rf"\(?\s*~\s*\{{\s*1'b0\s*,\s*{IDENT}\s*\}}\s*\+\s*{one_lit}\s*\)?\s*;",
        out,
    ):
        w_hi, wname = int(m.group(1)), m.group(2)
        if w_hi >= 4:
            neg_wire_defs[wname] = w_hi

    for m in list(re.finditer(r"(?m)^(\s*)(?:reg|logic)\s*\[\s*(\d+)\s*:\s*0\s*\]\s*([^;]+);", out)):
        indent, msb_s, names_str = m.group(1), m.group(2), m.group(3)
        msb = int(msb_s)
        if msb < 4:
            continue
        parts = [p.strip() for p in names_str.split(",") if p.strip()]
        for rname in parts:
            if rname in ports or not re.fullmatch(IDENT, rname):
                continue
            # Ensure no bit-range writes or continuous assign target.
            if re.search(rf"\b{re.escape(rname)}\s*\[[^\]]+\]\s*(<=|=)", out):
                continue
            if re.search(rf"\bassign\s+{re.escape(rname)}\b", out):
                continue
            assigns = list(re.finditer(rf"\b{re.escape(rname)}\s*(<=|=)\s*([^;]+);", out))
            if not assigns or len(assigns) > 2:
                continue
            if any(a.group(1) != "<=" for a in assigns):
                continue
            load_match = None
            new_load_rhs = None
            ok_all = True
            for am in assigns:
                rhs = am.group(2).strip()
                if re.fullmatch(zero_lit, rhs):
                    continue
                if load_match is not None:
                    ok_all = False
                    break
                # Form A: (cond) ? {1'b1, x} : ~{1'b0, x} + 1
                ma = re.fullmatch(
                    rf"\(?\s*([^;?]+?)\s*\)?\s*\?\s*\{{\s*1'b1\s*,\s*({IDENT})\s*\}}\s*:\s*"
                    rf"\(?\s*~\s*\{{\s*1'b0\s*,\s*\2\s*\}}\s*\+\s*{one_lit}\s*\)?",
                    rhs,
                )
                if ma:
                    cond, xname = ma.group(1).strip(), ma.group(2)
                    if re.search(rf"\b{re.escape(xname)}\s*\[\s*{msb - 1}\s*\]", cond) and "||" not in cond and "|" not in cond:
                        load_match = am
                        new_load_rhs = f"({cond}) ? {xname} : (~{xname} + {msb}'d1)"
                        continue
                # Form B: direct load from verified negated wire of matching width
                if rhs in neg_wire_defs and neg_wire_defs[rhs] == msb:
                    load_match = am
                    new_load_rhs = f"{rhs}[{msb - 1}:0]"
                    continue
                ok_all = False
                break
            if not ok_all or load_match is None or new_load_rhs is None:
                continue

            lo_name = f"_opt_lo_{rname}"
            if re.search(rf"\b{re.escape(lo_name)}\b", out):
                continue
            # Rewrite declaration.
            decl_pat = re.compile(
                rf"(?m)^(\s*)(?:reg|logic)\s*\[\s*{msb}\s*:\s*0\s*\]\s*([^;]*\b{re.escape(rname)}\b[^;]*);"
            )
            dm = decl_pat.search(out)
            if not dm:
                continue
            d_indent, d_names = dm.group(1), dm.group(2)
            d_parts = [p.strip() for p in d_names.split(",") if p.strip()]
            d_others = [p for p in d_parts if p != rname]
            new_decl = f"{d_indent}reg [{msb - 1}:0] {lo_name};\n{d_indent}wire [{msb}:0] {rname} = {{|{lo_name}, {lo_name}}};"
            if d_others:
                new_decl = f"{d_indent}reg [{msb}:0] {', '.join(d_others)};\n" + new_decl
            out = out[: dm.start()] + new_decl + out[dm.end() :]
            # Rewrite assignments to `rname`.
            def _rw_r(am: re.Match[str]) -> str:
                rhs = am.group(1).strip()
                if re.fullmatch(zero_lit, rhs):
                    return f"{lo_name} <= {msb}'d0;"
                return f"{lo_name} <= {new_load_rhs};"

            out = re.sub(rf"\b{re.escape(rname)}\s*<=\s*([^;]+);", _rw_r, out)
    return out


def narrow_sign_ext_msb_add(source: str, top: str) -> str:
    """Narrow `{co, sum} = {1'b0, x} + r;` when `r` is already `{|lo, lo}`."""
    del top
    code = _strip_comments(source)
    out = code
    for m in list(
        re.finditer(
            rf"\bwire\s*\[\s*(\d+)\s*:\s*0\s*\]\s*({IDENT})\s*=\s*"
            rf"\{{\s*\|\s*({IDENT})\s*,\s*\3\s*\}}\s*;",
            code,
        )
    ):
        msb = int(m.group(1))
        rname, lo_name = m.group(2), m.group(3)
        add_pat = re.compile(
            rf"\bassign\s*\{{\s*({IDENT})\s*,\s*({IDENT})\s*\}}\s*=\s*"
            rf"\{{\s*1'b0\s*,\s*({IDENT})\s*\}}\s*\+\s*{re.escape(rname)}\s*;"
        )

        def _rw_add(mm: re.Match[str], _r=rname, _lo=lo_name, _msb=msb) -> str:
            co_n, sum_n, x_n = mm.group(1), mm.group(2), mm.group(3)
            cw = f"_opt_c_{_r}"
            sw = f"_opt_s_{_r}"
            if re.search(rf"\b{re.escape(cw)}\b", out) or re.search(rf"\b{re.escape(sw)}\b", out):
                return mm.group(0)
            return (
                f"wire {cw};\n"
                f"wire [{_msb - 1}:0] {sw};\n"
                f"assign {{{cw}, {sw}}} = {{1'b0, {x_n}}} + {{1'b0, {_lo}}};\n"
                f"assign {co_n} = (|{_lo}) & {cw};\n"
                f"assign {sum_n} = {{(|{_lo}) ^ {cw}, {sw}}};"
            )

        out = add_pat.sub(_rw_add, out)
    return out


SOURCE_RULES = [
    ("src-drop-or-flag", drop_redundant_or_flag),
    ("src-drop-neg-msb", drop_neg_sign_ext_msb),
    ("src-narrow-neg-add", narrow_sign_ext_msb_add),
    ("src-const-mux-spec", specialize_const_mux_submod),
    ("src-cond-negate", conditional_negate_chain),
    ("src-cond-negate-nba", conditional_negate_nba_rev),
    ("src-counter-wrap", natural_counter_wrap),
    ("src-factor-enable", factor_common_enable),
    ("src-gate-acc", gate_accumulator_input),
    ("src-shrink-1bit-reg", shrink_single_bit_wide_regs),
    ("src-merge-case-arms", merge_opposite_case_arms),
]


# ---------------------------------------------------------------------------
# Phase 2 & 3) RTLIL word-level arithmetic graph transforms (0 Token)
# ---------------------------------------------------------------------------
def _max_bit_id(mod: dict[str, Any]) -> int:
    top_id = 1
    for group in ("ports", "netnames"):
        for info in mod.get(group, {}).values():
            for b in info.get("bits", []):
                if isinstance(b, int) and b > top_id:
                    top_id = b
    for cell in mod.get("cells", {}).values():
        for bits in cell.get("connections", {}).values():
            for b in bits:
                if isinstance(b, int) and b > top_id:
                    top_id = b
    return top_id


def _is_unsigned(cell: dict[str, Any]) -> bool:
    params = cell.get("parameters", {})
    for key in ("A_SIGNED", "B_SIGNED"):
        if key in params:
            raw = params[key]
            val = int(raw, 2) if isinstance(raw, str) else int(raw)
            if val != 0:
                return False
    return True


def _pad_unsigned(bits: list[Any], width: int) -> list[Any]:
    return (list(bits) + ["0"] * width)[:width]


def _trim_unsigned(bits: list[Any]) -> list[Any]:
    """Drop high-order constant zeros from an unsigned operand bit vector."""
    out = list(bits)
    while len(out) > 1 and out[-1] == "0":
        out.pop()
    return out


def _has_explicit_xz(source: str) -> bool:
    """Detect explicit x/z/? literals or a default-x branch in RTL source."""
    clean = _strip_comments(source or "")
    pattern = re.compile(
        r"(?:\d+\s*)?'[bdhBDH][0-9a-fA-F_xXzZ?]*[xXzZ?][0-9a-fA-F_xXzZ?]*(?![A-Za-z0-9_])"
        r"|(?<![A-Za-z0-9_])'[xXzZ?](?![A-Za-z0-9_])"
        r"|\bdefault\s*:\s*[^;\n]*\b[xXzZ?]\b"
    )
    return bool(pattern.search(clean))


def _tainted_bits(mod: dict[str, Any], initial: set[int] | None = None) -> set[int]:
    """Conservatively mark integer bit IDs tainted by literal 'x'/'z' or `initial` seeds."""
    tainted: set[int] = set(initial or ())
    changed = True
    while changed:
        changed = False
        for cell in mod.get("cells", {}).values():
            ins: list[Any] = []
            outs: list[int] = []
            dirs = cell.get("port_directions", {})
            for port, bits in cell.get("connections", {}).items():
                if dirs.get(port) == "output":
                    outs.extend(b for b in bits if isinstance(b, int))
                else:
                    ins.extend(bits)
            has_xz_param = any(
                isinstance(v, str) and any(ch in v.lower() for ch in ("x", "z"))
                for v in cell.get("parameters", {}).values()
            )
            if has_xz_param or any(b in ("x", "z") or b in tainted for b in ins):
                for ob in outs:
                    if ob not in tainted:
                        tainted.add(ob)
                        changed = True
    return tainted


# ---------------------------------------------------------------------------
# Fine-grained explicit-X isolation ("X lifting + reachability partitioning").
#
# We temporarily lift every explicit x/z literal in the top-level Verilog
# source into slices of a fresh auxiliary input port.  The lifted design is
# elaborated with `opt_expr -mux_undef` (so compiler-generated proc_mux
# placeholders become ordinary 2-state don't-cares), but the lifted port bits
# remain real inputs.  Forward reachability from those bits identifies exactly
# the explicit-X dependent cone; every other combinational cell is pure 2-state
# and can be sent through ABC/sharing.  After optimisation the auxiliary port
# is stripped and the original x/z literals are put back.  This is generic and
# never refers to module or signal names.
# ---------------------------------------------------------------------------
_XLIFT_LITERAL_RE = re.compile(
    r"(?<![A-Za-z0-9_$])(?:(\d+)\s*)?'([sS]?)([bBoOdDhH])?([0-9a-fA-F_xXzZ?]+)"
)


def _mask_verilog_comments(source: str) -> str:
    """Replace comments by spaces while keeping offsets/newlines stable."""
    def _blank(m: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"//[^\n]*|/\*.*?\*/", _blank, source, flags=re.S)


def _explicit_literal_bits_msb(size: int | None, signed: bool, base: str | None, digits: str) -> list[str] | None:
    """Expand an x/z-bearing Verilog literal into its bit characters (MSB first)."""
    if base is None:
        # Unbased unsized literal ('x / 'z): context-dependent width; leave it
        # to the conservative legacy path.
        return None
    b = base.lower()
    if b == "d":
        if any(ch in "xXzZ?" for ch in digits):
            bits = [("z" if ch == "?" else ch.lower()) for ch in digits]
            bits = [bits[0] if bits else "x"] * (size or 32)
        else:
            width = size or 32
            bits = list(format(int(digits) & ((1 << width) - 1), f"0{width}b"))
    elif b in ("b", "o", "h"):
        step = {"b": 1, "o": 3, "h": 4}[b]
        bits: list[str] = []
        for ch in digits:
            if ch in "xXzZ?":
                bits.extend([("z" if ch == "?" else ch.lower())] * step)
            else:
                try:
                    bits.extend(list(format(int(ch, 16 if b == "h" else (8 if b == "o" else 2)), f"0{step}b")))
                except ValueError:
                    return None
    else:
        return None
    if size is not None:
        if len(bits) < size:
            pad = bits[0] if signed and bits else "0"
            bits = [pad] * (size - len(bits)) + bits
        bits = bits[-size:]
    return bits


def _lift_explicit_xz_source(source: str, top: str) -> tuple[str, list[str], str] | None:
    """Lift top-level explicit x/z literals into a new auxiliary input port.

    Returns (lifted_source, literal_bits_lsb_first, port_name) or None when the
    source is not suited to this path (e.g. x literals only in submodules).
    """
    masked = _mask_verilog_comments(source)
    tm = re.search(rf"\bmodule\s+{re.escape(top)}\b.*?\bendmodule\b", masked, re.S)
    if not tm:
        return None
    t0, t1 = tm.span()
    matches = []
    for m in _XLIFT_LITERAL_RE.finditer(masked):
        digits = m.group(4)
        if any(ch in "xXzZ?" for ch in digits):
            matches.append(m)
    if not matches:
        return None
    # Only top-level literals are lifted: a literal inside another module would
    # reference a port that does not exist there.
    if any(m.start() < t0 or m.start() >= t1 for m in matches):
        return None

    existing = set(re.findall(rf"\b{IDENT}\b", masked))
    port_name = "__xsafe_x"
    while port_name in existing:
        port_name += "_"

    pieces: list[str] = []
    bits_lsb: list[str] = []
    last = 0
    total = 0
    for m in matches:
        size_s, signed_s, base, digits = m.groups()
        size = int(size_s) if size_s else None
        if base is None and size is None:
            return None
        if size is None and base is not None:
            size = None  # unsized based literal: use natural digit width
        bits_msb = _explicit_literal_bits_msb(size, bool(signed_s), base, digits)
        if bits_msb is None:
            return None
        lo = total
        hi = total + len(bits_msb) - 1
        total += len(bits_msb)
        bits_lsb.extend(reversed(bits_msb))
        pieces.append(source[last:m.start()])
        pieces.append(f"{port_name}[{hi}:{lo}]")
        last = m.end()
    pieces.append(source[last:])
    lifted = "".join(pieces)

    # Insert the auxiliary input port into the top-level module header.
    mm = re.search(rf"\bmodule\s+{re.escape(top)}\b", lifted)
    if not mm:
        return None
    i = mm.end()
    while i < len(lifted) and lifted[i].isspace():
        i += 1
    if i < len(lifted) and lifted[i] == "#":
        j = lifted.find("(", i)
        if j < 0:
            return None
        depth = 0
        k = j
        while k < len(lifted):
            if lifted[k] == "(":
                depth += 1
            elif lifted[k] == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        i = k + 1
    j = lifted.find("(", i)
    if j < 0:
        return None
    depth = 0
    k = j
    while k < len(lifted):
        if lifted[k] == "(":
            depth += 1
        elif lifted[k] == ")":
            depth -= 1
            if depth == 0:
                break
        k += 1
    header = lifted[j:k + 1]
    w = total
    if re.search(r"\b(input|output|inout)\b", header):
        lifted = lifted[:k] + f",\n    input [{w - 1}:0] {port_name}\n" + lifted[k:]
    else:
        lifted = lifted[:k] + f", {port_name}" + lifted[k:]
        semi = lifted.find(";", k)
        lifted = lifted[:semi + 1] + f"\n    input [{w - 1}:0] {port_name};\n" + lifted[semi + 1:]
    return lifted, bits_lsb, port_name


def _restore_explicit_xz_netlist(netlist: str, top: str, bits_lsb: list[str], port_name: str) -> str | None:
    """Remove the auxiliary lift port and substitute the original x/z literals."""
    w = len(bits_lsb)

    def _lit(idx: int) -> str:
        ch = bits_lsb[idx]
        return {"x": "1'bx", "z": "1'bz", "0": "1'b0", "1": "1'b1"}.get(ch, "1'bx")

    m = re.search(
        rf"\bmodule\s+{re.escape(top)}\b\s*(?:#\s*\(.*?\)\s*)?\(([^;]*?)\)\s*;",
        netlist,
        re.S,
    )
    if not m:
        return None
    plist = m.group(1)
    esc = re.escape(port_name)
    new_plist = re.sub(rf"\s*,\s*{esc}\b|\b{esc}\s*,\s*", "", plist)
    if new_plist == plist:
        return None
    netlist = netlist[:m.start(1)] + new_plist + netlist[m.end(1):]
    netlist = re.sub(
        rf"(?m)^\s*(?:input|wire)\s*(?:\[[^\]]*\]\s*)?{esc}\s*;\s*\n", "", netlist
    )

    def _rangerep(mo: re.Match[str]) -> str:
        hi = int(mo.group(1))
        lo = int(mo.group(2))
        if not (0 <= hi < w and 0 <= lo < w):
            return mo.group(0)
        if hi == lo:
            return _lit(hi)
        step = -1 if hi > lo else 1
        return "{" + ",".join(_lit(i) for i in range(hi, lo + step, step)) + "}"

    def _bitrep(mo: re.Match[str]) -> str:
        idx = int(mo.group(1))
        return _lit(idx) if 0 <= idx < w else mo.group(0)

    # Restore multi-bit part-selects (including signed/unsigned decimal index
    # literals such as `'sd17:'sd15` emitted by `write_verilog -noattr`).
    netlist = re.sub(
        rf"\b{esc}\s*\[\s*(?:'[sS]?[dD])?(\d+)\s*:\s*(?:'[sS]?[dD])?(\d+)\s*\]",
        _rangerep,
        netlist,
    )
    netlist = re.sub(
        rf"\b{esc}\s*\[\s*(?:'[sS]?[dD])?(\d+)\s*\]",
        _bitrep,
        netlist,
    )
    if re.search(rf"(?<![A-Za-z0-9_$]){esc}\b(?!\s*\[)", netlist):
        cat = "{" + ",".join(_lit(i) for i in range(w - 1, -1, -1)) + "}"
        netlist = re.sub(rf"(?<![A-Za-z0-9_$]){esc}\b(?!\s*\[)", cat, netlist)
    # Fail safe to the legacy conservative path if any unexpected reference to
    # the auxiliary lift port remains.
    if re.search(rf"(?<![A-Za-z0-9_$]){esc}\b", netlist):
        return None
    return netlist


class PrefixBuilder:
    """Constructs Sklansky parallel-prefix Boolean networks directly in Yosys RTLIL JSON."""

    def __init__(self, mod: dict[str, Any]):
        self.mod = mod
        self.bits = count(_max_bit_id(mod) + 1)
        self.ids = count(len(mod.get("cells", {})) + 1)

    def new_bit(self) -> int:
        return next(self.bits)

    def _gate1(self, kind: str, a: Any) -> int:
        y = self.new_bit()
        self.mod["cells"][f"$pfx_{next(self.ids)}"] = {
            "hide_name": 1,
            "type": kind,
            "parameters": {"A_SIGNED": 0, "A_WIDTH": 1, "Y_WIDTH": 1},
            "attributes": {},
            "port_directions": {"A": "input", "Y": "output"},
            "connections": {"A": [a], "Y": [y]},
        }
        return y

    def _gate2(self, kind: str, a: Any, b: Any) -> int:
        y = self.new_bit()
        self.mod["cells"][f"$pfx_{next(self.ids)}"] = {
            "hide_name": 1,
            "type": kind,
            "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": 1, "B_WIDTH": 1, "Y_WIDTH": 1},
            "attributes": {},
            "port_directions": {"A": "input", "B": "input", "Y": "output"},
            "connections": {"A": [a], "B": [b], "Y": [y]},
        }
        return y

    def NOT(self, a: Any) -> Any:
        if a == "0":
            return "1"
        if a == "1":
            return "0"
        return self._gate1("$not", a)

    def AND(self, a: Any, b: Any) -> Any:
        if a == "0" or b == "0":
            return "0"
        if a == "1":
            return b
        if b == "1":
            return a
        if a == b:
            return a
        return self._gate2("$and", a, b)

    def OR(self, a: Any, b: Any) -> Any:
        if a == "1" or b == "1":
            return "1"
        if a == "0":
            return b
        if b == "0":
            return a
        if a == b:
            return a
        return self._gate2("$or", a, b)

    def XOR(self, a: Any, b: Any) -> Any:
        if a == "0":
            return b
        if b == "0":
            return a
        if a == "1":
            return self.NOT(b)
        if b == "1":
            return self.NOT(a)
        if a == b:
            return "0"
        return self._gate2("$xor", a, b)

    def assign_bus(self, cname: str, src_bits: list[Any], dst_bits: list[Any]) -> None:
        w = len(dst_bits)
        self.mod["cells"][cname] = {
            "hide_name": 1,
            "type": "$pos",
            "parameters": {"A_SIGNED": 0, "A_WIDTH": w, "Y_WIDTH": w},
            "attributes": {},
            "port_directions": {"A": "input", "Y": "output"},
            "connections": {"A": list(src_bits)[:w], "Y": list(dst_bits)},
        }

    def sklansky_gp(self, g_in: list[Any], p_in: list[Any]) -> tuple[list[Any], list[Any]]:
        n = len(g_in)
        g, p = list(g_in), list(p_in)
        step = 1
        while step < n:
            ng, np = list(g), list(p)
            for base in range(0, n, step * 2):
                lo = base + step - 1
                if lo >= n:
                    break
                for hi in range(lo + 1, min(base + step * 2, n)):
                    ng[hi] = self.OR(g[hi], self.AND(p[hi], g[lo]))
                    np[hi] = self.AND(p[hi], p[lo])
            g, p = ng, np
            step *= 2
        return g, p

    def sklansky_and_prefix(self, bits: list[Any]) -> list[Any]:
        n = len(bits)
        cur = list(bits)
        step = 1
        while step < n:
            nxt = list(cur)
            for base in range(0, n, step * 2):
                lo = base + step - 1
                if lo >= n:
                    break
                for hi in range(lo + 1, min(base + step * 2, n)):
                    nxt[hi] = self.AND(cur[hi], cur[lo])
            cur = nxt
            step *= 2
        return cur

    def add(self, a_bits: list[Any], b_bits: list[Any], cin: Any = "0", out_width: int | None = None):
        w = out_width or max(len(a_bits), len(b_bits))
        a = _pad_unsigned(a_bits, w)
        b = _pad_unsigned(b_bits, w)
        if all(bit == "0" for bit in b):
            if cin == "0":
                return a, ["0"] * w, ["0"] * w
            p_and = self.sklansky_and_prefix(a)
            carries = [self.AND(cin, p_and[i]) for i in range(w)]
            sums = [self.XOR(a[i], cin if i == 0 else carries[i - 1]) for i in range(w)]
            return sums, carries, p_and
        p0 = [self.XOR(a[i], b[i]) for i in range(w)]
        g0 = [self.AND(a[i], b[i]) for i in range(w)]
        g_init = list(g0)
        if cin != "0":
            g_init[0] = self.OR(g0[0], self.AND(p0[0], cin))
        g, p = self.sklansky_gp(g_init, p0)
        sums = [self.XOR(p0[i], cin if i == 0 else g[i - 1]) for i in range(w)]
        return sums, g, p

    def brent_kung_gp(self, g_in: list[Any], p_in: list[Any]) -> tuple[list[Any], list[Any]]:
        """Low-fanout (<=2) Brent-Kung inclusive prefix network for (G, P) pairs."""
        n = len(g_in)
        if n == 0:
            return [], []
        g, p = list(g_in), list(p_in)
        height = max(1, (n - 1).bit_length()) if n > 1 else 0

        def combine(g_old, p_old, g_new, p_new, i: int, j: int) -> None:
            # Node i absorbs the lower-order prefix j:
            # G_i' = G_i | (P_i & G_j), P_i' = P_i & P_j.
            g_new[i] = self.OR(g_old[i], self.AND(p_old[i], g_old[j]))
            p_new[i] = self.AND(p_old[i], p_old[j])

        # Up-sweep: build group prefixes at the right edge of each power-of-two block.
        for d in range(height):
            step = 1 << (d + 1)
            half = 1 << d
            ng, np = list(g), list(p)
            for k in range(0, n, step):
                i = k + step - 1
                j = k + half - 1
                if i < n:
                    combine(g, p, ng, np, i, j)
            g, p = ng, np

        # Down-sweep: distribute the remaining prefixes with at most two fans per node.
        for d in range(height - 2, -1, -1):
            step = 1 << (d + 1)
            half = 1 << d
            ng, np = list(g), list(p)
            for k in range(0, n, step):
                i = k + 3 * half - 1
                j = k + step - 1
                if i < n:
                    combine(g, p, ng, np, i, j)
            g, p = ng, np
        return g, p

    def kogge_stone_gp(self, g_in: list[Any], p_in: list[Any]) -> tuple[list[Any], list[Any]]:
        """Low-fanout (<=2) Kogge-Stone inclusive prefix network.

        Depth log2(n) like Sklansky but every prefix node only drives the
        adjacent lanes of the next level, at the cost of more nodes.
        """
        n = len(g_in)
        if n == 0:
            return [], []
        g, p = list(g_in), list(p_in)
        step = 1
        while step < n:
            ng, np = list(g), list(p)
            for i in range(step, n):
                ng[i] = self.OR(g[i], self.AND(p[i], g[i - step]))
                np[i] = self.AND(p[i], p[i - step])
            g, p = ng, np
            step *= 2
        return g, p

    def kogge_stone_and_prefix(self, bits: list[Any]) -> list[Any]:
        """Low-fanout (<=2) Kogge-Stone inclusive AND-prefix network."""
        n = len(bits)
        cur = list(bits)
        step = 1
        while step < n:
            nxt = list(cur)
            for i in range(step, n):
                nxt[i] = self.AND(cur[i], cur[i - step])
            cur = nxt
            step *= 2
        return cur

    def brent_kung_and_prefix(self, bits: list[Any]) -> list[Any]:
        """Low-area (~2N gates, fanout <=2) Brent-Kung inclusive AND-prefix network."""
        n = len(bits)
        if n <= 1:
            return list(bits)
        cur = list(bits)
        height = max(1, (n - 1).bit_length())
        # Up-sweep: compute block AND prefixes at right edge of each 2^(d+1) block.
        for d in range(height):
            step = 1 << (d + 1)
            half = 1 << d
            nxt = list(cur)
            for k in range(0, n, step):
                i = k + step - 1
                j = k + half - 1
                if i < n:
                    nxt[i] = self.AND(cur[i], cur[j])
            cur = nxt
        # Down-sweep: propagate prefixes to intermediate indices.
        for d in range(height - 2, -1, -1):
            step = 1 << (d + 1)
            half = 1 << d
            nxt = list(cur)
            for k in range(0, n, step):
                i = k + 3 * half - 1
                j = k + step - 1
                if i < n:
                    nxt[i] = self.AND(cur[i], cur[j])
            cur = nxt
        return cur

    def add_bk(
        self,
        a_bits: list[Any],
        b_bits: list[Any],
        cin: Any = "0",
        out_width: int | None = None,
    ):
        """Brent-Kung variant of add() with max fanout 2 and lower wiring cost."""
        w = out_width or max(len(a_bits), len(b_bits))
        a = _pad_unsigned(a_bits, w)
        b = _pad_unsigned(b_bits, w)
        if all(bit == "0" for bit in b):
            if cin == "0":
                return a, ["0"] * w, ["0"] * w
            p_and = self.brent_kung_and_prefix(a)
            carries = [self.AND(cin, p_and[i]) for i in range(w)]
            sums = [self.XOR(a[i], cin if i == 0 else carries[i - 1]) for i in range(w)]
            return sums, carries, p_and
        p0 = [self.XOR(a[i], b[i]) for i in range(w)]
        g0 = [self.AND(a[i], b[i]) for i in range(w)]
        g_init = list(g0)
        if cin != "0":
            g_init[0] = self.OR(g0[0], self.AND(p0[0], cin))
        g, p = self.brent_kung_gp(g_init, p0)
        sums = [self.XOR(p0[i], cin if i == 0 else g[i - 1]) for i in range(w)]
        return sums, g, p

    def add_ks(
        self,
        a_bits: list[Any],
        b_bits: list[Any],
        cin: Any = "0",
        out_width: int | None = None,
    ):
        """Kogge-Stone variant of add() with max fanout 2 and late-carry incrementer path."""
        w = out_width or max(len(a_bits), len(b_bits))
        a = _pad_unsigned(a_bits, w)
        b = _pad_unsigned(b_bits, w)
        if all(bit == "0" for bit in b):
            if cin == "0":
                return a, ["0"] * w, ["0"] * w
            p_and = self.kogge_stone_and_prefix(a)
            carries = [self.AND(cin, p_and[i]) for i in range(w)]
            sums = [self.XOR(a[i], cin if i == 0 else carries[i - 1]) for i in range(w)]
            return sums, carries, p_and
        p0 = [self.XOR(a[i], b[i]) for i in range(w)]
        g0 = [self.AND(a[i], b[i]) for i in range(w)]
        g_init = list(g0)
        if cin != "0":
            g_init[0] = self.OR(g0[0], self.AND(p0[0], cin))
        g, p = self.kogge_stone_gp(g_init, p0)
        sums = [self.XOR(p0[i], cin if i == 0 else g[i - 1]) for i in range(w)]
        return sums, g, p


def apply_comm_arith_cse(doc: dict[str, Any], top: str) -> bool:
    """Canonicalize commutative unsigned $add/$eq/$ne and fold duplicate $mux/$add."""
    mod = doc["modules"][top]
    cells = mod.get("cells", {})
    changed = False

    def _bit_key(b: Any) -> tuple[int, Any]:
        return (0, b) if isinstance(b, int) else (1, str(b))

    def _vec_key(bits: list[Any]) -> tuple[tuple[int, Any], ...]:
        return tuple(_bit_key(b) for b in bits)

    pb = PrefixBuilder(mod)
    for cname, cell in list(cells.items()):
        if cell.get("type") == "$mux":
            a = cell["connections"]["A"]
            b = cell["connections"]["B"]
            if a == b:
                pb.assign_bus(cname, a, cell["connections"]["Y"])
                changed = True

    seen: dict[tuple[Any, ...], list[Any]] = {}
    for cname in sorted(list(cells.keys())):
        cell = cells.get(cname)
        if not cell:
            continue
        ct = cell.get("type")
        if ct not in ("$add", "$eq", "$ne") or not _is_unsigned(cell):
            continue
        a = _trim_unsigned(cell["connections"]["A"])
        b = _trim_unsigned(cell["connections"]["B"])
        y = cell["connections"]["Y"]
        ka, kb = _vec_key(a), _vec_key(b)
        pair = (ka, kb) if ka <= kb else (kb, ka)
        key = (ct, pair, len(y))
        if key in seen:
            pb.assign_bus(cname, seen[key], y)
            changed = True
        else:
            seen[key] = list(y)
    return changed


def apply_brent_kung_arithmetic(
    doc: dict[str, Any], top: str, variant: str = "widest", min_width: int = 12
) -> bool:
    """Selectively replace unsigned $add cells with Brent-Kung prefix adders.

    variant="widest": replace only the single widest eligible $add.
    variant="all":    replace every eligible $add with width >= min_width.
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    candidates: list[tuple[int, int, str, dict[str, Any]]] = []
    for cname, cell in list(mod.get("cells", {}).items()):
        if cell.get("type") != "$add" or not _is_unsigned(cell):
            continue
        a, b, y = cell["connections"]["A"], cell["connections"]["B"], cell["connections"]["Y"]
        if len(y) < 6 or any(bit in tainted for bit in a + b):
            continue
        candidates.append((len(y), len(a) + len(b), cname, cell))
    if not candidates:
        return False
    if variant == "widest":
        candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
        selected = candidates[:1]
    else:
        selected = [item for item in candidates if item[0] >= min_width]
        selected.sort(key=lambda item: (-item[0], item[2]))
    if not selected:
        return False

    pb = PrefixBuilder(mod)
    changed = False
    for width, _span, cname, cell in selected:
        a, b, y = cell["connections"]["A"], cell["connections"]["B"], cell["connections"]["Y"]
        sums, _, _ = pb.add_bk(a, b, cin="0", out_width=width)
        pb.assign_bus(cname, sums, y)
        changed = True
    return changed


def apply_zero_sum_detect(doc: dict[str, Any], top: str) -> bool:
    """Replace zero-equality checks on unsigned `$add(A, B)` outputs with carry-free detection.

    Mathematical identity mod 2^W (no carry chain required):
        (A + B) mod 2^W == 0  <=>  for every i in [0, W-1], (A[i] ^ B[i]) == carry_in[i]
    Wait: since carry out of bit i-1 equals (A[i-1] | B[i-1]) whenever all lower sum bits are 0
    by induction (if bit 0 sum is 0 then A[0]==B[0], so carry_1 = A[0]&B[0] = A[0]|B[0]):
        (A + B) mod 2^W == 0  <=>  ((A ^ B) ^ {(A | B)[W-2:0], 1'b0}) == 0
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    cells = mod.get("cells", {})

    # Map exact `$add` output bit tuples -> (cname, cell) for untainted unsigned adds
    add_by_y: dict[tuple[Any, ...], tuple[str, dict[str, Any]]] = {}
    for cname, cell in list(cells.items()):
        if cell.get("type") != "$add" or not _is_unsigned(cell):
            continue
        a = cell["connections"]["A"]
        b = cell["connections"]["B"]
        y = cell["connections"]["Y"]
        if len(y) < 6 or any(bit in tainted for bit in a + b + y):
            continue
        if all(bit == "0" for bit in a) or all(bit == "0" for bit in b):
            continue
        add_by_y[tuple(y)] = (cname, cell)

    if not add_by_y:
        return False

    def _is_zero_vec(bits: list[Any]) -> bool:
        return bool(bits) and all(bit == "0" for bit in bits)

    pb = PrefixBuilder(mod)
    changed = False
    for cname, cell in list(cells.items()):
        if cname not in cells:
            continue
        ctype = cell.get("type", "")
        if ctype not in ("$logic_not", "$reduce_or", "$reduce_bool", "$eq", "$ne"):
            continue
        target_bits: list[Any] | None = None
        invert = False
        if ctype == "$logic_not":
            target_bits = list(cell["connections"]["A"])
            invert = True
        elif ctype in ("$reduce_or", "$reduce_bool"):
            target_bits = list(cell["connections"]["A"])
            invert = False
        else:
            ca = list(cell["connections"]["A"])
            cb = list(cell["connections"]["B"])
            if _is_zero_vec(cb):
                target_bits = ca
            elif _is_zero_vec(ca):
                target_bits = cb
            else:
                continue
            invert = ctype == "$eq"

        if not target_bits or any(bit in tainted for bit in target_bits):
            continue
        info = add_by_y.get(tuple(target_bits))
        if info is None:
            continue
        _acn, acell = info
        w = len(target_bits)
        a_bits = _pad_unsigned(acell["connections"]["A"], w)
        b_bits = _pad_unsigned(acell["connections"]["B"], w)
        diff_bits = []
        for i in range(w):
            p_i = pb.XOR(a_bits[i], b_bits[i])
            if i == 0:
                diff_bits.append(p_i)
            else:
                g_prev = pb.OR(a_bits[i - 1], b_bits[i - 1])
                diff_bits.append(pb.XOR(p_i, g_prev))
        nz_bit = pb.new_bit()
        cells[f"$zsd_or_{next(pb.ids)}"] = {
            "hide_name": 1,
            "type": "$reduce_or",
            "parameters": {"A_SIGNED": 0, "A_WIDTH": w, "Y_WIDTH": 1},
            "attributes": {},
            "port_directions": {"A": "input", "Y": "output"},
            "connections": {"A": diff_bits, "Y": [nz_bit]},
        }
        out_bit = pb.NOT(nz_bit) if invert else nz_bit
        cy = cell["connections"]["Y"]
        pb.assign_bus(cname, [out_bit] + ["0"] * (len(cy) - 1), cy)
        changed = True
    return changed


def apply_prefix_cmp(doc: dict[str, Any], top: str, tree: str = "bk", min_width: int = 12) -> bool:
    """Replace wide unsigned comparators ($gt/$lt/$ge/$le) with 1-bit prefix borrow trees.

    Only computes the MSB prefix (G, P) without any sum XOR stage, lowering wide
    comparator latency from O(W) ripple to O(log W).
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    cells = mod.get("cells", {})
    targets = []
    for cname, cell in list(cells.items()):
        ctype = cell.get("type", "")
        if ctype not in ("$gt", "$lt", "$ge", "$le") or not _is_unsigned(cell):
            continue
        ca = cell["connections"]["A"]
        cb = cell["connections"]["B"]
        if any(bit in tainted for bit in ca + cb):
            continue
        pa, pb_in = _trim_unsigned(ca), _trim_unsigned(cb)
        w = max(len(pa), len(pb_in))
        if w < min_width:
            continue
        targets.append((cname, cell, pa, pb_in, ctype[1:], w))
    if not targets:
        return False

    pb = PrefixBuilder(mod)
    for cname, cell, pa, pb_in, cmp_mode, w in targets:
        if cname not in cells:
            continue
        a_bits = _pad_unsigned(pa, w)
        b_bits = _pad_unsigned(pb_in, w)
        # Swap operands for lt/ge so we always evaluate gt/le via A + ~B.
        if cmp_mode in ("lt", "ge"):
            a_bits, b_bits = b_bits, a_bits
        not_b = [pb.NOT(bit) for bit in b_bits]
        p0 = [pb.XOR(a_bits[i], not_b[i]) for i in range(w)]
        g0 = [pb.AND(a_bits[i], not_b[i]) for i in range(w)]
        if tree == "ks":
            g_z, _p_z = pb.kogge_stone_gp(g0, p0)
        elif tree == "sklansky":
            g_z, _p_z = pb.sklansky_gp(g0, p0)
        else:
            g_z, _p_z = pb.brent_kung_gp(g0, p0)
        gt_bit = g_z[w - 1]
        out_bit = gt_bit if cmp_mode in ("gt", "lt") else pb.NOT(gt_bit)
        cy = cell["connections"]["Y"]
        pb.assign_bus(cname, [out_bit] + ["0"] * (len(cy) - 1), cy)
    return True


def apply_addsub_mux_sharing(
    doc: dict[str, Any], top: str, use_sklansky: bool = False, tree: str = "sklansky"
) -> bool:
    """Fuse $add(A,B) + $sub(A,B) feeding a $mux into one controlled adder-subtractor."""
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    pb = PrefixBuilder(mod)
    adds: dict[tuple[tuple[Any, ...], tuple[Any, ...]], tuple[str, dict[str, Any]]] = {}
    subs: dict[tuple[tuple[Any, ...], tuple[Any, ...]], tuple[str, dict[str, Any]]] = {}
    for cname, cell in list(mod["cells"].items()):
        if cell["type"] in ("$add", "$sub") and _is_unsigned(cell):
            a, b, y = cell["connections"]["A"], cell["connections"]["B"], cell["connections"]["Y"]
            if len(y) < 6 or any(bit in tainted for bit in a + b):
                continue
            pa, pb_in = tuple(_trim_unsigned(a)), tuple(_trim_unsigned(b))
            if cell["type"] == "$add":
                adds[(pa, pb_in)] = (cname, cell)
                adds[(pb_in, pa)] = (cname, cell)
            else:
                subs[(pa, pb_in)] = (cname, cell)

    changed = False
    for key in sorted(set(adds) & set(subs), key=str):
        acn, ac = adds[key]
        scn, sc = subs[key]
        if acn not in mod["cells"] or scn not in mod["cells"]:
            continue
        ya, ys_bits = tuple(ac["connections"]["Y"]), tuple(sc["connections"]["Y"])
        if len(ya) != len(ys_bits):
            continue
        w = len(ya)
        for mcn, mc in list(mod["cells"].items()):
            if mc["type"] != "$mux":
                continue
            ma, mb, ms = tuple(mc["connections"]["A"]), tuple(mc["connections"]["B"]), mc["connections"]["S"][0]
            if (ma, mb) == (ya, ys_bits):
                sub_sel = ms
            elif (ma, mb) == (ys_bits, ya):
                sub_sel = pb.NOT(ms)
            else:
                continue
            a_bits = _pad_unsigned(list(key[0]), w)
            b_bits = _pad_unsigned(list(key[1]), w)
            b_xor = [pb.XOR(b_bits[i], sub_sel) for i in range(w)]
            if use_sklansky:
                if tree == "bk":
                    res_bits, _, _ = pb.add_bk(a_bits, b_xor, cin=sub_sel, out_width=w)
                elif tree == "ks":
                    res_bits, _, _ = pb.add_ks(a_bits, b_xor, cin=sub_sel, out_width=w)
                else:
                    res_bits, _, _ = pb.add(a_bits, b_xor, cin=sub_sel, out_width=w)
            else:
                res_ext = [pb.new_bit() for _ in range(w + 1)]
                mod["cells"][f"$as_ext_{next(pb.ids)}"] = {
                    "hide_name": 1,
                    "type": "$add",
                    "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": w + 1, "B_WIDTH": w + 1, "Y_WIDTH": w + 1},
                    "attributes": {},
                    "port_directions": {"A": "input", "B": "input", "Y": "output"},
                    "connections": {
                        "A": [sub_sel] + a_bits,
                        "B": [sub_sel] + b_xor,
                        "Y": res_ext,
                    },
                }
                res_bits = res_ext[1:]
            pb.assign_bus(mcn, res_bits, mc["connections"]["Y"])
            changed = True
            break
    return changed


def apply_carry_in_add_fusion(doc: dict[str, Any], top: str) -> bool:
    """Fuse $add($add(A, B), cin) where one outer addend is a 1-bit carry-in.

    Uses the low-bit encoding A_ext = (A << 1) | cin, B_ext = (B << 1) | cin
    and takes bits [1:W_out+1], which equals (A + B + cin) mod 2^W_out without
    truncating the carry-in or any sum bit.
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    add_by_y: dict[tuple[Any, ...], str] = {}
    for cname, cell in list(mod.get("cells", {}).items()):
        if cell.get("type") == "$add" and _is_unsigned(cell):
            add_by_y[tuple(cell["connections"]["Y"])] = cname

    pb = PrefixBuilder(mod)
    changed = False

    def _match_cin_add(cell_obj: dict[str, Any]) -> tuple[list[Any], Any] | None:
        ca = cell_obj["connections"]["A"]
        cb = cell_obj["connections"]["B"]
        for op_bits, cin_bits in ((ca, cb), (cb, ca)):
            nz = [i for i, bit in enumerate(cin_bits) if bit != "0"]
            if len(nz) == 1 and nz[0] == 0:
                return list(op_bits), cin_bits[0]
        return None

    for cname, cell in list(mod.get("cells", {}).items()):
        if cname not in mod["cells"] or cell.get("type") != "$add" or not _is_unsigned(cell):
            continue
        a, b, y = cell["connections"]["A"], cell["connections"]["B"], cell["connections"]["Y"]
        if len(y) < 6 or any(bit in tainted for bit in a + b + y):
            continue
        w_out = len(y)
        matched_direct = _match_cin_add(cell)
        if matched_direct is not None:
            other, cin_bit = matched_direct
            inner_name = add_by_y.get(tuple(other))
            if not inner_name or inner_name == cname or inner_name not in mod["cells"]:
                continue
            inner = mod["cells"][inner_name]
            if inner.get("type") != "$add" or not _is_unsigned(inner):
                continue
            ia, ib = inner["connections"]["A"], inner["connections"]["B"]
            iy = inner["connections"]["Y"]
            if len(iy) != w_out or len(other) != w_out:
                continue
            if any(bit in tainted for bit in ia + ib + iy):
                continue
            a_ext = [cin_bit] + _pad_unsigned(ia, w_out)
            b_ext = [cin_bit] + _pad_unsigned(ib, w_out)
            y_ext = [pb.new_bit() for _ in range(w_out + 1)]
            mod["cells"][f"$cadd_{next(pb.ids)}"] = {
                "hide_name": 1,
                "type": "$add",
                "parameters": {
                    "A_SIGNED": 0, "B_SIGNED": 0,
                    "A_WIDTH": w_out + 1, "B_WIDTH": w_out + 1, "Y_WIDTH": w_out + 1,
                },
                "attributes": {},
                "port_directions": {"A": "input", "B": "input", "Y": "output"},
                "connections": {"A": a_ext, "B": b_ext, "Y": y_ext},
            }
            pb.assign_bus(cname, y_ext[1 : w_out + 1], y)
            changed = True
            continue

        # Associative case mod 2^W: $add(X, $add(B, cin)) -> $add({cin, X}, {cin, B})[W:1]
        for x_bits, sub_bits in ((a, b), (b, a)):
            sub_trim = sub_bits[:w_out]
            inner_name = add_by_y.get(tuple(sub_trim))
            if not inner_name or inner_name == cname or inner_name not in mod["cells"]:
                continue
            inner = mod["cells"][inner_name]
            if inner.get("type") != "$add" or not _is_unsigned(inner):
                continue
            sub_m = _match_cin_add(inner)
            if sub_m is None:
                continue
            b_inner, cin_bit = sub_m
            if len(inner["connections"]["Y"]) != w_out:
                continue
            if any(bit in tainted for bit in list(x_bits) + b_inner + [cin_bit]):
                continue
            a_ext = [cin_bit] + _pad_unsigned(list(x_bits), w_out)
            b_ext = [cin_bit] + _pad_unsigned(b_inner, w_out)
            y_ext = [pb.new_bit() for _ in range(w_out + 1)]
            mod["cells"][f"$cadd_{next(pb.ids)}"] = {
                "hide_name": 1,
                "type": "$add",
                "parameters": {
                    "A_SIGNED": 0, "B_SIGNED": 0,
                    "A_WIDTH": w_out + 1, "B_WIDTH": w_out + 1, "Y_WIDTH": w_out + 1,
                },
                "attributes": {},
                "port_directions": {"A": "input", "B": "input", "Y": "output"},
                "connections": {"A": a_ext, "B": b_ext, "Y": y_ext},
            }
            pb.assign_bus(cname, y_ext[1 : w_out + 1], y)
            changed = True
            break
    return changed


def _local_ablation_flags() -> set[str]:
    """Optional comma-separated ablation switches via OPTI_LOCAL_ABLATION."""
    raw = os.environ.get("OPTI_LOCAL_ABLATION", "")
    return {tok.strip().lower() for tok in raw.split(",") if tok.strip()}


def apply_pipeline_preadd_retiming(doc: dict[str, Any], top: str) -> bool:
    """Move operand additions ahead of pure pipeline registers (pre-add retiming).

    For a pipelined stage `{c, s} <= (A + B) + cin` (or `cin + (A + B)`) where
    A and B each come from an equal-depth chain of plain/reset/enabled delay
    registers, compute `P = A + B` at the *source* side of the chain and
    pipeline the (W+1)-bit P instead of the two W-bit operands.  Supports
    zero-reset `$dff`, `$adff`, `$sdff`, `$dffe`, `$adffe`, `$sdffe`, and
    `$sdffce` chains with identical clock/enable/reset controls and exclusive
    fanout.
    """
    mod = doc["modules"][top]
    cells = mod["cells"]

    def _out_bits(cell: dict[str, Any]) -> list[int]:
        dirs = cell.get("port_directions", {})
        out: list[int] = []
        for port, bits in cell["connections"].items():
            if dirs.get(port) == "output":
                out.extend(b for b in bits if isinstance(b, int))
        return out

    driver: dict[int, str] = {}
    for cname, cell in cells.items():
        for bit in _out_bits(cell):
            driver[bit] = cname
    uses: dict[int, int] = {}
    for cell in cells.values():
        dirs = cell.get("port_directions", {})
        for port, bits in cell["connections"].items():
            if dirs.get(port) != "output":
                for bit in bits:
                    if isinstance(bit, int):
                        uses[bit] = uses.get(bit, 0) + 1
    for pinfo in mod.get("ports", {}).values():
        if pinfo["direction"] == "output":
            for bit in pinfo["bits"]:
                if isinstance(bit, int):
                    uses[bit] = uses.get(bit, 0) + 1

    reg_types = ("$dff", "$adff", "$sdff", "$dffe", "$adffe", "$sdffe", "$sdffce")

    def _is_zero_reset_val(val: Any) -> bool:
        if val is None:
            return True
        if isinstance(val, str):
            return all(ch == "0" for ch in val)
        return int(val) == 0

    def _chain_from(qbits: list[Any]):
        """Return (register_cells_operand_to_source, base_bits) or None."""
        if not qbits or any(not isinstance(b, int) for b in qbits):
            return None
        w = len(qbits)
        chain: list[str] = []
        cur = list(qbits)
        while True:
            dname = driver.get(cur[0])
            if dname is None:
                return None
            rc = cells[dname]
            if rc["type"] not in reg_types or list(rc["connections"].get("Q", [])) != cur:
                return None
            if len(cur) != w:
                return None
            chain.append(dname)
            d_bits = rc["connections"].get("D", [])
            if len(d_bits) != w:
                return None
            prev_name = driver.get(d_bits[0]) if isinstance(d_bits[0], int) else None
            if (
                prev_name is not None
                and prev_name in cells
                and cells[prev_name]["type"] in reg_types
                and list(cells[prev_name]["connections"].get("Q", [])) == list(d_bits)
            ):
                if any(uses.get(b, 0) != 1 for b in cur):
                    return None
                cur = list(d_bits)
                continue
            if any(uses.get(b, 0) != 1 for b in cur):
                return None
            return chain, list(d_bits)

    candidates = []
    for an, ac in list(cells.items()):
        if ac["type"] != "$add" or not _is_unsigned(ac):
            continue
        y = ac["connections"]["Y"]
        if any(not isinstance(bb, int) for bb in y):
            continue
        matched_side = None
        for inner_port, cin_port in (("A", "B"), ("B", "A")):
            inner_bits = ac["connections"][inner_port]
            cin_bits = ac["connections"][cin_port]
            if len(cin_bits) != 1 or any(not isinstance(bb, int) for bb in inner_bits + cin_bits):
                continue
            if len(inner_bits) != len(y) or len(inner_bits) < 6:
                continue
            inner_name = driver.get(inner_bits[0])
            if inner_name is None or inner_name == an or inner_name not in cells:
                continue
            ic = cells[inner_name]
            if ic["type"] != "$add" or not _is_unsigned(ic):
                continue
            if list(ic["connections"]["Y"]) != list(inner_bits):
                continue
            if any(uses.get(bb, 0) != 1 for bb in inner_bits):
                continue
            ia, ib = ic["connections"]["A"], ic["connections"]["B"]
            if len(ia) != len(ib) or len(ia) != len(inner_bits) - 1:
                continue
            matched_side = (inner_port, inner_name, ic, ia, ib)
            break
        if matched_side is not None:
            candidates.append((an, ac, *matched_side))

    if not candidates:
        return False

    new_bits = count(_max_bit_id(mod) + 1)
    new_ids = count(len(cells) + 1)

    def _fresh(prefix: str) -> str:
        while True:
            name = f"${prefix}_{next(new_ids)}"
            if name not in cells:
                return name

    changed = False
    used_inner: set[str] = set()
    used_regs: set[str] = set()
    ctrl_params = (
        "CLK_POLARITY", "EN_POLARITY",
        "ARST_POLARITY", "ARST_VALUE",
        "SRST_POLARITY", "SRST_VALUE",
    )
    ctrl_ports = ("CLK", "EN", "ARST", "SRST")

    for an, ac, inner_port, inner_name, ic, ia, ib in candidates:
        if an not in cells or inner_name not in cells or inner_name in used_inner:
            continue
        ca = _chain_from(ia)
        cb = _chain_from(ib)
        if not ca or not cb:
            continue
        chain_a, base_a = ca
        chain_b, base_b = cb
        if len(chain_a) != len(chain_b) or not set(chain_a).isdisjoint(chain_b):
            continue
        if any(r in used_regs for r in chain_a + chain_b):
            continue
        ref = cells[chain_a[0]]
        ref_type = ref["type"]
        ok = True
        for rn in chain_a + chain_b:
            rc = cells[rn]
            if rc["type"] != ref_type:
                ok = False
                break
            for p in ctrl_params:
                if rc.get("parameters", {}).get(p) != ref.get("parameters", {}).get(p):
                    ok = False
                    break
            if not ok:
                break
            for p in ctrl_ports:
                if rc["connections"].get(p) != ref["connections"].get(p):
                    ok = False
                    break
            if not ok:
                break
        if not ok:
            continue
        if "ARST_VALUE" in ref.get("parameters", {}) and not _is_zero_reset_val(ref["parameters"]["ARST_VALUE"]):
            continue
        if "SRST_VALUE" in ref.get("parameters", {}) and not _is_zero_reset_val(ref["parameters"]["SRST_VALUE"]):
            continue

        w = len(ia)
        d = len(chain_a)

        # Pre-adder at the source side of the operand pipeline.
        pre_y = [next(new_bits) for _ in range(w + 1)]
        pre_name = _fresh("preadd")
        cells[pre_name] = {
            "hide_name": 1,
            "type": "$add",
            "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": w, "B_WIDTH": w, "Y_WIDTH": w + 1},
            "attributes": {},
            "port_directions": {"A": "input", "B": "input", "Y": "output"},
            "connections": {"A": list(base_a), "B": list(base_b), "Y": pre_y},
        }
        # Pipeline the narrower (W+1)-bit pre-sum.
        prev_q = pre_y
        for k in range(d):
            rc = cells[chain_a[k]]
            q = [next(new_bits) for _ in range(w + 1)]
            rn = _fresh("prereg")
            params = dict(rc.get("parameters", {}))
            params["WIDTH"] = w + 1
            if "ARST_VALUE" in params:
                params["ARST_VALUE"] = "0" * (w + 1)
            if "SRST_VALUE" in params:
                params["SRST_VALUE"] = "0" * (w + 1)
            conns = {"CLK": list(rc["connections"]["CLK"]), "D": list(prev_q), "Q": q}
            dirs = {"CLK": "input", "D": "input", "Q": "output"}
            for cp in ("EN", "ARST", "SRST"):
                if cp in rc["connections"]:
                    conns[cp] = list(rc["connections"][cp])
                    dirs[cp] = "input"
            cells[rn] = {
                "hide_name": 1,
                "type": rc["type"],
                "parameters": params,
                "attributes": {},
                "port_directions": dirs,
                "connections": conns,
            }
            used_regs.add(chain_a[k])
            used_regs.add(chain_b[k])
            prev_q = q

        # Late stage now only adds the 1-bit carry to the wide pre-sum.
        ac["connections"][inner_port] = list(prev_q)
        ac["parameters"][f"{inner_port}_WIDTH"] = w + 1

        del cells[inner_name]
        used_inner.add(inner_name)
        for rn in chain_a + chain_b:
            if rn in cells:
                del cells[rn]
        changed = True
    return changed


_SINK_PLAIN_TYPES = ("$dff", "$adff", "$sdff")
_SINK_ENABLED_TYPES = ("$dffe", "$adffe", "$sdffe")
_SINK_PLAIN_TO_ENABLED = {"$dff": "$dffe", "$adff": "$adffe", "$sdff": "$sdffe"}
_SINK_ENABLED_TO_PLAIN = {"$dffe": "$dff", "$adffe": "$adff", "$sdffe": "$sdff"}


def _reg_param_int(cell: dict[str, Any], name: str, default: int = 0) -> int:
    """Read a Yosys binary-encoded register parameter as an integer."""
    raw = cell.get("parameters", {}).get(name)
    if raw is None:
        return default
    if isinstance(raw, int):
        return raw
    try:
        return int(str(raw), 2)
    except (TypeError, ValueError):
        return default


def _reg_zero_reset(cell: dict[str, Any]) -> bool:
    """True when the register has no reset or a reset value made only of zero bits."""
    params = cell.get("parameters", {})
    for key in ("ARST_VALUE", "SRST_VALUE"):
        raw = params.get(key)
        if raw is None:
            continue
        if isinstance(raw, str):
            if any(ch != "0" for ch in raw):
                return False
        elif int(raw) != 0:
            return False
    return True


def _reg_same_controls(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Compare clock/reset polarity and nets with numeric parameter normalization."""
    for pname in ("CLK_POLARITY", "ARST_POLARITY", "SRST_POLARITY"):
        if _reg_param_int(a, pname) != _reg_param_int(b, pname):
            return False
    for port in ("CLK", "ARST", "SRST"):
        pa = a.get("connections", {}).get(port)
        pb = b.get("connections", {}).get(port)
        if (pa is None) != (pb is None):
            return False
        if pa is not None and list(pa) != list(pb):
            return False
    return True


def apply_pipeline_enable_sink(doc: dict[str, Any], top: str, debug: bool = False) -> bool:
    """Sink an enabled zero-reset pipeline's enables to the final stage.

    For a K >= 2 stage zero-reset pipeline whose 1-bit enable shift chain
    `e_0 -> e_1 -> ... -> e_{K-1}` drives enabled registers (`$dffe/$adffe/
    $sdffe`) at every stage: if every enabled register of stage s < K-1 either
      A) has its Q bits feeding only a pure zero-reset delay-register chain of
         exactly K-1-s stages (no intermediate tap), or
      B) has its Q bits reaching (through combinational cells only) nothing but
         the D ports of stage s+1 enabled registers,
    then all early-stage enables are stripped and `e_{K-1}` is applied to the
    final register of each condition-A delay chain.  The transformed pipeline
    is cycle-equivalent to the original for every reachable input sequence.
    """
    mod = doc["modules"][top]
    cells = mod.get("cells", {})

    def _width(cell: dict[str, Any]) -> int:
        w = cell.get("connections", {}).get("Q", [])
        return len(w)

    drivers: dict[int, list[tuple[str, str, int]]] = {}
    consumers: dict[int, list[tuple[str, str, int]]] = {}
    for cname, cell in cells.items():
        dirs = cell.get("port_directions", {})
        for port, bits in cell.get("connections", {}).items():
            is_out = dirs.get(port) == "output"
            for idx, bit in enumerate(bits):
                if not isinstance(bit, int):
                    continue
                if is_out:
                    drivers.setdefault(bit, []).append((cname, port, idx))
                else:
                    consumers.setdefault(bit, []).append((cname, port, idx))
    top_outputs: set[int] = set()
    input_bits: set[int] = set()
    for pinfo in mod.get("ports", {}).values():
        for bit in pinfo.get("bits", []):
            if isinstance(bit, int):
                if pinfo.get("direction") == "output":
                    top_outputs.add(bit)
                else:
                    input_bits.add(bit)

    def _q_bits(cell: dict[str, Any]) -> list[Any]:
        return list(cell.get("connections", {}).get("Q", []))

    def _d_bits(cell: dict[str, Any]) -> list[Any]:
        return list(cell.get("connections", {}).get("D", []))

    def _follow_delay_chain(qbit: int, length: int, ref: dict[str, Any]):
        """Follow `length` pure zero-reset delay registers holding one Q lane."""
        chain: list[tuple[str, int]] = []
        cur: Any = qbit
        for _ in range(length):
            if not isinstance(cur, int):
                return None
            cons = consumers.get(cur, [])
            if len(cons) != 1 or cur in top_outputs:
                return None
            cname, port, idx = cons[0]
            dcell = cells.get(cname)
            if dcell is None or port != "D":
                return None
            if dcell.get("type") not in _SINK_PLAIN_TYPES:
                return None
            if not _reg_zero_reset(dcell) or not _reg_same_controls(dcell, ref):
                return None
            dbits = _d_bits(dcell)
            qbits = _q_bits(dcell)
            if idx >= len(dbits) or idx >= len(qbits):
                return None
            chain.append((cname, idx))
            cur = qbits[idx]
        return chain

    def _cone_ok(qbit: int, next_group: set[str]) -> bool:
        """Check every fanout endpoint of qbit is the D of a next-stage enabled reg."""
        stack: list[Any] = [qbit]
        seen_bits: set[int] = set()
        seen_cells: set[str] = set()
        while stack:
            b = stack.pop()
            if not isinstance(b, int) or b in seen_bits:
                continue
            seen_bits.add(b)
            for cname, port, _idx in consumers.get(b, []):
                cell = cells.get(cname)
                if cell is None:
                    return False
                ctype = cell.get("type", "")
                if ctype in _SINK_ENABLED_TYPES:
                    if cname in next_group and port == "D":
                        continue
                    return False
                if ctype in _SINK_PLAIN_TYPES or not ctype.startswith("$") or SEQ_CELL_RE.fullmatch(ctype):
                    return False
                if cname in seen_cells:
                    continue
                seen_cells.add(cname)
                dirs = cell.get("port_directions", {})
                for outp, obits in cell.get("connections", {}).items():
                    if dirs.get(outp) == "output":
                        stack.extend(obits)
        return True

    # Identify all 1-bit plain zero-reset shift-register chains
    plain1: dict[str, dict[str, Any]] = {}
    for cname, cell in cells.items():
        if cell.get("type") not in _SINK_PLAIN_TYPES:
            continue
        if _width(cell) != 1 or not _reg_zero_reset(cell):
            continue
        d = _d_bits(cell)
        q = _q_bits(cell)
        if len(d) == 1 and len(q) == 1 and isinstance(d[0], int) and isinstance(q[0], int):
            plain1[cname] = cell
    d_to_reg = {cells[c]["connections"]["D"][0]: c for c in plain1}
    q_driven = {cells[c]["connections"]["D"][0] for c in plain1}
    starts = [c for c in plain1 if cells[c]["connections"]["D"][0] not in
              {cells[o]["connections"]["Q"][0] for o in plain1}]
    starts.sort()

    # Try each candidate shift chain; return True on the first valid pipeline.
    for start in starts:
        chain = [start]
        seen = {start}
        while True:
            q = cells[chain[-1]]["connections"]["Q"][0]
            nxt = d_to_reg.get(q)
            if nxt is None or nxt in seen:
                break
            seen.add(nxt)
            chain.append(nxt)
        if len(chain) < 2:
            continue
        level_of: dict[int, int] = {}
        level_of[cells[chain[0]]["connections"]["D"][0]] = 0
        for i, rn in enumerate(chain):
            level_of[cells[rn]["connections"]["Q"][0]] = i + 1
        groups: dict[int, list[str]] = {}
        for cname, cell in cells.items():
            if cell.get("type") not in _SINK_ENABLED_TYPES:
                continue
            en = cell.get("connections", {}).get("EN", [])
            if len(en) != 1 or not isinstance(en[0], int) or en[0] not in level_of:
                continue
            lv = level_of[en[0]]
            groups.setdefault(lv, []).append(cname)
        if not groups:
            continue
        max_lv = max(groups)
        if max_lv < 1 or any(lv not in groups for lv in range(max_lv + 1)):
            if debug:
                print(f"[sink-debug] chain={chain} levels={sorted(groups)} non-contiguous")
            continue
        k_depth = max_lv + 1

        ok = True
        last_req: dict[str, set[int]] = {}
        delay_members: set[str] = set()
        for s in range(k_depth - 1):
            next_group = set(groups.get(s + 1, []))
            length = k_depth - 1 - s
            for cname in groups.get(s, []):
                cell = cells[cname]
                qbits = _q_bits(cell)
                for idx, qb in enumerate(qbits):
                    if not isinstance(qb, int):
                        ok = False
                        break
                    dchain = _follow_delay_chain(qb, length, cell)
                    if dchain is not None:
                        delay_members.update(nm for nm, _idx in dchain)
                        last_name, last_idx = dchain[-1]
                        last_req.setdefault(last_name, set()).add(last_idx)
                        continue
                    if _cone_ok(qb, next_group):
                        continue
                    ok = False
                    if debug:
                        print(
                            f"[sink-debug] chain_ok=False stage={s} cell={cname} bit={idx} "
                            f"q={qb} len={length} type={cell.get('type')}"
                        )
                    break
                if not ok:
                    break
            if not ok:
                break
        if not ok:
            continue
        for dcname, lanes in last_req.items():
            dcell = cells.get(dcname)
            if dcell is None or dcell.get("type") not in _SINK_PLAIN_TO_ENABLED:
                ok = False
                break
            if len(_q_bits(dcell)) != len(lanes):
                ok = False
                if debug:
                    print(f"[sink-debug] delay reg {dcname} partial lanes {sorted(lanes)}")
                break
        if not ok:
            continue

        # Chain entry i produces enable level i+1; the final stage uses level
        # K-1, which is the Q of chain[K-2] (the possible extra output-valid
        # shift register at level K is intentionally left untouched).
        e_last = cells[chain[k_depth - 2]]["connections"]["Q"][0]
        for s in range(k_depth - 1):
            for cname in groups.get(s, []):
                cell = cells[cname]
                plain = _SINK_ENABLED_TO_PLAIN.get(cell.get("type", ""))
                if plain is None:
                    ok = False
                    break
                cell["type"] = plain
                cell.get("connections", {}).pop("EN", None)
                cell.get("port_directions", {}).pop("EN", None)
                cell.get("parameters", {}).pop("EN_POLARITY", None)
            if not ok:
                break
        if not ok:
            # Restore is impossible after partial mutation; validate before
            # mutating would be cleaner, so this branch should never trigger.
            return False
        for dcname in last_req:
            cell = cells[dcname]
            en_type = _SINK_PLAIN_TO_ENABLED[cell["type"]]
            cell["type"] = en_type
            cell.setdefault("connections", {})["EN"] = [e_last]
            cell.setdefault("port_directions", {})["EN"] = "input"
            cell.setdefault("parameters", {})["EN_POLARITY"] = "0" * 31 + "1"
        # Rename the rewritten pipeline registers (and every register of the
        # condition-A delay chains) so name-based sequential equivalence proofs
        # do not assert that their *changed* state functions are equal.  The
        # rename is a pure naming change; outputs still match by port name and
        # Yosys equiv_induct then closes the unbounded output-equivalence proof.
        touched_bits: set[int] = set()
        for s in range(k_depth - 1):
            for cname in groups.get(s, []):
                for bit in _q_bits(cells[cname]):
                    if isinstance(bit, int):
                        touched_bits.add(bit)
        for dcname in set(last_req) | delay_members:
            for bit in _q_bits(cells[dcname]):
                if isinstance(bit, int):
                    touched_bits.add(bit)
        netnames = mod.get("netnames", {})
        port_names = set(mod.get("ports", {}).keys())
        used_names = set(netnames.keys())
        for key in sorted(list(netnames.keys())):
            if key in port_names:
                continue
            info = netnames.get(key)
            if not info or not any(
                isinstance(bit, int) and bit in touched_bits for bit in info.get("bits", [])
            ):
                continue
            base = re.sub(r"[^A-Za-z0-9_]", "_", key).strip("_") or "reg"
            fresh = f"{base}_v10sunk"
            while fresh in used_names:
                fresh += "_"
            used_names.add(fresh)
            netnames[fresh] = netnames.pop(key)
        if debug:
            print(
                f"[sink-debug] applied K={k_depth} chain={chain[:k_depth]} "
                f"early_groups={ {s: len(groups[s]) for s in range(k_depth - 1)} } "
                f"delay_last={sorted(last_req)}"
            )
        return True
    return False


def _collect_cmp_sub_matches(
    mod: dict[str, Any],
) -> tuple[
    dict[tuple[tuple[Any, ...], tuple[Any, ...]], list[tuple[str, dict[str, Any]]]],
    list[tuple[str, dict[str, Any], tuple[tuple[Any, ...], tuple[Any, ...]], str, int]],
]:
    tainted = _tainted_bits(mod)
    subs: dict[tuple[tuple[Any, ...], tuple[Any, ...]], list[tuple[str, dict[str, Any]]]] = {}
    for cname, cell in list(mod["cells"].items()):
        if cell["type"] != "$sub" or not _is_unsigned(cell):
            continue
        a, b = cell["connections"]["A"], cell["connections"]["B"]
        if any(bit in tainted for bit in a + b):
            continue
        key = (tuple(_trim_unsigned(a)), tuple(_trim_unsigned(b)))
        subs.setdefault(key, []).append((cname, cell))

    matched = []
    for cname, cell in list(mod["cells"].items()):
        if cell["type"] not in ("$lt", "$gt", "$le", "$ge") or not _is_unsigned(cell):
            continue
        ca, cb_in = cell["connections"]["A"], cell["connections"]["B"]
        if any(bit in tainted for bit in ca + cb_in):
            continue
        pa, pb_in = tuple(_trim_unsigned(ca)), tuple(_trim_unsigned(cb_in))
        if (pb_in, pa) in subs:
            inv = {"lt": "gt", "gt": "lt", "le": "ge", "ge": "le"}[cell["type"][1:]]
            w = max(len(pa), len(pb_in))
            matched.append((cname, cell, (pb_in, pa), inv, w))
        elif (pa, pb_in) in subs:
            w = max(len(pa), len(pb_in))
            matched.append((cname, cell, (pa, pb_in), cell["type"][1:], w))
    return subs, matched


def apply_cmp_sub_fusion(doc: dict[str, Any], top: str, mode: str = "hybrid") -> bool:
    """Fuse unsigned compare + subtract pairs into borrow-subtractors (hybrid or all-Sklansky)."""
    mod = doc["modules"][top]
    subs, matched = _collect_cmp_sub_matches(mod)

    # Even a single unsigned compare+subtract pair is worth fusing.  The two
    # RTLIL rules ("hybrid-cmp-sub" and "cmp-sub-all-sklansky") still exercise
    # both the hybrid and the all-Sklansky variant when len(matched) == 1.
    if not matched:
        return False
    pb = PrefixBuilder(mod)

    for idx, (cname, cell, key, cmp_mode, w) in enumerate(matched):
        if key not in subs:
            continue
        cy = cell["connections"]["Y"]
        a_sub = _pad_unsigned(list(key[0]), w)
        b_sub = _pad_unsigned(list(key[1]), w)
        prefix_kind = ""
        if mode == "all_sklansky" or (mode == "hybrid" and idx % 2 == 1):
            prefix_kind = "sklansky"
        elif mode == "all_bk" or (mode == "hybrid-bk" and idx % 2 == 1):
            prefix_kind = "bk"
        elif mode == "all_ks" or (mode == "hybrid-ks" and idx % 2 == 1):
            prefix_kind = "ks"
        elif isinstance(mode, str) and mode.startswith("prefix-"):
            # Ablation knob: the first N matched pairs use Sklansky, the rest
            # keep the shared ripple subtractor form.
            k = int(mode.split("-", 1)[1])
            prefix_kind = "sklansky" if idx < k else ""
        elif isinstance(mode, str) and mode.startswith("drop-"):
            # Ablation knob: prefix every matched pair except the one at index N.
            j = int(mode.split("-", 1)[1])
            prefix_kind = "" if idx == j else "sklansky"
        use_skl = bool(prefix_kind)
        if not use_skl:
            dy = [pb.new_bit() for _ in range(w + 1)]
            mod["cells"][f"$hyb_sub_{next(pb.ids)}"] = {
                "hide_name": 1,
                "type": "$sub",
                "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": w + 1, "B_WIDTH": w + 1, "Y_WIDTH": w + 1},
                "attributes": {},
                "port_directions": {"A": "input", "B": "input", "Y": "output"},
                "connections": {"A": a_sub + ["0"], "B": b_sub + ["0"], "Y": dy},
            }
            borrow = dy[w]
            ge_bit = pb.NOT(borrow)
            if cmp_mode in ("gt", "le"):
                neq = pb.new_bit()
                mod["cells"][f"$hyb_neq_{next(pb.ids)}"] = {
                    "hide_name": 1,
                    "type": "$ne",
                    "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": w, "B_WIDTH": w, "Y_WIDTH": 1},
                    "attributes": {},
                    "port_directions": {"A": "input", "B": "input", "Y": "output"},
                    "connections": {"A": a_sub, "B": b_sub, "Y": [neq]},
                }
                gt_bit = pb.AND(ge_bit, neq)
            else:
                gt_bit = ge_bit
            diff = dy[:w]
        else:
            not_b = [pb.NOT(bit) for bit in b_sub]
            p0 = [pb.XOR(a_sub[i], not_b[i]) for i in range(w)]
            g0 = [pb.AND(a_sub[i], not_b[i]) for i in range(w)]
            if prefix_kind == "bk":
                g_zero, p_zero = pb.brent_kung_gp(g0, p0)
            elif prefix_kind == "ks":
                g_zero, p_zero = pb.kogge_stone_gp(g0, p0)
            else:
                g_zero, p_zero = pb.sklansky_gp(g0, p0)
            gt_bit = g_zero[w - 1]
            ge_bit = pb.OR(g_zero[w - 1], p_zero[w - 1])
            diff = [pb.XOR(p0[i], "1" if i == 0 else pb.OR(g_zero[i - 1], p_zero[i - 1])) for i in range(w)]

        cmp_bit = {"gt": gt_bit, "le": pb.NOT(gt_bit), "ge": ge_bit, "lt": pb.NOT(ge_bit)}[cmp_mode]
        pb.assign_bus(cname, [cmp_bit] + ["0"] * (len(cy) - 1), cy)
        for sname, sc in subs.pop(key, []):
            sy = sc["connections"]["Y"]
            pb.assign_bus(sname, [diff[i] if i < w else pb.NOT(ge_bit) for i in range(len(sy))], sy)
    return True


def apply_abs_diff_add_share(doc: dict[str, Any], top: str) -> bool:
    """Share one extended subtractor across $sub(A,B)+$sub(B,A) and comparators.

    diff = {0,A} - {0,B} (W+1 bits) gives both the primary difference and the
    borrow bit diff[W] = (A < B).  The reverse subtractor becomes -diff via
    $neg, and optional $gt/$lt/$ge/$le cells are rebuilt from borrow plus a
    nonzero flag instead of duplicating wide comparators.
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)

    sub_groups: dict[tuple[tuple[Any, ...], tuple[Any, ...]], list[tuple[str, dict[str, Any]]]] = {}
    for cname, cell in list(mod.get("cells", {}).items()):
        if cell.get("type") != "$sub" or not _is_unsigned(cell):
            continue
        a, b = cell["connections"]["A"], cell["connections"]["B"]
        if any(bit in tainted for bit in a + b):
            continue
        at, bt = tuple(_trim_unsigned(a)), tuple(_trim_unsigned(b))
        if at == bt or max(len(at), len(bt)) < 6:
            continue
        sub_groups.setdefault((at, bt), []).append((cname, cell))

    cmp_entries: list[tuple[str, dict[str, Any], tuple[Any, ...], tuple[Any, ...]]] = []
    for cname, cell in list(mod.get("cells", {}).items()):
        if cell.get("type") not in ("$gt", "$lt", "$ge", "$le") or not _is_unsigned(cell):
            continue
        a, b = cell["connections"]["A"], cell["connections"]["B"]
        if any(bit in tainted for bit in a + b):
            continue
        cmp_entries.append((cname, cell, tuple(_trim_unsigned(a)), tuple(_trim_unsigned(b))))

    keys = [k for k in sub_groups if (k[1], k[0]) in sub_groups]
    keys.sort(key=str)
    seen: set[frozenset] = set()
    pb = PrefixBuilder(mod)
    changed = False

    for a_key, b_key in keys:
        # Process each unordered operand pair once, with a deterministic orientation.
        if str((a_key, b_key)) > str((b_key, a_key)):
            continue
        pair_id = frozenset((a_key, b_key))
        if pair_id in seen:
            continue
        seen.add(pair_id)
        cells_ab = sub_groups.get((a_key, b_key), [])
        cells_ba = sub_groups.get((b_key, a_key), [])
        if not cells_ab or not cells_ba:
            continue
        w = max(len(a_key), len(b_key))
        a_ext = _pad_unsigned(list(a_key), w) + ["0"]
        b_ext = _pad_unsigned(list(b_key), w) + ["0"]
        diff_bits = [pb.new_bit() for _ in range(w + 1)]
        mod["cells"][f"$abd_diff_{next(pb.ids)}"] = {
            "hide_name": 1,
            "type": "$sub",
            "parameters": {
                "A_SIGNED": 0, "B_SIGNED": 0,
                "A_WIDTH": w + 1, "B_WIDTH": w + 1, "Y_WIDTH": w + 1,
            },
            "attributes": {},
            "port_directions": {"A": "input", "B": "input", "Y": "output"},
            "connections": {"A": a_ext, "B": b_ext, "Y": diff_bits},
        }
        for cname, sc in cells_ab:
            sy = sc["connections"]["Y"]
            vals = [diff_bits[i] if i <= w else diff_bits[w] for i in range(len(sy))]
            pb.assign_bus(cname, vals, sy)
        neg_bits = [pb.new_bit() for _ in range(w + 1)]
        mod["cells"][f"$abd_neg_{next(pb.ids)}"] = {
            "hide_name": 1,
            "type": "$neg",
            "parameters": {"A_SIGNED": 0, "A_WIDTH": w + 1, "Y_WIDTH": w + 1},
            "attributes": {},
            "port_directions": {"A": "input", "Y": "output"},
            "connections": {"A": diff_bits, "Y": neg_bits},
        }
        for cname, sc in cells_ba:
            sy = sc["connections"]["Y"]
            vals = [neg_bits[i] if i <= w else neg_bits[w] for i in range(len(sy))]
            pb.assign_bus(cname, vals, sy)

        borrow = diff_bits[w]
        not_borrow = pb.NOT(borrow)
        cache: dict[str, Any] = {"borrow": borrow, "not_borrow": not_borrow}

        def _nonzero() -> Any:
            if "nz" not in cache:
                nz = pb.new_bit()
                mod["cells"][f"$abd_nz_{next(pb.ids)}"] = {
                    "hide_name": 1,
                    "type": "$reduce_or",
                    "parameters": {"A_SIGNED": 0, "A_WIDTH": w, "Y_WIDTH": 1},
                    "attributes": {},
                    "port_directions": {"A": "input", "Y": "output"},
                    "connections": {"A": diff_bits[:w], "Y": [nz]},
                }
                cache["nz"] = nz
            return cache["nz"]

        def _gt() -> Any:
            if "gt" not in cache:
                cache["gt"] = pb.AND(not_borrow, _nonzero())
            return cache["gt"]

        def _le() -> Any:
            if "le" not in cache:
                cache["le"] = pb.OR(borrow, pb.NOT(_nonzero()))
            return cache["le"]

        for cname, cc, ca_key, cb_key in cmp_entries:
            if (ca_key, cb_key) == (a_key, b_key):
                swapped = False
            elif (ca_key, cb_key) == (b_key, a_key):
                swapped = True
            else:
                continue
            kind = cc["type"][1:]
            if not swapped:
                if kind == "gt":
                    bit = _gt()
                elif kind == "lt":
                    bit = borrow
                elif kind == "ge":
                    bit = not_borrow
                else:
                    bit = _le()
            else:
                if kind == "gt":
                    bit = borrow
                elif kind == "lt":
                    bit = _gt()
                elif kind == "ge":
                    bit = _le()
                else:
                    bit = not_borrow
            cy = cc["connections"]["Y"]
            pb.assign_bus(cname, [bit] + ["0"] * (len(cy) - 1), cy)
        changed = True
    return changed


def apply_sklansky_arithmetic(
    doc: dict[str, Any], top: str, tree: str = "sklansky", skip_inc: bool = False
) -> bool:
    """Replace wide unsigned $add/$sub and 1-bit incrementers with prefix trees.

    tree: "sklansky" (minimum depth, high fanout), "bk" (Brent-Kung, max fanout
    2, 2*log depth) or "ks" (Kogge-Stone, max fanout 2, log depth).
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    pb = PrefixBuilder(mod)
    if tree == "bk":
        add_tree = pb.add_bk
    elif tree == "ks":
        add_tree = pb.add_ks
    else:
        add_tree = pb.add

    # Map output bit-tuple -> (cname, cell) for cascaded (A+B)+cin fusion
    add_drivers: dict[tuple[Any, ...], tuple[str, dict[str, Any]]] = {}
    for cname, cell in list(mod["cells"].items()):
        if cell["type"] == "$add" and _is_unsigned(cell):
            add_drivers[tuple(cell["connections"]["Y"])] = (cname, cell)

    changed = False
    for cname, cell in list(mod["cells"].items()):
        if cname not in mod["cells"]:
            continue
        if cell["type"] != "$add" or not _is_unsigned(cell):
            continue
        a, b, y = cell["connections"]["A"], cell["connections"]["B"], cell["connections"]["Y"]
        if len(y) < 6:
            continue
        # Detect 1-bit incrementer: A + cin (where non-zero bits of B <= 1).
        # The prefix AND tree depends only on the wide operand A, so we only
        # require A to be 2-state untainted; the late-arriving 1-bit cin is
        # gated only at the final XOR stage (verified downstream by equiv check).
        b_nonzero = [i for i, bit in enumerate(b) if bit != "0"]
        a_nonzero = [i for i, bit in enumerate(a) if bit != "0"]
        inc_a = len(b_nonzero) == 1 and b_nonzero[0] == 0 and len(a_nonzero) >= 6
        inc_b = len(a_nonzero) == 1 and a_nonzero[0] == 0 and len(b_nonzero) >= 6
        if skip_inc and (inc_a or inc_b):
            # Two-operand-only mode: leave lightweight 1-bit incrementers and
            # late carry-in stages untouched.
            continue
        if inc_a:
            if not any(bit in tainted for bit in a):
                sums, _, _ = add_tree(a, ["0"] * len(y), cin=b[0], out_width=len(y))
                pb.assign_bus(cname, sums, y)
                changed = True
            continue
        if inc_b:
            if not any(bit in tainted for bit in b):
                sums, _, _ = add_tree(b, ["0"] * len(y), cin=a[0], out_width=len(y))
                pb.assign_bus(cname, sums, y)
                changed = True
            continue
        if any(bit in tainted for bit in a + b):
            continue
        # Detect cascaded adder: (x + y) + cin
        if not skip_inc and len(b_nonzero) == 1 and b_nonzero[0] == 0:
            a_trim = tuple(a)
            if a_trim in add_drivers and add_drivers[a_trim][0] != cname:
                p_name, p_cell = add_drivers[a_trim]
                pa, pb_in = p_cell["connections"]["A"], p_cell["connections"]["B"]
                if not any(bit in tainted for bit in pa + pb_in):
                    sums, _, _ = add_tree(pa, pb_in, cin=b[0], out_width=len(y))
                    pb.assign_bus(cname, sums, y)
                    changed = True
                    continue
        # Replace wide unsigned ripple adders (8+ bits)
        if len(y) >= 8 and len(a_nonzero) >= 6 and len(b_nonzero) >= 6:
            sums, _, _ = add_tree(a, b, cin="0", out_width=len(y))
            pb.assign_bus(cname, sums, y)
            changed = True
    return changed


def partition_2state_subcircuit(
    doc: dict[str, Any],
    top: str,
    submod_name: str,
    initial_tainted: set[int] | None = None,
) -> bool:
    """Extract pure 2-state combinational cells into `<submod_name>` leaving X/Z & FFs untouched.

    `initial_tainted` lets callers mark additional bit IDs (e.g. bits lifted
    from explicit source x/z literals) as the roots of the protected X cone.
    """
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod, initial_tainted)
    core_cells: dict[str, dict[str, Any]] = {}
    outer_cells: dict[str, dict[str, Any]] = {}
    for cname, cell in mod.get("cells", {}).items():
        if SEQ_CELL_RE.fullmatch(cell["type"]):
            outer_cells[cname] = cell
            continue
        all_bits: list[Any] = []
        for bits in cell.get("connections", {}).values():
            all_bits.extend(bits)
        has_xz = any(b in ("x", "z") or b in tainted for b in all_bits)
        has_xz_param = any(
            isinstance(v, str) and any(ch in v.lower() for ch in ("x", "z"))
            for v in cell.get("parameters", {}).values()
        )
        if has_xz or has_xz_param:
            outer_cells[cname] = cell
        else:
            core_cells[cname] = cell

    if len(core_cells) < 3:
        return False

    core_in: set[int] = set()
    core_out: set[int] = set()
    for cell in core_cells.values():
        dirs = cell.get("port_directions", {})
        for port, bits in cell.get("connections", {}).items():
            ints = [b for b in bits if isinstance(b, int)]
            if dirs.get(port) == "output":
                core_out.update(ints)
            else:
                core_in.update(ints)

    outer_in: set[int] = set()
    outer_out: set[int] = set()
    for cell in outer_cells.values():
        dirs = cell.get("port_directions", {})
        for port, bits in cell.get("connections", {}).items():
            ints = [b for b in bits if isinstance(b, int)]
            if dirs.get(port) == "output":
                outer_out.update(ints)
            else:
                outer_in.update(ints)

    top_in: set[int] = set()
    top_out: set[int] = set()
    for pinfo in mod.get("ports", {}).values():
        ints = [b for b in pinfo.get("bits", []) if isinstance(b, int)]
        if pinfo["direction"] == "input":
            top_in.update(ints)
        else:
            top_out.update(ints)

    sub_in_bits = sorted(core_in & ((top_in | outer_out) - core_out))
    sub_out_bits = sorted(core_out & (top_out | outer_in))
    if not sub_in_bits or not sub_out_bits:
        return False

    sub_ports: dict[str, Any] = {}
    inst_conns: dict[str, list[int]] = {}
    inst_dirs: dict[str, str] = {}
    for idx, bit in enumerate(sub_in_bits):
        pn = f"i_{idx}"
        sub_ports[pn] = {"direction": "input", "bits": [bit]}
        inst_conns[pn] = [bit]
        inst_dirs[pn] = "input"
    for idx, bit in enumerate(sub_out_bits):
        pn = f"o_{idx}"
        sub_ports[pn] = {"direction": "output", "bits": [bit]}
        inst_conns[pn] = [bit]
        inst_dirs[pn] = "output"

    doc["modules"][submod_name] = {
        "attributes": {},
        "ports": sub_ports,
        "cells": core_cells,
        "netnames": {},
    }
    outer_cells["$core2s_inst"] = {
        "hide_name": 1,
        "type": submod_name,
        "parameters": {},
        "attributes": {},
        "port_directions": inst_dirs,
        "connections": inst_conns,
    }
    mod["cells"] = outer_cells
    return True


RTLIL_ARITH_RULES = [
    "comm-arith-cse",
    "preadd-retime",
    "pipeline-enable-sink",
    "zero-sum-detect",
    "abs-diff-add-share",
    "addsub-mux-share",
    "hybrid-cmp-sub",
    "cmp-sub-all-sklansky",
    "cmp-sub-all-bk",
    "cmp-sub-all-ks",
    "prefix-cmp-bk",
    "carry-fuse-bk",
    "carry-fuse-prefix-bk",
    "carry-fuse-prefix-ks",
    "sklansky-arith",
    "kogge-stone-arith",
    "brent-kung-arith",
    "kogge-stone-2op",
    "cmp-sub-drop-sweep",
]

# Named + parameterised compare/subtract fusion variants all derive from one
# pre-fusion snapshot so they form a fair deterministic portfolio.
_CMP_SUB_MODE_PREFIXES = ("drop-", "prefix-")

XSAFE_ABC_RECIPES: list[tuple[str, str]] = [
    ("xsafe-share", "opt -full\nshare -aggressive\nopt -full\nclean"),
    (
        "xsafe-level-aig",
        'techmap\nopt -fast\nabc -g aig -script "+strash; rewrite -l; refactor -l; rewrite -z -l; refactor -z -l; rewrite -l"\nopt_clean',
    ),
    (
        "xsafe-dc2-bal-rw",
        'techmap\nopt -fast\nabc -g aig -script "+strash; dc2; balance; rewrite -l; balance"\nopt_clean',
    ),
    (
        "xsafe-simple-bal",
        'techmap\nopt -fast\nabc -g simple -script "+strash; balance; rewrite -l; refactor -l; balance; dch; map -B 0.0"\nopt_clean',
    ),
    (
        "xsafe-abc-D1",
        "techmap\nopt -fast\nabc -D 1 -g aig\nopt_clean",
    ),
    (
        "xsafe-depth-bal-rw",
        'techmap\nopt -fast\nabc -g aig -script "+strash; balance; rewrite -l; refactor -l; balance; rewrite -z -l; balance; refactor -z -l; balance"\nopt_clean',
    ),
    # Technology/fanout-aware full_sta recipes (CMOS4 choice+amap, generic gate mfs2, delay-targeted map)
    (
        "xsafe-cmos-dch",
        'techmap\nopt -fast\nabc -g cmos4 -script "+strash; dc2; dch; amap"\nopt_clean',
    ),
    (
        "xsafe-gates-mfs",
        'techmap\nopt -fast\nabc -g gates -script "+strash; dch; map; mfs2; cleanup"\nopt_clean',
    ),
    (
        "xsafe-gates-bal-mfs",
        'techmap\nopt -fast\nabc -g gates -script "+strash; balance; rewrite -l; refactor -l; balance; dch; map; mfs2; cleanup"\nopt_clean',
    ),
    # Generic ABC9 & 4-LUT mfs2 synergy recipes
    (
        "xsafe-bal-lut4",
        'techmap\nopt -fast\nabc -lut 4 -script "+strash; balance; rewrite -l; refactor -l; balance; if -K 4; mfs2"\nopt_clean',
    ),
    (
        "xsafe-syn3-lut4",
        'techmap\nopt -fast\nabc -lut 4 -script "+strash; &get -n; &syn3; &put; if -K 4; mfs2"\nopt_clean',
    ),
    (
        "xsafe-fraig-syn3-lut4",
        'techmap\nopt -fast\nabc -lut 4 -script "+strash; &get -n; &fraig -x; &syn3; &dc2; &put; if -K 4; mfs2"\nopt_clean',
    ),
    (
        "xsafe-syn3-dc2",
        'techmap\nopt -fast\nabc -g aig -script "+strash; &get -n; &syn3; &dc2; &put; balance"\nopt_clean',
    ),
    (
        "xsafe-syn3-dc2-mfs2",
        'techmap\nopt -fast\nabc -g gates -script "+strash; &get -n; &syn3; &dc2; &put; dch; map; mfs2; cleanup"\nopt_clean',
    ),
    # v12 ABC9 LUT-MFS-Balance-Remap & syn4/gates closed-loop recipes
    (
        "xsafe-if4-mfs-b-if4",
        'techmap\nopt -fast\nabc -lut 4 -script "+strash; &get -n; &fraig -x; &syn3; &dc2; &if -K 4; &mfs; &st; &b; &put; if -K 4; mfs2"\nopt_clean',
    ),
    (
        "xsafe-lut4-mfs-gates",
        'techmap\nopt -fast\nabc -g gates -script "+strash; &get -n; &fraig -x; &syn3; &dc2; &put; if -K 4; mfs2; st; balance; dch; map; mfs2; cleanup"\nopt_clean',
    ),
    (
        "xsafe-if4-syn4-mfs2",
        'techmap\nopt -fast\nabc -lut 4 -script "+strash; &get -n; &fraig -x; &syn4; &put; if -K 4; mfs2"\nopt_clean',
    ),
    (
        "xsafe-gates-D600",
        'techmap\nopt -fast\nabc -g gates -script "+strash; dch; map -D 600; mfs2; cleanup"\nopt_clean',
    ),
]

XSAFE_STA_AWARE_RECIPES: tuple[str, ...] = (
    "xsafe-cmos-dch",
    "xsafe-gates-mfs",
    "xsafe-gates-D600",
)

XSAFE_LUT_SYN_RECIPES: tuple[str, ...] = (
    "xsafe-bal-lut4",
    "xsafe-syn3-lut4",
    "xsafe-fraig-syn3-lut4",
    "xsafe-syn3-dc2",
    "xsafe-gates-bal-mfs",
    "xsafe-syn3-dc2-mfs2",
    "xsafe-if4-mfs-b-if4",
    "xsafe-lut4-mfs-gates",
    "xsafe-if4-syn4-mfs2",
)

# Expensive optional recipes (kept out of the default list: zero wins and very
# slow on the recorded suites).  Only an explicit `deep_local` request enables them.
XSAFE_OPTIONAL_ABC_RECIPES: dict[str, str] = {
    "xsafe-deepsyn": 'techmap\nopt -fast\nabc -g aig -script "+&get -n; &st; &deepsyn -I 4 -J 30 -T 2; &put"\nopt_clean',
}

# A timing-violating local near seed only gets the cheap `xsafe-share`
# (`opt -full; share -aggressive`) timing rescue.
XSAFE_NEAR_SEED_RECIPES: tuple[str, ...] = (
    "xsafe-share",
)

# Complementary Pass-2 polish recipes run once on the Phase-4 Pass-1 winner
# (only when Pass 1 refreshed the best netlist).
XSAFE_PASS2_POLISH_RECIPES: tuple[str, ...] = (
    "xsafe-dc2-bal-rw",
    "xsafe-depth-bal-rw",
    "xsafe-gates-mfs",
    "xsafe-gates-D600",
    "xsafe-level-aig",
    "xsafe-simple-bal",
    "xsafe-syn3-dc2-mfs2",
)

# Ultra-light Pass-3 polish (only triggered when Pass-2 improved `best`).
XSAFE_PASS3_POLISH_RECIPES: tuple[str, ...] = (
    "xsafe-depth-bal-rw",
    "xsafe-gates-D600",
    "xsafe-gates-mfs",
    "xsafe-dc2-bal-rw",
)


def _active_abc_recipes(deep_local: bool = False) -> list[tuple[str, str]]:
    ablation = _local_ablation_flags()
    recipes = list(XSAFE_ABC_RECIPES)
    if "no_sta_recipes" in ablation:
        recipes = [r for r in recipes if r[0] not in XSAFE_STA_AWARE_RECIPES]
    if deep_local:
        recipes.extend(XSAFE_OPTIONAL_ABC_RECIPES.items())
    return recipes


def _is_local_near_seed(
    area: float,
    depth: int,
    base_area: float,
    base_depth: int,
    *,
    eval_mode: str = "demo",
    delay_ps: float | None = None,
    base_delay_ps: float | None = None,
) -> bool:
    """Potentially recoverable timing/depth-violating candidate."""
    if eval_mode == "full_sta" and delay_ps is not None and base_delay_ps is not None:
        # Any candidate that already beats the baseline area and only slightly
        # overruns the STA delay is a useful seed for the ABC timing rescue.
        return area < base_area - 1e-6 and base_delay_ps + 1e-6 < delay_ps <= base_delay_ps * 1.20
    return area <= base_area * 0.97 and base_depth < depth <= base_depth + 6


def _local_seed_key(rtl: str) -> str:
    return re.sub(r"\s+", " ", _strip_comments(rtl or "")).strip()


def _elaborate_json(source: str, top: str, work_dir: str, opts: str | None = None) -> dict[str, Any] | None:
    os.makedirs(work_dir, exist_ok=True)
    in_v = os.path.join(work_dir, "input.v")
    with open(in_v, "w", encoding="utf-8") as fh:
        fh.write(source)
    in_ys = in_v.replace("\\", "/")
    ir_json = os.path.join(work_dir, "ir.json")
    ir_ys = ir_json.replace("\\", "/")

    def _run_with(opts_script: str) -> dict[str, Any] | None:
        script = (
            f"read_verilog -sv {in_ys}\nhierarchy -check -top {top}\nproc\nflatten\n"
            f"memory_map\n{opts_script}\nwrite_json {ir_ys}"
        )
        ok, _ = _run_yosys(script, work_dir, name="elab", timeout=45)
        if not ok or not os.path.isfile(ir_json):
            return None
        try:
            return json.load(open(ir_json, encoding="utf-8"))
        except Exception:
            return None

    if opts is not None:
        return _run_with(opts)
    if _has_explicit_xz(source):
        return _run_with(_KEEP_UNDEFINED)
    # First keep the historical netlist for pure two-state sources with no
    # spurious taint; only re-elaborate without -keepdc when a complete
    # two-state always block falsely introduced proc_mux default-x bits.
    keep_doc = _run_with(_KEEP_UNDEFINED)
    if keep_doc is None:
        return None
    mod = (keep_doc.get("modules") or {}).get(top)
    if mod is not None and _tainted_bits(mod):
        drop_doc = _run_with(_DROP_UNDEFINED)
        if drop_doc is not None:
            return drop_doc
    return keep_doc


def _has_single_cmp_sub_pair(source: str, top: str, work_dir: str) -> bool:
    doc = _elaborate_json(source, top, work_dir)
    if not doc or top not in doc.get("modules", {}):
        return False
    _, matched = _collect_cmp_sub_matches(doc["modules"][top])
    return len(matched) == 1


def _count_cmp_sub_pairs(source: str, top: str, work_dir: str) -> int:
    doc = _elaborate_json(source, top, work_dir)
    if not doc or top not in doc.get("modules", {}):
        return 0
    _, matched = _collect_cmp_sub_matches(doc["modules"][top])
    return len(matched)


def _local_workers() -> int:
    """Thread concurrency for independent local prescreening (set OPTI_LOCAL_WORKERS=1 for serial)."""
    raw = os.environ.get("OPTI_LOCAL_WORKERS", "").strip()
    if raw:
        try:
            return max(1, min(12, int(raw)))
        except ValueError:
            pass
    return max(1, min(8, os.cpu_count() or 1))


def _generate_arith_candidate(
    source: str,
    orig_source: str,
    top: str,
    mode: str,
    work_dir: str,
    pre_elab_doc: dict[str, Any] | None = None,
) -> str | None:
    if pre_elab_doc is not None:
        doc = copy.deepcopy(pre_elab_doc)
    else:
        elab_opts = (
            "opt -full"
            if mode == "addsub-mux-share" and not _has_explicit_xz(source)
            else None
        )
        doc = _elaborate_json(source, top, work_dir, opts=elab_opts)
    if not doc or top not in doc.get("modules", {}):
        return None
    if mode == "addsub-mux-share":
        changed = apply_addsub_mux_sharing(doc, top, use_sklansky=False)
        if not changed:
            changed = apply_addsub_mux_sharing(doc, top, use_sklansky=True)
    elif mode == "hybrid-cmp-sub":
        changed = apply_cmp_sub_fusion(doc, top, mode="hybrid")
    elif mode == "cmp-sub-all-sklansky":
        changed = apply_cmp_sub_fusion(doc, top, mode="all_sklansky")
    elif mode == "cmp-sub-all-sub":
        changed = apply_cmp_sub_fusion(doc, top, mode="all_sub")
    elif mode == "cmp-sub-all-bk":
        changed = apply_cmp_sub_fusion(doc, top, mode="all_bk")
    elif mode == "cmp-sub-all-ks":
        changed = apply_cmp_sub_fusion(doc, top, mode="all_ks")
    elif mode == "hybrid-cmp-sub-bk":
        changed = apply_cmp_sub_fusion(doc, top, mode="hybrid-bk")
    elif mode == "hybrid-cmp-sub-ks":
        changed = apply_cmp_sub_fusion(doc, top, mode="hybrid-ks")
    elif mode == "sklansky-arith":
        c1 = apply_addsub_mux_sharing(doc, top, use_sklansky=True)
        c2 = apply_sklansky_arithmetic(doc, top)
        changed = c1 or c2
    elif mode == "brent-kung-arith":
        c1 = apply_addsub_mux_sharing(doc, top, use_sklansky=True)
        c2 = apply_sklansky_arithmetic(doc, top, tree="bk")
        changed = c1 or c2
    elif mode == "kogge-stone-arith":
        c1 = apply_addsub_mux_sharing(doc, top, use_sklansky=True)
        c2 = apply_sklansky_arithmetic(doc, top, tree="ks")
        changed = c1 or c2
    elif mode == "kogge-stone-2op":
        c1 = apply_addsub_mux_sharing(doc, top, use_sklansky=True)
        c2 = apply_sklansky_arithmetic(doc, top, tree="ks", skip_inc=True)
        changed = c1 or c2
    elif mode == "zero-sum-detect":
        changed = apply_zero_sum_detect(doc, top)
    elif mode == "prefix-cmp-bk":
        changed = apply_prefix_cmp(doc, top, tree="bk")
    elif mode == "prefix-cmp-ks":
        changed = apply_prefix_cmp(doc, top, tree="ks")
    elif isinstance(mode, str) and (mode.startswith("prefix-") or mode.startswith("drop-")):
        changed = apply_cmp_sub_fusion(doc, top, mode=mode)
    elif mode == "abs-diff-add-share":
        changed = apply_abs_diff_add_share(doc, top)
    elif mode == "comm-arith-cse":
        changed = apply_comm_arith_cse(doc, top)
    elif mode == "carry-fuse-bk":
        changed = apply_carry_in_add_fusion(doc, top)
    elif mode == "carry-fuse-prefix-bk":
        c1 = apply_carry_in_add_fusion(doc, top)
        if c1:
            apply_sklansky_arithmetic(doc, top, tree="bk")
        changed = c1
    elif mode == "carry-fuse-prefix-ks":
        c1 = apply_carry_in_add_fusion(doc, top)
        if c1:
            apply_sklansky_arithmetic(doc, top, tree="ks")
        changed = c1
    elif mode == "carry-fuse-bk-widest":
        c1 = apply_carry_in_add_fusion(doc, top)
        c2 = apply_brent_kung_arithmetic(doc, top, variant="widest")
        changed = c1 or c2
    elif mode == "carry-fuse-bk-all12":
        c1 = apply_carry_in_add_fusion(doc, top)
        c2 = apply_brent_kung_arithmetic(doc, top, variant="all", min_width=12)
        changed = c1 or c2
    elif mode == "bk-widest":
        changed = apply_brent_kung_arithmetic(doc, top, variant="widest")
    elif mode == "bk-all12":
        changed = apply_brent_kung_arithmetic(doc, top, variant="all", min_width=12)
    elif mode == "preadd-retime":
        changed = apply_pipeline_preadd_retiming(doc, top)
        if not changed and pre_elab_doc is None:
            # Fold sync-reset / clock-enable muxes into $sdff/$dffe/$adffe/$sdffe
            # so pre-add retiming generalizes beyond plain async-reset pipelines.
            dff_doc = _elaborate_json(
                source, top, os.path.join(work_dir, "_dff_elab"),
                opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
            )
            if dff_doc and top in dff_doc.get("modules", {}):
                if apply_pipeline_preadd_retiming(dff_doc, top):
                    doc = dff_doc
                    changed = True
    elif mode == "pipeline-enable-sink":
        changed = apply_pipeline_enable_sink(doc, top)
        if not changed and pre_elab_doc is None:
            dff_doc = _elaborate_json(
                source, top, os.path.join(work_dir, "_dff_elab"),
                opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
            )
            if dff_doc and top in dff_doc.get("modules", {}):
                if apply_pipeline_enable_sink(dff_doc, top):
                    doc = dff_doc
                    changed = True
    else:
        return None
    if not changed:
        return None

    opt_json = os.path.join(work_dir, "opt.json")
    mapped_v = os.path.join(work_dir, "mapped.v")
    with open(opt_json, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    opt_ys = opt_json.replace("\\", "/")
    map_ys = mapped_v.replace("\\", "/")
    script = f"read_json {opt_ys}\n{_KEEP_UNDEFINED}\nwrite_verilog -noattr {map_ys}"
    ok, _ = _run_yosys(script, work_dir, name=f"emit_{mode}", timeout=45)
    if not ok or not os.path.isfile(mapped_v):
        return None
    netlist = open(mapped_v, encoding="utf-8", errors="replace").read()
    return emit_single_module_verilog(orig_source, top, netlist)


def _generate_lifted_xsafe_abc_candidate(
    source: str,
    orig_source: str,
    top: str,
    recipe_name: str,
    recipe_cmd: str,
    work_dir: str,
) -> str | None:
    """Explicit-X path: lift x/z literals to a pseudo port, then isolate only
    their forward-reachable cone and optimise the remaining 2-state subcircuit."""
    lifted = _lift_explicit_xz_source(source, top)
    if not lifted:
        return None
    lifted_source, xbits, port_name = lifted
    elab_dir = os.path.join(work_dir, "lifted_elab")
    # Elaborate with implicit proc_mux x placeholders resolved as don't-cares;
    # the lifted port keeps the source-level explicit X values opaque.
    doc = _elaborate_json(
        lifted_source, top, elab_dir,
        opts="opt_expr -mux_undef\nopt_merge\nopt_clean",
    )
    if not doc or top not in doc.get("modules", {}):
        return None
    mod = doc["modules"][top]
    pport = mod.get("ports", {}).get(port_name)
    if not pport:
        return None
    submod = f"{top}__core2s"
    if not partition_2state_subcircuit(
        doc, top, submod, initial_tainted=set(pport.get("bits", []))
    ):
        return None
    part_json = os.path.join(work_dir, "lift_part.json")
    with open(part_json, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    mapped_v = os.path.join(work_dir, "mapped.v")
    part_ys = part_json.replace("\\", "/")
    map_ys = mapped_v.replace("\\", "/")
    script = (
        f"read_json {part_ys}\ncd {submod}\n{recipe_cmd}\ncd ..\n"
        f"hierarchy -top {top}\nflatten\n{_KEEP_UNDEFINED}\n"
        f"write_verilog -noattr {map_ys}"
    )
    ok, _ = _run_yosys(script, work_dir, name=f"abc_{recipe_name}", timeout=45)
    if not ok or not os.path.isfile(mapped_v):
        return None
    netlist = open(mapped_v, encoding="utf-8", errors="replace").read()
    cand_full = emit_single_module_verilog(orig_source, top, netlist)
    return _restore_explicit_xz_netlist(cand_full, top, xbits, port_name)


def _run_plain_xsafe_abc_candidate(
    source: str,
    orig_source: str,
    top: str,
    recipe_name: str,
    recipe_cmd: str,
    work_dir: str,
    pre_elab_doc: dict[str, Any] | None = None,
) -> str | None:
    explicit_xz = _has_explicit_xz(source)
    if pre_elab_doc is not None:
        doc = copy.deepcopy(pre_elab_doc)
        os.makedirs(work_dir, exist_ok=True)
        in_v = os.path.join(work_dir, "input.v")
        with open(in_v, "w", encoding="utf-8") as fh:
            fh.write(source)
    else:
        doc = _elaborate_json(source, top, work_dir)
    if not doc or top not in doc.get("modules", {}):
        return None
    mod = doc["modules"][top]
    tainted = _tainted_bits(mod)
    mapped_v = os.path.join(work_dir, "mapped.v")
    map_ys = mapped_v.replace("\\", "/")
    in_ys = os.path.join(work_dir, "input.v").replace("\\", "/")

    # Only source-level explicit X/Z needs -keepdc plus four-state isolation.
    # Complete two-state always blocks can otherwise get unreachable proc_mux
    # default-x bits under -keepdc, so non-explicit sources use plain opt_expr.
    if not explicit_xz and not tainted:
        # The simple-gates recipe is sensitive to opt_merge on some iterative
        # sequential circuits (it can add +2 ltp); keep its historical pre-pass
        # there, while combinational circuits keep the opt_merge normalization.
        has_seq_cells = any(
            SEQ_CELL_RE.fullmatch(str(c.get("type", "")))
            for c in mod.get("cells", {}).values()
        )
        prepass = (
            "opt_expr\nopt_clean"
            if recipe_name == "xsafe-simple-bal" and has_seq_cells
            else "opt_expr\nopt_merge\nopt_clean"
        )
        script = (
            f"read_verilog -sv {in_ys}\nhierarchy -check -top {top}\nproc\nflatten\n"
            f"{prepass}\n{recipe_cmd}\nwrite_verilog -noattr {map_ys}"
        )
    else:
        submod = f"{top}__core2s"
        if not partition_2state_subcircuit(doc, top, submod):
            return None
        part_json = os.path.join(work_dir, "part.json")
        with open(part_json, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        part_ys = part_json.replace("\\", "/")
        script = (
            f"read_json {part_ys}\ncd {submod}\n{recipe_cmd}\ncd ..\n"
            f"hierarchy -top {top}\nflatten\n{_KEEP_UNDEFINED}\n"
            f"write_verilog -noattr {map_ys}"
        )
    ok, _ = _run_yosys(script, work_dir, name=f"abc_{recipe_name}", timeout=45)
    if not ok or not os.path.isfile(mapped_v):
        return None
    netlist = open(mapped_v, encoding="utf-8", errors="replace").read()
    return emit_single_module_verilog(orig_source, top, netlist)


def _word_arith_count(mod: dict[str, Any]) -> int:
    return sum(
        1 for c in (mod.get("cells") or {}).values()
        if str(c.get("type", "")) in ("$add", "$sub", "$mul", "$div", "$mod")
    )


def _prepare_xsafe_seed(
    source: str,
    orig_source: str,
    top: str,
    prep_dir: str,
    pre_elab_doc: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Run one-time elaboration & 2-state partitioning shared across all Phase-4 recipes."""
    os.makedirs(prep_dir, exist_ok=True)
    explicit_xz = _has_explicit_xz(source)
    orig_explicit_xz = _has_explicit_xz(orig_source) if orig_source else explicit_xz
    if explicit_xz and orig_explicit_xz and "no_xlift" not in _local_ablation_flags():
        lifted = _lift_explicit_xz_source(source, top)
        if lifted:
            lifted_source, xbits, port_name = lifted
            elab_dir = os.path.join(prep_dir, "lifted_elab")
            ldoc = _elaborate_json(
                lifted_source, top, elab_dir,
                opts="opt_expr -mux_undef\nopt_merge\nopt_clean",
            )
            if ldoc and top in ldoc.get("modules", {}):
                lmod = ldoc["modules"][top]
                cell_count = len(lmod.get("cells") or {})
                arith_count = _word_arith_count(lmod)
                pport = lmod.get("ports", {}).get(port_name)
                submod = f"{top}__core2s"
                if pport and partition_2state_subcircuit(
                    ldoc, top, submod, initial_tainted=set(pport.get("bits", []))
                ):
                    part_json = os.path.join(prep_dir, "lift_part.json")
                    with open(part_json, "w", encoding="utf-8") as fh:
                        json.dump(ldoc, fh)
                    return {
                        "mode": "lifted",
                        "part_json": part_json,
                        "submod": submod,
                        "top": top,
                        "orig_source": orig_source,
                        "source": source,
                        "xbits": xbits,
                        "port_name": port_name,
                        "cell_count": cell_count,
                        "arith_count": arith_count,
                    }

    in_v = os.path.join(prep_dir, "input.v")
    if pre_elab_doc is not None:
        doc = copy.deepcopy(pre_elab_doc)
        with open(in_v, "w", encoding="utf-8") as fh:
            fh.write(source)
    else:
        doc = _elaborate_json(source, top, prep_dir)
    if not doc or top not in doc.get("modules", {}):
        return None
    mod = doc["modules"][top]
    cell_count = len(mod.get("cells") or {})
    arith_count = _word_arith_count(mod)
    tainted = _tainted_bits(mod)
    if not explicit_xz and not tainted:
        has_seq_cells = any(
            SEQ_CELL_RE.fullmatch(str(c.get("type", "")))
            for c in mod.get("cells", {}).values()
        )
        return {
            "mode": "direct",
            "in_v": in_v,
            "has_seq_cells": has_seq_cells,
            "top": top,
            "orig_source": orig_source,
            "source": source,
            "cell_count": cell_count,
            "arith_count": arith_count,
        }
    submod = f"{top}__core2s"
    if not partition_2state_subcircuit(doc, top, submod):
        return None
    part_json = os.path.join(prep_dir, "part.json")
    with open(part_json, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return {
        "mode": "partitioned",
        "part_json": part_json,
        "submod": submod,
        "top": top,
        "orig_source": orig_source,
        "source": source,
        "cell_count": cell_count,
        "arith_count": arith_count,
    }


def _run_xsafe_abc_from_prepared(
    prepared: dict[str, Any],
    recipe_name: str,
    recipe_cmd: str,
    work_dir: str,
) -> str | None:
    """Execute one ABC recipe against a pre-elaborated/pre-partitioned seed."""
    # Yosys `share -aggressive` solves pairwise SAT exclusivity over cells;
    # on large flattened bit-level netlists (>400 cells with <=1 word-level
    # arithmetic op) there are no word-level ops to share and it stalls until
    # timeout.  Effective word-level sharing finishes in <1s, so cap at 10s.
    if recipe_name == "xsafe-share":
        if int(prepared.get("cell_count", 0)) > 400 and int(prepared.get("arith_count", 0)) <= 1:
            return None
        recipe_timeout = 10
    else:
        recipe_timeout = 45

    os.makedirs(work_dir, exist_ok=True)
    top = prepared["top"]
    orig_source = prepared["orig_source"]
    mapped_v = os.path.join(work_dir, "mapped.v")
    map_ys = mapped_v.replace("\\", "/")
    pmode = prepared["mode"]

    if pmode == "lifted":
        part_ys = prepared["part_json"].replace("\\", "/")
        submod = prepared["submod"]
        script = (
            f"read_json {part_ys}\ncd {submod}\n{recipe_cmd}\ncd ..\n"
            f"hierarchy -top {top}\nflatten\n{_KEEP_UNDEFINED}\n"
            f"write_verilog -noattr {map_ys}"
        )
        ok, _ = _run_yosys(script, work_dir, name=f"abc_{recipe_name}", timeout=recipe_timeout)
        if ok and os.path.isfile(mapped_v):
            netlist = open(mapped_v, encoding="utf-8", errors="replace").read()
            cand_full = emit_single_module_verilog(orig_source, top, netlist)
            restored = _restore_explicit_xz_netlist(
                cand_full, top, prepared["xbits"], prepared["port_name"]
            )
            if restored:
                return restored
        # Fall back to the conservative legacy path if lifted restoration fails.
        fb_dir = os.path.join(work_dir, "fallback_plain")
        return _run_plain_xsafe_abc_candidate(
            prepared["source"], orig_source, top, recipe_name, recipe_cmd, fb_dir
        )

    if pmode == "direct":
        in_ys = prepared["in_v"].replace("\\", "/")
        prepass = (
            "opt_expr\nopt_clean"
            if recipe_name == "xsafe-simple-bal" and prepared["has_seq_cells"]
            else "opt_expr\nopt_merge\nopt_clean"
        )
        script = (
            f"read_verilog -sv {in_ys}\nhierarchy -check -top {top}\nproc\nflatten\n"
            f"{prepass}\n{recipe_cmd}\nwrite_verilog -noattr {map_ys}"
        )
    else:
        part_ys = prepared["part_json"].replace("\\", "/")
        submod = prepared["submod"]
        script = (
            f"read_json {part_ys}\ncd {submod}\n{recipe_cmd}\ncd ..\n"
            f"hierarchy -top {top}\nflatten\n{_KEEP_UNDEFINED}\n"
            f"write_verilog -noattr {map_ys}"
        )

    ok, _ = _run_yosys(script, work_dir, name=f"abc_{recipe_name}", timeout=recipe_timeout)
    if not ok or not os.path.isfile(mapped_v):
        return None
    netlist = open(mapped_v, encoding="utf-8", errors="replace").read()
    return emit_single_module_verilog(orig_source, top, netlist)


def _generate_xsafe_abc_candidate(
    source: str,
    orig_source: str,
    top: str,
    recipe_name: str,
    recipe_cmd: str,
    work_dir: str,
) -> str | None:
    prep_dir = os.path.join(work_dir, "_prep")
    prepared = _prepare_xsafe_seed(source, orig_source, top, prep_dir)
    if not prepared:
        return None
    return _run_xsafe_abc_from_prepared(prepared, recipe_name, recipe_cmd, work_dir)


def _record_non_winning_sinks(
    cand_rtl: str,
    label: str,
    prof: dict[str, Any],
    base_area: float | None,
    base_depth: int,
    eval_mode: str,
    base_delay_ps: float | None,
    near_sink: list[dict[str, Any]] | None,
    timing_sink: list[dict[str, Any]] | None,
) -> None:
    cand_fp = (
        round(float(prof["area"]), 3),
        round(float(prof["delay_ps"]), 2) if prof.get("delay_ps") is not None else -1.0,
        int(prof["depth"]),
    )

    def _same_seed(existing: dict[str, Any], key: str) -> bool:
        if _local_seed_key(existing["rtl"]) == key:
            return True
        ex_fp = (
            round(float(existing["area"]), 3),
            round(float(existing["delay_ps"]), 2) if existing.get("delay_ps") is not None else -1.0,
            int(existing["depth"]),
        )
        return ex_fp == cand_fp

    if (
        near_sink is not None
        and base_area is not None
        and _is_local_near_seed(
            float(prof["area"]), int(prof["depth"]), base_area, base_depth,
            eval_mode=eval_mode, delay_ps=prof.get("delay_ps"), base_delay_ps=base_delay_ps,
        )
    ):
        nkey = _local_seed_key(cand_rtl)
        if not any(_same_seed(s, nkey) for s in near_sink):
            near_sink.append({
                "rtl": cand_rtl,
                "area": float(prof["area"]),
                "depth": int(prof["depth"]),
                "delay_ps": prof.get("delay_ps"),
                "label": label,
            })
            near_sink.sort(key=lambda s: (s["area"], float(s.get("delay_ps") or 0.0), s["label"]))
            del near_sink[2:]
    if (
        timing_sink is not None
        and eval_mode == "full_sta"
        and base_area is not None
        and base_delay_ps is not None
        and prof.get("delay_ps") is not None
        and float(prof["delay_ps"]) < float(base_delay_ps) - 1e-6
        and float(prof["area"]) <= float(base_area) * 1.06
    ):
        tkey = _local_seed_key(cand_rtl)
        if not any(_same_seed(s, tkey) for s in timing_sink):
            timing_sink.append({
                "rtl": cand_rtl,
                "area": float(prof["area"]),
                "depth": int(prof["depth"]),
                "delay_ps": prof.get("delay_ps"),
                "label": label,
            })
            timing_sink.sort(key=lambda s: (float(s.get("delay_ps") or 1e9), s["area"], s["label"]))
            del timing_sink[2:]


def _prescreen_candidate(
    cand_rtl: str,
    label: str,
    top: str,
    work_dir: str,
    eda_timeout: int,
    eval_mode: str,
    constr_path: str,
) -> dict[str, Any]:
    """Thread-safe syntax probe + Yosys PPA profiling for one candidate."""
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label or "cand"))
    cand_dir = os.path.join(work_dir, f"local_{safe_label}")
    os.makedirs(cand_dir, exist_ok=True)
    cand_path = os.path.join(cand_dir, "cand.v")
    with open(cand_path, "w", encoding="utf-8") as fh:
        fh.write(cand_rtl.rstrip() + "\n")

    syn_ok, syn_err = eda.quick_syntax_check(cand_path)
    if not syn_ok:
        return {
            "ok": False, "stage": "syntax", "cand_rtl": cand_rtl,
            "cand_path": cand_path, "cand_dir": cand_dir, "prof": None,
            "error": syn_err,
        }

    prof = eda.synthesize_and_profile(
        cand_path, top, cand_dir, tag=safe_label, timeout=eda_timeout,
        eval_mode=eval_mode, constr_path=constr_path,
    )
    if not prof["ok"]:
        return {
            "ok": False, "stage": "synth", "cand_rtl": cand_rtl,
            "cand_path": cand_path, "cand_dir": cand_dir, "prof": None,
            "error": prof["error"],
        }
    return {
        "ok": True, "stage": "ok", "cand_rtl": cand_rtl,
        "cand_path": cand_path, "cand_dir": cand_dir, "prof": prof,
        "error": "",
    }


def _contender_rank_key(
    prof: dict[str, Any],
    base_area: float,
    base_depth: int,
    eval_mode: str,
    base_delay_ps: float | None,
    orig_idx: int,
) -> tuple[float, float, float, int]:
    """Deterministic ranking favoring higher 0.5*area + 0.3*timing weighted gain."""
    area = float(prof["area"])
    area_gain = (base_area - area) / base_area if base_area > 0 else 0.0
    if eval_mode == "full_sta" and base_delay_ps is not None and prof.get("delay_ps") is not None:
        d_ps = float(prof["delay_ps"])
        timing_gain = (float(base_delay_ps) - d_ps) / max(1.0, float(base_delay_ps))
        return (-(0.5 * area_gain + 0.3 * timing_gain), area, d_ps, orig_idx)
    depth = float(prof["depth"])
    depth_gain = (float(base_depth) - depth) / max(1.0, float(base_depth))
    return (-(0.5 * area_gain + 0.3 * depth_gain), area, depth, orig_idx)


def _eval_and_accept(
    cand_rtl: str,
    label: str,
    mode_tag: str,
    baseline_path: str,
    top: str,
    work_dir: str,
    best: dict[str, Any],
    base_depth: int,
    tb_file: str,
    equiv_tb_mode: str,
    env_file: str,
    circuit_type: str,
    enable_formal: bool,
    formal_timeout: int,
    eda_timeout: int,
    base_area: float | None = None,
    near_sink: list[dict[str, Any]] | None = None,
    timing_sink: list[dict[str, Any]] | None = None,
    eval_mode: str = "demo",
    constr_path: str = "",
    base_delay_ps: float | None = None,
    prescreened: dict[str, Any] | None = None,
    score_mode: str = "strict",
) -> tuple[bool, dict[str, Any]]:
    """Run PPA prescreen first; only invoke equivalence check if PPA beats current best."""
    ps = prescreened or _prescreen_candidate(
        cand_rtl, label, top, work_dir, eda_timeout, eval_mode, constr_path
    )
    if not ps["ok"]:
        return False, {
            "round": 0, "repair": 0, "mode": mode_tag, "area": None, "depth": None, "delay_ps": None,
            "status": "SYNTH_FAIL", "tokens": 0,
            "note": f"{label}: {eda.summarize_error_note('synthesis', ps['error'])}",
        }
    cand_path = ps["cand_path"]
    cand_dir = ps["cand_dir"]
    prof = ps["prof"]

    better, reason = eda.is_better_candidate(
        cand_area=prof["area"],
        cand_depth=prof["depth"],
        best_area=best["area"],
        best_depth=best["depth"],
        base_depth=base_depth,
        base_area=base_area,
        eval_mode=eval_mode,
        cand_delay_ps=prof.get("delay_ps"),
        best_delay_ps=best.get("delay_ps"),
        base_delay_ps=base_delay_ps,
        score_mode=score_mode,
    )
    # Hard acceptance red line in strict mode: a candidate may never exceed the
    # original baseline area, even on the best-so-far depth/delay-improvement path.
    if score_mode != "weighted" and better and base_area is not None and not (prof["area"] < base_area):
        better = False
        reason = f"area_not_below_baseline ({prof['area']:.3f} >= {base_area:.3f})"
    if not better:
        _record_non_winning_sinks(
            cand_rtl, label, prof, base_area, base_depth, eval_mode, base_delay_ps,
            near_sink, timing_sink,
        )
        return False, {
            "round": 0, "repair": 0, "mode": mode_tag, "area": prof["area"], "depth": prof["depth"],
            "delay_ps": prof.get("delay_ps"),
            "status": "PRESCREEN_SKIP", "tokens": 0, "note": f"{label}: {reason}",
        }

    eq = eda.check_equivalence(
        gold_rtl=baseline_path,
        opt_rtl=cand_path,
        top=top,
        equiv_dir=os.path.join(cand_dir, "equiv"),
        tb_file=tb_file,
        equiv_tb_mode=equiv_tb_mode,
        env_file=env_file,
        timeout=eda_timeout,
        circuit_type=circuit_type,
        enable_formal=enable_formal,
        formal_timeout=formal_timeout,
    )
    if not eq["ok"]:
        return False, {
            "round": 0, "repair": 0, "mode": mode_tag, "area": prof["area"], "depth": prof["depth"],
            "delay_ps": prof.get("delay_ps"),
            "status": f"EQUIV_{eq['status']}", "tokens": 0,
            "note": f"{label}: {eda.summarize_error_note('equiv', eq['summary'])}",
        }

    if best.get("accepted") and (near_sink is not None or timing_sink is not None):
        prev_prof = {
            "area": best["area"],
            "depth": best["depth"],
            "delay_ps": best.get("delay_ps"),
        }
        prev_label = best["win_labels"][-1] if best.get("win_labels") else "prev_best"
        _record_non_winning_sinks(
            best["rtl"], prev_label, prev_prof, base_area, base_depth, eval_mode, base_delay_ps,
            near_sink, timing_sink,
        )

    best["rtl"] = cand_rtl
    best["area"] = prof["area"]
    best["seq_area"] = prof.get("seq_area", 0.0)
    best["depth"] = prof["depth"]
    best["delay_ps"] = prof.get("delay_ps")
    best["crit_path_summary"] = prof.get("crit_path_summary", "")
    best["summary"] = prof["summary"]
    best["equiv"] = eq["status"]
    best["equiv_evidence"] = eq.get("evidence", "")
    best["equiv_src"] = eq["tb_source"]
    best["accepted"] = True
    best["win_labels"].append(label)
    return True, {
        "round": 0, "repair": 0, "mode": mode_tag, "area": prof["area"], "depth": prof["depth"],
        "delay_ps": prof.get("delay_ps"),
        "status": eq["status"], "tokens": 0,
        "note": f"{label} NEW BEST ({reason}, {eq['tb_source']})",
    }


def run_local_cross_layer(
    state: dict[str, Any],
    base_prof: dict[str, Any],
    baseline_rtl: str,
    top: str,
    tb_file: str,
    local_mode: str = "full",
) -> dict[str, Any]:
    """Run zero-token cross-layer local optimization (`src`, `rtlil`, `abc`, or `full`)."""
    t0 = time.time()
    work_dir = os.path.abspath(state["work_dir"])
    baseline_path = os.path.abspath(state["baseline_path"])
    equiv_tb_mode = state.get("equiv_tb_mode", "file")
    env_file = state.get("env_file", ".env")
    circuit_type = base_prof["circuit_type"]
    enable_formal = bool(state.get("enable_formal", True))
    formal_timeout = int(state.get("formal_timeout", 12))
    eda_timeout = int(state.get("eda_timeout", 120))
    base_area = float(base_prof["area"])
    base_depth = int(base_prof["depth"])
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = base_prof.get("delay_ps")

    best: dict[str, Any] = {
        "rtl": baseline_rtl,
        "area": float(base_prof["area"]),
        "seq_area": float(base_prof.get("seq_area", 0.0)),
        "depth": base_depth,
        "delay_ps": base_delay_ps,
        "crit_path_summary": base_prof.get("crit_path_summary", ""),
        "summary": base_prof["summary"],
        "equiv": "BASELINE",
        "equiv_src": "",
        "accepted": False,
        "win_labels": [],
    }
    history: list[dict[str, Any]] = []
    # Phase 1-3 near seeds are profiled only (no equivalence check yet); up to
    # three smallest-area timing-violating candidates and up to three
    # delay-improved area-near candidates are kept as Phase-4 seeds.
    local_near_seeds: list[dict[str, Any]] = []
    local_timing_seeds: list[dict[str, Any]] = []
    common_kw = dict(
        baseline_path=baseline_path,
        top=top,
        work_dir=work_dir,
        best=best,
        base_area=base_area,
        base_depth=base_depth,
        tb_file=tb_file,
        equiv_tb_mode=equiv_tb_mode,
        env_file=env_file,
        circuit_type=circuit_type,
        enable_formal=enable_formal,
        formal_timeout=formal_timeout,
        eda_timeout=eda_timeout,
        eval_mode=eval_mode,
        constr_path=constr_path,
        base_delay_ps=base_delay_ps,
        score_mode=score_mode,
    )

    def _log_retained_near_seed(entry: dict[str, Any], label: str) -> None:
        if entry.get("status") != "PRESCREEN_SKIP":
            return
        for seed in local_near_seeds + local_timing_seeds:
            if seed["label"] == label:
                kind = "near" if seed in local_near_seeds else "timing-favorable"
                print(
                    f"[agent] [{state.get('case_name', top)}] Local {kind} seed retained: {label} "
                    f"area={seed['area']:.3f}, delay={seed.get('delay_ps')}, ltp={seed['depth']} "
                    f"(base_area={base_area:.3f}, base_depth={base_depth})",
                    flush=True,
                )
                break

    ablation = _local_ablation_flags()

    if local_mode in ("src", "full") and "no_src" not in ablation:
        # Phase 1: Composable generic source-level rewrites.
        # Try against best["rtl"]; if already modified by an earlier rule,
        # also probe baseline_rtl so sibling source rules still seed Phase 4.
        seen_src_keys = {_local_seed_key(baseline_rtl)}
        for label, rule_fn in SOURCE_RULES:
            targets = [best["rtl"]]
            if _local_seed_key(best["rtl"]) != _local_seed_key(baseline_rtl):
                targets.append(baseline_rtl)
            for t_idx, src_in in enumerate(targets):
                base_clean = _strip_comments(src_in)
                try:
                    cand = rule_fn(src_in, top)
                except Exception:
                    continue
                if _strip_comments(cand) == base_clean:
                    continue
                ckey = _local_seed_key(cand)
                if ckey in seen_src_keys:
                    continue
                seen_src_keys.add(ckey)
                eff_label = label if t_idx == 0 else f"{label}__base"
                won, entry = _eval_and_accept(
                    cand, eff_label, "local_src", near_sink=local_near_seeds,
                    timing_sink=local_timing_seeds, **common_kw
                )
                history.append(entry)
                if won:
                    print(
                        f"[agent] [{state.get('case_name', top)}] Local {eff_label} WIN: "
                        f"area={best['area']:.3f}, ltp={best['depth']} ({best['equiv_src']})",
                        flush=True,
                    )
                else:
                    _log_retained_near_seed(entry, eff_label)

        # Also evaluate the combined structural-cleanup chain when >=2 safe rules
        # apply together (prevents greedy early replacement from dropping a rule
        # whose synergy only pays off after downstream rules apply).
        combo_src = baseline_rtl
        combo_hits = 0
        for clabel, cfn in SOURCE_RULES:
            if clabel in ("src-drop-or-flag", "src-drop-neg-msb", "src-cond-negate"):
                try:
                    nxt = cfn(combo_src, top)
                except Exception:
                    continue
                if _strip_comments(nxt) != _strip_comments(combo_src):
                    combo_src = nxt
                    combo_hits += 1
        if combo_hits >= 2:
            ckey = _local_seed_key(combo_src)
            if ckey not in seen_src_keys:
                seen_src_keys.add(ckey)
                won, entry = _eval_and_accept(
                    combo_src, "src-combo", "local_src", near_sink=local_near_seeds,
                    timing_sink=local_timing_seeds, **common_kw
                )
                history.append(entry)
                if won:
                    print(
                        f"[agent] [{state.get('case_name', top)}] Local src-combo WIN: "
                        f"area={best['area']:.3f}, ltp={best['depth']} ({best['equiv_src']})",
                        flush=True,
                    )
                else:
                    _log_retained_near_seed(entry, "src-combo")

    elab_cache: dict[tuple[str, str | None], dict[str, Any] | None] = {}
    workers = _local_workers()

    def _get_cached_elab(source: str, opts: str | None = None) -> dict[str, Any] | None:
        ckey = (_local_seed_key(source), opts)
        if ckey not in elab_cache:
            with tempfile.TemporaryDirectory(prefix="rtlil_elab_cache_") as td:
                elab_cache[ckey] = _elaborate_json(source, top, td, opts=opts)
        return elab_cache[ckey]

    def _commit_prescreened_batch(
        items: list[tuple[int, str, str, dict[str, Any]]],
        mode_tag: str,
        near_sink: list[dict[str, Any]] | None = None,
        timing_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        """Deterministically rank prescreened contenders and verify only top winners."""
        items_sorted = sorted(items, key=lambda x: x[0])
        entries_by_idx: dict[int, dict[str, Any]] = {}
        contenders: list[tuple[int, str, str, dict[str, Any]]] = []
        retained_labels: list[str] = []

        for idx, label, cand_rtl, ps in items_sorted:
            if not ps["ok"]:
                entries_by_idx[idx] = {
                    "round": 0, "repair": 0, "mode": mode_tag,
                    "area": None, "depth": None, "delay_ps": None,
                    "status": "SYNTH_FAIL", "tokens": 0,
                    "note": f"{label}: {eda.summarize_error_note('synthesis', ps['error'])}",
                }
                continue
            prof = ps["prof"]
            better, reason = eda.is_better_candidate(
                cand_area=prof["area"],
                cand_depth=prof["depth"],
                best_area=best["area"],
                best_depth=best["depth"],
                base_depth=base_depth,
                base_area=base_area,
                eval_mode=eval_mode,
                cand_delay_ps=prof.get("delay_ps"),
                best_delay_ps=best.get("delay_ps"),
                base_delay_ps=base_delay_ps,
                score_mode=score_mode,
            )
            if score_mode != "weighted" and better and not (prof["area"] < base_area):
                better = False
                reason = f"area_not_below_baseline ({prof['area']:.3f} >= {base_area:.3f})"
            if not better:
                _record_non_winning_sinks(
                    cand_rtl, label, prof, base_area, base_depth, eval_mode, base_delay_ps,
                    near_sink, timing_sink,
                )
                entry = {
                    "round": 0, "repair": 0, "mode": mode_tag,
                    "area": prof["area"], "depth": prof["depth"],
                    "delay_ps": prof.get("delay_ps"),
                    "status": "PRESCREEN_SKIP", "tokens": 0,
                    "note": f"{label}: {reason}",
                }
                entries_by_idx[idx] = entry
                retained_labels.append(label)
            else:
                contenders.append((idx, label, cand_rtl, ps))

        contenders.sort(
            key=lambda it: _contender_rank_key(
                it[3]["prof"], base_area, base_depth, eval_mode, base_delay_ps, it[0]
            )
        )
        for idx, label, cand_rtl, ps in contenders:
            won, entry = _eval_and_accept(
                cand_rtl, label, mode_tag, near_sink=near_sink,
                timing_sink=timing_sink, prescreened=ps, **common_kw
            )
            entries_by_idx[idx] = entry
            if won:
                print(
                    f"[agent] [{state.get('case_name', top)}] Local {label} WIN: "
                    f"area={best['area']:.3f}, ltp={best['depth']} ({best['equiv_src']})",
                    flush=True,
                )
            elif entry.get("status") == "PRESCREEN_SKIP":
                retained_labels.append(label)

        for idx, label, _cand_rtl, _ps in items_sorted:
            entry = entries_by_idx[idx]
            history.append(entry)
            if label in retained_labels:
                _log_retained_near_seed(entry, label)

    if local_mode in ("rtlil", "full"):
        # Phase 2 & 3: Word-level RTLIL arithmetic transforms
        cmp_sub_seed: str | None = None
        cmp_sub_batch_done = False
        cmp_sub_modes = (
            "hybrid-cmp-sub", "cmp-sub-all-sklansky",
            "cmp-sub-all-bk", "cmp-sub-all-ks",
        )
        prefix_arith_done = False
        prefix_modes = (
            "sklansky-arith", "kogge-stone-arith", "brent-kung-arith", "kogge-stone-2op",
        )
        for mode in RTLIL_ARITH_RULES:
            if mode == "cmp-sub-drop-sweep" and "no_drop_sweep" in ablation:
                continue
            if mode == "preadd-retime" and "no_preadd" in ablation:
                continue
            if mode in cmp_sub_modes:
                if cmp_sub_batch_done:
                    continue
                cmp_sub_batch_done = True
                if cmp_sub_seed is None:
                    cmp_sub_seed = best["rtl"]
                active_cmodes = [m for m in RTLIL_ARITH_RULES if m in cmp_sub_modes]
                cs_doc = _get_cached_elab(cmp_sub_seed, opts=None)
                if not cs_doc:
                    continue

                def _run_cs_item(arg: tuple[int, str]):
                    idx, cm = arg
                    with tempfile.TemporaryDirectory(prefix=f"rtlil_{cm}_") as td:
                        ccand = _generate_arith_candidate(
                            cmp_sub_seed, baseline_rtl, top, cm, td, pre_elab_doc=cs_doc
                        )
                    if not ccand:
                        return None
                    ps = _prescreen_candidate(
                        ccand, cm, top, work_dir, eda_timeout, eval_mode, constr_path
                    )
                    return (idx, cm, ccand, ps)

                ctasks = list(enumerate(active_cmodes))
                if workers > 1 and len(ctasks) > 1:
                    with ThreadPoolExecutor(max_workers=min(workers, len(ctasks))) as pool:
                        raw_cs = list(pool.map(_run_cs_item, ctasks))
                else:
                    raw_cs = [_run_cs_item(t) for t in ctasks]
                cbatch = [it for it in raw_cs if it is not None]
                if cbatch:
                    _commit_prescreened_batch(
                        cbatch, "local_rtlil",
                        near_sink=local_near_seeds, timing_sink=local_timing_seeds,
                    )
                continue
            if mode in prefix_modes:
                if prefix_arith_done:
                    continue
                prefix_arith_done = True
                # Evaluate all sibling prefix trees (Sklansky / Kogge-Stone / Brent-Kung)
                # in parallel from the same pre-prefix snapshot, then commit deterministically.
                prefix_snap = best["rtl"]
                active_pmodes = [m for m in RTLIL_ARITH_RULES if m in prefix_modes]
                add_base_seed = (
                    score_mode == "weighted"
                    and _local_seed_key(prefix_snap) != _local_seed_key(baseline_rtl)
                    and "preadd-retime" not in best["win_labels"]
                )
                snap_doc = _get_cached_elab(prefix_snap, opts=None)
                base_doc = _get_cached_elab(baseline_rtl, opts=None) if add_base_seed else None
                ptasks: list[tuple[int, str, str, str, dict[str, Any]]] = []
                p_idx = 0
                for pm in active_pmodes:
                    if snap_doc:
                        ptasks.append((p_idx, pm, pm, prefix_snap, snap_doc))
                        p_idx += 1
                    if add_base_seed and base_doc:
                        ptasks.append((p_idx, pm, f"{pm}__base", baseline_rtl, base_doc))
                        p_idx += 1

                def _run_prefix_item(arg: tuple[int, str, str, str, dict[str, Any]]):
                    idx, pm, rlabel, rseed, rdoc = arg
                    with tempfile.TemporaryDirectory(prefix=f"rtlil_{rlabel}_") as td:
                        pcand = _generate_arith_candidate(
                            rseed, baseline_rtl, top, pm, td, pre_elab_doc=rdoc
                        )
                    if not pcand:
                        return None
                    ps = _prescreen_candidate(
                        pcand, rlabel, top, work_dir, eda_timeout, eval_mode, constr_path
                    )
                    return (idx, rlabel, pcand, ps)

                if workers > 1 and len(ptasks) > 1:
                    with ThreadPoolExecutor(max_workers=min(workers, len(ptasks))) as pool:
                        raw_p = list(pool.map(_run_prefix_item, ptasks))
                else:
                    raw_p = [_run_prefix_item(t) for t in ptasks]
                pbatch = [it for it in raw_p if it is not None]
                if pbatch:
                    _commit_prescreened_batch(
                        pbatch, "local_rtlil",
                        near_sink=local_near_seeds, timing_sink=local_timing_seeds,
                    )
                continue
            if mode == "cmp-sub-drop-sweep":
                # Deterministic coverage sweep: prefix every matched pair except
                # one, rotating the shared ripple pair over all matched pairs.
                # All sweep variants derive from one cached pre-fusion snapshot
                # and are prescreened in parallel before verifying the winner.
                snap = cmp_sub_seed if cmp_sub_seed is not None else best["rtl"]
                snap_doc = _get_cached_elab(snap, opts=None)
                if not snap_doc or top not in snap_doc.get("modules", {}):
                    continue
                _, matched_pairs = _collect_cmp_sub_matches(snap_doc["modules"][top])
                sweep_modes = [f"drop-{j}" for j in range(min(len(matched_pairs), 12))]
                if not sweep_modes:
                    continue

                def _run_sweep_item(arg: tuple[int, str]):
                    idx, smode = arg
                    with tempfile.TemporaryDirectory(prefix=f"rtlil_{smode}_") as td:
                        scand = _generate_arith_candidate(
                            snap, baseline_rtl, top, smode, td, pre_elab_doc=snap_doc
                        )
                    if not scand:
                        return None
                    ps = _prescreen_candidate(
                        scand, smode, top, work_dir, eda_timeout, eval_mode, constr_path
                    )
                    return (idx, smode, scand, ps)

                tasks = list(enumerate(sweep_modes))
                if workers > 1 and len(tasks) > 1:
                    with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
                        raw_items = list(pool.map(_run_sweep_item, tasks))
                else:
                    raw_items = [_run_sweep_item(t) for t in tasks]
                batch = [it for it in raw_items if it is not None]
                if batch:
                    _commit_prescreened_batch(
                        batch, "local_rtlil",
                        near_sink=local_near_seeds, timing_sink=local_timing_seeds,
                    )
                continue

            seed_for_mode = best["rtl"]
            is_cmp_sub_mode = (
                mode in (
                    "hybrid-cmp-sub", "cmp-sub-all-sklansky",
                    "cmp-sub-all-bk", "cmp-sub-all-ks",
                )
                or (
                    mode.startswith(_CMP_SUB_MODE_PREFIXES)
                    and mode not in ("prefix-cmp-bk", "prefix-cmp-ks")
                )
            )
            if is_cmp_sub_mode:
                # Every compare/subtract fusion variant derives from the same
                # pre-fusion snapshot so the deterministic portfolio is fair.
                if cmp_sub_seed is None:
                    cmp_sub_seed = best["rtl"]
                seed_for_mode = cmp_sub_seed
            elab_opts = (
                "opt -full"
                if mode == "addsub-mux-share" and not _has_explicit_xz(seed_for_mode)
                else None
            )
            seed_candidates: list[tuple[str, str]] = [(mode, seed_for_mode)]
            for run_label, run_seed in seed_candidates:
                cached_doc = _get_cached_elab(run_seed, opts=elab_opts)
                if not cached_doc:
                    continue
                with tempfile.TemporaryDirectory(prefix=f"rtlil_{run_label}_") as td:
                    cand = _generate_arith_candidate(
                        run_seed, baseline_rtl, top, mode, td, pre_elab_doc=cached_doc
                    )
                    if not cand and mode in ("preadd-retime", "pipeline-enable-sink"):
                        dff_opts = "opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean"
                        dff_doc = _get_cached_elab(run_seed, opts=dff_opts)
                        if dff_doc:
                            cand = _generate_arith_candidate(
                                run_seed, baseline_rtl, top, mode, td, pre_elab_doc=dff_doc
                            )
                if not cand:
                    continue
                won, entry = _eval_and_accept(
                    cand, run_label, "local_rtlil", near_sink=local_near_seeds,
                    timing_sink=local_timing_seeds, **common_kw
                )
                history.append(entry)
                if won:
                    print(
                        f"[agent] [{state.get('case_name', top)}] Local {run_label} WIN: "
                        f"area={best['area']:.3f}, ltp={best['depth']} ({best['equiv_src']})",
                        flush=True,
                    )
                else:
                    _log_retained_near_seed(entry, run_label)
                if mode == "carry-fuse-bk" and run_label == mode:
                    carry_area = entry.get("area")
                    carry_depth = entry.get("depth")
                    carry_delay = entry.get("delay_ps")
                    near_overrun = (
                        (
                            eval_mode == "full_sta"
                            and carry_delay is not None
                            and base_delay_ps is not None
                            and base_delay_ps < float(carry_delay) <= base_delay_ps * 1.20
                        )
                        or (
                            eval_mode != "full_sta"
                            and carry_depth is not None
                            and base_depth < int(carry_depth) <= base_depth + 6
                        )
                    )
                    if (
                        carry_area is not None
                        and float(carry_area) < base_area
                        and near_overrun
                    ):
                        # Carry fusion helped area but left a small depth overrun:
                        # selectively retry with a low-fanout Brent-Kung prefix tree.
                        for variant_mode, variant_label in (
                            ("carry-fuse-bk-widest", "carry-fuse-bk-widest"),
                            ("carry-fuse-bk-all12", "carry-fuse-bk-all12"),
                        ):
                            with tempfile.TemporaryDirectory(prefix=f"rtlil_{variant_mode}_") as td:
                                vcand = _generate_arith_candidate(
                                    run_seed, baseline_rtl, top, variant_mode, td,
                                    pre_elab_doc=cached_doc,
                                )
                            if not vcand:
                                continue
                            vwon, ventry = _eval_and_accept(
                                vcand, variant_label, "local_rtlil",
                                timing_sink=local_timing_seeds, **common_kw
                            )
                            history.append(ventry)
                            if vwon:
                                print(
                                    f"[agent] [{state.get('case_name', top)}] Local {variant_label} WIN: "
                                    f"area={best['area']:.3f}, ltp={best['depth']} ({best['equiv_src']})",
                                    flush=True,
                                )

    # Phase 4: ABC refinement (both `abc` and `full` modes).  Seeds are the
    # deduplicated [current best, original baseline], the small timing-violating
    # near-seed portfolio and the delay-improved area-near seeds.  All
    # (seed, recipe) jobs from every eligible seed are flattened into ONE
    # ThreadPoolExecutor batch; after deterministic prescreen ranking the
    # globally best contender is verified once.  When Pass 1 refreshes best, a
    # complementary single-batch Pass-2 polish is run on the new winner.
    if local_mode in ("abc", "full"):
        recipes = _active_abc_recipes(bool(state.get("deep_local", False)))
        seeds: list[dict[str, Any]] = []
        seen_seed_keys: set[str] = set()

        def _add_seed(rtl: str, origin: str, area: float | None = None, kind: str = "") -> None:
            key = _local_seed_key(rtl)
            if not key or key in seen_seed_keys:
                return
            seen_seed_keys.add(key)
            seeds.append({"rtl": rtl, "origin": origin, "kind": kind or origin, "area": area})

        _add_seed(best["rtl"], "best", best.get("area"), kind="best")
        # If Phases 1-3 already removed >=15% of the register area, the
        # un-retimed baseline is dominated: skip its full recipe sweep.
        base_seq_area = float(base_prof.get("seq_area", 0.0) or 0.0)
        best_seq_area = float(best.get("seq_area", 0.0) or 0.0)
        skip_baseline = base_seq_area > 0.0 and best_seq_area < base_seq_area * 0.85
        if not skip_baseline:
            _add_seed(baseline_rtl, "baseline", base_area, kind="baseline")
        for idx_n, near in enumerate(local_near_seeds):
            origin_n = "near" if idx_n == 0 else f"near{idx_n + 1}"
            _add_seed(near["rtl"], origin_n, near.get("area"), kind="near")
        if "no_timing_seeds" not in ablation:
            for idx_t, timing in enumerate(local_timing_seeds):
                origin_t = "timing" if idx_t == 0 else f"timing{idx_t + 1}"
                _add_seed(timing["rtl"], origin_t, timing.get("area"), kind="timing")

        near_allowed = set(XSAFE_NEAR_SEED_RECIPES) | {
            "xsafe-abc-D1", "xsafe-simple-bal", "xsafe-gates-mfs", "xsafe-cmos-dch",
            "xsafe-bal-lut4", "xsafe-syn3-lut4", "xsafe-fraig-syn3-lut4", "xsafe-syn3-dc2",
            "xsafe-gates-bal-mfs", "xsafe-syn3-dc2-mfs2", "xsafe-if4-mfs-b-if4",
            "xsafe-lut4-mfs-gates", "xsafe-if4-syn4-mfs2", "xsafe-gates-D600",
        }
        pass2_recipe_map = dict(XSAFE_ABC_RECIPES)

        with tempfile.TemporaryDirectory(prefix="abc_prep_all_") as prep_root:
            tasks: list[tuple[int, str, str, str, dict[str, Any]]] = []
            for si, seed in enumerate(seeds):
                origin = seed["origin"]
                kind = seed["kind"]
                seed_recipes = recipes
                if kind == "near":
                    if score_mode == "weighted":
                        seed_recipes = [r for r in recipes if r[0] in near_allowed]
                    else:
                        seed_recipes = [r for r in recipes if r[0] in XSAFE_NEAR_SEED_RECIPES]
                # Auxiliary seeds are pruned to bound wall-clock while preserving
                # baseline (always eligible) and timing seeds (prefix trees start
                # slightly wider and often shrink 4-6% under ABC/CMOS4/MFS mapping).
                prune_ratio = 1.06 if kind == "timing" else 1.01
                prune_ref = base_area if score_mode == "weighted" else float(best["area"])
                if (
                    kind not in ("best", "baseline")
                    and seed.get("area") is not None
                    and float(seed["area"]) > prune_ref * prune_ratio
                ):
                    continue
                prep_dir = os.path.join(prep_root, f"prep_{si}_{origin}")
                cached_doc = elab_cache.get((_local_seed_key(seed["rtl"]), None))
                prepared = _prepare_xsafe_seed(
                    seed["rtl"], baseline_rtl, top, prep_dir, pre_elab_doc=cached_doc
                )
                if not prepared:
                    continue
                for recipe_name, recipe_cmd in seed_recipes:
                    label = recipe_name if origin == "best" else f"{recipe_name}__{origin}"
                    tasks.append((len(tasks), label, recipe_name, recipe_cmd, prepared))

            def _run_abc_task(arg: tuple[int, str, str, str, dict[str, Any]]):
                idx, label, recipe_name, recipe_cmd, prepared = arg
                with tempfile.TemporaryDirectory(prefix=f"abc_{recipe_name}_") as td:
                    rcand = _run_xsafe_abc_from_prepared(prepared, recipe_name, recipe_cmd, td)
                if not rcand:
                    return None
                ps = _prescreen_candidate(
                    rcand, label, top, work_dir, eda_timeout, eval_mode, constr_path
                )
                return (idx, label, rcand, ps)

            if tasks:
                if workers > 1 and len(tasks) > 1:
                    with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
                        raw_items = list(pool.map(_run_abc_task, tasks))
                else:
                    raw_items = [_run_abc_task(t) for t in tasks]
                batch = [it for it in raw_items if it is not None]
                if batch:
                    pass1_prev_key = _local_seed_key(best["rtl"])
                    _commit_prescreened_batch(batch, "local_abc")
                    if _local_seed_key(best["rtl"]) != pass1_prev_key:
                        # Pass-2 complementary polish on the Pass-1 winner only.
                        p2dir = os.path.join(prep_root, "pass2_prep")
                        p2prepared = _prepare_xsafe_seed(
                            best["rtl"], baseline_rtl, top, p2dir,
                            pre_elab_doc=elab_cache.get((_local_seed_key(best["rtl"]), None)),
                        )
                        if p2prepared:
                            p2tasks = [
                                (
                                    i, f"{rn}__pass2", rn,
                                    pass2_recipe_map[rn], p2prepared,
                                )
                                for i, rn in enumerate(XSAFE_PASS2_POLISH_RECIPES)
                                if rn in pass2_recipe_map
                            ]
                            if p2tasks:
                                if workers > 1 and len(p2tasks) > 1:
                                    with ThreadPoolExecutor(max_workers=min(workers, len(p2tasks))) as pool:
                                        raw_p2 = list(pool.map(_run_abc_task, p2tasks))
                                else:
                                    raw_p2 = [_run_abc_task(t) for t in p2tasks]
                                p2batch = [it for it in raw_p2 if it is not None]
                                if p2batch:
                                    pass2_prev_key = _local_seed_key(best["rtl"])
                                    _commit_prescreened_batch(p2batch, "local_abc_pass2")
                                    if _local_seed_key(best["rtl"]) != pass2_prev_key:
                                        p3dir = os.path.join(prep_root, "pass3_prep")
                                        p3prepared = _prepare_xsafe_seed(
                                            best["rtl"], baseline_rtl, top, p3dir,
                                            pre_elab_doc=elab_cache.get((_local_seed_key(best["rtl"]), None)),
                                        )
                                        if p3prepared:
                                            p3tasks = [
                                                (
                                                    i, f"{rn}__pass3", rn,
                                                    pass2_recipe_map[rn], p3prepared,
                                                )
                                                for i, rn in enumerate(XSAFE_PASS3_POLISH_RECIPES)
                                                if rn in pass2_recipe_map
                                            ]
                                            if p3tasks:
                                                if workers > 1 and len(p3tasks) > 1:
                                                    with ThreadPoolExecutor(max_workers=min(workers, len(p3tasks))) as pool:
                                                        raw_p3 = list(pool.map(_run_abc_task, p3tasks))
                                                else:
                                                    raw_p3 = [_run_abc_task(t) for t in p3tasks]
                                                p3batch = [it for it in raw_p3 if it is not None]
                                                if p3batch:
                                                    _commit_prescreened_batch(p3batch, "local_abc_pass3")

    best["history"] = history
    best["elapsed_sec"] = time.time() - t0
    return best


def _mini_rescue_enabled() -> bool:
    raw = os.environ.get("OPTI_MINI_RESCUE")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "off", "no", "")


def rescue_near_best_with_abc(near_rtl: str, state: dict[str, Any]) -> dict[str, Any] | None:
    """Pull a near_best candidate back under base timing/depth with zero-token rewrites.

    When `OPTI_MINI_RESCUE` is enabled (default), runs a parallel Mini Cross-Layer
    Rescue covering both STA-aware ABC recipes (`xsafe-share`, `xsafe-simple-bal`,
    `xsafe-cmos-dch`, `xsafe-gates-mfs`, `xsafe-synch2`, `xsafe-abc-D1`, etc.)
    and word-level prefix transforms (`kogge-stone-arith`, `bk-widest`, `bk-all12`),
    ranking prescreened contenders by 0.5*area + 0.3*timing before formal/sim verification.
    """
    top = state["top"]
    baseline_rtl = state["baseline_rtl"]
    baseline_path = os.path.abspath(state["baseline_path"])
    base_depth = int(state["base_depth"])
    best_area = float(state["best_area"])
    best_depth = int(state["best_depth"])
    work_dir = os.path.abspath(state["work_dir"])
    base_area = float(state["base_area"]) if state.get("base_area") is not None else None
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = state.get("base_delay_ps")
    best_delay_ps = state.get("best_delay_ps")
    eda_timeout = int(state.get("eda_timeout", 120))
    r_idx = int(state.get("round_idx", 1))
    mini_rescue = _mini_rescue_enabled()

    def _prescreen_rescue(cand: str | None, rname: str) -> dict[str, Any] | None:
        if not cand:
            return None
        rdir = os.path.join(work_dir, f"rescue_r{r_idx}_{rname}")
        os.makedirs(rdir, exist_ok=True)
        cpath = os.path.join(rdir, "cand.v")
        with open(cpath, "w", encoding="utf-8") as fh:
            fh.write(cand.rstrip() + "\n")
        syn_ok, _ = eda.quick_syntax_check(cpath)
        if not syn_ok:
            return None
        prof = eda.synthesize_and_profile(
            cpath, top, rdir, tag=rname, timeout=eda_timeout,
            eval_mode=eval_mode, constr_path=constr_path,
        )
        if not prof["ok"]:
            return None
        better, reason = eda.is_better_candidate(
            prof["area"], prof["depth"], best_area, best_depth, base_depth,
            base_area=base_area,
            eval_mode=eval_mode,
            cand_delay_ps=prof.get("delay_ps"),
            best_delay_ps=best_delay_ps,
            base_delay_ps=base_delay_ps,
            score_mode=score_mode,
        )
        if not better:
            return None
        if score_mode != "weighted" and base_area is not None and not (prof["area"] < base_area):
            return None
        return {
            "cand": cand, "rname": rname, "rdir": rdir, "cpath": cpath,
            "prof": prof, "reason": reason,
        }

    def _verify_rescue(item: dict[str, Any]) -> dict[str, Any] | None:
        eq = eda.check_equivalence(
            gold_rtl=baseline_path,
            opt_rtl=item["cpath"],
            top=top,
            equiv_dir=os.path.join(item["rdir"], "equiv"),
            tb_file=state.get("tb_file", ""),
            equiv_tb_mode=state.get("equiv_tb_mode", "file"),
            env_file=state.get("env_file", ".env"),
            timeout=eda_timeout,
            circuit_type=state.get("circuit_type", "auto"),
            enable_formal=bool(state.get("enable_formal", True)),
            formal_timeout=int(state.get("formal_timeout", 12)),
        )
        if not eq["ok"]:
            return None
        prof = item["prof"]
        return {
            "rtl": item["cand"],
            "area": prof["area"],
            "seq_area": prof.get("seq_area", 0.0),
            "depth": prof["depth"],
            "delay_ps": prof.get("delay_ps"),
            "crit_path_summary": prof.get("crit_path_summary", ""),
            "summary": prof["summary"],
            "equiv_status": eq["status"],
            "equiv_evidence": eq.get("evidence", ""),
            "equiv_src": eq["tb_source"],
            "recipe": item["rname"],
            "reason": item["reason"],
        }

    recipe_map = dict(XSAFE_ABC_RECIPES)
    if mini_rescue:
        target_recipes = [
            ("xsafe-share", recipe_map["xsafe-share"]),
            ("xsafe-simple-bal", recipe_map["xsafe-simple-bal"]),
            ("xsafe-cmos-dch", recipe_map["xsafe-cmos-dch"]),
            ("xsafe-gates-mfs", recipe_map["xsafe-gates-mfs"]),
            ("xsafe-gates-D600", recipe_map["xsafe-gates-D600"]),
            ("xsafe-bal-lut4", recipe_map["xsafe-bal-lut4"]),
            ("xsafe-syn3-lut4", recipe_map["xsafe-syn3-lut4"]),
            ("xsafe-fraig-syn3-lut4", recipe_map["xsafe-fraig-syn3-lut4"]),
            ("xsafe-syn3-dc2", recipe_map["xsafe-syn3-dc2"]),
            ("xsafe-abc-D1", recipe_map["xsafe-abc-D1"]),
            ("xsafe-level-aig", recipe_map["xsafe-level-aig"]),
            ("xsafe-depth-bal-rw", recipe_map["xsafe-depth-bal-rw"]),
            ("xsafe-dc2-bal-rw", recipe_map["xsafe-dc2-bal-rw"]),
            ("xsafe-gates-bal-mfs", recipe_map["xsafe-gates-bal-mfs"]),
            ("xsafe-syn3-dc2-mfs2", recipe_map["xsafe-syn3-dc2-mfs2"]),
            ("xsafe-if4-mfs-b-if4", recipe_map["xsafe-if4-mfs-b-if4"]),
            ("xsafe-lut4-mfs-gates", recipe_map["xsafe-lut4-mfs-gates"]),
            ("xsafe-if4-syn4-mfs2", recipe_map["xsafe-if4-syn4-mfs2"]),
        ]
        arith_modes = ("zero-sum-detect", "carry-fuse-prefix-bk", "kogge-stone-arith", "bk-widest")
    else:
        target_recipes = [
            ("xsafe-abc-D1", recipe_map["xsafe-abc-D1"]),
            ("xsafe-level-aig", recipe_map["xsafe-level-aig"]),
            ("xsafe-depth-bal-rw", recipe_map["xsafe-depth-bal-rw"]),
            ("xsafe-dc2-bal-rw", recipe_map["xsafe-dc2-bal-rw"]),
        ]
        arith_modes = ("bk-widest", "bk-all12")

    contenders: list[tuple[int, dict[str, Any]]] = []
    workers = _local_workers()
    with tempfile.TemporaryDirectory(prefix="rescue_prep_") as prep_dir:
        prepared = _prepare_xsafe_seed(near_rtl, baseline_rtl, top, prep_dir)
        if prepared:
            if mini_rescue and workers > 1:
                def _run_abc(arg: tuple[int, tuple[str, str]]):
                    idx, (rname, rcmd) = arg
                    with tempfile.TemporaryDirectory(prefix=f"rescue_{rname}_") as td:
                        cand = _run_xsafe_abc_from_prepared(prepared, rname, rcmd, td)
                    ps = _prescreen_rescue(cand, rname)
                    return (idx, ps) if ps else None

                with ThreadPoolExecutor(max_workers=min(workers, len(target_recipes))) as pool:
                    for res in pool.map(_run_abc, enumerate(target_recipes)):
                        if res is not None:
                            contenders.append(res)
            else:
                for idx, (rname, rcmd) in enumerate(target_recipes):
                    with tempfile.TemporaryDirectory(prefix=f"rescue_{rname}_") as td:
                        cand = _run_xsafe_abc_from_prepared(prepared, rname, rcmd, td)
                    ps = _prescreen_rescue(cand, rname)
                    if ps:
                        if not mini_rescue:
                            verified = _verify_rescue(ps)
                            if verified:
                                return verified
                        else:
                            contenders.append((idx, ps))

    if mini_rescue or not contenders:
        with tempfile.TemporaryDirectory(prefix="rescue_bk_elab_") as elab_td:
            bk_doc = _elaborate_json(near_rtl, top, elab_td)
        if bk_doc:
            base_idx = len(target_recipes)
            for off, mode in enumerate(arith_modes):
                with tempfile.TemporaryDirectory(prefix=f"rescue_{mode}_") as td:
                    cand = _generate_arith_candidate(
                        near_rtl, baseline_rtl, top, mode, td, pre_elab_doc=bk_doc
                    )
                ps = _prescreen_rescue(cand, mode)
                if ps:
                    if not mini_rescue:
                        verified = _verify_rescue(ps)
                        if verified:
                            return verified
                    else:
                        contenders.append((base_idx + off, ps))

    if not contenders:
        return None
    ref_area = base_area if base_area is not None else best_area
    contenders.sort(
        key=lambda it: _contender_rank_key(
            it[1]["prof"], ref_area, base_depth, eval_mode, base_delay_ps, it[0]
        )
    )
    for _idx, item in contenders:
        verified = _verify_rescue(item)
        if verified:
            return verified
    return None


def _polish_depth_allowed(
    cur_area: float,
    cur_depth: int,
    cand_area: float,
    cand_depth: int,
    base_depth: int,
) -> bool:
    """Reject tiny area gains that regress depth; allow only bounded depth-aware trades."""
    if cand_area >= cur_area:
        return False
    if cand_depth <= cur_depth:
        return True
    area_drop = (cur_area - cand_area) / cur_area if cur_area > 0 else 0.0
    return (
        area_drop >= 0.015
        and cand_depth <= min(base_depth, cur_depth + 2)
    )


def _polish_delay_allowed(
    cur_area: float,
    cur_delay_ps: float,
    cand_area: float,
    cand_delay_ps: float,
    base_delay_ps: float,
) -> bool:
    """Reject tiny area gains that regress STA delay; never exceed base_delay_ps."""
    if cand_area >= cur_area or cand_delay_ps > base_delay_ps + 1e-6:
        return False
    if cand_delay_ps <= cur_delay_ps + 1e-6:
        return True
    area_drop = (cur_area - cand_area) / cur_area if cur_area > 0 else 0.0
    delay_inc = (cand_delay_ps - cur_delay_ps) / max(1.0, cur_delay_ps)
    return area_drop >= 0.015 and delay_inc <= 0.02


def polish_best_with_xsafe_abc(rtl: str, state: dict[str, Any]) -> dict[str, Any] | None:
    """Post-LLM zero-token ABC polish with an explicit timing/depth-regression guard."""
    top = state["top"]
    baseline_rtl = state.get("baseline_rtl", "")
    baseline_path = os.path.abspath(state["baseline_path"])
    base_depth = int(state["base_depth"])
    cur_area = float(state.get("candidate_area", state.get("best_area", 0.0)))
    cur_depth = int(state.get("candidate_depth", state.get("best_depth", base_depth)))
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = state.get("base_delay_ps")
    cur_delay_ps = state.get("candidate_delay_ps", state.get("best_delay_ps", base_delay_ps))
    work_dir = os.path.abspath(state["work_dir"])
    recipe_map = dict(XSAFE_ABC_RECIPES)
    recipes = [
        ("xsafe-level-aig", recipe_map["xsafe-level-aig"]),
        ("xsafe-dc2-bal-rw", recipe_map["xsafe-dc2-bal-rw"]),
        ("xsafe-share", recipe_map["xsafe-share"]),
    ]
    if _mini_rescue_enabled():
        recipes.extend([
            ("xsafe-abc-D1", recipe_map["xsafe-abc-D1"]),
            ("xsafe-simple-bal", recipe_map["xsafe-simple-bal"]),
            ("xsafe-gates-mfs", recipe_map["xsafe-gates-mfs"]),
            ("xsafe-gates-D600", recipe_map["xsafe-gates-D600"]),
            ("xsafe-fraig-syn3-lut4", recipe_map["xsafe-fraig-syn3-lut4"]),
            ("xsafe-syn3-dc2-mfs2", recipe_map["xsafe-syn3-dc2-mfs2"]),
            ("xsafe-if4-mfs-b-if4", recipe_map["xsafe-if4-mfs-b-if4"]),
            ("xsafe-lut4-mfs-gates", recipe_map["xsafe-lut4-mfs-gates"]),
            ("xsafe-if4-syn4-mfs2", recipe_map["xsafe-if4-syn4-mfs2"]),
        ])
    best_result: dict[str, Any] | None = None
    with tempfile.TemporaryDirectory(prefix="polish_prep_") as prep_dir:
        prepared = _prepare_xsafe_seed(rtl, baseline_rtl, top, prep_dir)
        if not prepared:
            return None
        for rname, rcmd in recipes:
            with tempfile.TemporaryDirectory(prefix=f"polish_{rname}_") as td:
                cand = _run_xsafe_abc_from_prepared(prepared, rname, rcmd, td)
            if not cand:
                continue
            pdir = os.path.join(work_dir, f"polish_r{state.get('round_idx', 1)}_{rname}")
            os.makedirs(pdir, exist_ok=True)
            cpath = os.path.join(pdir, "cand.v")
            with open(cpath, "w", encoding="utf-8") as fh:
                fh.write(cand.rstrip() + "\n")
            syn_ok, _ = eda.quick_syntax_check(cpath)
            if not syn_ok:
                continue
            prof = eda.synthesize_and_profile(
                cpath, top, pdir, tag=rname, timeout=int(state.get("eda_timeout", 120)),
                eval_mode=eval_mode, constr_path=constr_path,
            )
            if not prof["ok"]:
                continue
            better, reason = eda.is_better_candidate(
                prof["area"], prof["depth"], cur_area, cur_depth, base_depth,
                base_area=(float(state["base_area"]) if state.get("base_area") is not None else None),
                eval_mode=eval_mode,
                cand_delay_ps=prof.get("delay_ps"),
                best_delay_ps=cur_delay_ps,
                base_delay_ps=base_delay_ps,
                score_mode=score_mode,
            )
            if not better:
                continue
            if score_mode == "weighted":
                timing_safe = True
            elif (
                eval_mode == "full_sta"
                and cur_delay_ps is not None
                and base_delay_ps is not None
                and prof.get("delay_ps") is not None
            ):
                timing_safe = _polish_delay_allowed(
                    cur_area, float(cur_delay_ps), float(prof["area"]), float(prof["delay_ps"]), float(base_delay_ps)
                )
            else:
                timing_safe = _polish_depth_allowed(
                    cur_area, cur_depth, float(prof["area"]), int(prof["depth"]), base_depth,
                )
            if not timing_safe:
                continue
            eq = eda.check_equivalence(
                gold_rtl=baseline_path,
                opt_rtl=cpath,
                top=top,
                equiv_dir=os.path.join(pdir, "equiv"),
                tb_file=state.get("tb_file", ""),
                equiv_tb_mode=state.get("equiv_tb_mode", "file"),
                env_file=state.get("env_file", ".env"),
                timeout=int(state.get("eda_timeout", 120)),
                circuit_type=state.get("circuit_type", "auto"),
                enable_formal=bool(state.get("enable_formal", True)),
                formal_timeout=int(state.get("formal_timeout", 12)),
            )
            if not eq["ok"]:
                continue
            cur_area = float(prof["area"])
            cur_depth = int(prof["depth"])
            cur_delay_ps = prof.get("delay_ps")
            best_result = {
                "rtl": cand,
                "area": cur_area,
                "seq_area": prof.get("seq_area", 0.0),
                "depth": cur_depth,
                "delay_ps": cur_delay_ps,
                "crit_path_summary": prof.get("crit_path_summary", ""),
                "summary": prof["summary"],
                "equiv_status": eq["status"],
                "equiv_evidence": eq.get("evidence", ""),
                "equiv_src": eq["tb_source"],
                "recipe": rname,
                "reason": reason,
            }
    return best_result


_LLM_CROSS_LAYER_RECIPES: tuple[str, ...] = (
    "xsafe-simple-bal",
    "xsafe-gates-mfs",
    "xsafe-fraig-syn3-lut4",
    "xsafe-if4-mfs-b-if4",
    "xsafe-lut4-mfs-gates",
    "xsafe-dc2-bal-rw",
    "xsafe-depth-bal-rw",
    "xsafe-syn3-dc2-mfs2",
)

_LLM_CROSS_LAYER_PASS2_RECIPES: tuple[str, ...] = (
    "xsafe-dc2-bal-rw",
    "xsafe-depth-bal-rw",
    "xsafe-gates-mfs",
    "xsafe-gates-D600",
    "xsafe-simple-bal",
)

_LLM_CROSS_LAYER_RTLIL_MODES: tuple[str, ...] = (
    "comm-arith-cse",
    "zero-sum-detect",
    "carry-fuse-bk",
    "carry-fuse-prefix-bk",
    "carry-fuse-prefix-ks",
    "prefix-cmp-bk",
    "hybrid-cmp-sub",
    "brent-kung-arith",
    "preadd-retime",
    "pipeline-enable-sink",
)


def cross_layer_polish_llm_candidate(
    cand_rtl: str,
    state: dict[str, Any],
    *,
    raw_prof: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Apply parallel RTLIL + ABC9/LUT4/MFS2 + Pass-2 polish to a promising LLM RTL candidate.

    Compares the *polished* PPA against the current `best` (preventing raw LLM
    candidates from being unfairly rejected against an ABC-polished local best)
    and only invokes equivalence checking for contenders that strictly beat `best`.
    """
    top = state["top"]
    baseline_rtl = state.get("baseline_rtl", "")
    baseline_path = os.path.abspath(state["baseline_path"])
    base_area = float(state["base_area"])
    base_depth = int(state["base_depth"])
    best_area = float(state["best_area"])
    best_depth = int(state["best_depth"])
    eval_mode = str(state.get("eval_mode", "demo") or "demo")
    score_mode = str(state.get("score_mode", "strict") or "strict")
    constr_path = str(state.get("constr_path", "") or "")
    base_delay_ps = state.get("base_delay_ps")
    best_delay_ps = state.get("best_delay_ps")
    eda_timeout = int(state.get("eda_timeout", 120))
    work_dir = os.path.abspath(state["work_dir"])
    r_idx = int(state.get("round_idx", 1))
    rep_idx = int(state.get("repair_idx", 0))
    workers = _local_workers()
    recipe_map = dict(XSAFE_ABC_RECIPES)

    def _is_win(prof: dict[str, Any]) -> tuple[bool, str]:
        ok_b, rsn = eda.is_better_candidate(
            prof["area"], prof["depth"], best_area, best_depth, base_depth,
            base_area=base_area,
            eval_mode=eval_mode,
            cand_delay_ps=prof.get("delay_ps"),
            best_delay_ps=best_delay_ps,
            base_delay_ps=base_delay_ps,
            score_mode=score_mode,
        )
        if score_mode != "weighted" and ok_b and not (float(prof["area"]) < base_area):
            return False, "area_not_below_baseline"
        return ok_b, rsn

    # 1) Build compact RTLIL seed variants from the LLM candidate in parallel.
    seeds: list[tuple[str, str, dict[str, Any] | None]] = [("raw", cand_rtl, raw_prof)]
    seen_keys = {_local_seed_key(cand_rtl)}
    with tempfile.TemporaryDirectory(prefix=f"llm_xl_r{r_idx}_") as root_td:
        base_doc = _elaborate_json(cand_rtl, top, os.path.join(root_td, "elab_raw"))
        if base_doc and top in base_doc.get("modules", {}):
            def _gen_mode(mode: str):
                with tempfile.TemporaryDirectory(prefix=f"xl_{mode}_") as td:
                    cc = _generate_arith_candidate(
                        cand_rtl, baseline_rtl, top, mode, td, pre_elab_doc=base_doc
                    )
                    if not cc and mode in ("preadd-retime", "pipeline-enable-sink"):
                        dff_doc = _elaborate_json(
                            cand_rtl, top, os.path.join(td, "dff"),
                            opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
                        )
                        if dff_doc and top in dff_doc.get("modules", {}):
                            cc = _generate_arith_candidate(
                                cand_rtl, baseline_rtl, top, mode, td, pre_elab_doc=dff_doc
                            )
                    if not cc:
                        return None
                    ps = _prescreen_candidate(
                        cc, f"llm_r{r_idx}f{rep_idx}_{mode}", top, work_dir,
                        min(35, eda_timeout), eval_mode, constr_path,
                    )
                    if not ps["ok"]:
                        return None
                    return (mode, cc, ps["prof"])

            if workers > 1:
                with ThreadPoolExecutor(max_workers=min(workers, len(_LLM_CROSS_LAYER_RTLIL_MODES))) as pool:
                    rtlil_outs = [o for o in pool.map(_gen_mode, _LLM_CROSS_LAYER_RTLIL_MODES) if o is not None]
            else:
                rtlil_outs = [o for m in _LLM_CROSS_LAYER_RTLIL_MODES if (o := _gen_mode(m)) is not None]

            rtlil_ranked = []
            for idx_m, (mode, cc, prof) in enumerate(rtlil_outs):
                key = _local_seed_key(cc)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                rank = _contender_rank_key(prof, base_area, base_depth, eval_mode, base_delay_ps, idx_m)
                rtlil_ranked.append((rank, mode, cc, prof))
            rtlil_ranked.sort(key=lambda x: x[0])
            if rtlil_ranked:
                raw_rk = (
                    _contender_rank_key(raw_prof, base_area, base_depth, eval_mode, base_delay_ps, 9999)
                    if raw_prof is not None else None
                )
                seeds.append((rtlil_ranked[0][1], rtlil_ranked[0][2], rtlil_ranked[0][3]))
                if len(rtlil_ranked) > 1 and (raw_rk is None or rtlil_ranked[1][0] < raw_rk):
                    seeds.append((rtlil_ranked[1][1], rtlil_ranked[1][2], rtlil_ranked[1][3]))

        # 2) Prepare and run one flattened parallel ABC9/LUT4/MFS2 batch across selected seeds.
        tasks: list[tuple[int, str, str, str, dict[str, Any]]] = []
        raw_contenders: list[tuple[int, str, str, dict[str, Any], str]] = []
        for s_idx, (sname, srtl, sprof) in enumerate(seeds):
            if sprof is not None and sname != "raw":
                win_s, rsn_s = _is_win(sprof)
                if win_s:
                    raw_contenders.append((len(raw_contenders), f"llm+{sname}", srtl, sprof, rsn_s))
            prep = _prepare_xsafe_seed(
                srtl, baseline_rtl, top, os.path.join(root_td, f"prep_{s_idx}_{sname}")
            )
            if not prep:
                continue
            rlist = _LLM_CROSS_LAYER_RECIPES if sname == "raw" else _LLM_CROSS_LAYER_RECIPES[:8]
            for rn in rlist:
                rcmd = recipe_map.get(rn)
                if not rcmd:
                    continue
                label = f"{rn}" if sname == "raw" else f"{sname}+{rn}"
                tasks.append((len(tasks), label, rn, rcmd, prep))

        def _run_task(arg: tuple[int, str, str, str, dict[str, Any]]):
            idx, label, rn, rcmd, prep = arg
            with tempfile.TemporaryDirectory(prefix=f"xlabc_{rn}_") as td:
                cc = _run_xsafe_abc_from_prepared(prep, rn, rcmd, td)
                if not cc:
                    return None
                ps = _prescreen_candidate(
                    cc, f"llm_r{r_idx}f{rep_idx}_{label}", top, work_dir,
                    min(35, eda_timeout), eval_mode, constr_path,
                )
                if not ps["ok"]:
                    return None
                return (idx, label, cc, ps["prof"])

        abc_outs = []
        if tasks:
            if workers > 1 and len(tasks) > 1:
                with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
                    abc_outs = [o for o in pool.map(_run_task, tasks) if o is not None]
            else:
                abc_outs = [o for t in tasks if (o := _run_task(t)) is not None]

        # 3) Run Pass-2 complementary polish on the single best Pass-1 output (even if slightly below best).
        pool_all: list[tuple[tuple[float, float, float, int], str, str, dict[str, Any]]] = []
        for idx, label, cc, prof in abc_outs:
            rk = _contender_rank_key(prof, base_area, base_depth, eval_mode, base_delay_ps, idx)
            pool_all.append((rk, label, cc, prof))
        for idx, label, cc, prof, _rsn in raw_contenders:
            rk = _contender_rank_key(prof, base_area, base_depth, eval_mode, base_delay_ps, 10000 + idx)
            pool_all.append((rk, label, cc, prof))
        pool_all.sort(key=lambda x: x[0])

        if pool_all:
            _top_rk, top_lbl, top_rtl, top_prof = pool_all[0]
            p2_prep = _prepare_xsafe_seed(top_rtl, baseline_rtl, top, os.path.join(root_td, "prep_pass2"))
            if p2_prep:
                p2_tasks = [
                    (20000 + i, f"{top_lbl}->{rn}", rn, recipe_map[rn], p2_prep)
                    for i, rn in enumerate(_LLM_CROSS_LAYER_PASS2_RECIPES)
                    if rn in recipe_map
                ]
                if p2_tasks:
                    if workers > 1 and len(p2_tasks) > 1:
                        with ThreadPoolExecutor(max_workers=min(workers, len(p2_tasks))) as pool:
                            p2_outs = [o for o in pool.map(_run_task, p2_tasks) if o is not None]
                    else:
                        p2_outs = [o for t in p2_tasks if (o := _run_task(t)) is not None]
                    for idx, label, cc, prof in p2_outs:
                        rk = _contender_rank_key(prof, base_area, base_depth, eval_mode, base_delay_ps, idx)
                        pool_all.append((rk, label, cc, prof))
                    pool_all.sort(key=lambda x: x[0])

    # 4) Verify only contenders that strictly beat current `best`, best-ranked first.
    seen_verify: set[str] = set()
    for _rk, label, cc, prof in pool_all:
        win_ok, reason = _is_win(prof)
        if not win_ok:
            continue
        k = _local_seed_key(cc)
        if k in seen_verify:
            continue
        seen_verify.add(k)
        vdir = os.path.join(work_dir, f"llm_xl_r{r_idx}f{rep_idx}_{re.sub(r'[^A-Za-z0-9_.-]+', '_', label)}")
        os.makedirs(vdir, exist_ok=True)
        cpath = os.path.join(vdir, "cand.v")
        with open(cpath, "w", encoding="utf-8") as fh:
            fh.write(cc.rstrip() + "\n")
        eq = eda.check_equivalence(
            gold_rtl=baseline_path,
            opt_rtl=cpath,
            top=top,
            equiv_dir=os.path.join(vdir, "equiv"),
            tb_file=state.get("tb_file", ""),
            equiv_tb_mode=state.get("equiv_tb_mode", "file"),
            env_file=state.get("env_file", ".env"),
            timeout=eda_timeout,
            circuit_type=state.get("circuit_type", "auto"),
            enable_formal=bool(state.get("enable_formal", True)),
            formal_timeout=int(state.get("formal_timeout", 12)),
        )
        if eq["ok"]:
            return {
                "rtl": cc,
                "area": float(prof["area"]),
                "seq_area": float(prof.get("seq_area", 0.0)),
                "depth": int(prof["depth"]),
                "delay_ps": prof.get("delay_ps"),
                "crit_path_summary": prof.get("crit_path_summary", ""),
                "summary": prof["summary"],
                "equiv_status": eq["status"],
                "equiv_evidence": eq.get("evidence", ""),
                "equiv_src": eq["tb_source"],
                "recipe": label,
                "reason": reason,
            }
    return None
