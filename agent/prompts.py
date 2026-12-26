"""Prompt assembly, tactical cards, and compact trajectory formatting for v2."""

from __future__ import annotations

import os
import re
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPTS_DIR = os.path.join(ROOT_DIR, "prompts")
HIGH_SEQ_AREA_PCT = 20.0
_FAIL_SLOTS = ("SYNTH_FAIL", "EQUIV_FAIL", "AREA_NO_GAIN", "DELAY_PS_OVERRUN")

COMB_HINTS = (
    "- 这是纯组合逻辑电路，重点挖掘：公共子表达式共享 (CSE)、退化 MUX/分支合并、"
    "常量折叠、位宽裁剪、进位链与比较器简化。\n"
    "- 先对照上方面积 Top-5 与关键路径画像找主要面积/时序瓶颈，再决定改写；"
    "严禁改变任何边界条件（如 `<` vs `<=`、溢出回绕行为、无符号/有符号扩展位宽）。"
)

SEQ_HINTS = (
    "- 这是时序逻辑电路，**首要铁律**是保持每个时钟周期的输入输出节拍、握手/valid 延迟周期数、"
    "以及复位有效电平与初值（含未复位寄存器保持行为）100% 不变。\n"
    "- **优先轴（full_sta 实证）**：把重复的状态/指针/标志译码改为基于旧状态的一次统一译码；"
    "在不改变存储写地址、使能、空/满回绕边界的前提下共享 `±1` 组合逻辑；再解耦慢复合门与高扇出。\n"
    "- **寄存器压缩强警示**：历史 24/24 个降低 `seq_area` 的候选均因 `delay_ps` 恶化或等价失败而未过红线，"
    "且 Yosys `synth` 已自动裁剪死寄存器与单 bit 读的冗余位。不要盲目删除寄存器或压缩状态位；"
    "只有逐拍等价证明完整且 `delay_ps <= 基线` 时才可尝试。拒绝只做改名或无效清理。"
)

TACTICAL_CARDS: dict[str, dict[str, str]] = {
    "A": {
        "title": "方向 A：位路由/多路选择的结构化数据通路战术",
        "card": (
            "- **诊断**：综合采用 `synth -flatten`，子模块边界会被展平，不能靠保留层级或封装单门子模块来影响时序；"
            "恒 0/1 输入的 MUX 会浪费成整颗选择门，位路由/移位也常映射为多级选择与高扇出控制。\n"
            "- **改写范式**：将恒 0/1 输入的选择器降为 `in & ~sel` / `in | sel` 或直接位运算；"
            "合并重复的位切片/控制译码，共享公共子表达式；把串联选择层级改写为共享或平衡结构，"
            "并对照面积 Top-5 与关键路径画像判断 MUX/复合门/高扇出节点是否为主瓶颈。\n"
            "- **防坑点**：逐位核对选择编码、位宽与输出顺序，不改端口/参数；改完同时核对当前模式的时序护栏、"
            "扇出与面积画像（full_sta 以实际映射后的 `delay_ps` 为准），不得靠更慢的复合门换微小面积。"
        ),
    },
    "B": {
        "title": "方向 B：控制译码 + 增量/累加混合战术",
        "card": (
            "- **痛点**：`case` 控制译码常挂在宽位 `+1`/累加器关键路径底端，且 `if (cnt==0) acc<=x; else acc<=acc+x;` 会多出宽位加载 MUX。\n"
            "- **改写范式**：\n"
            "  1) 合并互补控制条件、最小化 `case` 译码与冗余比较位；组合 `case` 含 Don't-Care 时可用等价最小布尔式；\n"
            "  2) **保留显式的首拍旁路/加载分支**，把首拍选择放在结果侧（如 `next = first ? x : y + z`），"
            "不要为省结果 MUX 把首拍清零下推到加法器输入；\n"
            "  3) 满计数/零检测只共享不增加串行层数的公共子表达式，并核对 `default` 的合法值域。\n"
            "- **full_sta 防坑警示**：把“累加加载”改为操作数门控送入加法器输入（如先按控制位把反馈值清零再相加）"
            "会形成 `控制译码/门控 → 加法器 → 寄存器` 的新关键路径；历史同类改写 `delay_ps +34.5%`。"
            "禁止把操作数门控放进算术进位链前；保持显式首拍旁路加载，并完整保留使能与复位边界。"
        ),
    },
    "C": {
        "title": "方向 C：互斥条件算术/符号-幅值数据通路战术",
        "card": (
            "- **痛点**：互斥 `if/else` 分支中的宽位 `+` 与 `-` 常综合为并行加减器与宽位结果 MUX；"
            "符号、幅值与零检测也常重复计算。\n"
            "- **优先改写**：**保留并行加/减器**，只统一符号、幅值、零检测与可共享的公共子表达式，"
            "让选择发生在算术结果之后；清理重复的动态/零符号扩展。逐一核对“同号、异号且前者大、"
            "异号且后者大、零结果”四类边界，保持原溢出回绕、相等与有符号语义。\n"
            "- **单器融合强警示**：历史中把加减合并为单一受控加减器（操作数取反/选择、LSB 进位注入、"
            "再由进位与零检测选择结果）的 29/29 个候选全部 `delay_ps +24%~+60%`；取反/选择与进位输入"
            "都落在进位链前，符号/零检测又依赖进位输出。仅当关键路径确定不经过该运算器或时序余量充裕时，"
            "才可考虑单器融合，并必须重新证明 `delay_ps <= 基线`。"
        ),
    },
    "D": {
        "title": "方向 D：级联与流水线宽位算术战术",
        "card": (
            "- **痛点**：① 展开的 `gt = (b < cand); rem = gt ? cand - b : cand;` 会同时综合出重复比较器与减法器；"
            "② 三操作数加法 `a + b + c` 易被拆成两级加法链并映射为冗长 `XOR/XNOR` 树。\n"
            "- **改写范式**：\n"
            "  1) **保留独立比较器**：只共享已算出的减法结果作为后续余数/差值，清理重复的零扩展、"
            "位宽转换与无用高位；比较谓词仍由独立比较器给出，不让下一级 MUX 等待减法进位链；\n"
            "  2) 若确实存在可共享的减法中间量，统一用 `W+1` 位差值核对借位/符号与 `<`、`<=` 边界，"
            "**严禁**把 `W` 位减法的最高位误当借位；\n"
            "  3) 多操作数加法/进位融合必须严格证明逐位进位等价，禁止因拼接或重复操作数而错误地多注入进位；"
            "缺少完整等价证明时优先保留原结构，只做平衡树、公共子表达式与位宽清理。\n"
            "- **高风险警示**：用减法借位/符号取代独立比较器的“试减法二合一”历史 4/4 全部 `delay_ps +42%~+66%`；"
            "比较被推到减法进位链末端并串行驱动余数选择，默认禁止。"
        ),
    },
    "E": {
        "title": "方向 E：迭代 FSM 数据通路/存储缓冲控制战术",
        "card": (
            "- **痛点**：① 时序块阻塞赋值 `=` 多次修改指针/标志导致重复译码与重复 `±1` 逻辑；"
            "② 状态/满空/读写使能分别从多个中间表达式重算，形成长控制链。\n"
            "- **改写范式**：\n"
            "  1) **旧状态单次译码**：先显式展开“旧值 → 组合 next → 寄存器更新”，从同一份旧寄存器值一次得到更新使能、"
            "标志与指针次态；不要在存储写入之后再用新值重算旧判定；\n"
            "  2) **共享 `±1` 组合逻辑**：互斥的增/减分支可共享加一/减一的公共结构，但必须保持原更新顺序、"
            "存储写地址、使能与空/满回绕定义逐拍一致；\n"
            "  3) 不改变周期节拍，用公共子表达式与等价控制合并缩短译码链。\n"
            "- **强警示**：不要为降 `seq_area` 盲目删寄存器或压缩状态位——历史 24/24 个此类候选均因延时或等价失败；"
            "Yosys 已自动裁剪死寄存器和单 bit 读的冗余位。任何位宽/状态改写须先证明所有空满/回绕边界与逐拍等价，"
            "并重新核验 `delay_ps <= 基线`。"
        ),
    },
}


def _load_template(filename: str) -> str:
    path = os.path.join(PROMPTS_DIR, filename)
    return open(path, encoding="utf-8").read()


PORTFOLIO_DIRECTIVES: dict[str, str] = {
    "area_share": (
        "\n\n### 本分支主攻方向：资源共享与控制化简路线（优先极小面积）\n"
        "- 重点执行：合并互补控制条件、清理退化选择门/冗余位宽/公共子表达式、把重复状态/满空/指针译码"
        "合并为基于旧状态的一次译码，并在不改写存储写地址与空满回绕边界的前提下共享 `±1` 组合逻辑。\n"
        "- 在满足 `{{TIMING_RAIL}}` 前提下压低完整芯片面积；**不要默认合并宽位加减为单器、"
        "不要用操作数门控替代显式首拍加载、不要盲目删寄存器或压缩状态位**（历史同类候选分别为 "
        "29/29 延时 +24%~+60%、延时 +34.5%、24/24 未过红线）。\n"
        "- 若画像显示 `seq_area` 占比高，先拆解慢复合门与高扇出控制，保留原寄存器和边界语义，"
        "再做可证明等价的公共逻辑共享。"
    ),
    "arch_balance": (
        "\n\n### 本分支主攻方向：算术微架构与关键路径平衡路线（优先低延时+紧凑面积）\n"
        "- 重点执行：**保留独立比较器与并行加/减器**，只共享减法结果/符号/零检测/公共子表达式；"
        "平衡多路选择与归约树，解耦迟到控制信号，并定位慢复合门与高扇出热点（综合已 `synth -flatten`，不要靠保留层级）。\n"
        "- 在严守 `{{TIMING_RAIL}}` 的前提下同步降低组合门面积与关键路径延时；"
        "多操作数进位融合必须证明无重复进位/操作数注入；单器加减融合仅在关键路径不经过该运算器时考虑。"
        "若 `seq_area` 占比高，优先旧状态单次译码、共享 `±1` 与高扇出解耦，不盲目压缩状态位。"
    ),
    "seq_ctrl_flatten": (
        "\n\n### 本时序分支主攻方向：控制扁平化与单次译码（优先极小面积）\n"
        "- 将时钟块内多分支阻塞赋值 `=` 展开为“组合次态块 + 非阻塞寄存器更新”，"
        "把重复状态/满空/指针判断合并为基于**旧状态**的一次译码，并共享 `±1` 组合逻辑。\n"
        "- 严格保持未复位寄存器与显式 `'x` 语义，端口、位宽与功能完全不变；"
        "不得改动存储写地址、使能与空/满回绕边界。高 `seq_area` 时也**不得盲目删寄存器或压缩状态位**："
        "历史 24/24 个降 `seq_area` 候选均未过红线，Yosys 已自动裁剪死寄存器/单 bit 读冗余位；"
        "优先解耦慢复合门与高扇出，并在 `{{TIMING_RAIL}}` 下只保留等价证明完整的有益改动。"
    ),
    "seq_datapath_balance": (
        "\n\n### 本时序分支主攻方向：数据通路平衡与跨周期资源共享（优先低延时+紧凑面积）\n"
        "- 在互斥周期之间只共享可证明等价且不经过进位链的公共控制/符号/零检测与 `±1` 逻辑；"
        "**保留并行加/减器和显式首拍旁路加载**，不要强制单器融合或把操作数门控放进进位链前；"
        "把迟到控制信号从长算术链解耦，严守 `{{TIMING_RAIL}}`。\n"
        "- 保持全部寄存器更新时序、存储写地址、空/满回绕、复位与显式 `'x` 语义不变；"
        "不要盲目删除寄存器/压缩状态位（历史 24/24 降 `seq_area` 候选未过红线），优先解耦慢复合门与高扇出。"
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


def _is_full_sta(state: dict[str, Any]) -> bool:
    return str(state.get("eval_mode", "demo") or "demo") == "full_sta"


def _is_weighted_score(state: dict[str, Any]) -> bool:
    return str(state.get("score_mode", "strict") or "strict") == "weighted"


def _timing_rail(state: dict[str, Any]) -> str:
    if _is_full_sta(state):
        if _is_weighted_score(state):
            return "最大化加权分 0.5*面积降幅% + 0.3*延时降幅%（单项回退上限 <= +15%）"
        return "delay_ps <= 基线"
    return "ltp <= 基线"


def _compact_prompt_enabled() -> bool:
    """Deduplicated compact full_sta prompt (opt out via OPTI_COMPACT_PROMPT=0 for ablation)."""
    raw = os.environ.get("OPTI_COMPACT_PROMPT")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "off", "no", "")


def _bare_prompt_enabled() -> bool:
    """Bare prompt ablation switch (OPTI_BARE_PROMPT=1 drops tactical cards & STA guidance)."""
    raw = os.environ.get("OPTI_BARE_PROMPT")
    if raw is None:
        return False
    return raw.strip().lower() not in ("0", "false", "off", "no", "")


_STRUCTURAL_HINT_GUIDANCE: dict[str, str] = {
    "iter_multi_twos_comp": (
        "**迭代多二补码(`~x+1`)**：**注意 Yosys `opt_clean` 已自动裁剪未读影子寄存器与只读单 bit 的宽寄存器，"
        "禁止把轮次浪费在仅删除死寄存器上！** 真正能省 FF/面积的做法：把同步于非零计数的 1-bit 运行标志改为组合 `|cnt`、"
        "把符号扩展 MSB 寄存器改为 `|lo`、消除 `-abs(x)` 双取反（当条件含 `x[W-1]` 时等价于 `cond ? {1'b1, x} : ~{1'b0, x} + 1`）；"
        "非关键输出条件取反可改共享 OR-前缀（`orp[0]=0; orp[W-1:1]=orp[W-2:0]|x[W-2:0]; y=x^({W{c}}&orp)`）；"
        "务必保留 `divisor==0` 与复位边界。"
    ),
    "mutex_addsub_zero_check": (
        "**互斥加减+零检测**：合并重复的 `a+b`/`b+a`；优先**保留并行 `a-b` 与 `a+b`**，"
        "把 `(a+b)==0` 替换为无进位链零和检测 `~(|((a^b) ^ {(a|b)[W-2:0], 1'b0}))`；"
        "可用 `{0,a}-{0,b}` 借位与 `a==b` 共享比较；后端会自动施加并行前缀与 ABC9/LUT4 精修。"
    ),
    "cascaded_cmp_sub": (
        "**级联比较-减法链**：保持每级精确 `<` vs `<=` 与位宽截断语义（勿随意改为有符号/非恢复式而破坏截断边界）；"
        "优先清理重复零扩展与无用高位，使每级仅用最小有效位宽，后端会自动执行借位前缀与 LUT4 精修。"
    ),
    "pipelined_multi_op_add": (
        "**多级流水线宽位加法**：可把前级操作数预加前移，并消除中间级冗余使能（仅末级保留使能），"
        "或改写为分块预加 + 末级进位跳过/并行前缀；务必保持每个输出延迟周期数与复位初值 100% 不变。"
    ),
    "serial_arith_into_acc": (
        "**串行算术入累加器**：**不要浪费轮次只删未读影子寄存器（Yosys 已自动裁剪），且严禁改动累加使能/空满门控条件！**"
        "若存在 `a+b`、`a-b`、`b-a`、`a>b` 再进累加器，可折叠为单受控加减器（**此时无需再保留独立 `a>b` 比较器**）："
        "`d = {1'b0, a} + (op_sub ? {1'b1, ~b} : {1'b0, b}) + op_sub; neg = op_sub & d[W]; mag = d ^ {(W+1){neg}};`"
        "**切勿单独生成 `term = mag + neg; acc <= acc + term;`（会多一级串联加法器！）**，"
        "请直接把 `+ neg` 折入累加器：`acc_next = (first ? 0 : acc) + {pad, mag} + neg;`（单级加法完成）；"
        "若含 `2^k` 深度缓冲计数器，可将 `< 2^k` 化简为 `!cnt[k]`、`> 0` 化简为 `|cnt`、互斥增减合并为 `if (wr ^ rd) cnt <= wr ? cnt+1 : cnt-1`"
        "（**不要**用 `cnt[k]` 替代 `== 2^k`，以免不可达状态破坏归纳等价），模 `2^m` 计数器可省去冗余满值清零分支。"
        "后端会自动叠加 `carry-fuse-prefix-bk` 与 ABC9 精修。"
    ),
    "blocking_mem_with_xz": (
        "**阻塞赋值存储控制(含'x)**：展开为旧状态单次译码 + 共享指针 `±1` + 精确写使能，"
        "100% 保留所有 `'x` 赋值分支、以及复位分支中原本未赋值寄存器的保持语义。"
    ),
    "redundant_ctrl_or_wide_reg": (
        "**潜在冗余寄存器**：**Yosys `opt_clean` 已自动裁剪未读影子寄存器与只读单 bit 的宽寄存器，"
        "禁止把轮次浪费在仅删除死寄存器上！** 请集中精力替换真正存活的冗余状态："
        "恒等于 `|cnt` 的 1-bit 运行标志、恒等于 `|lo` 的符号扩展 MSB 寄存器，或重复的算术/控制译码，"
        "并核对复位与握手周期逐拍等价。"
    ),
}


def _structural_hints_guidance(state: dict[str, Any]) -> str:
    if not _is_full_sta(state) or not _is_weighted_score(state) or _bare_prompt_enabled():
        return ""
    hints = list(state.get("structural_hints") or [])
    if not hints:
        return ""
    lines = ["\n\n### 微架构突破指引（后端将自动叠加并行前缀 + ABC9/LUT4/MFS2 精修，请专注结构重构）"]
    for h in hints:
        txt = _STRUCTURAL_HINT_GUIDANCE.get(h)
        if txt:
            lines.append(f"- {txt}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _full_sta_note(weighted: bool = False) -> str:
    if _compact_prompt_enabled():
        if weighted:
            return (
                "### full_sta 加权要点\n"
                "- 优先结构重构：消冗余寄存器/标志/死影子、合并重复算子与公共使能、无进位零和检测、串行算术折入进位、旧状态单次译码与流水使能下沉；"
                "后端会自动对你输出的清晰行为级 RTL 施加并行前缀与 ABC9/LUT4/MFS2 精修，`synth -flatten` 已展平层级。"
            )
        return (
            "### 完整面积与 ABC Liberty STA 约束（full_sta）\n"
            "- 完整面积含 `dfflibmap` 寄存器；时序硬红线为 `delay_ps <= 基线`（`ltp` 仅参考）。\n"
            "- 避免堆叠 `OAI33_X1`/`AOI222_X1`/`FA`/`HA` 慢复合门、高扇出、单器加减融合、减法借位代比较或操作数门控入进位链；"
            "不盲目删寄存器（除非逐拍等价且 `delay_ps <= 基线`）。`synth -flatten` 已展平层级。"
        )
    return (
        "### 完整面积与 ABC Liberty STA 专项约束（full_sta 原生口径）\n"
        "- **面积包含 `dfflibmap` 映射后的寄存器面积**：高 `seq_area` 不等于优先砍寄存器。"
        "历史 24/24 个降低 `seq_area` 的候选均因 `delay_ps` 恶化或等价失败而未过红线，"
        "且 Yosys `synth` 已自动裁剪死寄存器、单 bit 读寄存器与其他冗余位。不要盲目删除寄存器/压缩状态位；"
        "优先基于旧状态单次译码、在不改存储写地址/空满回绕边界下共享 `±1` 组合逻辑，"
        "再解耦慢复合门与高扇出。\n"
        "- **时序硬红线是 ABC Liberty `delay_ps <= 基线`**（`INV_X1` / `10 fF` / `WireLoad=none`）；"
        "`ltp` 仅是级数参考，不是接受护栏。严禁靠堆叠 `OAI33_X1`/`AOI222_X1`/`FA`/`HA` 等慢复合门"
        "或制造高扇出来换面积；也严禁把操作数门控下推到算术进位链前（历史 `delay_ps +34.5%`）、"
        "强制合并宽位加减为单器（29/29 延时 +24%~+60%）或用减法借位替代独立比较器"
        "（4/4 延时 +42%~+66%）。综合已 `synth -flatten`，不要靠封装子模块或保留层级影响映射。"
    )


def _seq_area_guidance(state: dict[str, Any], stage: str = "base") -> str:
    """Full-STA-only guidance when registers dominate total area."""
    if not _is_full_sta(state) or _bare_prompt_enabled():
        return ""
    if stage == "best":
        area = state.get("best_area", state.get("base_area"))
        seq = state.get("best_seq_area", state.get("base_seq_area"))
        label = "当前最优"
    else:
        area = state.get("base_area")
        seq = state.get("base_seq_area")
        label = "基线"
    try:
        area_f = float(area)
        seq_f = float(seq)
    except (TypeError, ValueError):
        return ""
    if area_f <= 0.0 or seq_f <= 0.0:
        return ""
    pct = seq_f / area_f * 100.0
    if pct < HIGH_SEQ_AREA_PCT:
        return ""
    if _compact_prompt_enabled():
        return (
            f"\n\n### 高 seq_area 提示（{label} {seq_f:.3f}/{area_f:.3f} µm² = {pct:.1f}%）\n"
            "- 优先做旧状态单次译码、共享互斥 `±1`、拆分慢复合门/高扇出，或可逐拍证明的流水线前移预加；"
            "不盲目删状态位或改变复位/握手节拍。"
        )
    return (
        f"\n\n### 高 seq_area 占比专项诊断（{label} {seq_f:.3f}/{area_f:.3f} µm² = {pct:.1f}%）\n"
        "- **先看边界与组合控制，不要先砍寄存器**：历史 24/24 个降低 `seq_area` 的候选均因 `delay_ps` "
        "恶化或等价失败而未过红线，Yosys `synth` 也已自动裁剪死寄存器、单 bit 读寄存器与无扇出高位。"
        "盲目删除寄存器/压缩状态位风险极高。\n"
        "- **full_sta 优先轴**：基于旧状态的一次性译码；在不改动存储写地址、使能、空/满回绕与更新顺序的"
        "前提下共享 `±1` 组合逻辑；拆分或解耦慢复合门与高扇出，只共享公共子表达式。\n"
        "- 若仍要尝试寄存器位宽/状态编码组合改写，必须先证明同拍旧值到次态的映射对全部可达状态等价、"
        "逐拍保持端口时序/握手与复位/未复位/`'x` 语义，并重新验证 `delay_ps <= 基线`；不得用延时回退换面积。"
    )


def _four_state_guard(state: dict[str, Any]) -> str:
    """One-line generic four-state literal guard when the baseline has explicit x/z."""
    if not _has_explicit_xz_source(state.get("baseline_rtl", "")):
        return ""
    return (
        "\n- **四态字面量铁律**：源码含显式 'x/'z 赋值，必须原样保留所有 'x/'z 赋值分支与触发条件，"
        "严禁改为 0/保持旧值/删除，否则必触发四态等价失败。"
    )


def _has_explicit_xz_source(source: Any) -> bool:
    text = str(source or "")
    if not text:
        return False
    try:
        from agent import local_opt

        return bool(local_opt._has_explicit_xz(text))
    except Exception:
        return False


def format_tactical_hints(state: dict[str, Any]) -> str:
    ctype = state.get("circuit_type", "comb")
    is_full_sta = _is_full_sta(state)
    if _bare_prompt_enabled():
        return (
            "- 在保证功能 100% 等价与不恶化时序护栏的前提下，尽量降低综合面积。"
            + _four_state_guard(state)
        )
    if _compact_prompt_enabled():
        base_hints = (
            "- **时序铁律**：保持每拍接口时序、复位初值与未复位保持行为 100% 不变；"
            "优先旧状态单次译码、共享互斥 `±1` 与组合公共子表达式、解耦慢复合门与高扇出。"
            if ctype == "seq" else
            "- **组合重点**：挖掘公共子表达式共享 (CSE)、退化分支合并、布尔化简、位宽清理与关键路径平衡，严守边界条件。"
        )
    else:
        base_hints = SEQ_HINTS if ctype == "seq" else COMB_HINTS
    if state.get("strategy") == "langgraph_v1":
        return (
            base_hints
            + ("\n\n" + _full_sta_note(_is_weighted_score(state)) if is_full_sta else "")
            + _four_state_guard(state)
        )

    tags = state.get("archetype_tags") or []
    hints_set = set(state.get("structural_hints") or [])
    sections = [base_hints]
    for tag in tags[:1 if _compact_prompt_enabled() else 2]:
        card = TACTICAL_CARDS.get(tag)
        if card:
            if _compact_prompt_enabled():
                # Keep all constructive rewriting bullets and trim repeated negative stats
                card_lines = [
                    ln for ln in card["card"].splitlines()
                    if not any(k in ln for k in ("历史 24/24", "29/29 个候选", "4/4 全部", "历史同类改写"))
                    and not (
                        tag == "C"
                        and "serial_arith_into_acc" in hints_set
                        and "单器融合" in ln
                    )
                    and not (
                        tag == "B"
                        and "serial_arith_into_acc" in hints_set
                        and ("首拍清零下推" in ln or "保留显式的首拍旁路" in ln)
                    )
                ]
                sections.append(f"### {card['title']}\n" + "\n".join(card_lines))
            else:
                sections.append(f"### {card['title']}\n{card['card']}")
    text = "\n\n".join(sections)
    focus = state.get("portfolio_focus", "")
    if focus in PORTFOLIO_DIRECTIVES:
        text += PORTFOLIO_DIRECTIVES[focus].replace("{{TIMING_RAIL}}", _timing_rail(state))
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
    if is_full_sta:
        text += "\n\n" + _full_sta_note(_is_weighted_score(state))
        text += _structural_hints_guidance(state)
    text += _four_state_guard(state)
    return text


def _history_slot(
    item: dict[str, Any],
    *,
    base_delay_ps: float | None = None,
    eval_mode: str = "demo",
) -> tuple[str, float | None, float | None]:
    """Return (typed failure slot, delay overrun ps, delay overrun pct) for one attempt."""
    over_ps: float | None = None
    over_pct: float | None = None
    delay_ps = item.get("delay_ps")
    if eval_mode == "full_sta" and delay_ps is not None and base_delay_ps is not None:
        try:
            delay_f = float(delay_ps)
            base_f = float(base_delay_ps)
            if base_f > 0 and delay_f > base_f + 1e-6:
                over_ps = delay_f - base_f
                over_pct = over_ps / base_f * 100.0
        except (TypeError, ValueError):
            pass
    if over_ps is None and item.get("delay_overrun_ps") is not None:
        try:
            over_ps = float(item["delay_overrun_ps"])
            over_pct = float(item.get("delay_overrun_pct")) if item.get("delay_overrun_pct") is not None else None
        except (TypeError, ValueError):
            over_ps = None

    explicit = str(item.get("failure_slot") or item.get("failure_type") or "")
    if explicit in _FAIL_SLOTS:
        return explicit, over_ps, over_pct
    status = str(item.get("status") or "")
    note = str(item.get("note") or "")
    if status == "SYNTH_FAIL" or status.startswith("SYNTH_F"):
        return "SYNTH_FAIL", over_ps, over_pct
    if status.startswith("EQUIV_"):
        return "EQUIV_FAIL", over_ps, over_pct
    if over_ps is not None:
        return "DELAY_PS_OVERRUN", over_ps, over_pct
    if status in ("PRESCREEN_SKIP", "DUP_SKIP"):
        return "AREA_NO_GAIN", None, None
    if status == "PASS" or item.get("verified_ok"):
        if "NEW BEST" in note or "救活" in note or "accepted" in note.lower():
            return "", None, None
        return "AREA_NO_GAIN", None, None
    return "", None, None


def format_history_summary(
    history: list[dict[str, Any]],
    base_area: float | None = None,
    base_depth: int | None = None,
    max_items: int = 6,
    *,
    base_delay_ps: float | None = None,
    eval_mode: str = "demo",
) -> str:
    if not history:
        return "- (尚无历史轮次)"
    # The summary drives the next LLM action: prefer LLM rounds (round >= 1) and
    # keep local 0-token attempts only when no LLM attempt exists yet.
    scoped: list[dict[str, Any]] = []
    for item in history:
        try:
            r_num = int(item.get("round", 0) or 0)
        except (TypeError, ValueError):
            r_num = 0
        if r_num >= 1:
            scoped.append(item)
    if not scoped:
        # Collapse verbose R0 local search rows into one compact summary line.
        local_only = [
            it for it in history
            if str(it.get("mode", "")).startswith("local_")
        ]
        if len(local_only) > 2:
            wins = [
                it for it in local_only
                if "NEW BEST" in str(it.get("note", "")) or it.get("status") == "PASS"
            ]
            best_loc = wins[-1] if wins else local_only[-1]
            a_val = best_loc.get("area")
            d_val = best_loc.get("delay_ps")
            pct = (
                f" ({(float(a_val) - float(base_area)) / float(base_area) * 100.0:+.1f}%)"
                if a_val is not None and base_area and base_area > 0 else ""
            )
            dp = f", delay={float(d_val):.2f}ps" if d_val is not None else ""
            return (
                f"- R0 (local_summary, {len(local_only)} tries): "
                f"area={f'{float(a_val):.3f}µm²' if a_val is not None else 'N/A'}{pct}{dp}, "
                f"ltp={best_loc.get('depth', '?')} — {str(best_loc.get('note', ''))[:100]}"
            )
        scoped = list(history)
    classified: list[tuple[dict[str, Any], str, float | None, float | None]] = []
    slot_counts = {slot: 0 for slot in _FAIL_SLOTS}
    for item in scoped:
        slot, over_ps, over_pct = _history_slot(
            item, base_delay_ps=base_delay_ps, eval_mode=eval_mode
        )
        classified.append((item, slot, over_ps, over_pct))
        if slot in slot_counts:
            slot_counts[slot] += 1

    lines: list[str] = []
    total_slots = sum(slot_counts.values())
    if total_slots:
        slot_txt = ", ".join(f"{slot}={slot_counts[slot]}" for slot in _FAIL_SLOTS)
        lines.append(f"- 失败槽位统计（LLM 轮次）: {slot_txt}")

    trailing = 0
    for item, _slot, _ops, _opct in reversed(classified):
        note = str(item.get("note") or "")
        status = str(item.get("status") or "")
        if item.get("accepted") is True or (
            status == "PASS" and ("NEW BEST" in note or "救活" in note)
        ):
            break
        trailing += 1
    if trailing >= 2:
        lines.append(
            f"- **停滞提示（最近连续 {trailing} 次无新最优）**：停止重复同一轴；在“组合数据通路微调 ↔ "
            "旧状态单次译码/共享 ±1/控制化简 ↔ 关键路径解耦/高扇出与慢门拆分/迟到控制前移”之间"
            "切换正交优化轴后再试；不要靠盲目删寄存器、压缩状态位或单器融合换面积。"
        )

    recent = classified[-max_items:]
    for item, slot, over_ps, over_pct in recent:
        r = item.get("round", "?")
        rep = item.get("repair", 0)
        tag = f"R{r}" if rep == 0 else f"R{r}-fix{rep}"
        mode = item.get("mode", "")
        status = item.get("status", "")
        area = item.get("area")
        depth = item.get("depth")
        delay_ps = item.get("delay_ps")
        note = str(item.get("note", "") or "").replace("\n", " ")
        slot_txt = ""
        if slot:
            slot_txt = f", FAIL_SLOT={slot}"
            if slot == "DELAY_PS_OVERRUN" and over_ps is not None:
                pct_txt = f" / +{over_pct:.1f}%" if over_pct is not None else ""
                slot_txt += f" (超基线 +{over_ps:.2f} ps{pct_txt})"
        if area is not None and depth is not None:
            area_str = f"{float(area):.3f}µm²"
            if base_area and base_area > 0:
                pct = (float(area) - float(base_area)) / float(base_area) * 100.0
                area_str += f" ({pct:+.1f}%)"
            delay_part = f", delay={float(delay_ps):.2f}ps" if delay_ps is not None else ""
            depth_str = f"{depth}"
            # In full_sta mode ltp is reference-only: do not present ">baseline" as a violation.
            if eval_mode != "full_sta" and base_depth is not None:
                if int(depth) > int(base_depth):
                    depth_str += f" (>基线{base_depth}, 超+{int(depth) - int(base_depth)})"
                elif int(depth) < int(base_depth):
                    depth_str += f" (<基线{base_depth})"
            lines.append(
                f"- {tag} ({mode}): area={area_str}{delay_part}, ltp={depth_str}, "
                f"status={status}{slot_txt} — {note}"
            )
        else:
            lines.append(f"- {tag} ({mode}): status={status}{slot_txt} — {note}")
    return "\n".join(lines)


def _timing_guardrail_text(state: dict[str, Any]) -> str:
    if _is_full_sta(state):
        if _is_weighted_score(state):
            return (
                "**综合得分目标（full_sta 加权模式）**：最大化 `0.5×完整面积降幅% + 0.3×delay_ps降幅%`"
                "（含 `dfflibmap` 寄存器面积；`delay_ps` 约束 `INV_X1 / 10 fF / WireLoad=none`；`ltp` 仅参考；单项不超基线 +15%）。"
                "双赢最佳，也接受高性价比权衡（如少量面积/延时换另一维大幅收益）。"
            )
        return (
            "**时序硬红线（full_sta）**：综合后 ABC Liberty 静态时序 `delay_ps` **严禁大于基线**"
            "（`delay_ps <= 基线`；统一约束 `INV_X1` / `10 fF` / `WireLoad=none`；"
            "`synth -flatten` 后经 `dfflibmap` 与 ABC 映射）。`ltp` 仅作级数参考，不是本模式护栏；"
            "在此前提下尽可能降低完整芯片面积（`Chip area`，含 `dfflibmap` 寄存器面积），并尽量同步降低 `delay_ps`。"
        )
    return (
        "综合后**逻辑深度 (`ltp`) 严禁大于基线**，在此前提下尽可能大幅减小芯片面积 (`Chip area`)，"
        "并尽量压缩关键路径深度。"
    )


def _plan_redline_text(state: dict[str, Any]) -> str:
    if _is_full_sta(state):
        if _is_weighted_score(state):
            return (
                "核对等价性红线（如 `<` vs `<=`、复位与使能保持、阻塞赋值展开顺序），"
                "并估算本次改写对综合加权分 `0.5×面积降幅% + 0.3×延时降幅%` 的净贡献"
            )
        return (
            "核对等价性红线（如 `<` vs `<=`、复位与使能保持、阻塞赋值展开顺序、`delay_ps <= 基线`）"
        )
    return "核对等价性红线（如 `<` vs `<=`、复位与使能保持、阻塞赋值展开顺序、控制 `ltp <= 基线`）"


def _metric_comparison_text(state: dict[str, Any]) -> str:
    base_area = float(state.get("base_area", 0.0) or 0.0)
    best_area = float(state.get("best_area", base_area) or base_area)
    base_depth = int(state.get("base_depth", 0) or 0)
    best_depth = int(state.get("best_depth", base_depth) or base_depth)
    if _is_full_sta(state):
        bd = state.get("base_delay_ps")
        od = state.get("best_delay_ps")
        if od is None:
            od = bd
        bd_txt = f"{float(bd):.2f} ps" if bd is not None else "N/A"
        od_txt = f"{float(od):.2f} ps" if od is not None else "N/A"
        rail = f"（硬护栏 `delay_ps <= {bd_txt}`；`ltp` 仅作参考）" if bd is not None else "（`ltp` 仅作参考）"
        return (
            f"基线 area={base_area:.3f} µm², delay_ps={bd_txt} → 当前最优 area={best_area:.3f} µm², "
            f"delay_ps={od_txt}{rail}；基线 ltp={base_depth} → 当前 ltp={best_depth}（仅参考）"
        )
    return (
        f"基线 area={base_area:.3f}, ltp={base_depth} → 当前最优 area={best_area:.3f}, ltp={best_depth}"
    )


def build_init_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_optimize_v2.md")
    ctype = state.get("circuit_type", "comb")
    ctype_label = "时序逻辑 (Sequential)" if ctype == "seq" else "组合逻辑 (Combinational)"
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{DETECTED_ARCHETYPES}}": state.get("archetype_summary", "通用 RTL"),
        "{{BASELINE_METRICS}}": state.get("base_summary", ""),
        "{{TIMING_GUARDRAIL}}": _timing_guardrail_text(state),
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state) + _seq_area_guidance(state, "base"),
        "{{PLAN_REDLINE}}": _plan_redline_text(state),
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
    best_summary = state.get("best_summary") or state.get("base_summary", "")
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{DETECTED_ARCHETYPES}}": state.get("archetype_summary", "通用 RTL"),
        "{{METRIC_COMPARISON}}": _metric_comparison_text(state),
        "{{TIMING_GUARDRAIL}}": _timing_guardrail_text(state),
        "{{PLAN_REDLINE}}": _plan_redline_text(state),
        "{{BASE_AREA}}": f"{state.get('base_area', 0.0):.3f}",
        "{{BASE_DEPTH}}": str(state.get("base_depth", 0)),
        "{{BEST_AREA}}": f"{state.get('best_area', 0.0):.3f}",
        "{{BEST_DEPTH}}": str(state.get("best_depth", 0)),
        "{{BEST_SUMMARY}}": best_summary,
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state) + _seq_area_guidance(state, "best"),
        "{{HISTORY_SUMMARY}}": format_history_summary(
            state.get("history", []),
            base_area=state.get("base_area"),
            base_depth=state.get("base_depth"),
            base_delay_ps=state.get("base_delay_ps"),
            eval_mode=str(state.get("eval_mode", "demo") or "demo"),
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
    is_sta = _is_full_sta(state)
    extra_placeholders: dict[str, str] = {}
    if is_sta:
        bd_raw = state.get("base_delay_ps")
        nd_raw = state.get("near_best_delay_ps")
        if nd_raw is None:
            nd_raw = bd_raw
        bd_ps = float(bd_raw) if bd_raw is not None else 0.0
        nd_ps = float(nd_raw) if nd_raw is not None else bd_ps
        excess_ps = max(0.0, nd_ps - bd_ps)
        excess_pct = (excess_ps / bd_ps * 100.0) if bd_ps > 0 else 0.0
        fix_intro = (
            "上一轮我们已找到一个**功能等价 PASS 且面积明显下降**的候选 RTL，但它的 ABC Liberty 静态时序延时 "
            f"(`delay_ps`) 比基线超标 **+{excess_ps:.2f} ps / +{excess_pct:.1f}%**，被时序护栏暂时拦下。"
        )
        fix_title = "`delay_fix`（full_sta 原生：定向压延时）"
        fix_target = (
            f"**保持当前低面积架构的优势，专攻把关键路径延时压回 `delay_ps <= {bd_ps:.2f} ps`**"
            f"（当前 {nd_ps:.2f} ps，超出基线 **+{excess_ps:.2f} ps / +{excess_pct:.1f}%**，"
            f"需至少降低 {excess_ps:.2f} ps；`ltp` 仅作级数参考，不再作为护栏）。"
        )
        extra_constraint = (
            f"- **时序硬红线（full_sta）**：`delay_ps <= {bd_ps:.2f} ps`"
            "（ABC Liberty / `INV_X1` / 10 fF / WireLoad=none）；`ltp` 仅作级数参考。"
            "最终版本仍须面积低于基线且功能等价。"
        )
        diag_heading = "延时对比与关键路径诊断（ABC Liberty STA）"
        near_timing_text = (
            f"**delay_ps={nd_ps:.2f} ps**（超出基线 **+{excess_ps:.2f} ps / +{excess_pct:.1f}%**）"
        )
        base_timing_text = f"**delay_ps={bd_ps:.2f} ps**（ltp={base_depth}，仅参考）"
        fix_tag = "delay_fix"
        guide_heading = "定向压延时建议（full_sta `delay_fix`）"

        crit_parts: list[str] = [
            f"- **超标量（先算清）**：near_best delay_ps={nd_ps:.2f} ps，基线={bd_ps:.2f} ps，"
            f"超出 **+{excess_ps:.2f} ps / +{excess_pct:.1f}%**；`ltp` 仅作级数参考。"
        ]
        near_crit = str(state.get("near_best_crit_path") or "").strip()
        if near_crit:
            crit_parts.append(
                "- **ABC stime -p 关键路径画像（near_best）**：\n"
                + "\n".join("  " + ln for ln in near_crit.splitlines())
            )
        else:
            crit_parts.append(
                "- **ABC stime -p 关键路径画像**：无 near_best 关键路径明细，"
                "请从上方 near_best 摘要的慢门/高扇出与端点定位。"
            )
        ltp_hint = _format_critical_path_hint(state.get("near_best_ltp_steps"))
        crit_parts.append(
            "- **拓扑长链参考（ltp，仅参考）**：\n"
            + "\n".join("  " + ln for ln in ltp_hint.splitlines())
        )
        crit_hint = "\n".join(crit_parts)

        mode_guidance = (
            "### `delay_fix` 定向手段（按画像的慢门/扇出/端点证据选择，不要盲改）\n"
            f"- **硬目标**：从 {nd_ps:.2f} ps 压到 `<= {bd_ps:.2f} ps`，"
            f"至少降低 **{excess_ps:.2f} ps（{excess_pct:.1f}%）**；不能只降 `ltp` 级数。\n"
            "- **慢门堆叠**：若关键路径连续串接 `OAI33_X1`/`AOI222_X1`/`FA`/`HA` 等高输入复合门或进位链，"
            "重排为更浅的串并联/共享结构，拆分宽输入慢门，把可并行的子表达式前移，避免用更慢的复合门换级数。\n"
            "- **高扇出节点**：优先看画像中的最大扇出门与延迟增量热点；拆分/复制驱动、局部重编码或降低共享度以减小负载，"
            "但新增逻辑不得把面积吃回去，最终总 `delay_ps` 必须下降。\n"
            "- **迟到控制信号**：若端点落在寄存器 D/EN 或宽位选择器，将迟到使能/选择提前或改为单级门控，"
            "避免它串入长算术/选择链末端；不要改变周期节拍、复位/使能行为。\n"
            "- **时序—面积双红线**：当前面积 "
            f"{near_area:.3f} µm²（{area_delta:+.2f}% vs 基线）；必须保持面积低于基线并尽量保住已得收益，"
            f"不得简单回退到基线（基线面积 {base_area:.3f} µm²，基线 delay_ps={bd_ps:.2f} ps）。\n"
            "- **若 `seq_area` 占比高**：不要盲目删寄存器/压缩状态位（历史 24/24 降 `seq_area` 候选未过红线）；"
            "优先旧状态单次译码、共享 `±1`、关键路径解耦与高扇出/慢门拆分，所有改写须逐拍等价。"
            "若历史显示同一轴反复失败，按“历史尝试摘要”的停滞提示切换正交轴。"
        )
        plan_ask = (
            f"造成延时超出的关键路径卡在哪类慢门/高扇出/迟到控制信号（引用上方画像的门名、级数、终点与源码行）、"
            f"准备如何至少降低 {excess_ps:.2f} ps（{excess_pct:.1f}%）、以及如何保住面积优势与功能等价。"
        )
        fix_basis = "压延时"
        extra_placeholders = {
            "{{NEAR_DELAY_PS}}": f"{nd_ps:.2f}",
            "{{BASE_DELAY_PS}}": f"{bd_ps:.2f}",
            "{{DELAY_EXCESS_PS}}": f"{excess_ps:.2f}",
            "{{DELAY_EXCESS_PCT}}": f"{excess_pct:.1f}",
        }
    else:
        fix_intro = (
            "上一轮我们已找到一个**功能等价 PASS 且面积明显下降**的候选 RTL，但它的逻辑深度 (`ltp`) "
            f"比基线略超 **+{excess}** 级，被深度护栏暂时拦下。"
        )
        fix_title = "定向压深度 `depth_fix`"
        fix_target = (
            f"**保持当前低面积架构的优势，专攻将关键路径深度压缩至 `ltp <= {base_depth}`"
            f"（当前为 {near_depth}，需至少压低 {excess} 级）！**"
        )
        extra_constraint = ""
        diag_heading = "深度对比与关键路径诊断"
        near_timing_text = f"**ltp={near_depth}**（超出基线 +{excess} 级）"
        base_timing_text = f"**ltp={base_depth}**"
        fix_tag = "depth_fix"
        guide_heading = "定向压深度建议"
        crit_hint = _format_critical_path_hint(state.get("near_best_ltp_steps"))
        mode_guidance = (
            "- 以关键路径长链与门级画像定位瓶颈：若是进位/比较级联，可改并行前缀/进位选择/平衡归约树，"
            "或把迟到控制从进位链中解耦；若是多级选择/移位链，共享或平衡子表达式、减少串行层数"
            "（综合已 `synth -flatten`，不要依赖子模块封装或保留层级）；若是高扇出节点，拆分/复制驱动以缩短关键路径。\n"
            "- 保持当前低面积架构，改完同时检查当前模式护栏（demo 为 `ltp <= 基线`）与面积收益；不允许退回基线。"
        )
        plan_ask = (
            f"造成 `ltp` 超出的具体长链在哪里、准备如何压低至少 {excess} 级、"
            "以及如何保住面积优势与功能等价。"
        )
        fix_basis = "压深度"

    replacements = {
        "{{FIX_INTRO}}": fix_intro,
        "{{FIX_TITLE}}": fix_title,
        "{{FIX_TARGET}}": fix_target,
        "{{FIX_TAG}}": fix_tag,
        "{{EXTRA_CONSTRAINT}}": extra_constraint,
        "{{DIAG_HEADING}}": diag_heading,
        "{{GUIDE_HEADING}}": guide_heading,
        "{{MODE_GUIDANCE}}": mode_guidance,
        "{{PLAN_ASK}}": plan_ask,
        "{{FIX_BASIS}}": fix_basis,
        "{{NEAR_TIMING_TEXT}}": near_timing_text,
        "{{BASE_TIMING_TEXT}}": base_timing_text,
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
        "{{CRITICAL_PATH_HINT}}": crit_hint,
        "{{OPTIMIZATION_HINTS}}": format_tactical_hints(state),
        "{{HISTORY_SUMMARY}}": format_history_summary(
            state.get("history", []),
            base_area=base_area,
            base_depth=base_depth,
            base_delay_ps=state.get("base_delay_ps"),
            eval_mode=str(state.get("eval_mode", "demo") or "demo"),
        ),
        "{{NEAR_RTL}}": state.get("near_best_rtl") or state.get("best_rtl") or state.get("baseline_rtl", ""),
    }
    replacements.update(extra_placeholders)
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl
