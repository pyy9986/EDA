#!/usr/bin/env python3
"""
scripts/test_agent_mock.py —— 零 API 消耗的 LangGraph v2 全链路自动化验收测试

验证内容（全部调用真实 Yosys + iverilog + LangGraph，不消耗任何 LLM API 额度）：
  1. normal                      : 首轮获得真实面积收益，后续无提升触发早停
  2. syntax_repair               : 综合语法报错 -> 自动触发 repair 分支自修复并成功
  3. equiv_repair                : VCD 波形等价失败 -> 自动触发 repair 分支自修复并成功
  4. degrade_rollback            : 后续轮次持续等价失败 -> 触发 Best-so-far 安全回滚至 R1 最优解
  5. profile_comb_seq            : 验证 Yosys 画像能准确区分组合电路(case1)与时序电路(case5)
  6. classifier_all_cases        : 静态特征分类器在 case1~case8 的通用方向命中与无硬编码检查
  7. extract_verilog_plan_code   : Plan-then-Code 带分析前缀/多代码块/无围栏/截断提取单测
  8. depth_fix_flow              : near_best -> depth_fix -> NEW BEST 完整状态机流转验证
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import json

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import classifier, eda, experience, graph, llm_client, local_opt, prompts  # noqa: E402
from agent.state import OptState  # noqa: E402


def _run_mock(
    case_name: str,
    mock_mode: str,
    td: str,
    max_rounds: int = 3,
    max_repairs: int = 2,
    strategy: str = "langgraph_v2",
) -> OptState:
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
        "strategy": strategy,
        "record_csv": False,
        "start_time": time.time(),
    }
    return graph.run_single_case(init)


def test_classifier_all_cases(td: str) -> None:
    print("\n=== [Test 6/8] classifier_all_cases (静态分类器通用命中 + 无硬编码审查) ===")
    expected = {
        "case1": "A",
        "case2": "B",
        "case3": "C",
        "case4": "D",
        "case5": "B",
        "case6": "E",
        "case7": "D",
        "case8": "E",
    }

    # Anti-hardcoding audit on classifier.py and prompts.py
    forbidden = [
        "barrel_shifter", "fp_rounding", "fixed_point_subtractor", "div_16bit",
        "verified_accu", "LIFObuffer", "verified_adder_64bit", "verified_radix2_div",
        "case1", "case2", "case3", "case4", "case5", "case6", "case7", "case8",
    ]
    for rel in ("agent/classifier.py", "agent/prompts.py"):
        src = open(os.path.join(ROOT_DIR, rel), encoding="utf-8").read()
        for token in forbidden:
            assert not re.search(rf"\b{re.escape(token)}\b", src, re.I), (
                f"Hardcoded identifier '{token}' found in {rel}!"
            )

    for cname, req_tag in expected.items():
        rtl_path = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
        top = eda.detect_top(rtl_path)
        rtl_src = open(rtl_path, encoding="utf-8", errors="replace").read()
        prof = eda.synthesize_and_profile(rtl_path, top, os.path.join(td, "cls", cname), "base")
        assert prof["ok"], f"{cname} baseline synth failed: {prof.get('error')}"
        cls = classifier.classify_circuit(
            rtl_source=rtl_src,
            circuit_type=prof["circuit_type"],
            top_cells=prof.get("all_cells", prof["top_cells"]),
            total_area=prof["area"],
            depth=prof["depth"],
            ltp_steps=prof.get("ltp_steps", []),
        )
        print(f"  - {cname} ({top}, {prof['circuit_type']}): tags={cls['tags']} | scores={cls['scores']}")
        assert req_tag in cls["tags"], f"{cname} expected tag '{req_tag}', got {cls['tags']} (scores={cls['scores']})"
    print("[PASS] classifier_all_cases: 全部 8 个用例通用方向命中且零硬编码！")


def test_extract_verilog_plan_then_code() -> None:
    print("\n=== [Test 7/8] extract_verilog_plan_then_code (Plan-then-Code 提取加固) ===")
    # 1. Chinese plan + single fenced verilog block
    t1 = (
        "优化计划：\n"
        "1. 发现 7 个退化选择器，改为与门。\n"
        "2. 保留平衡树确保 ltp <= 3。\n"
        "```verilog\n"
        "module demo_top(input a, output b);\n"
        "  assign b = a;\n"
        "endmodule\n"
        "```\n"
    )
    ok1, code1, err1 = llm_client.extract_verilog_safe(t1, "demo_top")
    assert ok1 and "module demo_top" in code1 and "优化计划" not in code1, (ok1, err1, code1)

    # 2. Small snippet block inside plan + full module block at end
    t2 = (
        "优化思路：把下面语句\n"
        "```verilog\n"
        "wire x = a & b;\n"
        "```\n"
        "重构为完整模块：\n"
        "```verilog\n"
        "module demo_top(input a, input b, output y);\n"
        "  assign y = a & b;\n"
        "endmodule\n"
        "```\n"
    )
    ok2, code2, err2 = llm_client.extract_verilog_safe(t2, "demo_top")
    assert ok2 and "module demo_top" in code2 and "endmodule" in code2, (ok2, err2, code2)

    # 3. Full module block followed by trailing non-module snippet
    t3 = (
        "```verilog\n"
        "module demo_top(input a, output y);\n"
        "  assign y = ~a;\n"
        "endmodule\n"
        "```\n"
        "补充说明片段：\n"
        "```text\n"
        "assign y = ~a;\n"
        "```\n"
    )
    ok3, code3, err3 = llm_client.extract_verilog_safe(t3, "demo_top")
    assert ok3 and "module demo_top" in code3 and "endmodule" in code3, (ok3, err3, code3)

    # 4. Unfenced raw module surrounded by Chinese prose
    t4 = (
        "以下是优化后的完整代码：\n"
        "module demo_top(input a, output y);\n"
        "  assign y = a;\n"
        "endmodule\n"
        "以上已完成等价性核对。\n"
    )
    ok4, code4, err4 = llm_client.extract_verilog_safe(t4, "demo_top")
    assert ok4 and code4.startswith("module demo_top") and code4.endswith("endmodule"), (ok4, err4, code4)

    # 5. Truncated code missing endmodule must fail cleanly
    t5 = (
        "优化计划：重构模块。\n"
        "```verilog\n"
        "module demo_top(input a, output y);\n"
        "  assign y = a;\n"
        "```\n"
    )
    ok5, _code5, err5 = llm_client.extract_verilog_safe(t5, "demo_top")
    assert not ok5 and "endmodule" in err5, (ok5, err5)

    print("[PASS] extract_verilog_plan_then_code: 5/5 提取边界用例全部通过！")


def test_scenarios() -> None:
    with tempfile.TemporaryDirectory(prefix="agent_mock_test_") as td:
        # 1. normal
        print("\n=== [Test 1/8] normal (优化 + 早停收敛) ===")
        st1 = _run_mock("case1", "normal", td, max_rounds=4, max_repairs=1)
        assert st1["accepted"], f"Expected accepted=True, got {st1.get('accepted')}"
        assert st1["best_area"] < st1["base_area"], f"Expected area down: {st1['best_area']} vs {st1['base_area']}"
        assert st1["best_depth"] <= st1["base_depth"], f"Depth degraded: {st1['best_depth']} > {st1['base_depth']}"
        assert st1["best_equiv"] == "PASS"
        assert "early_stop" in st1["stop_reason"], f"Expected early stop, got {st1['stop_reason']}"
        assert os.path.isfile(st1["final_rtl_path"]) and os.path.isfile(st1["report_path"])
        print(f"[PASS] normal: area {st1['base_area']:.3f}->{st1['best_area']:.3f}, stop={st1['stop_reason']}")

        # 2. syntax_repair
        print("\n=== [Test 2/8] syntax_repair (综合语法错误自修复) ===")
        st2 = _run_mock("case1", "syntax_repair", td, max_rounds=1, max_repairs=2)
        statuses2 = [h["status"] for h in st2["history"]]
        assert "SYNTH_FAIL" in statuses2, f"Expected SYNTH_FAIL in history, got {statuses2}"
        assert st2["accepted"] and st2["best_equiv"] == "PASS", f"Repair should succeed: {statuses2}"
        assert st2["llm_calls"] == 2, f"Expected 2 LLM calls (1 fail + 1 repair), got {st2['llm_calls']}"
        print(f"[PASS] syntax_repair: history={statuses2}, area={st2['best_area']:.3f}")

        # 3. equiv_repair
        print("\n=== [Test 3/8] equiv_repair (等价性失败自修复) ===")
        st3 = _run_mock("case1", "equiv_repair", td, max_rounds=1, max_repairs=2)
        statuses3 = [h["status"] for h in st3["history"]]
        assert "EQUIV_FAIL" in statuses3, f"Expected EQUIV_FAIL in history, got {statuses3}"
        assert st3["accepted"] and st3["best_equiv"] == "PASS", f"Equiv repair should succeed: {statuses3}"
        assert st3["llm_calls"] == 2, f"Expected 2 LLM calls, got {st3['llm_calls']}"
        print(f"[PASS] equiv_repair: history={statuses3}, area={st3['best_area']:.3f}")

        # 4. degrade_rollback
        print("\n=== [Test 4/8] degrade_rollback (后续轮次失败 -> Best-so-far 安全回滚) ===")
        st4 = _run_mock("case1", "degrade_rollback", td, max_rounds=2, max_repairs=1)
        assert st4["accepted"] and st4["best_round"] == 1, f"Expected rollback to round 1: best_round={st4['best_round']}"
        emitted = open(st4["final_rtl_path"], encoding="utf-8").read()
        assert "~(" not in emitted, "Rollback failed: buggy RTL leaked into final optimized.v!"
        print(f"[PASS] degrade_rollback: kept round 1 best area={st4['best_area']:.3f}, final RTL verified clean")

        # 5. comb vs seq profiling
        print("\n=== [Test 5/8] profile_comb_seq (组合/时序电路画像识别) ===")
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
        print(
            f"[PASS] profile_comb_seq: case1={p1['circuit_type']} (area={p1['area']:.3f}), "
            f"case5={p5['circuit_type']} (area={p5['area']:.3f}, cells={len(p5['top_cells'])})"
        )

        # 6. classifier across all 8 cases + anti-hardcode audit
        test_classifier_all_cases(td)

        # 7. extract_verilog_safe robustness
        test_extract_verilog_plan_then_code()

        # 8. near_best -> depth_fix -> NEW BEST
        print("\n=== [Test 8/9] depth_fix_flow (near_best -> depth_fix -> NEW BEST) ===")
        st8 = _run_mock("case1", "depth_fix", td, max_rounds=3, max_repairs=1)
        hist8 = st8["history"]
        assert len(hist8) >= 2, f"Expected >=2 rounds in history, got {hist8}"
        r1, r2 = hist8[0], hist8[1]
        assert r1["status"] == "PASS" and r1["area"] < st8["base_area"] and r1["depth"] > st8["base_depth"], (
            f"R1 should be lower-area near_best above base_depth: {r1} vs base area={st8['base_area']}, ltp={st8['base_depth']}"
        )
        assert "near_best" in r1["note"], f"Expected near_best note on R1, got {r1}"
        assert r2["mode"] == "depth_fix", f"Expected R2 mode=depth_fix, got {r2}"
        assert "NEW BEST" in r2["note"], f"Expected NEW BEST on R2, got {r2}"
        assert st8["accepted"] and st8["best_round"] == 2
        assert st8["best_depth"] <= st8["base_depth"] and st8["best_area"] < st8["base_area"]
        assert st8["best_equiv"] == "PASS"
        print(
            f"[PASS] depth_fix_flow: R1 area={r1['area']:.3f} ltp={r1['depth']}>{st8['base_depth']} (near_best) -> "
            f"R2 depth_fix area={r2['area']:.3f} ltp={r2['depth']}<={st8['base_depth']} (NEW BEST)"
        )

        # 9. portfolio 2-way selection flow
        print("\n=== [Test 9/10] portfolio_flow (2路正交探索择优) ===")
        baseline9 = os.path.join(ROOT_DIR, "case", "case1", "rtl.v")
        init9: OptState = {
            "case_name": "case1",
            "baseline_path": baseline9,
            "outdir": os.path.join(td, "out_portfolio"),
            "work_dir": os.path.join(td, "work_portfolio"),
            "equiv_tb_mode": "auto",
            "enable_formal": True,
            "enable_portfolio": True,
            "max_rounds": 1,
            "max_repairs": 1,
            "patience": 2,
            "max_total_tokens": 30000,
            "mock_mode": "portfolio",
            "exp_tag": "mock_portfolio",
            "strategy": "langgraph_v3",
            "record_csv": False,
            "start_time": time.time(),
        }
        st9 = graph.run_single_case(init9)
        assert st9["portfolio_used"] is True
        assert st9["accepted"] and st9["best_area"] < st9["base_area"] and st9["best_depth"] <= st9["base_depth"]
        assert st9["llm_calls"] == 2, f"Expected 2 portfolio LLM calls in R1, got {st9['llm_calls']}"
        modes9 = [h["mode"] for h in st9["history"]]
        assert "portfolio_A" in modes9, f"Expected loser portfolio_A recorded in history, got {modes9}"
        loser9 = next(h for h in st9["history"] if h["mode"] == "portfolio_A")
        assert loser9["status"] == "PRESCREEN_SKIP", f"Portfolio loser should be PPA-prescreened: {loser9}"
        fp = {"area": 1.23456, "depth": 7, "all_cells": [("X", 2, 1.23456)]}
        assert graph._ppa_fingerprint(fp) == graph._ppa_fingerprint(dict(fp))
        print(
            f"[PASS] portfolio_flow: area {st9['base_area']:.3f}->{st9['best_area']:.3f}, "
            f"equiv={st9['equiv_tb_source']}, calls={st9['llm_calls']}, history_modes={modes9}, "
            f"loser_status={loser9['status']}"
        )

        # 10. v4 zero-token cross-layer local_opt + SEARCH/REPLACE + anti-hardcoding
        print("\n=== [Test 10/10] v4_local_opt_and_patch (0-Token 跨层引擎 + 局部补丁 + 反硬编码) ===")
        forbidden = [
            "barrel_shifter", "fp_rounding", "fixed_point_subtractor", "div_16bit",
            "verified_accu", "LIFObuffer", "verified_adder_64bit", "verified_radix2_div",
            "case1", "case2", "case3", "case4", "case5", "case6", "case7", "case8",
        ]
        for rel in ("agent/local_opt.py", "agent/experience.py"):
            src = open(os.path.join(ROOT_DIR, rel), encoding="utf-8").read()
            for tok in forbidden:
                assert not re.search(rf"\b{re.escape(tok)}\b", src, re.I), (
                    f"Hardcoded identifier '{tok}' found in {rel}!"
                )
        # v5e clean skill library: anonymity, confidence schema, anti-leak write guard.
        clean_db = os.path.join(ROOT_DIR, "experiments", "v5_skills_clean.json")
        clean_text = open(clean_db, encoding="utf-8").read()
        clean_data = json.loads(clean_text)
        forbidden_skill_tokens = forbidden + [
            "SP", "FULL", "dividend_save", "dataOut", "stack_mem", "fifo",
            "fifo_mac_ctrl", "iter_signed_alu",
        ]
        for tok in forbidden_skill_tokens:
            assert not re.search(rf"\b{re.escape(tok)}\b", clean_text, re.I), (
                f"Skill library leaked benchmark/signal identifier: {tok}"
            )
        assert not re.search(r"0x[0-9a-f]+|\b\d+'[bdh][0-9a-fx_]+\b|\.v:\d+", clean_text, re.I)
        for entry in clean_data["skills"]:
            assert entry["confidence"] in ("high", "medium")
            assert len(entry["strategy"]) <= 60 and entry["trials"] >= entry["wins"] >= 1
            assert experience._clean_entry(entry, "skill"), entry
        for entry in clean_data["anti_patterns"]:
            assert len(entry["lesson"]) <= 50 and experience._clean_entry(entry, "anti"), entry
        hints, warnings = experience.retrieve_experience(clean_db, "comb", ["C"], limit=2)
        assert hints and "合并为受控加减器" in hints[0], hints
        assert len("\n".join(hints + warnings)) <= 180, (hints, warnings)
        writable_db = os.path.join(td, "v5_skills_write_guard_probe.json")
        writable = dict(clean_data)
        writable["read_only"] = False
        with open(writable_db, "w", encoding="utf-8") as fh:
            json.dump(writable, fh, ensure_ascii=False)
        n_before = len(experience._load_db(writable_db)["skills"])
        experience.record_skill(
            writable_db, "comb", ["C"], "共享互斥算术并保持原有采样边界", -1.0, -1.0
        )
        assert len(experience._load_db(writable_db)["skills"]) == n_before + 1
        experience.record_skill(
            writable_db, "comb", ["C"], "修复 SP 后 dataOut 保持 4'hF at rtl.v:12", -9.0, -9.0
        )
        experience.record_anti_pattern(
            writable_db, "seq", ["E"], "反例输入 a=0x12345678 时首次差异不一致"
        )
        after = experience._load_db(writable_db)
        assert len(after["skills"]) == n_before + 1 and len(after["anti_patterns"]) == len(clean_data["anti_patterns"])
        experience.record_skill(clean_db, "comb", ["C"], "共享互斥算术并保持原有采样边界", -1.0, -1.0)
        assert open(clean_db, encoding="utf-8").read() == clean_text, "clean skill DB must stay read-only"
        # v5_core C pieces: R1 early-stop + stall score, portfolio prescreen/dedupe, depth-safe polish.
        early_state = {
            "case_name": "early_probe", "top": "dummy", "round_idx": 1, "repair_idx": 0,
            "action_mode": "init",
            "history": [{
                "round": 1, "repair": 0, "mode": "init", "area": 88.0, "depth": 11,
                "status": "PRESCREEN_SKIP", "tokens": 100, "note": "prescreen",
            }],
            "candidate_ok": False, "fail_stage": "prescreen", "last_error": "skip",
            "equiv_status": "ERROR",
            "best_rtl": "module dummy; endmodule\n", "best_area": 90.0, "best_depth": 10,
            "best_summary": "", "best_round": 0, "best_equiv": "PASS",
            "best_equiv_evidence": "VERIFIED-SAT", "accepted": True, "no_improve_streak": 0,
            "base_area": 100.0, "base_depth": 10, "near_best_rtl": "", "near_best_area": 0.0,
            "near_best_depth": 0, "near_best_summary": "", "near_best_round": 0,
            "depth_fix_attempts": 0, "strategy": "langgraph_v4", "max_rounds": 2,
            "patience": 2, "max_total_tokens": 30000, "total_tokens": 120,
            "experience_db": "", "skill_mode": "off", "archetype_tags": ["A"],
            "circuit_type": "comb",
        }
        early_upd = graph.evaluate_node(early_state)
        assert early_upd["stop_reason"] == "r1_early_stop_local_significant", early_upd
        assert abs(early_upd["stall_score"] - 1.0) < 1e-9, early_upd
        assert local_opt._polish_depth_allowed(100.0, 20, 99.5, 21, 25) is False
        assert local_opt._polish_depth_allowed(100.0, 20, 98.0, 21, 25) is True
        assert local_opt._polish_depth_allowed(100.0, 20, 95.0, 23, 25) is False
        assert local_opt._polish_depth_allowed(100.0, 20, 99.9, 20, 25) is True
        print("[PASS] v5_core guards: R1 early-stop/stall + portfolio prescreen/fingerprint + polish depth guard")
        # Patch unit tests
        base_v = "module demo(input a, input b, output y);\n  wire t = a | b;\n  assign y = t;\nendmodule\n"
        patch_resp = (
            "计划：将或门改为与门。\n"
            "<<<<<<< SEARCH\n"
            "  wire t = a | b;\n"
            "=======\n"
            "  wire t = a & b;\n"
            ">>>>>>> REPLACE\n"
        )
        ok_p, out_p, err_p = llm_client.apply_search_replace_safe(base_v, patch_resp, "demo")
        assert ok_p and "a & b" in out_p, (ok_p, err_p, out_p)

        # Fallback to full verilog block when no SEARCH/REPLACE marker
        full_resp = "计划：完整输出。\n```verilog\n" + base_v + "```\n"
        ok_f, out_f, err_f = llm_client.apply_search_replace_safe(base_v, full_resp, "demo")
        assert ok_f and "module demo" in out_f, (ok_f, err_f, out_f)

        # Real 0-token local_mode="full" on case1 and case3
        for cname in ("case1", "case3"):
            bp = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
            st_loc: OptState = {
                "case_name": cname,
                "baseline_path": bp,
                "outdir": os.path.join(td, f"out_v4loc_{cname}"),
                "work_dir": os.path.join(td, f"work_v4loc_{cname}"),
                "equiv_tb_mode": "auto",
                "enable_formal": True,
                "local_mode": "full",
                "max_rounds": 0,
                "max_repairs": 0,
                "patience": 2,
                "max_total_tokens": 0,
                "exp_tag": f"mock_v4loc_{cname}",
                "strategy": "langgraph_v4",
                "record_csv": False,
                "start_time": time.time(),
            }
            res_loc = graph.run_single_case(st_loc)
            assert res_loc["accepted"] and res_loc["total_tokens"] == 0, f"{cname} failed 0-token local opt: {res_loc}"
            assert res_loc["best_area"] < res_loc["base_area"] and res_loc["best_depth"] <= res_loc["base_depth"]
            assert res_loc["best_equiv"] == "PASS"
            print(
                f"  - {cname}: 0-Token area {res_loc['base_area']:.3f}->{res_loc['best_area']:.3f}, "
                f"ltp {res_loc['base_depth']}->{res_loc['best_depth']}, equiv={res_loc['best_equiv']}"
            )

        # v6c PPA weight guard: tiny area gain may not buy a large depth regression.
        assert eda.is_better_candidate(
            63.042, 51, 63.840, 48, 51, base_area=76.342
        ) == (False, "depth_regression_outweighs_area_gain")
        assert eda.is_better_candidate(
            222.376, 76, 227.962, 70, 80, base_area=238.602
        ) == (False, "depth_regression_outweighs_area_gain")
        assert eda.is_better_candidate(99.0, 10, 100.0, 10, 10, base_area=100.0)[0]
        assert not eda.is_better_candidate(100.0, 9, 100.0, 10, 10, base_area=100.0)[0]
        assert eda.is_better_candidate(93.0, 11, 100.0, 10, 20, base_area=200.0)[0]
        # Backward compatibility when base_area is omitted.
        assert eda.is_better_candidate(99.0, 10, 100.0, 10, 10)[0]
        print("[PASS] v6c PPA weight guard: area/depth trade + baseline area red line")

        # v6c fake-taint fix for pure two-state sources, explicit-x guard unchanged.
        c3_path = os.path.join(ROOT_DIR, "case", "case3", "rtl.v")
        c3_src = open(c3_path, encoding="utf-8").read()
        assert not local_opt._has_explicit_xz(c3_src)
        c3_doc = local_opt._elaborate_json(c3_src, eda.detect_top(c3_path), os.path.join(td, "v6c_taint_c3"))
        assert c3_doc
        assert len(local_opt._tainted_bits(c3_doc["modules"][eda.detect_top(c3_path)])) == 0
        c2_path = os.path.join(ROOT_DIR, "case", "case2", "rtl.v")
        c2_src = open(c2_path, encoding="utf-8").read()
        assert local_opt._has_explicit_xz(c2_src)
        c2_doc = local_opt._elaborate_json(c2_src, eda.detect_top(c2_path), os.path.join(td, "v6c_taint_c2"))
        assert c2_doc and local_opt._tainted_bits(c2_doc["modules"][eda.detect_top(c2_path)])
        assert local_opt._trim_unsigned(["a", "b", "0", "0"]) == ["a", "b"]
        print("[PASS] v6c fake-taint fix: no-explicit-x pure 2-state taint=0; explicit-x kept")

        # v6c three new RTLIL arithmetic rules: candidate generation + equivalence.
        rule_probes = [
            (
                "v6c_carry_probe",
                "carry-fuse-bk",
                "module carry_probe(input [15:0] a, input [15:0] b, input cin, output [16:0] y);\n"
                "  assign y = a + b + cin;\nendmodule\n",
            ),
            (
                "v6c_bk_probe",
                "bk-all12",
                "module bk_probe(input [31:0] a, input [31:0] b, output [31:0] y);\n"
                "  assign y = a + b;\nendmodule\n",
            ),
            (
                "v6c_absdiff_probe",
                "abs-diff-add-share",
                "module absdiff_probe(input [7:0] a, input [7:0] b, output [8:0] d1, "
                "output [8:0] d2, output gt);\n"
                "  assign d1 = {1'b0, a} - {1'b0, b};\n"
                "  assign d2 = {1'b0, b} - {1'b0, a};\n"
                "  assign gt = (a > b);\nendmodule\n",
            ),
        ]
        for tag, rule_mode, rule_src in rule_probes:
            rdir = os.path.join(td, tag)
            os.makedirs(rdir, exist_ok=True)
            top_name = rule_src.split("module ")[1].split("(")[0].strip()
            base_path = os.path.join(rdir, "base.v")
            open(base_path, "w", encoding="utf-8").write(rule_src)
            rule_cand = local_opt._generate_arith_candidate(
                rule_src, rule_src, top_name, rule_mode, os.path.join(rdir, "gen")
            )
            assert rule_cand, f"{rule_mode} produced no candidate"
            cand_path = os.path.join(rdir, "cand.v")
            open(cand_path, "w", encoding="utf-8").write(rule_cand)
            rule_eq = eda.check_equivalence(
                gold_rtl=base_path, opt_rtl=cand_path, top=top_name,
                equiv_dir=os.path.join(rdir, "equiv"), tb_file="",
                equiv_tb_mode="auto", timeout=60, circuit_type="comb",
                enable_formal=True, formal_timeout=10,
            )
            assert rule_eq["status"] == "PASS", f"{rule_mode} equivalence failed: {rule_eq}"
            print(f"  - {rule_mode}: candidate generated, equivalence {rule_eq['status']} ({rule_eq['evidence']})")
        print("[PASS] v6c RTLIL arith v2: carry-in add fusion + Brent-Kung + abs-diff share")

        # v6d sequential portfolio routing and generic directives.
        seq_state = {
            "enable_portfolio": True, "enable_seq_portfolio": True,
            "portfolio_used": False, "action_mode": "init",
            "max_total_tokens": 30000, "total_tokens": 0, "base_area": 100.0,
            "best_area": 100.0, "circuit_type": "seq", "archetype_tags": ["E"],
        }
        seq_state_default = {k: v for k, v in seq_state.items() if k != "enable_seq_portfolio"}
        assert not graph._should_trigger_portfolio(seq_state_default)
        assert not graph._should_trigger_portfolio(
            dict(seq_state_default, action_mode="refine", accepted=False, stall_score=2.0)
        )
        assert graph._should_trigger_portfolio(
            dict(seq_state_default, circuit_type="comb", archetype_tags=["C"])
        )
        assert graph._should_trigger_portfolio(seq_state)
        assert graph._should_trigger_portfolio(dict(seq_state, archetype_tags=["B", "E"]))
        assert not graph._should_trigger_portfolio(dict(seq_state, best_area=97.0))
        assert not graph._should_trigger_portfolio(dict(seq_state, total_tokens=18000))
        assert not graph._should_trigger_portfolio(dict(seq_state, portfolio_used=True))
        assert not graph._should_trigger_portfolio(dict(seq_state, archetype_tags=["B"]))
        assert graph._should_trigger_portfolio(
            dict(seq_state, action_mode="refine", accepted=False, stall_score=2.0)
        )
        assert not graph._should_trigger_portfolio(
            dict(seq_state, action_mode="refine", accepted=False, stall_score=1.0)
        )
        rank_good = {
            "verified_ok": False, "synth_ok": True, "extract_ok": True,
            "fail_stage": "equiv", "status": "EQUIV_FAIL", "area": 20.0, "depth": 5,
            "error": "L2 诊断摘要: 端口通过率 3/4 100%波形一致",
        }
        rank_bad = dict(rank_good, area=10.0, error="L2 诊断摘要: 端口通过率 1/4 100%波形一致")
        assert graph._portfolio_rank(rank_good, 10) < graph._portfolio_rank(rank_bad, 10)
        assert graph._portfolio_rank(rank_good, 10, both_equiv_fail=False) > graph._portfolio_rank(
            rank_bad, 10, both_equiv_fail=False
        )
        no_rate_small = dict(rank_good, area=5.0, error="no diagnostics")
        no_rate_large = dict(rank_good, area=10.0, error="no diagnostics")
        assert graph._portfolio_rank(no_rate_small, 10) < graph._portfolio_rank(no_rate_large, 10)
        assert graph._portfolio_branches("seq") == [
            ("A", "seq_ctrl_flatten", "portfolio_A"),
            ("B", "seq_datapath_balance", "portfolio_B"),
        ]
        assert graph._portfolio_branches("comb") == [
            ("A", "area_share", "portfolio_A"),
            ("B", "arch_balance", "portfolio_B"),
        ]
        seq_prompt = prompts.build_init_prompt(
            dict(seq_state, top="demo_seq", archetype_summary="seq",
                 baseline_metrics="", baseline_rtl="module demo_seq; endmodule\n",
                 portfolio_focus="seq_ctrl_flatten")
        )
        assert "组合次态块" in seq_prompt and "单次译码" in seq_prompt
        seq_prompt_b = prompts.build_init_prompt(
            dict(seq_state, top="demo_seq", archetype_summary="seq",
                 baseline_metrics="", baseline_rtl="module demo_seq; endmodule\n",
                 portfolio_focus="seq_datapath_balance")
        )
        assert "互斥分支/周期" in seq_prompt_b and "迟到控制信号" in seq_prompt_b
        print("[PASS] v6d seq portfolio: hard_seq routing + orthogonal directives")

        # v6d dynamic +1 bonus round bounds.
        bonus = dict(early_state)
        bonus.update({
            "round_idx": 2, "max_rounds": 2, "total_tokens": 1000,
            "max_total_tokens": 30000,
            "history": [{
                "round": 2, "repair": 0, "mode": "init", "status": "PRESCREEN_SKIP",
                "area": 90.0, "depth": 11, "tokens": 500, "note": "prescreen",
            }],
            "near_best_rtl": "module nb; endmodule\n", "near_best_area": 90.0,
            "near_best_depth": 11, "near_best_summary": "", "near_best_round": 1,
            "accepted": False, "best_area": 100.0, "best_depth": 10,
            "base_area": 100.0, "base_depth": 10, "depth_fix_attempts": 0,
            "candidate_ok": False, "fail_stage": "prescreen", "last_error": "x",
            "equiv_status": "SKIP", "allow_bonus_round": True,
        })
        upd_bonus = graph.evaluate_node(bonus)
        assert upd_bonus["stop_reason"] == "" and upd_bonus["round_idx"] == 3
        assert upd_bonus["action_mode"] == "depth_fix"
        assert upd_bonus["depth_fix_attempts"] == 1
        bonus_default = dict(bonus, allow_bonus_round=False)
        assert graph.evaluate_node(bonus_default)["stop_reason"].startswith("max_rounds_reached")
        bonus_missing = {k: v for k, v in bonus.items() if k != "allow_bonus_round"}
        assert graph.evaluate_node(bonus_missing)["stop_reason"].startswith("max_rounds_reached")
        assert not graph.evaluate_node(bonus, allow_bonus_round=False)["stop_reason"] == ""
        hard_cap = dict(bonus, round_idx=3)
        assert graph.evaluate_node(hard_cap)["stop_reason"].startswith("max_rounds_reached")
        tight = dict(bonus, total_tokens=16500)
        assert graph.evaluate_node(tight)["stop_reason"].startswith("max_rounds_reached")
        recover = dict(bonus, near_best_rtl="", near_best_area=0.0, near_best_depth=0)
        recover["history"] = [dict(bonus["history"][0], status="EQUIV_FAIL")]
        upd_recover = graph.evaluate_node(recover)
        assert upd_recover["stop_reason"] == "" and upd_recover["round_idx"] == 3
        assert upd_recover["action_mode"] == "refine"
        dead = dict(recover)
        dead["history"] = [dict(bonus["history"][0], status="SYNTH_FAIL")]
        assert graph.evaluate_node(dead)["stop_reason"].startswith("max_rounds_reached")
        print("[PASS] v6d bonus round: quality near_best / recoverable miss gated to max_rounds+1")

        # v6d depth_fix-only minimal critical-path hint.
        steps = [
            "0: \\a [1]",
            "1: $abc$12$new_n3 (via $abc$12$blif$12$1)",
            "2: /tmp/gen.v:157$add$3 (via $abc$12$blif$12$2)",
            "3: \\q [0] (via $auto$ff.cc:337:slice$9)",
        ]
        hint = prompts._format_critical_path_hint(steps)
        assert len(hint.splitlines()) <= 3
        assert "\\a [1]" in hint and "\\q [0]" in hint and "gen.v:157" in hint
        anon_hint = prompts._format_critical_path_hint([
            "0: \\a [1]", "1: $abc$9$new_n1 (via $abc$9$blif$9$1)", "2: \\q [0]",
        ])
        assert len(anon_hint.splitlines()) <= 3 and "匿名" in anon_hint
        hint_state = dict(
            early_state, top="demo_seq", circuit_type="seq", base_area=100.0,
            base_depth=10, near_best_area=90.0, near_best_depth=12,
            near_best_summary="s", base_summary="b", archetype_summary="seq",
            baseline_rtl="module demo_seq(input clk, output reg q); endmodule\n",
            best_rtl="module demo_seq(input clk, output reg q); endmodule\n",
            near_best_rtl="module demo_seq(input clk, output reg q); endmodule\n",
            near_best_ltp_steps=steps, history=[], archetype_tags=["E"],
        )
        depth_prompt = prompts.build_depth_fix_prompt(hint_state)
        assert "自动提取的关键长链定位" in depth_prompt
        assert "\\a [1]" in depth_prompt and "gen.v:157" in depth_prompt
        init_prompt = prompts.build_init_prompt(hint_state)
        refine_prompt = prompts.build_refine_prompt(hint_state)
        assert "自动提取的关键长链定位" not in init_prompt and "gen.v:157" not in init_prompt
        assert "自动提取的关键长链定位" not in refine_prompt and "gen.v:157" not in refine_prompt
        print("[PASS] v6d depth_fix hint: <=3 lines, only injected in depth_fix prompt")
        print("[PASS] v4_local_opt_and_patch: 反硬编码 + SEARCH/REPLACE + 0-Token 跨层优化全通过！")

    print("\n========================================================")
    print("全部 10 项 LangGraph v4 闭环验收测试通过（0 Token 消耗）！")
    print("========================================================")


if __name__ == "__main__":
    test_scenarios()
