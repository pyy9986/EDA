#!/usr/bin/env python3
"""
scripts/test_agent_mock.py —— 零 API 消耗的 LangGraph 全链路自动化验收测试

验证内容（全部调用真实 Yosys + iverilog + LangGraph，不消耗任何 LLM API 额度）：
  1. normal           : 首轮获得真实面积收益，后续无提升触发早停
  2. syntax_repair    : 综合语法报错 -> 自动触发 repair 分支自修复并成功
  3. equiv_repair     : VCD 波形等价失败 -> 自动触发 repair 分支自修复并成功
  4. degrade_rollback : 后续轮次持续等价失败 -> 触发 Best-so-far 安全回滚至 R1 最优解
  5. profile_comb_seq : 验证 Yosys 画像能准确区分组合电路(case1)与时序电路(case5)
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import eda, graph  # noqa: E402
from agent.state import OptState  # noqa: E402


def _run_mock(case_name: str, mock_mode: str, td: str, max_rounds: int = 3, max_repairs: int = 2) -> OptState:
    baseline = os.path.join(ROOT_DIR, "case", case_name, "rtl.v")
    init: OptState = {
        "case_name": case_name,
        "baseline_path": baseline,
        "outdir": os.path.join(td, f"out_{mock_mode}"),
        "work_dir": os.path.join(td, f"work_{mock_mode}"),
        "equiv_tb_mode": "file",
        "max_rounds": max_rounds,
        "max_repairs": max_repairs,
        "patience": 2,
        "max_total_tokens": 30000,
        "mock_mode": mock_mode,
        "exp_tag": f"mock_{mock_mode}",
        "strategy": "langgraph_v1",
        "record_csv": False,
        "start_time": time.time(),
    }
    return graph.run_single_case(init)


def test_scenarios() -> None:
    with tempfile.TemporaryDirectory(prefix="agent_mock_test_") as td:
        # 1. normal
        print("\n=== [Test 1/5] normal (优化 + 早停收敛) ===")
        st1 = _run_mock("case1", "normal", td, max_rounds=4, max_repairs=1)
        assert st1["accepted"], f"Expected accepted=True, got {st1.get('accepted')}"
        assert st1["best_area"] < st1["base_area"], f"Expected area down: {st1['best_area']} vs {st1['base_area']}"
        assert st1["best_depth"] <= st1["base_depth"], f"Depth degraded: {st1['best_depth']} > {st1['base_depth']}"
        assert st1["best_equiv"] == "PASS"
        assert "early_stop" in st1["stop_reason"], f"Expected early stop, got {st1['stop_reason']}"
        assert os.path.isfile(st1["final_rtl_path"]) and os.path.isfile(st1["report_path"])
        print(f"[PASS] normal: area {st1['base_area']:.3f}->{st1['best_area']:.3f}, stop={st1['stop_reason']}")

        # 2. syntax_repair
        print("\n=== [Test 2/5] syntax_repair (综合语法错误自修复) ===")
        st2 = _run_mock("case1", "syntax_repair", td, max_rounds=1, max_repairs=2)
        statuses2 = [h["status"] for h in st2["history"]]
        assert "SYNTH_FAIL" in statuses2, f"Expected SYNTH_FAIL in history, got {statuses2}"
        assert st2["accepted"] and st2["best_equiv"] == "PASS", f"Repair should succeed: {statuses2}"
        assert st2["llm_calls"] == 2, f"Expected 2 LLM calls (1 fail + 1 repair), got {st2['llm_calls']}"
        print(f"[PASS] syntax_repair: history={statuses2}, area={st2['best_area']:.3f}")

        # 3. equiv_repair
        print("\n=== [Test 3/5] equiv_repair (等价性失败自修复) ===")
        st3 = _run_mock("case1", "equiv_repair", td, max_rounds=1, max_repairs=2)
        statuses3 = [h["status"] for h in st3["history"]]
        assert "EQUIV_FAIL" in statuses3, f"Expected EQUIV_FAIL in history, got {statuses3}"
        assert st3["accepted"] and st3["best_equiv"] == "PASS", f"Equiv repair should succeed: {statuses3}"
        assert st3["llm_calls"] == 2, f"Expected 2 LLM calls, got {st3['llm_calls']}"
        print(f"[PASS] equiv_repair: history={statuses3}, area={st3['best_area']:.3f}")

        # 4. degrade_rollback
        print("\n=== [Test 4/5] degrade_rollback (后续轮次失败 -> Best-so-far 安全回滚) ===")
        st4 = _run_mock("case1", "degrade_rollback", td, max_rounds=2, max_repairs=1)
        assert st4["accepted"] and st4["best_round"] == 1, f"Expected rollback to round 1: best_round={st4['best_round']}"
        emitted = open(st4["final_rtl_path"], encoding="utf-8").read()
        assert "~(" not in emitted, "Rollback failed: buggy RTL leaked into final optimized.v!"
        print(f"[PASS] degrade_rollback: kept round 1 best area={st4['best_area']:.3f}, final RTL verified clean")

        # 5. comb vs seq profiling
        print("\n=== [Test 5/5] profile_comb_seq (组合/时序电路画像识别) ===")
        p1 = eda.synthesize_and_profile(
            os.path.join(ROOT_DIR, "case", "case1", "rtl.v"),
            "barrel_shifter",
            os.path.join(td, "prof1"),
            "c1",
        )
        p5 = eda.synthesize_and_profile(
            os.path.join(ROOT_DIR, "case", "case5", "rtl.v"),
            "verified_accu",
            os.path.join(td, "prof5"),
            "c5",
        )
        assert p1["ok"] and p1["circuit_type"] == "comb", f"case1 should be comb: {p1}"
        assert p5["ok"] and p5["circuit_type"] == "seq" and len(p5["top_cells"]) > 0, f"case5 should be seq: {p5}"
        print(f"[PASS] profile_comb_seq: case1={p1['circuit_type']} (area={p1['area']:.3f}), "
              f"case5={p5['circuit_type']} (area={p5['area']:.3f}, cells={len(p5['top_cells'])})")

    print("\n========================================================")
    print("全部 5 项 LangGraph 闭环验收测试通过（0 Token 消耗）！")
    print("========================================================")


if __name__ == "__main__":
    test_scenarios()
