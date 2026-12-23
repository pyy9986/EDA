"""Prompt assembly, tactical cards, and compact trajectory formatting for v2."""

from __future__ import annotations

import os
import re
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPTS_DIR = os.path.join(ROOT_DIR, "prompts")

COMB_HINTS = (
    "- 这是纯组合逻辑电路，重点挖掘：公共子表达式共享 (CSE)、退化 MUX/分支合并、"
    "常量折叠、位宽裁剪、进位链与比较器简化。\n"
    "- 严禁改变任何边界条件（如 `<` vs `<=`、溢出回绕行为、无符号/有符号扩展位宽）。"
)

SEQ_HINTS = (
    "- 这是时序逻辑电路，**首要铁律**是保持每个时钟周期的输入输出节拍、握手/valid 延迟周期数、"
    "以及复位有效电平与初值（含未复位寄存器保持行为）100% 不变。\n"
    "- 仅清理无用寄存器与未使用的控制位是不够的（综合器会自动 `opt_clean`），必须实质性压缩组合数据通路、"
    "跨周期共享运算器、或扁平化重复状态译码。"
)

TACTICAL_CARDS: dict[str, dict[str, str]] = {
    "A": {
        "title": "方向 A：结构化多路选择/位路由战术",
        "card": (
            "- **痛点**：子模块封装边界会阻断常量传播（如 `mux(a, 1'b0, sel)` 浪费为整颗 `MUX2`，"
            "改为独立 `mask0` 表达式 `a & ~sel` 可直降 ~43% 面积）；但若粗暴展平为行为级移位，`ltp` 极易突破基线。\n"
            "- **改写范式**：将恒 0/恒 1 输入的多路选择器退化为 `in0 & ~sel` / `in0 | sel`（可封装为紧凑单门子模块保留层级深度），"
            "其余双向位保留 `sel ? in1 : in0`；若 `ltp` 紧张，保持原有平衡级数或重排大跨度选择到末级。\n"
            "- **防坑点**：切勿把所有位直接改写成 `in >> ctrl` 后不检查深度；保证每级输出与基线严格逐位等价。"
        ),
    },
    "B": {
        "title": "方向 B：控制译码 + 增量/累加混合战术",
        "card": (
            "- **痛点**：`case` 控制译码常挂在宽位 `+1`/累加器关键路径底端，且 `if (cnt==0) acc<=x; else acc<=acc+x;` 会多出宽位加载 MUX。\n"
            "- **改写范式**：\n"
            "  1) 组合 `case` 含 Don't-Care 时，直接化简为最小布尔积之和，避免冗余比较位；\n"
            "  2) 迟到 1-bit 控制进宽位 `+1` 时，预计算进位传播前缀（如分块 `all_ones`）再异或/与注入；\n"
            "  3) 累加加载改为操作数门控：`wire [W-1:0] base = (|cnt) ? acc : 0; acc <= base + din;` 替代宽位 2:1 MUX；满计数用位与判定替代 `==` 比较器。\n"
            "- **防坑点**：保持 `default: x` 合法值域一致；避免改动使能/复位反馈环路导致 `ltp` 变长。"
        ),
    },
    "C": {
        "title": "方向 C：互斥条件算术/符号-幅值数据通路战术",
        "card": (
            "- **痛点**：互斥 `if/else` 分支中的宽位 `+` 与 `-` 通常不会被综合器自动合并，导致 2~3 套并行加减器 + 宽位结果 MUX。\n"
            "- **改写范式**：抽取单一受控加减器复用，**关键技巧——用位拼接注入 1-bit 进位避免拆成两级加法器**："
            "`wire [W-1:0] b_op = do_sub ? ~b : b; wire [W+1:0] s_ext = {1'b0, a, do_sub} + {1'b0, b_op, do_sub}; "
            "wire [W-1:0] mag = s_ext[W:1];`；复用 `mag == 0` 做零检测，大幅削减算术门与 MUX 面积。\n"
            "- **防坑点**：严格保留原代码溢出回绕与符号判断边界（例如区分 `sum == 0` 与 `a == b`，"
            "以及异号分支的比较方向），切勿用近似语义替换；务必核对位宽切片 `[W:1]`。"
        ),
    },
    "D": {
        "title": "方向 D：级联与流水线宽位算术战术",
        "card": (
            "- **痛点**：① 展开的 `gt = (b < cand); rem = gt ? cand - b : cand;` 会同时综合出重复比较器与减法器；"
            "② 三操作数加法 `a + b + c` 易被拆成两级加法链并映射为冗长 `XOR/XNOR` 树。\n"
            "- **改写范式**：\n"
            "  1) **试减法二合一（位宽铁律）**：对 `W` 位无符号数做试减法时，**必须声明 `W+1` 位差值** "
            "`wire [W:0] sub = {1'b0, x} - {1'b0, y};`，借位位是最高位 `sub[W]`（**严禁**用 `W` 位减法的 `sub[W-1]` 当借位！）；"
            "`y <= x` 为 `~sub[W]`，严格小于 `y < x` 为 `~sub[W] & (|sub[W-1:0])`；\n"
            "  2) **单加法器进位融合**：对 `W` 位 `a + b + cin`（1-bit `cin`），"
            "用 `wire [W+1:0] s_ext = {1'b0, a, cin} + {1'b0, b, cin};` 并取 `s_ext[W+1:1]` 为 `{cout, sum}`，"
            "避免两级串联加法链并大幅缩短 `ltp` 与 `XOR/XNOR` 面积；\n"
            "  3) 裁剪高位恒零信号与死变量，保留流水线拍数与 `o_en` 节拍不变。\n"
            "- **防坑点**：**头号红线**——逐字核对 `<` 与 `<=` 以及 `W+1` 位借位位索引；注意首级与后续级位宽差异。"
        ),
    },
    "E": {
        "title": "方向 E：迭代 FSM 数据通路/存储缓冲控制战术",
        "card": (
            "- **痛点**：① 跨互斥周期的独立 `~x+1` / 加减器未被共享；② 时序块阻塞赋值 `=` 多次修改指针导致重复译码；"
            "③ 宽寄存器仅使用了符号位等个别 bit 却保留完整位宽。\n"
            "- **改写范式**：\n"
            "  1) **跨周期资源复用**：梳理入口预处理、迭代主循环与出口恢复的互斥周期，共享同一套加/取反单元（注意权衡新增 MUX 面积）；\n"
            "  2) **先算 `next_ptr` 单次译码**：将嵌套 `if-else` 展平为基于旧寄存器值的 `push_en`/`pop_en` 与 `ptr_next`，标志位仅译码一次；\n"
            "  3) **位宽裁剪**：仅读单 bit 的保存寄存器压缩为 1-bit。\n"
            "- **防坑点**：时序块若含阻塞赋值 `=`，须先展开为“旧值→组合 next→新值”；逐项核对复位信号是否故意漏复位某输出寄存器，保持完全一致。"
        ),
    },
}


def _load_template(filename: str) -> str:
    path = os.path.join(PROMPTS_DIR, filename)
    return open(path, encoding="utf-8").read()


PORTFOLIO_DIRECTIVES: dict[str, str] = {
    "area_share": (
        "\n\n### 本分支主攻方向：资源共享与控制化简路线（优先极小面积）\n"
        "- 重点执行：合并互斥加减/取反单元、用操作数门控替代宽位加载 MUX、"
        "消除退化选择门、扁平化重复状态/满空译码、裁剪无用高位或死寄存器。\n"
        "- 在满足 `ltp <= 基线` 前提下，尽最大可能压低芯片总面积。"
    ),
    "arch_balance": (
        "\n\n### 本分支主攻方向：算术微架构与关键路径平衡路线（优先低延时+紧凑面积）\n"
        "- 重点执行：用 `{1'b0,a,cin} + {1'b0,b,cin}` 取 `[W+1:1]` 实现单加法器进位融合、"
        "解耦迟到控制信号到进位链末级、平衡多路选择/归约树或保留极简层级子模块。\n"
        "- 在显著压缩或保持 `ltp` 的前提下同步降低组合门面积。"
    ),
    "seq_ctrl_flatten": (
        "\n\n### 本时序分支主攻方向：控制扁平化与单次译码（优先极小面积）\n"
        "- 将时钟块内多分支阻塞赋值 `=` 展开为“组合次态块 + 非阻塞寄存器更新”，"
        "把重复状态/满空/指针判断合并为基于次态的一次译码。\n"
        "- 严格保持未复位寄存器与显式 `'x` 语义，端口、位宽与功能完全不变；"
        "在满足 `ltp <= 基线` 的前提下压缩面积。"
    ),
    "seq_datapath_balance": (
        "\n\n### 本时序分支主攻方向：数据通路平衡与跨周期资源共享（优先低延时+紧凑面积）\n"
        "- 在互斥分支/周期之间共享宽位加减、取反与比较运算器，用操作数门控替代宽位加载选择器；"
        "把迟到控制信号从长进位链中解耦，严守 `ltp <= 基线`。\n"
        "- 保持全部寄存器更新时序、复位行为与显式 `'x` 语义不变。"
    ),
}


def should_use_experience(state: dict[str, Any]) -> bool:
    """Skill-mode gate: off / always / on_stall (inject only after a stalled round)."""
    mode = str(state.get("skill_mode", "always") or "always")
    if mode == "off":
        return False
    if mode == "always":
        return True
    if mode == "on_stall":
        r_idx = int(state.get("round_idx", 1))
        stalled = (
            int(state.get("no_improve_streak", 0)) > 0
            or int(state.get("best_round", 0)) < r_idx - 1
            or state.get("action_mode") == "depth_fix"
        )
        return r_idx > 1 and stalled
    return True


def format_tactical_hints(state: dict[str, Any]) -> str:
    ctype = state.get("circuit_type", "comb")
    base_hints = SEQ_HINTS if ctype == "seq" else COMB_HINTS
    if state.get("strategy") == "langgraph_v1":
        return base_hints

    tags = state.get("archetype_tags") or []
    sections = [base_hints]
    for tag in tags[:2]:
        card = TACTICAL_CARDS.get(tag)
        if card:
            sections.append(f"### {card['title']}\n{card['card']}")
    text = "\n\n".join(sections)
    focus = state.get("portfolio_focus", "")
    if focus in PORTFOLIO_DIRECTIVES:
        text += PORTFOLIO_DIRECTIVES[focus]
    db_path = state.get("experience_db", "")
    if db_path and should_use_experience(state):
        from agent import experience

        s_hints, a_hints = experience.retrieve_experience(
            db_path,
            circuit_type=ctype,
            tags=list(tags or []),
            limit=2,
        )
        if s_hints:
            text += "\n\n### 历史跨电路验证有效经验（可选参考）\n" + "\n".join(f"- {s}" for s in s_hints)
        if a_hints:
            text += "\n\n### 历史失败反模式警示（务必避开）\n" + "\n".join(f"- {a}" for a in a_hints)
    return text


def format_history_summary(
    history: list[dict[str, Any]],
    base_area: float | None = None,
    base_depth: int | None = None,
    max_items: int = 6,
) -> str:
    if not history:
        return "- (尚无历史轮次)"
    recent = history[-max_items:]
    lines: list[str] = []
    for item in recent:
        r = item.get("round", "?")
        rep = item.get("repair", 0)
        tag = f"R{r}" if rep == 0 else f"R{r}-fix{rep}"
        mode = item.get("mode", "")
        status = item.get("status", "")
        area = item.get("area")
        depth = item.get("depth")
        note = item.get("note", "")
        if area is not None and depth is not None:
            area_str = f"{area:.3f}µm²"
            if base_area and base_area > 0:
                pct = (float(area) - float(base_area)) / float(base_area) * 100.0
                area_str += f" ({pct:+.1f}%)"
            depth_str = f"{depth}"
            if base_depth is not None and int(depth) > int(base_depth):
                depth_str += f" (>基线{base_depth}, 超+{int(depth) - int(base_depth)})"
            elif base_depth is not None and int(depth) < int(base_depth):
                depth_str += f" (<基线{base_depth})"
            lines.append(
                f"- {tag} ({mode}): area={area_str}, ltp={depth_str}, status={status} — {note}"
            )
        else:
            lines.append(f"- {tag} ({mode}): status={status} — {note}")
    return "\n".join(lines)


def build_init_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_optimize_v2.md")
    ctype = state.get("circuit_type", "comb")
    ctype_label = "时序逻辑 (Sequential)" if ctype == "seq" else "组合逻辑 (Combinational)"
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{DETECTED_ARCHETYPES}}": state.get("archetype_summary", "通用 RTL"),
        "{{BASELINE_METRICS}}": state.get("base_summary", ""),
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state),
        "{{RTL_SOURCE}}": state.get("baseline_rtl", ""),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl


def build_repair_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_repair.md")
    failed_rtl = state.get("candidate_rtl") or state.get("last_raw_response", "")[:1500]
    error_summary = state.get("last_error", "(no error details)")
    if state.get("fail_stage") == "equiv":
        from agent import eda as _eda

        error_summary = _eda.summarize_error_note("equiv", error_summary, max_chars=700)
    replacements = {
        "{{TOP}}": state.get("top", ""),
        "{{FAIL_STAGE}}": state.get("fail_stage", "unknown"),
        "{{ERROR_SUMMARY}}": error_summary,
        "{{BASELINE_RTL}}": state.get("baseline_rtl", ""),
        "{{FAILED_RTL}}": failed_rtl,
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl


def build_refine_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_refine.md")
    ctype = state.get("circuit_type", "comb")
    ctype_label = "时序逻辑 (Sequential)" if ctype == "seq" else "组合逻辑 (Combinational)"
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{DETECTED_ARCHETYPES}}": state.get("archetype_summary", "通用 RTL"),
        "{{BASE_AREA}}": f"{state.get('base_area', 0.0):.3f}",
        "{{BASE_DEPTH}}": str(state.get("base_depth", 0)),
        "{{BEST_AREA}}": f"{state.get('best_area', 0.0):.3f}",
        "{{BEST_DEPTH}}": str(state.get("best_depth", 0)),
        "{{BEST_SUMMARY}}": state.get("best_summary") or state.get("base_summary", ""),
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state),
        "{{HISTORY_SUMMARY}}": format_history_summary(
            state.get("history", []),
            base_area=state.get("base_area"),
            base_depth=state.get("base_depth"),
        ),
        "{{BEST_RTL}}": state.get("best_rtl") or state.get("baseline_rtl", ""),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl


def _format_critical_path_hint(ltp_steps: list[str] | None) -> str:
    """Return at most 3 readable lines describing the near_best critical chain."""
    steps = [str(s) for s in (ltp_steps or []) if str(s).strip()]
    if not steps:
        return "（无可用 ltp 明细，请依据上方摘要定位长链）"

    def _signal(step: str) -> str:
        text = re.sub(r"^\s*\d+\s*:\s*", "", step).strip()
        return re.split(r"\s+\(via\s+", text, maxsplit=1)[0].strip() or text

    start = _signal(steps[0])
    end = _signal(steps[-1])
    locs: list[str] = []
    for step in steps:
        for m in re.finditer(r"([A-Za-z0-9_./\\-]+\.(?:v|sv)):(\d+)", step):
            loc = f"{os.path.basename(m.group(1))}:{m.group(2)}"
            if loc not in locs:
                locs.append(loc)
    lines = [f"- 长链起点: {start}", f"- 长链终点: {end}"]
    if locs:
        lines.append("- 关键源码行提示: " + ", ".join(locs[:3]))
    else:
        lines.append("- 中间节点为匿名 $abc$ 单元，仅保留起止端口/寄存器")
    return "\n".join(lines[:3])


def build_depth_fix_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_depth_fix.md")
    ctype = state.get("circuit_type", "comb")
    ctype_label = "时序逻辑 (Sequential)" if ctype == "seq" else "组合逻辑 (Combinational)"
    base_area = float(state.get("base_area", 0.0))
    base_depth = int(state.get("base_depth", 0))
    near_area = float(state.get("near_best_area", base_area))
    near_depth = int(state.get("near_best_depth", base_depth))
    area_delta = ((near_area - base_area) / base_area * 100.0) if base_area > 0 else 0.0
    excess = max(1, near_depth - base_depth)
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{DETECTED_ARCHETYPES}}": state.get("archetype_summary", "通用 RTL"),
        "{{BASE_AREA}}": f"{base_area:.3f}",
        "{{BASE_DEPTH}}": str(base_depth),
        "{{NEAR_AREA}}": f"{near_area:.3f}",
        "{{NEAR_AREA_DELTA}}": f"{area_delta:+.2f}%",
        "{{NEAR_DEPTH}}": str(near_depth),
        "{{DEPTH_EXCESS}}": str(excess),
        "{{NEAR_SUMMARY}}": state.get("near_best_summary") or state.get("base_summary", ""),
        "{{BASE_SUMMARY}}": state.get("base_summary", ""),
        "{{CRITICAL_PATH_HINT}}": _format_critical_path_hint(state.get("near_best_ltp_steps")),
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state),
        "{{HISTORY_SUMMARY}}": format_history_summary(
            state.get("history", []),
            base_area=base_area,
            base_depth=base_depth,
        ),
        "{{NEAR_RTL}}": state.get("near_best_rtl") or state.get("best_rtl") or state.get("baseline_rtl", ""),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl
