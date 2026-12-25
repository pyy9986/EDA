"""Zero-token static RTL archetype classifier based on generic syntax and Yosys stats."""

from __future__ import annotations

import re
from typing import Any

ARCHETYPE_LABELS: dict[str, str] = {
    "A": "结构化多路选择/位路由",
    "B": "控制译码+增量/累加混合",
    "C": "互斥条件算术/符号-幅值数据通路",
    "D": "级联与流水线宽位算术",
    "E": "迭代 FSM 数据通路/存储缓冲控制",
}

_VERILOG_KEYWORDS = {
    "module", "endmodule", "input", "output", "inout", "wire", "reg", "logic",
    "integer", "localparam", "parameter", "assign", "always", "always_ff",
    "always_comb", "always_latch", "if", "else", "case", "casez", "casex",
    "endcase", "default", "for", "while", "begin", "end", "function",
    "endfunction", "task", "endtask", "generate", "endgenerate", "genvar",
    "initial", "posedge", "negedge", "or", "and", "not", "xor", "xnor",
    "nand", "nor", "buf", "signed", "unsigned",
}


def _strip_comments(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"//.*", "", code)
    return code


def _extract_sequential_blocks(clean_code: str) -> list[str]:
    """Extract bodies of clocked always blocks using balanced begin/end scanning."""
    blocks: list[str] = []
    pattern = re.compile(
        r"\balways(?:_ff)?\s*@\s*\([^)]*(?:posedge|negedge)[^)]*\)",
        re.I,
    )
    token_re = re.compile(r"\b(begin|end)\b")
    for m in pattern.finditer(clean_code):
        pos = m.end()
        tail = clean_code[pos:]
        # Skip whitespace before checking for begin
        ws = len(tail) - len(tail.lstrip())
        start = pos + ws
        if clean_code[start:start + 5] == "begin":
            depth = 0
            end_pos = len(clean_code)
            for tm in token_re.finditer(clean_code, start):
                tok = tm.group(1)
                if tok == "begin":
                    depth += 1
                else:
                    depth -= 1
                    if depth == 0:
                        end_pos = tm.end()
                        break
            blocks.append(clean_code[start:end_pos])
        else:
            semi = clean_code.find(";", start)
            if semi != -1:
                blocks.append(clean_code[start:semi + 1])
    return blocks


def _count_submodule_instances(clean_code: str) -> int:
    """Count named-port submodule instantiation statements generically."""
    count = 0
    inst_re = re.compile(
        r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:#\s*\([^;]*\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\.[A-Za-z_][A-Za-z0-9_]*\s*\(",
        re.M,
    )
    for m in inst_re.finditer(clean_code):
        mod_type = m.group(1)
        if mod_type not in _VERILOG_KEYWORDS:
            count += 1
    return count


def _remove_for_headers(code: str) -> str:
    return re.sub(r"\bfor\s*\([^)]*\)", "", code)


def _count_wide_arith_ops(clean_code: str) -> tuple[int, int]:
    """Count non-trivial wide add/sub operations (excluding for-headers, ~x+1, and +/-1)."""
    stripped = _remove_for_headers(clean_code)
    # Remove unary invert-plus-one patterns so they are counted separately
    stripped = re.sub(r"~\s*[^\s;,)+\-]+\s*\+\s*(?:\d+'[bdh]0*1\b|'d1\b|'b1\b|1\b)", " _NEG1_ ", stripped)
    stripped = re.sub(r"~\{[^}]+\}\s*\+\s*(?:\d+'[bdh]0*1\b|'d1\b|'b1\b|1\b)", " _NEG1_ ", stripped)

    # Ignore constant +1 / -1 increments like cnt + 1, SP - 1'b1
    add_ops = 0
    for m in re.finditer(r"([A-Za-z0-9_\[\]:\)\$'}]+)\s*\+\s*([A-Za-z0-9_\[\]:\(\$'~{]+)", stripped):
        rhs = m.group(2).strip()
        if re.fullmatch(r"(?:\d+'[bdh]0*1|'d1|'b1|1)", rhs):
            continue
        add_ops += 1

    sub_ops = 0
    for m in re.finditer(r"([A-Za-z0-9_\[\]:\)\$'}]+)\s*-\s*([A-Za-z0-9_\[\]:\(\$'~{]+)", stripped):
        lhs = m.group(1).strip()
        rhs = m.group(2).strip()
        # Exclude range syntax like [WIDTH-1:0] or [N-2:0]
        if lhs in ("WIDTH", "DATA_WIDTH", "DAT_WIDTH", "STG_WIDTH", "N", "W", "M") and re.fullmatch(r"\d+", rhs):
            continue
        if re.fullmatch(r"(?:\d+'[bdh]0*1|'d1|'b1|1)", rhs):
            continue
        # Exclude single-char parameter minus constant inside brackets handled by line filter
        sub_ops += 1

    return add_ops, sub_ops


def _count_strict_lt_gt(clean_code: str) -> int:
    """Count strict '<' and '>' comparisons (excluding <=, >=, <<, >>)."""
    no_comments = _remove_for_headers(clean_code)
    # Remove shifts and <= / >= / ->
    tmp = re.sub(r"<<=|>>=|<<<|>>>|<<|>>|<=|>=|->", " ", no_comments)
    return len(re.findall(r"[<>]", tmp))


def _count_three_op_adds(clean_code: str) -> int:
    stripped = _remove_for_headers(clean_code)
    return len(re.findall(r"[^;\n=]+\+[^;\n=+{}]+\+[^;\n=+{}]+", stripped))


def _detect_seq_acc_load(seq_blocks: list[str]) -> bool:
    """Detect counter-driven accumulator with both direct load and self-accumulate branches."""
    if not seq_blocks:
        return False
    combined = "\n".join(seq_blocks)
    has_counter = bool(
        re.search(r"\b([A-Za-z_]\w*)\s*<=\s*\1\s*\+\s*(?:1|1'b1|1'd1|'d1)\b", combined)
    )
    if not has_counter:
        return False
    for blk in seq_blocks:
        acc_regs = set(
            re.findall(r"\b([A-Za-z_]\w*)\s*<=\s*\1\s*\+\s*(?!1\b|1'b1\b|1'd1\b|'d1\b)[^;]+;", blk)
        )
        for reg_name in acc_regs:
            loads = re.findall(
                rf"\b{re.escape(reg_name)}\s*<=\s*([^;]+);",
                blk,
            )
            for rhs in loads:
                rhs_s = rhs.strip()
                if re.fullmatch(r"(?:0|\d+'[bdh]0+|'d0|'b0|" + re.escape(reg_name) + r")", rhs_s):
                    continue
                if "+" not in rhs_s and "-" not in rhs_s:
                    return True
    return False


def _detect_seq_iter_fsm(seq_blocks: list[str]) -> bool:
    """Detect multi-cycle iterative FSM or shift-register feedback loop."""
    for blk in seq_blocks:
        if re.search(r"\bcase[zx]?\s*\(", blk):
            return True
        has_concat_shift = bool(re.search(r"<=\s*\{[^;]+\}", blk))
        has_else_if = bool(re.search(r"\belse\s+if\b", blk))
        has_counter = bool(
            re.search(r"\b([A-Za-z_]\w*)\s*<=\s*\1\s*\+\s*(?:1|1'b1|1'd1|'d1)\b", blk)
        )
        if has_concat_shift and has_else_if and has_counter:
            return True
    return False


def _parse_int_expr(expr: str) -> int | None:
    expr = expr.strip()
    if re.fullmatch(r"\d+", expr):
        return int(expr)
    return None


def _detect_single_bit_wide_regs(clean_code: str) -> list[str]:
    """Find declared wide registers (>=4 bits) that are only ever read at a single constant bit index."""
    wide_regs: list[str] = []
    decl_re = re.compile(
        r"\b(?:reg|logic)\s*\[\s*([^:\]]+)\s*:\s*([^\]]+)\s*\]\s*([^;]+);",
    )
    decl_spans: list[tuple[int, int]] = []
    candidates: list[str] = []

    for m in decl_re.finditer(clean_code):
        hi_raw, lo_raw, names_raw = m.group(1).strip(), m.group(2).strip(), m.group(3)
        # Skip memory arrays like reg [3:0] mem[0:3];
        if "[" in names_raw:
            continue
        hi = _parse_int_expr(hi_raw)
        lo = _parse_int_expr(lo_raw)
        if hi is not None and lo is not None:
            if abs(hi - lo) + 1 < 4:
                continue
        else:
            # Parameterized width declarations are generally wide
            pass
        decl_spans.append((m.start(), m.end()))
        for part in names_raw.split(","):
            name = part.strip().split("=")[0].strip()
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) and name not in _VERILOG_KEYWORDS:
                candidates.append(name)

    if not candidates:
        return []

    # Blank out declaration spans so declarations aren't mistaken for reads
    body_chars = list(clean_code)
    for s, e in decl_spans:
        for i in range(s, e):
            body_chars[i] = " "
    body = "".join(body_chars)

    # Also ignore LHS assignments: name <= ... or name = ... or name[...] <= ...
    for name in dict.fromkeys(candidates):
        read_total = 0
        single_bit_reads = 0
        for m in re.finditer(rf"\b{re.escape(name)}\b", body):
            after = body[m.end():]
            # Check if this occurrence is an LHS assignment target
            if re.match(r"\s*(?:\[[^\]]*\])?\s*(?:<=|=(?!=))", after):
                continue
            read_total += 1
            if re.match(r"\s*\[\s*\d+\s*\]", after):
                single_bit_reads += 1
        if read_total >= 1 and single_bit_reads == read_total:
            wide_regs.append(name)

    return wide_regs


def _detect_structural_hints(
    clean_code: str,
    circuit_type: str,
    seq_blocks: list[str],
    *,
    add_ops: int,
    sub_ops: int,
    strict_cmp_ops: int,
    three_op_add_count: int,
    neg_add_count: int,
    has_if_else: bool,
    has_reg_array: bool,
    has_zero_detect: bool,
    has_seq_blocking: bool,
    has_seq_iter_fsm: bool,
    single_bit_wide_regs: list[str],
) -> list[str]:
    """Extract generic structural bottleneck tags to steer LLM microarchitecture rewrites.

    Purely syntactic/structural; never references benchmark, module, or signal names.
    """
    hints: list[str] = []
    if circuit_type == "seq" and neg_add_count >= 2 and (has_seq_iter_fsm or has_seq_blocking):
        hints.append("iter_multi_twos_comp")
    if has_if_else and add_ops >= 1 and sub_ops >= 1 and has_zero_detect:
        hints.append("mutex_addsub_zero_check")
    if strict_cmp_ops >= 3 and sub_ops >= 3:
        hints.append("cascaded_cmp_sub")
    if circuit_type == "seq" and three_op_add_count >= 2:
        hints.append("pipelined_multi_op_add")
    if circuit_type == "seq" and add_ops >= 1 and (sub_ops >= 1 or has_reg_array):
        # Detect combinational sum/diff feeding a sequential accumulator update
        if re.search(r"\b([A-Za-z_]\w*)\s*<=\s*\1\s*\+\s*[A-Za-z_]\w*", "\n".join(seq_blocks)):
            hints.append("serial_arith_into_acc")
    has_explicit_xz = bool(re.search(r"(?:\d+\s*)?'[bdhBDH][0-9a-fA-F_xXzZ?]*[xXzZ?]", clean_code))
    if circuit_type == "seq" and has_seq_blocking and has_reg_array and has_explicit_xz:
        hints.append("blocking_mem_with_xz")
    if circuit_type == "seq":
        # Generic 1-bit flag register that mirrors a counter's zero/non-zero state:
        # e.g., initialized to 0, set to 1 when counter gets non-zero, cleared to 0 when counter gets 0.
        combined_seq = "\n".join(seq_blocks)
        one_bit_regs = re.findall(r"\b(?:reg|logic)\s+([A-Za-z_]\w*)\s*;", clean_code)
        cnt_regs = re.findall(r"\b([A-Za-z_]\w*)\s*<=\s*\1\s*\+\s*(?:1|\d+'[bdh]0*1|'d1|'b1)\b", combined_seq)
        has_flag_mirror = False
        for fr in set(one_bit_regs):
            if re.search(rf"\b{re.escape(fr)}\s*<=\s*(?:1'b1|'b1|1)\b", combined_seq) and re.search(
                rf"\b{re.escape(fr)}\s*<=\s*(?:1'b0|'b0|0)\b", combined_seq
            ):
                if cnt_regs:
                    has_flag_mirror = True
                    break
        if has_flag_mirror or single_bit_wide_regs:
            hints.append("redundant_ctrl_or_wide_reg")
    return hints


def classify_circuit(
    rtl_source: str,
    circuit_type: str,
    top_cells: list[tuple[str, int, float]],
    total_area: float,
    depth: int,
    ltp_steps: list[str] | None = None,
) -> dict[str, Any]:
    """Classify RTL into generic optimization archetypes (A-E) without hardcoding case/module names."""
    del ltp_steps  # Reserved for future path-aware heuristics
    clean_code = _strip_comments(rtl_source)
    code_no_ranges = re.sub(r"\[[^\]]*\]", "[]", clean_code)

    # ---- Yosys cell area ratios (normalize over combinational cells so DFF area doesn't dilute ratios) ----
    mux_area = 0.0
    xor_area = 0.0
    decode_area = 0.0
    comb_total_area = 0.0
    for name, _cnt, area in top_cells:
        uname = name.upper()
        if uname.startswith(("DFF", "DLH", "DLL", "SDFF", "TLAT")):
            continue
        comb_total_area += area
        if "MUX" in uname:
            mux_area += area
        elif re.search(r"XNOR|XOR|\bFA\b|FA_|HA_", uname):
            xor_area += area
        elif re.search(r"NOR|NAND|AOI|OAI|AND|OR", uname):
            decode_area += area

    denom = comb_total_area if comb_total_area > 0 else (total_area if total_area > 0 else 1.0)
    mux_ratio = mux_area / denom
    xor_ratio = xor_area / denom
    decode_ratio = decode_area / denom

    # ---- Generic RTL structural features ----
    module_defs = re.findall(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)", clean_code)
    submod_insts = _count_submodule_instances(clean_code)
    const_bind_count = len(re.findall(r"\.\w+\s*\(\s*1'b[01]\s*\)", clean_code))
    const_bind_count += len(re.findall(r"\?\s*1'b[01]\s*:\s*[^;\n]+|:\s*1'b[01]\b", clean_code))
    shift_ops = len(re.findall(r"<<|>>", clean_code))

    has_case = bool(re.search(r"\bcase[zx]?\s*\(", clean_code))
    has_dont_care = bool(re.search(r"(?:\d+'b|'b|')[01_]*[xX?]", clean_code))
    has_zero_detect = bool(
        re.search(r"==\s*(?:\d+'[bdh]0+|'d0|'b0|0\b)|\|\s*[A-Za-z_]\w*", clean_code)
    )

    # Remove declarations/ranges for operator counting to avoid [N-1:0] false positives
    add_ops, sub_ops = _count_wide_arith_ops(code_no_ranges)
    wide_arith_ops = add_ops + sub_ops
    strict_cmp_ops = _count_strict_lt_gt(code_no_ranges)
    three_op_add_count = _count_three_op_adds(code_no_ranges)
    neg_add_count = len(
        re.findall(r"~(?:\{[^}]+\}|[^\s;,)+\-]+)\s*\+\s*(?:\d+'[bdh]0*1\b|'d1\b|'b1\b|1\b)", clean_code)
    )
    has_if_else = bool(re.search(r"\bif\s*\(", clean_code) and re.search(r"\belse\b", clean_code))
    has_reg_array = bool(re.search(r"\b(?:reg|logic)\s*\[[^\]]+\]\s*[A-Za-z_]\w*\s*\[[^\]]+\]", clean_code))

    seq_blocks = _extract_sequential_blocks(clean_code) if circuit_type == "seq" else []
    has_seq_blocking = False
    for blk in seq_blocks:
        blk_no_for = _remove_for_headers(blk)
        if re.search(r"(?<![=!<>~&|^+\-])=(?!=)", blk_no_for):
            has_seq_blocking = True
            break

    has_seq_acc_load = _detect_seq_acc_load(seq_blocks) if circuit_type == "seq" else False
    has_seq_iter_fsm = _detect_seq_iter_fsm(seq_blocks) if circuit_type == "seq" else False
    single_bit_wide_regs = _detect_single_bit_wide_regs(clean_code) if circuit_type == "seq" else []

    # ---- Score 5 generic archetypes ----
    scores: dict[str, int] = {k: 0 for k in ARCHETYPE_LABELS}
    reasons: dict[str, list[str]] = {k: [] for k in ARCHETYPE_LABELS}

    # Direction A: Structured mux / bit-routing
    if mux_ratio >= 0.50:
        scores["A"] += 3
        reasons["A"].append(f"MUX单元面积占比高 ({mux_ratio * 100:.1f}%)")
    if len(module_defs) >= 2 and submod_insts >= 4 and xor_ratio < 0.15:
        scores["A"] += 2
        reasons["A"].append(f"存在子模块封装复用 ({submod_insts} 个实例)")
    if (const_bind_count >= 3 or shift_ops >= 2) and xor_ratio < 0.15:
        scores["A"] += 1
        reasons["A"].append("存在常量绑定选择或移位路由")

    # Direction B: Control decode + increment / accumulate hybrid
    if has_case and (circuit_type == "comb" or add_ops >= 1):
        scores["B"] += 2
        reasons["B"].append("case 控制译码驱动增量/数据通路")
    if has_dont_care:
        scores["B"] += 1
        reasons["B"].append("含 Don't-Care (x/?) 译码分支")
    if has_case and add_ops >= 1 and has_zero_detect:
        scores["B"] += 1
        reasons["B"].append("含宽位加法与零检测组合")
    if has_seq_acc_load:
        scores["B"] += 2
        reasons["B"].append("存在计数控载入/累加切换 MUX 模式")
    if xor_ratio >= 0.10 and decode_ratio >= 0.25 and (has_case or has_seq_acc_load):
        scores["B"] += 1
        reasons["B"].append(f"XOR/译码逻辑混合 (XOR {xor_ratio * 100:.1f}%, 译码 {decode_ratio * 100:.1f}%)")

    # Direction C: Mutually exclusive conditional arithmetic / sign-magnitude datapath
    if has_if_else and add_ops >= 1 and sub_ops >= 1 and wide_arith_ops >= 2:
        scores["C"] += 2
        reasons["C"].append(f"互斥 if/else 分支同时含宽位加({add_ops})/减({sub_ops})")
        if strict_cmp_ops >= 1 and not (strict_cmp_ops >= 3 and sub_ops >= 3):
            scores["C"] += 1
            reasons["C"].append("伴随宽位大小比较分支")
    if xor_ratio >= 0.25 and mux_ratio >= 0.05 and has_if_else and add_ops >= 1 and sub_ops >= 1:
        scores["C"] += 1
        reasons["C"].append(f"高比例算术门+选择门 (XOR {xor_ratio * 100:.1f}%, MUX {mux_ratio * 100:.1f}%)")

    # Direction D: Cascaded & pipelined wide arithmetic
    if strict_cmp_ops >= 3 and sub_ops >= 3:
        scores["D"] += 3
        reasons["D"].append(f"成对比较-减法级联 (比较 {strict_cmp_ops}, 减法 {sub_ops})")
    if three_op_add_count >= 2:
        scores["D"] += 3
        reasons["D"].append(f"多处三操作数加法 a+b+c ({three_op_add_count} 处)")
    if wide_arith_ops >= 3:
        scores["D"] += 1
        reasons["D"].append(f"宽位算术运算密集 ({wide_arith_ops} 处)")
    if depth >= 35 and xor_ratio >= 0.25:
        scores["D"] += 1
        reasons["D"].append(f"长进位链 (ltp={depth}, XOR {xor_ratio * 100:.1f}%)")
    if depth >= 45 and total_area >= 300.0:
        scores["D"] += 1
        reasons["D"].append(f"高深度大面积算术通路 (area={total_area:.1f}, ltp={depth})")

    # Direction E: Iterative FSM datapath / storage buffer control (sequential only)
    if circuit_type == "seq":
        if has_seq_blocking:
            scores["E"] += 3
            reasons["E"].append("时序块含阻塞赋值 '='")
        if has_reg_array:
            scores["E"] += 2
            reasons["E"].append("含存储阵列 reg/logic mem[] 读写控制")
        if neg_add_count >= 2:
            scores["E"] += 3
            reasons["E"].append(f"多处独立取反加一 ~x+1 ({neg_add_count} 处)")
        if single_bit_wide_regs:
            scores["E"] += 2
            reasons["E"].append(f"存在仅使用单bit的宽寄存器 ({', '.join(single_bit_wide_regs[:3])})")
        if has_seq_iter_fsm:
            scores["E"] += 2
            reasons["E"].append("含多周期 FSM/迭代移位反馈结构")

    ranked = sorted(
        [(tag, sc) for tag, sc in scores.items() if sc >= 2],
        key=lambda x: (-x[1], x[0]),
    )
    tags = [tag for tag, _ in ranked[:2]]

    structural_hints = _detect_structural_hints(
        clean_code,
        circuit_type,
        seq_blocks,
        add_ops=add_ops,
        sub_ops=sub_ops,
        strict_cmp_ops=strict_cmp_ops,
        three_op_add_count=three_op_add_count,
        neg_add_count=neg_add_count,
        has_if_else=has_if_else,
        has_reg_array=has_reg_array,
        has_zero_detect=has_zero_detect,
        has_seq_blocking=has_seq_blocking,
        has_seq_iter_fsm=has_seq_iter_fsm,
        single_bit_wide_regs=single_bit_wide_regs,
    )

    if tags:
        parts = []
        for t in tags:
            rs = "；".join(reasons[t])
            parts.append(f"方向 {t}（{ARCHETYPE_LABELS[t]}，分={scores[t]}）：{rs}")
        summary = " | ".join(parts)
    else:
        summary = "通用 RTL（未显著命中特定结构标签）"
    if structural_hints:
        summary += f" | 结构瓶颈={','.join(structural_hints)}"

    active_reasons = {t: reasons[t] for t in tags}
    return {
        "tags": tags,
        "scores": scores,
        "reasons": active_reasons,
        "summary": summary,
        "structural_hints": structural_hints,
    }
