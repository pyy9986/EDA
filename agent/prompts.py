"""Prompt assembly and compact trajectory formatting for the optimization agent."""

from __future__ import annotations

import os
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROMPTS_DIR = os.path.join(ROOT_DIR, "prompts")

COMB_HINTS = (
    "- 这是纯组合逻辑电路，请重点挖掘：公共子表达式共享 (CSE)、多余多路选择器/条件分支合并、"
    "常量折叠、冗余位宽裁剪、进位链/比较器结构简化与平衡多路选择树。\n"
    "- 若存在重复实例化的低效门级子模块，可直接改写为等价的简洁行为级/数据流表达，让 Yosys+ABC 全局优化。"
)

SEQ_HINTS = (
    "- 这是时序逻辑电路，**首要铁律**是保持每个时钟周期的输入输出时序节拍、握手/valid 延迟周期数、以及异步/同步复位有效电平与初值 100% 不变。\n"
    "- 请重点挖掘：合并冗余寄存器与中间暂存、消除恒定不变或未使用的状态位、化简状态机译码与计数器比较逻辑、"
    "共享互斥分支中的加法器/比较器/移位器、减少组合逻辑扇出与关键路径级数。\n"
    "- 严禁擅自增减流水线级数、改变输出打拍延迟、或修改复位触发条件。"
)


def _load_template(filename: str) -> str:
    path = os.path.join(PROMPTS_DIR, filename)
    return open(path, encoding="utf-8").read()


def format_history_summary(history: list[dict[str, Any]], max_items: int = 6) -> str:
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
            lines.append(
                f"- {tag} ({mode}): area={area:.3f}µm², ltp={depth}, status={status} — {note}"
            )
        else:
            lines.append(f"- {tag} ({mode}): status={status} — {note}")
    return "\n".join(lines)


def build_init_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_optimize_v2.md")
    ctype = state.get("circuit_type", "comb")
    ctype_label = "时序逻辑 (Sequential)" if ctype == "seq" else "组合逻辑 (Combinational)"
    hints = SEQ_HINTS if ctype == "seq" else COMB_HINTS
    replacements = {
        "{{CIRCUIT_TYPE}}": ctype_label,
        "{{BASELINE_METRICS}}": state.get("base_summary", ""),
        "{{OPTIMIZATION_HINTS}}": hints,
        "{{RTL_SOURCE}}": state.get("baseline_rtl", ""),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl


def build_repair_prompt(state: dict[str, Any]) -> str:
    tpl = _load_template("rtl_repair.md")
    failed_rtl = state.get("candidate_rtl") or state.get("last_raw_response", "")[:1500]
    replacements = {
        "{{TOP}}": state.get("top", ""),
        "{{FAIL_STAGE}}": state.get("fail_stage", "unknown"),
        "{{ERROR_SUMMARY}}": state.get("last_error", "(no error details)"),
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
        "{{BASE_AREA}}": f"{state.get('base_area', 0.0):.3f}",
        "{{BASE_DEPTH}}": str(state.get("base_depth", 0)),
        "{{BEST_AREA}}": f"{state.get('best_area', 0.0):.3f}",
        "{{BEST_DEPTH}}": str(state.get("best_depth", 0)),
        "{{BEST_SUMMARY}}": state.get("best_summary") or state.get("base_summary", ""),
        "{{HISTORY_SUMMARY}}": format_history_summary(state.get("history", [])),
        "{{BEST_RTL}}": state.get("best_rtl") or state.get("baseline_rtl", ""),
    }
    for k, v in replacements.items():
        tpl = tpl.replace(k, v)
    return tpl
