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

        # full_sta_local_arith low-fanout prefix variants + drop-one compare/subtract sweep knob.
        assert "kogge-stone-arith" in local_opt.RTLIL_ARITH_RULES
        assert "cmp-sub-drop-sweep" in local_opt.RTLIL_ARITH_RULES
        assert "xsafe-share" in local_opt.XSAFE_NEAR_SEED_RECIPES
        assert local_opt._is_local_near_seed(
            175.826, 59, 176.624, 63, eval_mode="full_sta", delay_ps=356.1, base_delay_ps=337.61
        )
        assert not local_opt._is_local_near_seed(
            177.0, 59, 176.624, 63, eval_mode="full_sta", delay_ps=356.1, base_delay_ps=337.61
        )
        full_sta_local_arith_rule_probes = [
            (
                "full_sta_local_arith_ks_arith_probe",
                "kogge-stone-arith",
                "module ks_arith_probe(input [15:0] a, input [15:0] b, output [15:0] y);\n"
                "  assign y = a + b;\nendmodule\n",
            ),
            (
                "full_sta_local_arith_bk_arith_probe",
                "brent-kung-arith",
                "module bk_arith_probe(input [15:0] a, input [15:0] b, output [16:0] y);\n"
                "  assign y = a + b + 1'b1;\nendmodule\n",
            ),
            (
                "full_sta_local_arith_drop_probe",
                "drop-1",
                "module drop_probe(input [7:0] a, input [7:0] b, output [7:0] d, output gt);\n"
                "  assign gt = (a > b);\n  assign d = a - b;\nendmodule\n",
            ),
        ]
        for tag, rule_mode, rule_src in full_sta_local_arith_rule_probes:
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
        print("[PASS] full_sta_local_arith low-fanout prefix + drop-one compare/subtract coverage knob")

        # full_sta_local_arith pipeline pre-add retiming + explicit-X lifting probes.
        assert "preadd-retime" in local_opt.RTLIL_ARITH_RULES
        preadd_src = (
            "module preadd_pipe_probe(\n"
            "  input clk, input rst, input [7:0] a, input [7:0] b, input cin,\n"
            "  output reg [8:0] sum_q\n"
            ");\n"
            "  reg [7:0] a_r1, b_r1, a_r2, b_r2;\n"
            "  wire [8:0] inner_sum = a_r2 + b_r2;\n"
            "  always @(posedge clk or posedge rst) begin\n"
            "    if (rst) begin\n"
            "      a_r1 <= 8'd0; b_r1 <= 8'd0; a_r2 <= 8'd0; b_r2 <= 8'd0; sum_q <= 9'd0;\n"
            "    end else begin\n"
            "      a_r1 <= a; b_r1 <= b; a_r2 <= a_r1; b_r2 <= b_r1;\n"
            "      sum_q <= inner_sum + cin;\n"
            "    end\n"
            "  end\n"
            "endmodule\n"
        )
        pdir = os.path.join(td, "full_sta_preadd_probe")
        os.makedirs(pdir, exist_ok=True)
        pbase = os.path.join(pdir, "base.v")
        open(pbase, "w", encoding="utf-8").write(preadd_src)
        pcand = local_opt._generate_arith_candidate(
            preadd_src, preadd_src, "preadd_pipe_probe", "preadd-retime", os.path.join(pdir, "gen")
        )
        assert pcand, "preadd-retime produced no candidate"
        pcand_path = os.path.join(pdir, "cand.v")
        open(pcand_path, "w", encoding="utf-8").write(pcand)
        peq = eda.check_equivalence(
            gold_rtl=pbase, opt_rtl=pcand_path, top="preadd_pipe_probe",
            equiv_dir=os.path.join(pdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert peq["status"] == "PASS", f"preadd-retime equivalence failed: {peq}"
        print(f"  - preadd-retime: candidate generated, equivalence {peq['status']} ({peq['evidence']})")

        xlift_src = (
            "module xlift_seq_probe(\n"
            "  input clk, input rst, input en, input sel, input [3:0] d,\n"
            "  output reg [3:0] y, output reg flag\n"
            ");\n"
            "  reg [3:0] mem_a, mem_b;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) begin\n"
            "      mem_a <= 4'd0; mem_b <= 4'd0; y <= 4'd0; flag <= 1'b0;\n"
            "    end else begin\n"
            "      if (en) begin\n"
            "        mem_a <= d;\n"
            "        mem_b <= mem_a;\n"
            "      end\n"
            "      flag <= (mem_a == mem_b) & (en ^ sel);\n"
            "      if (sel) y <= mem_a + mem_b;\n"
            "      else y <= 4'hx;\n"
            "    end\n"
            "  end\n"
            "endmodule\n"
        )
        lifted = local_opt._lift_explicit_xz_source(xlift_src, "xlift_seq_probe")
        assert lifted is not None, "_lift_explicit_xz_source returned None"
        xdir = os.path.join(td, "full_sta_xlift_probe")
        os.makedirs(xdir, exist_ok=True)
        xbase = os.path.join(xdir, "base.v")
        open(xbase, "w", encoding="utf-8").write(xlift_src)
        xcand = local_opt._generate_xsafe_abc_candidate(
            xlift_src, xlift_src, "xlift_seq_probe",
            "xsafe-dc2-bal-rw", dict(local_opt.XSAFE_ABC_RECIPES)["xsafe-dc2-bal-rw"],
            os.path.join(xdir, "gen"),
        )
        assert xcand, "lifted xsafe ABC produced no candidate"
        assert "1'bx" in xcand, "lifted xsafe ABC failed to preserve explicit X literal"
        xcand_path = os.path.join(xdir, "cand.v")
        open(xcand_path, "w", encoding="utf-8").write(xcand)
        xeq = eda.check_equivalence(
            gold_rtl=xbase, opt_rtl=xcand_path, top="xlift_seq_probe",
            equiv_dir=os.path.join(xdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert xeq["status"] == "PASS", f"lifted xsafe equivalence failed: {xeq}"
        print(f"  - xlift-xsafe: explicit X preserved, equivalence {xeq['status']} ({xeq['evidence']})")

        # Guard against Yosys part-select / signed-decimal index restoration bugs.
        synth_nl = (
            "module dummy_nl(a, __xsafe_x, y);\n"
            "  input a;\n"
            "  input [3:0] __xsafe_x;\n"
            "  output [3:0] y;\n"
            "  wire [2:0] s = __xsafe_x['sd3:'sd1];\n"
            "  wire b0 = __xsafe_x['sd0];\n"
            "  assign y = a ? {s, b0} : __xsafe_x;\n"
            "endmodule\n"
        )
        restored_nl = local_opt._restore_explicit_xz_netlist(
            synth_nl, "dummy_nl", ["x", "0", "1", "z"], "__xsafe_x"
        )
        assert restored_nl is not None, "_restore_explicit_xz_netlist returned None on 'sd part-select"
        assert "__xsafe_x" not in restored_nl, f"Unrestored __xsafe_x remained:\n{restored_nl}"
        assert "{1'bz,1'b1,1'b0}" in restored_nl, f"Part-select mismatch:\n{restored_nl}"
        assert "1'bx" in restored_nl, f"Single-bit mismatch:\n{restored_nl}"
        print("  - xlift-restore: 'sd part-select, 'sd single-bit, and bare vector restored cleanly")
        print("[PASS] full_sta_local_arith pre-add retiming + explicit-X lifting probes")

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
        assert (
            "互斥周期" in seq_prompt_b
            and "保留并行加/减器" in seq_prompt_b
            and "迟到控制信号" in seq_prompt_b
        )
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

        # 11. full_sta end-to-end profiling, classifier, guardrails, prompts, and isolated CSV
        print("\n=== [Test 11/11] full_sta_pipeline (完整面积 + ABC Liberty STA 统一主流程验证) ===")
        for cname in ("case3", "case5"):
            bp = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
            top = eda.detect_top(bp)
            prof_sta = eda.synthesize_and_profile(
                bp, top, os.path.join(td, f"sta_{cname}"), "base", eval_mode="full_sta"
            )
            assert prof_sta["ok"], f"{cname} full_sta failed: {prof_sta.get('error')}"
            assert prof_sta["eval_mode"] == "full_sta"
            assert prof_sta["delay_ps"] is not None and prof_sta["delay_ps"] > 0
            assert prof_sta["n_timing_partitions"] == 1, prof_sta
            assert prof_sta["unknown_cells"] == [], prof_sta["unknown_cells"]
            if cname == "case5":
                assert prof_sta["seq_area"] > 0, f"case5 seq_area should be > 0, got {prof_sta['seq_area']}"
            print(
                f"  - {cname} full_sta: area={prof_sta['area']:.3f} (seq={prof_sta['seq_area']:.2f}), "
                f"delay={prof_sta['delay_ps']:.2f}ps, n_part={prof_sta['n_timing_partitions']}"
            )

        # Classifier hits expected archetypes across all 8 cases under full_sta (DFF-excluded ratios)
        expected_cls = {
            "case1": "A", "case2": "B", "case3": "C", "case4": "D",
            "case5": "B", "case6": "E", "case7": "D", "case8": "E",
        }
        for cname, req_tag in expected_cls.items():
            bp = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
            top = eda.detect_top(bp)
            rtl_src = open(bp, encoding="utf-8", errors="replace").read()
            prof_c = eda.synthesize_and_profile(
                bp, top, os.path.join(td, f"cls_sta_{cname}"), "base", eval_mode="full_sta"
            )
            assert prof_c["ok"], f"{cname} full_sta cls synth failed"
            cls_c = classifier.classify_circuit(
                rtl_source=rtl_src,
                circuit_type=prof_c["circuit_type"],
                top_cells=prof_c.get("all_cells", prof_c["top_cells"]),
                total_area=prof_c["area"],
                depth=prof_c["depth"],
                ltp_steps=prof_c.get("ltp_steps", []),
            )
            assert req_tag in cls_c["tags"], (
                f"{cname} full_sta expected '{req_tag}', got {cls_c['tags']} (scores={cls_c['scores']})"
            )

        # full_sta delay_ps guardrails & near-best caching
        assert eda.is_better_candidate(
            90.0, 10, 100.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=520.0, best_delay_ps=500.0, base_delay_ps=500.0,
        )[0] is False
        assert eda.is_better_candidate(
            90.0, 10, 100.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=495.0, best_delay_ps=500.0, base_delay_ps=500.0,
        ) == (True, "area_improved")
        assert eda.is_better_candidate(
            94.0, 10, 95.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=490.0, best_delay_ps=450.0, base_delay_ps=500.0,
        ) == (False, "delay_regression_outweighs_area_gain")
        assert eda.is_near_best_candidate(
            90.0, 10, 100.0, 10, None, None,
            eval_mode="full_sta", cand_delay_ps=550.0, base_delay_ps=500.0, near_best_delay_ps=None,
        ) == (True, "first_near_best")

        # Prompt injection under full_sta
        sta_prompt = prompts.build_init_prompt({
            "eval_mode": "full_sta",
            "circuit_type": "seq",
            "archetype_summary": "方向 E",
            "archetype_tags": ["E"],
            "base_summary": "delay_ps: 500.00 ps",
            "baseline_rtl": "module demo_sta(input clk, output reg q); endmodule\n",
            "strategy": "langgraph_sta",
        })
        assert "dfflibmap" in sta_prompt and "delay_ps" in sta_prompt and "OAI33_X1" in sta_prompt

        # Isolated STA CSV writing without touching experiments/results.csv
        tmp_csv = os.path.join(td, "results_sta_probe.csv")
        st_sta: OptState = {
            "case_name": "case5",
            "baseline_path": os.path.join(ROOT_DIR, "case", "case5", "rtl.v"),
            "outdir": os.path.join(td, "out_sta_c5"),
            "work_dir": os.path.join(td, "work_sta_c5"),
            "equiv_tb_mode": "auto",
            "enable_formal": True,
            "local_mode": "none",
            "max_rounds": 0,
            "max_repairs": 0,
            "eval_mode": "full_sta",
            "csv_path": tmp_csv,
            "exp_tag": "mock_sta",
            "strategy": "langgraph_sta",
            "record_csv": True,
            "start_time": time.time(),
        }
        res_sta = graph.run_single_case(st_sta)
        assert res_sta["base_delay_ps"] is not None and res_sta["base_seq_area"] > 0
        csv_txt = open(tmp_csv, encoding="utf-8").read()
        assert "base_delay_ps" in csv_txt and "opt_delay_ps" in csv_txt and "base_seq_area" in csv_txt

        # Step-1 regression checks: stime branch-jump filter, llm_agent default skill_mode=off,
        # run_demo interactive variable safety, and serial-vs-parallel local_opt determinism.
        fake_stime = (
            'ABC: WireLoad = "none"  Gates = 665 ( 11.9 %)   Cap = 4.4 ff ( 4.2 %)   '
            'Area = 802.79 ( 88.7 %)   Delay = 2657.55 ps  ( 27.7 %)\n'
            'ABC: Path  0 -- 8 : 0 1 pi A = 0.00 Df = 8.7 -5.0 ps S = 10.2 ps Cin = 0.0 ff Cout = 3.4 ff Cmax = 0.0 ff G = 0\n'
            'ABC: Path  1 -- 44 : 1 7 BUF_X4 A = 1.86 Df = 34.2 -5.4 ps S = 10.8 ps Cin = 3.2 ff Cout = 13.5 ff Cmax = 242.3 ff G = 409\n'
            'ABC: Path  2 -- 61 : 1 8 INV_X2 A = 0.80 Df = 60.3 -7.5 ps S = 25.0 ps Cin = 3.1 ff Cout = 19.6 ff Cmax = 121.5 ff G = 615\n'
            'ABC: Path  3 -- 493 : 2 2 XNOR2_X1 A = 1.60 Df =1847.5 -15.4 ps S = 26.8 ps Cin = 2.3 ff Cout = 3.5 ff Cmax = 26.0 ff G = 137\n'
            'ABC: Path  4 -- 495 : 3 2 NOR3_X1 A = 1.06 Df =1895.7 -32.5 ps S = 38.4 ps Cin = 1.6 ff Cout = 3.4 ff Cmax = 16.0 ff G = 194\n'
            'ABC: Start-point = pi7 (\\B [4]).  End-point = po3 (\\odd [3]).\n'
        )
        parsed_t = eda._parse_abc_timing(fake_stime)
        assert len(parsed_t["crit_branch_jumps"]) == 1, parsed_t
        assert parsed_t["crit_branch_jumps"][0]["gate"] == "XNOR2_X1", parsed_t
        assert all(d["gate"] != "XNOR2_X1" for d in parsed_t["crit_delay_hotspots"]), parsed_t
        assert "合流支路跳变" in parsed_t["crit_path_summary"], parsed_t["crit_path_summary"]

        llm_src = open(os.path.join(ROOT_DIR, "llm_agent.py"), encoding="utf-8").read()
        assert '--skill-mode", default="off"' in llm_src, "llm_agent.py must default to --skill-mode off"
        demo_src = open(os.path.join(ROOT_DIR, "run_demo.py"), encoding="utf-8").read()
        assert 'getattr(args, "model"' not in demo_src, "run_demo.py interactive branch must not reference args"

        # Verify serial (workers=1) and parallel (workers=4) local_opt match deterministically on case3.
        prev_workers = os.environ.get("OPTI_LOCAL_WORKERS")
        try:
            det_results = {}
            for w_val in ("1", "4"):
                os.environ["OPTI_LOCAL_WORKERS"] = w_val
                st_det: OptState = {
                    "case_name": "case3",
                    "baseline_path": os.path.join(ROOT_DIR, "case", "case3", "rtl.v"),
                    "outdir": os.path.join(td, f"out_det_w{w_val}"),
                    "work_dir": os.path.join(td, f"work_det_w{w_val}"),
                    "equiv_tb_mode": "auto",
                    "enable_formal": True,
                    "local_mode": "full",
                    "max_rounds": 0,
                    "max_repairs": 0,
                    "eval_mode": "full_sta",
                    "exp_tag": f"mock_det_w{w_val}",
                    "strategy": "langgraph_sta",
                    "record_csv": False,
                    "start_time": time.time(),
                }
                det_results[w_val] = graph.run_single_case(st_det)
            assert det_results["1"]["accepted"] == det_results["4"]["accepted"] is True
            assert abs(det_results["1"]["best_area"] - det_results["4"]["best_area"]) < 1e-6
            assert abs(det_results["1"]["best_delay_ps"] - det_results["4"]["best_delay_ps"]) < 1e-6
            print(
                f"  - serial vs parallel determinism: area={det_results['4']['best_area']:.3f}, "
                f"delay={det_results['4']['best_delay_ps']:.2f}ps (exact match)"
            )
        finally:
            if prev_workers is None:
                os.environ.pop("OPTI_LOCAL_WORKERS", None)
            else:
                os.environ["OPTI_LOCAL_WORKERS"] = prev_workers
        # Step-2 regression checks: generalized preadd-retime (sync-reset + enable + commutative cin+inner)
        # and full_sta-aware ABC recipes + ablation hook.
        assert set(local_opt.XSAFE_STA_AWARE_RECIPES) == {"xsafe-cmos-dch", "xsafe-gates-mfs", "xsafe-gates-D600"}
        assert set(local_opt.XSAFE_LUT_SYN_RECIPES) == {
            "xsafe-bal-lut4", "xsafe-syn3-lut4", "xsafe-fraig-syn3-lut4", "xsafe-syn3-dc2",
            "xsafe-gates-bal-mfs", "xsafe-syn3-dc2-mfs2", "xsafe-if4-mfs-b-if4",
            "xsafe-lut4-mfs-gates", "xsafe-if4-syn4-mfs2",
        }
        assert "brent-kung-arith" in local_opt.RTLIL_ARITH_RULES
        assert '--score-mode", default="weighted"' in llm_src, "llm_agent.py must default to --score-mode weighted"
        prev_abl = os.environ.get("OPTI_LOCAL_ABLATION")
        try:
            os.environ["OPTI_LOCAL_ABLATION"] = "no_sta_recipes"
            abl_names = {n for n, _ in local_opt._active_abc_recipes()}
            assert not (abl_names & set(local_opt.XSAFE_STA_AWARE_RECIPES)), abl_names
            os.environ.pop("OPTI_LOCAL_ABLATION", None)
            full_names = {n for n, _ in local_opt._active_abc_recipes()}
            assert set(local_opt.XSAFE_STA_AWARE_RECIPES) <= full_names, full_names
        finally:
            if prev_abl is None:
                os.environ.pop("OPTI_LOCAL_ABLATION", None)
            else:
                os.environ["OPTI_LOCAL_ABLATION"] = prev_abl

        sdffe_preadd_src = (
            "module preadd_sdffe_probe(\n"
            "  input clk, input rst, input en, input [7:0] a, input [7:0] b, input cin,\n"
            "  output reg [8:0] sum_q\n"
            ");\n"
            "  reg [7:0] a_r1, b_r1, a_r2, b_r2;\n"
            "  wire [8:0] inner_sum = a_r2 + b_r2;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) begin\n"
            "      a_r1 <= 8'd0; b_r1 <= 8'd0; a_r2 <= 8'd0; b_r2 <= 8'd0; sum_q <= 9'd0;\n"
            "    end else if (en) begin\n"
            "      a_r1 <= a; b_r1 <= b; a_r2 <= a_r1; b_r2 <= b_r1;\n"
            "      sum_q <= cin + inner_sum;\n"
            "    end\n"
            "  end\n"
            "endmodule\n"
        )
        sdir = os.path.join(td, "step2_preadd_sdffe_probe")
        os.makedirs(sdir, exist_ok=True)
        sbase = os.path.join(sdir, "base.v")
        open(sbase, "w", encoding="utf-8").write(sdffe_preadd_src)
        scand = local_opt._generate_arith_candidate(
            sdffe_preadd_src, sdffe_preadd_src, "preadd_sdffe_probe", "preadd-retime",
            os.path.join(sdir, "gen"),
        )
        assert scand, "preadd-retime must generalize to sync-reset + enable ($sdffe) and commutative cin+inner"
        scand_path = os.path.join(sdir, "cand.v")
        open(scand_path, "w", encoding="utf-8").write(scand)
        seq_eq = eda.check_equivalence(
            gold_rtl=sbase, opt_rtl=scand_path, top="preadd_sdffe_probe",
            equiv_dir=os.path.join(sdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert seq_eq["status"] == "PASS", f"sdffe preadd-retime equiv failed: {seq_eq}"
        bp_s = eda.synthesize_and_profile(sbase, "preadd_sdffe_probe", os.path.join(sdir, "pb"), "base", eval_mode="full_sta")
        op_s = eda.synthesize_and_profile(scand_path, "preadd_sdffe_probe", os.path.join(sdir, "po"), "opt", eval_mode="full_sta")
        assert bp_s["ok"] and op_s["ok"] and op_s["seq_area"] < bp_s["seq_area"], (bp_s, op_s)
        print(
            f"  - generalized preadd-retime ($sdffe + commutative): seq_area {bp_s['seq_area']:.2f}->"
            f"{op_s['seq_area']:.2f}, equiv={seq_eq['status']} ({seq_eq['evidence']})"
        )
        # Step-3 regression checks: compact prompt deduplication, bare prompt ablation,
        # widened high-area-gain near_best rescue window, and ARES skip-LLM gate.
        p_state = {
            "eval_mode": "full_sta",
            "circuit_type": "seq",
            "archetype_summary": "方向 E",
            "archetype_tags": ["E", "B"],
            "base_area": 400.0,
            "base_seq_area": 160.0,
            "base_summary": "delay_ps: 500.00 ps",
            "baseline_rtl": "module demo_p3(input clk, output reg q); endmodule\n",
            "strategy": "langgraph_sta",
        }
        prev_cp = os.environ.get("OPTI_COMPACT_PROMPT")
        prev_bp = os.environ.get("OPTI_BARE_PROMPT")
        try:
            os.environ["OPTI_COMPACT_PROMPT"] = "0"
            os.environ["OPTI_BARE_PROMPT"] = "0"
            verbose_p = prompts.build_init_prompt(p_state)
            os.environ["OPTI_COMPACT_PROMPT"] = "1"
            compact_p = prompts.build_init_prompt(p_state)
            os.environ["OPTI_BARE_PROMPT"] = "1"
            bare_p = prompts.build_init_prompt(p_state)
            assert len(compact_p) < len(verbose_p) * 0.80, (len(compact_p), len(verbose_p))
            assert len(bare_p) < len(compact_p), (len(bare_p), len(compact_p))
            assert "OAI33_X1" in compact_p and "delay_ps" in compact_p
        finally:
            if prev_cp is None:
                os.environ.pop("OPTI_COMPACT_PROMPT", None)
            else:
                os.environ["OPTI_COMPACT_PROMPT"] = prev_cp
            if prev_bp is None:
                os.environ.pop("OPTI_BARE_PROMPT", None)
            else:
                os.environ["OPTI_BARE_PROMPT"] = prev_bp
        assert eda.is_near_best_candidate(
            95.0, 10, 100.0, 10, None, None,
            eval_mode="full_sta", cand_delay_ps=630.0, base_delay_ps=500.0, near_best_delay_ps=None,
        )[0] is True  # +26% delay accepted into rescue window when area cut >= 3%
        assert graph._ares_skip_llm_enabled({}) is False
        assert graph._ares_skip_llm_enabled({"ares_skip_llm": False}) is False
        assert graph._ares_skip_llm_enabled({"ares_skip_llm": True}) is True
        # Weighted score_mode assertions (0.5 * area_gain + 0.3 * delay_gain, +-15% rail)
        assert eda.is_better_candidate(
            96.0, 10, 100.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=500.5, best_delay_ps=500.0, base_delay_ps=500.0,
            score_mode="weighted",
        )[0] is True  # +4% area / -0.1% delay -> positive weighted gain
        assert eda.is_better_candidate(
            105.0, 10, 100.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=300.0, best_delay_ps=500.0, base_delay_ps=500.0,
            score_mode="weighted",
        )[0] is True  # -5% area / +40% delay -> positive weighted gain
        assert eda.is_better_candidate(
            85.0, 10, 100.0, 10, 10, base_area=100.0,
            eval_mode="full_sta", cand_delay_ps=600.0, best_delay_ps=500.0, base_delay_ps=500.0,
            score_mode="weighted",
        )[0] is False  # +20% delay exceeds +15% weighted rail
        assert graph._should_trigger_portfolio({
            "enable_portfolio": True, "portfolio_used": False, "action_mode": "init",
            "max_total_tokens": 30000, "total_tokens": 0, "circuit_type": "comb",
            "archetype_tags": ["C"], "eval_mode": "full_sta", "score_mode": "weighted",
            "base_area": 500.0, "best_area": 520.0, "base_delay_ps": 1000.0, "best_delay_ps": 700.0,
        }) is False  # weighted gain +7.0% already strong -> skip 2-branch portfolio
        print("[PASS] full_sta_pipeline: 综合/分类/护栏/Prompt/独立台账/Step1-3回归全部通过！")

        # ===== v10 generic upgrades: source enable factoring, pipeline enable sink,
        # kogge-stone-2op, xsafe-gates-bal-mfs, Pass-2 polish, x/z prompt guard =====
        print("\n=== [v10] 通用改造单测（factor-enable / enable-sink / ks2op / Pass2 / 四态护栏）===")
        rule_names = [name for name, _ in local_opt.SOURCE_RULES]
        assert "src-factor-enable" in rule_names, rule_names
        assert (
            rule_names.index("src-counter-wrap")
            < rule_names.index("src-factor-enable")
            < rule_names.index("src-gate-acc")
        ), rule_names
        assert "kogge-stone-2op" in local_opt.RTLIL_ARITH_RULES
        assert "pipeline-enable-sink" in local_opt.RTLIL_ARITH_RULES
        v10_recipes = dict(local_opt.XSAFE_ABC_RECIPES)
        assert "xsafe-gates-bal-mfs" in v10_recipes, sorted(v10_recipes)
        assert "mfs2" in v10_recipes["xsafe-gates-bal-mfs"]
        assert "xsafe-gates-bal-mfs" in local_opt.XSAFE_LUT_SYN_RECIPES
        assert tuple(local_opt.XSAFE_PASS2_POLISH_RECIPES) == (
            "xsafe-dc2-bal-rw", "xsafe-depth-bal-rw", "xsafe-gates-mfs",
            "xsafe-gates-D600", "xsafe-level-aig", "xsafe-simple-bal",
            "xsafe-syn3-dc2-mfs2",
        )
        assert all(r in v10_recipes for r in local_opt.XSAFE_PASS2_POLISH_RECIPES)
        assert tuple(local_opt.XSAFE_PASS3_POLISH_RECIPES) == (
            "xsafe-depth-bal-rw", "xsafe-gates-D600", "xsafe-gates-mfs", "xsafe-dc2-bal-rw",
        )
        assert all(r in v10_recipes for r in local_opt.XSAFE_PASS3_POLISH_RECIPES)
        # Broadened anti-hardcoding audit over all optimization/flow agent modules.
        v10_private_tokens = [
            "dividend_save", "dataOut", "dataIn", "stack_mem", "data_out_reg",
            "ready_add", "add_cnt", "end_cnt", "fifo_mac_ctrl", "iter_signed_alu",
            "start_cnt", "NEG_DIVISOR", "mac_shadow", "neg_b_reg", "abs_b",
            "divident_abs", "REMAINER", "QUOTIENT",
        ]
        for rel in (
            "agent/local_opt.py", "agent/experience.py", "agent/graph.py",
            "agent/eda.py", "agent/classifier.py", "agent/prompts.py",
            "agent/state.py", "agent/report.py",
        ):
            src = open(os.path.join(ROOT_DIR, rel), encoding="utf-8").read()
            for tok in forbidden:
                assert not re.search(rf"\b{re.escape(tok)}\b", src, re.I), (
                    f"Hardcoded identifier '{tok}' found in {rel}!"
                )
            for tok in v10_private_tokens:
                assert not re.search(rf"\b{re.escape(tok)}\b", src), (
                    f"Hardcoded private signal '{tok}' found in {rel}!"
                )

        # 1) src-factor-enable: generic rewrite + real equivalence.
        fac_src = (
            "module fac_probe(input clk, input rst_n, input en, input cond,\n"
            "  input [3:0] a, input [3:0] b, output reg [3:0] r);\n"
            "  always @(posedge clk or negedge rst_n) begin\n"
            "    if (!rst_n) r <= 4'd0;\n"
            "    else if (en && cond) begin r <= a; end\n"
            "    else if (en) begin r <= b; end\n"
            "  end\n"
            "endmodule\n"
        )
        fac_out = local_opt.factor_common_enable(fac_src, "fac_probe")
        assert fac_out != fac_src and "?" in fac_out and "else if (en)" in fac_out, fac_out
        assert "en && cond" not in fac_out, fac_out
        fdir = os.path.join(td, "v10_factor_enable_probe")
        os.makedirs(fdir, exist_ok=True)
        fbase = os.path.join(fdir, "base.v")
        fcand = os.path.join(fdir, "cand.v")
        open(fbase, "w", encoding="utf-8").write(fac_src)
        open(fcand, "w", encoding="utf-8").write(fac_out)
        feq = eda.check_equivalence(
            gold_rtl=fbase, opt_rtl=fcand, top="fac_probe",
            equiv_dir=os.path.join(fdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert feq["status"] == "PASS", f"factor_common_enable equivalence failed: {feq}"
        print(f"  - src-factor-enable: rewrite + equivalence {feq['status']} ({feq['evidence']})")

        # 2) apply_pipeline_enable_sink: synthetic sync-reset $sdffe K=3 pipeline
        #    (condition A delay chain + condition B inter-stage paths).
        sink_src = (
            "module sink_pipe_probe(\n"
            "  input clk, input rst, input en, input [7:0] a, input [7:0] b,\n"
            "  output reg [8:0] out_r, output [8:0] delayed, output o_valid\n"
            ");\n"
            "  reg vz1, vz2;\n"
            "  reg [8:0] x0, d0, x1, d0_d1, d0_d2;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) begin\n"
            "      vz1 <= 1'b0; vz2 <= 1'b0; out_r <= 9'd0;\n"
            "      x0 <= 9'd0; d0 <= 9'd0; x1 <= 9'd0; d0_d1 <= 9'd0; d0_d2 <= 9'd0;\n"
            "    end else begin\n"
            "      vz1 <= en;\n"
            "      vz2 <= vz1;\n"
            "      d0_d1 <= d0;\n"
            "      d0_d2 <= d0_d1;\n"
            "      if (en) begin x0 <= a + b; d0 <= a - b; end\n"
            "      if (vz1) x1 <= x0 + 9'd1;\n"
            "      if (vz2) out_r <= x1 + 9'd2;\n"
            "    end\n"
            "  end\n"
            "  assign delayed = d0_d2;\n"
            "  assign o_valid = vz2;\n"
            "endmodule\n"
        )
        sdir2 = os.path.join(td, "v10_pipeline_sink_probe")
        os.makedirs(sdir2, exist_ok=True)
        sink_base = os.path.join(sdir2, "base.v")
        open(sink_base, "w", encoding="utf-8").write(sink_src)
        sink_doc = local_opt._elaborate_json(
            sink_src, "sink_pipe_probe", os.path.join(sdir2, "elab"),
            opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
        )
        assert sink_doc, "sink synthetic elaboration failed"
        sink_types = {
            c["type"] for c in sink_doc["modules"]["sink_pipe_probe"]["cells"].values()
        }
        assert "$sdffe" in sink_types and "$sdff" in sink_types, sink_types
        import copy as _copy
        sink_copy = _copy.deepcopy(sink_doc)
        assert local_opt.apply_pipeline_enable_sink(sink_copy, "sink_pipe_probe") is True
        assert local_opt.apply_pipeline_enable_sink(sink_copy, "sink_pipe_probe") is False
        sink_cand = local_opt._generate_arith_candidate(
            sink_src, sink_src, "sink_pipe_probe", "pipeline-enable-sink",
            os.path.join(sdir2, "gen"),
        )
        assert sink_cand, "pipeline-enable-sink produced no candidate"
        sink_cand_path = os.path.join(sdir2, "cand.v")
        open(sink_cand_path, "w", encoding="utf-8").write(sink_cand)
        sink_eq = eda.check_equivalence(
            gold_rtl=sink_base, opt_rtl=sink_cand_path, top="sink_pipe_probe",
            equiv_dir=os.path.join(sdir2, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=90, circuit_type="seq",
            enable_formal=True, formal_timeout=12,
        )
        assert sink_eq["status"] == "PASS", f"pipeline-enable-sink equiv failed: {sink_eq}"
        assert sink_eq["evidence"] == "VERIFIED-INDUCT", sink_eq.get("evidence")
        print(
            f"  - pipeline-enable-sink: synthetic $sdffe K=3 '{sink_eq['status']}' "
            f"({sink_eq['evidence']})"
        )
        # Must not misfire on real sequential circuits without such a pipeline.
        for cname, rel, top_name in (
            ("case5", os.path.join("case", "case5", "rtl.v"), "verified_accu"),
            ("case6", os.path.join("case", "case6", "rtl.v"), "LIFObuffer"),
            ("case8", os.path.join("case", "case8", "rtl.v"), "verified_radix2_div"),
            ("hidden_sim_01", os.path.join("test", "hidden_sim_01_fifo_mac.v"), "fifo_mac_ctrl"),
            ("hidden_sim_02", os.path.join("test", "hidden_sim_02_iter_alu.v"), "iter_signed_alu"),
        ):
            nt_src = open(os.path.join(ROOT_DIR, rel), encoding="utf-8").read()
            nt_doc = local_opt._elaborate_json(
                nt_src, top_name, os.path.join(td, f"v10_sink_nt_{cname}"),
                opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
            )
            assert nt_doc and local_opt.apply_pipeline_enable_sink(nt_doc, top_name) is False, (
                f"pipeline-enable-sink misfired on {cname}"
            )
        print("  - pipeline-enable-sink: no false trigger on 5 other sequential circuits")

        # 3) explicit-x prompt guard (only for baselines holding 'x/'z literals)
        guard_hint = prompts.format_tactical_hints(dict(
            p_state,
            baseline_rtl=(
                "module demo_guard(input clk, input [3:0] d, output reg [3:0] q);\n"
                "  always @(posedge clk) q <= d ? d : 4'hx;\n"
                "endmodule\n"
            ),
        ))
        assert "四态字面量铁律" in guard_hint and "严禁改为 0/保持旧值/删除" in guard_hint
        assert "四态字面量铁律" not in prompts.format_tactical_hints(p_state)
        refine_tpl = open(os.path.join(ROOT_DIR, "prompts", "rtl_refine.md"), encoding="utf-8").read()
        assert "2–3 行" in refine_tpl and "≤80" in refine_tpl
        assert "省略冗余注释与多余空行" in refine_tpl
        print("  - prompt guard: explicit-x rule injected only when baseline has x/z; refine prompt compacted")
        print("[PASS] v10 generic upgrades: factor-enable + pipeline-enable-sink + ks2op/Pass2 recipes + 4-state guard")

        # ===== v11 generic upgrades =====
        print("\n=== [v11] 通用改造单测（bk-and-prefix / zero-sum-detect / prefix-cmp / drop-or-flag / drop-neg-msb / hints）===")
        assert "zero-sum-detect" in local_opt.RTLIL_ARITH_RULES
        assert "prefix-cmp-bk" in local_opt.RTLIL_ARITH_RULES
        assert "cmp-sub-all-bk" in local_opt.RTLIL_ARITH_RULES
        assert "cmp-sub-all-ks" in local_opt.RTLIL_ARITH_RULES
        assert rule_names.index("src-drop-or-flag") < rule_names.index("src-drop-neg-msb") < rule_names.index("src-cond-negate")
        assert callable(local_opt.cross_layer_polish_llm_candidate)

        # 1) brent_kung_and_prefix functional equivalence across widths
        for w in (1, 4, 8, 13):
            fake_mod = {"ports": {}, "netnames": {}, "cells": {}}
            pb_bk = local_opt.PrefixBuilder(fake_mod)
            in_bits = [pb_bk.new_bit() for _ in range(w)]
            out_bits = pb_bk.brent_kung_and_prefix(in_bits)
            assert len(out_bits) == w
            # Evaluate on a couple of patterns via cell graph simulation
            cells_bk = fake_mod["cells"]
            for pat in (0, (1 << w) - 1, (1 << (w // 2)) - 1):
                vals = {in_bits[i]: (pat >> i) & 1 for i in range(w)}
                vals["0"] = 0
                vals["1"] = 1
                pending = list(cells_bk.values())
                while pending:
                    nxt_pending = []
                    for c in pending:
                        a = c["connections"]["A"][0]
                        b = c["connections"]["B"][0]
                        y = c["connections"]["Y"][0]
                        if a in vals and b in vals:
                            vals[y] = vals[a] & vals[b]
                        else:
                            nxt_pending.append(c)
                    assert len(nxt_pending) < len(pending), "cycle in brent_kung_and_prefix"
                    pending = nxt_pending
                exp = 1
                for i in range(w):
                    exp &= (pat >> i) & 1
                    assert vals[out_bits[i]] == exp, (w, pat, i, vals[out_bits[i]], exp)
        print("  - PrefixBuilder.brent_kung_and_prefix: widths 1/4/8/13 exact match")

        # 2) apply_zero_sum_detect synthetic equivalence
        zsd_src = (
            "module zsd_probe(input [7:0] a, input [7:0] b, output eq0, output ne0);\n"
            "  wire [7:0] s = a + b;\n"
            "  assign eq0 = (s == 8'd0);\n"
            "  assign ne0 = (s != 8'd0);\n"
            "endmodule\n"
        )
        zdir = os.path.join(td, "v11_zsd_probe")
        os.makedirs(zdir, exist_ok=True)
        zbase = os.path.join(zdir, "base.v")
        open(zbase, "w", encoding="utf-8").write(zsd_src)
        zcand = local_opt._generate_arith_candidate(zsd_src, zsd_src, "zsd_probe", "zero-sum-detect", os.path.join(zdir, "gen"))
        assert zcand, "zero-sum-detect produced no candidate"
        zcand_path = os.path.join(zdir, "cand.v")
        open(zcand_path, "w", encoding="utf-8").write(zcand)
        zeq = eda.check_equivalence(
            gold_rtl=zbase, opt_rtl=zcand_path, top="zsd_probe",
            equiv_dir=os.path.join(zdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="comb",
            enable_formal=True, formal_timeout=10,
        )
        assert zeq["status"] == "PASS", f"zero-sum-detect equiv failed: {zeq}"
        print(f"  - zero-sum-detect: {zeq['status']} ({zeq['evidence']})")

        # 3) apply_prefix_cmp synthetic equivalence
        pcmp_src = (
            "module pcmp_probe(input [15:0] a, input [15:0] b, output gt, output lt, output ge, output le);\n"
            "  assign gt = (a > b); assign lt = (a < b); assign ge = (a >= b); assign le = (a <= b);\n"
            "endmodule\n"
        )
        pdir11 = os.path.join(td, "v11_pcmp_probe")
        os.makedirs(pdir11, exist_ok=True)
        pbase11 = os.path.join(pdir11, "base.v")
        open(pbase11, "w", encoding="utf-8").write(pcmp_src)
        for pmode in ("prefix-cmp-bk", "prefix-cmp-ks"):
            pcand = local_opt._generate_arith_candidate(pcmp_src, pcmp_src, "pcmp_probe", pmode, os.path.join(pdir11, f"gen_{pmode}"))
            assert pcand, f"{pmode} produced no candidate"
            pcand_p = os.path.join(pdir11, f"cand_{pmode}.v")
            open(pcand_p, "w", encoding="utf-8").write(pcand)
            peq = eda.check_equivalence(
                gold_rtl=pbase11, opt_rtl=pcand_p, top="pcmp_probe",
                equiv_dir=os.path.join(pdir11, f"eq_{pmode}"), tb_file="",
                equiv_tb_mode="auto", timeout=60, circuit_type="comb",
                enable_formal=True, formal_timeout=10,
            )
            assert peq["status"] == "PASS", f"{pmode} equiv failed: {peq}"
        print("  - prefix-cmp-bk / prefix-cmp-ks: PASS")

        # 4) compact conditional_negate_chain equivalence
        cn_src = (
            "module cn_probe(input s, input [7:0] x, output [7:0] y);\n"
            "  assign y = s ? ~x + 1'b1 : x;\n"
            "endmodule\n"
        )
        cn_out = local_opt.conditional_negate_chain(cn_src, "cn_probe")
        assert "_opt_orp_y" in cn_out and "generate" not in cn_out, cn_out
        cndir = os.path.join(td, "v11_cn_probe")
        os.makedirs(cndir, exist_ok=True)
        cn_base, cn_cand = os.path.join(cndir, "base.v"), os.path.join(cndir, "cand.v")
        open(cn_base, "w", encoding="utf-8").write(cn_src)
        open(cn_cand, "w", encoding="utf-8").write(cn_out)
        cneq = eda.check_equivalence(
            gold_rtl=cn_base, opt_rtl=cn_cand, top="cn_probe",
            equiv_dir=os.path.join(cndir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="comb",
            enable_formal=True, formal_timeout=10,
        )
        assert cneq["status"] == "PASS", f"conditional_negate_chain equiv failed: {cneq}"
        print(f"  - src-cond-negate (compact OR-prefix): {cneq['status']} ({cneq['evidence']})")

        # 5) drop_redundant_or_flag + drop_neg_sign_ext_msb synthetic equivalence
        ff_src = (
            "module ff_prune_probe(input clk, input rst, input go, input sgn, input [7:0] d, output [8:0] q, output busy_o);\n"
            "  reg [3:0] iter_c;\n"
            "  reg run_f;\n"
            "  reg [8:0] neg_w;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) begin\n"
            "      iter_c <= 0;\n"
            "      run_f <= 1'b0;\n"
            "      neg_w <= 0;\n"
            "    end else if (~run_f & go) begin\n"
            "      iter_c <= 1;\n"
            "      run_f <= 1'b1;\n"
            "      neg_w <= (sgn & d[7]) ? {1'b1, d} : ~{1'b0, d} + 1'b1;\n"
            "    end else if (run_f) begin\n"
            "      if (iter_c[3]) begin\n"
            "        iter_c <= 0;\n"
            "        run_f <= 1'b0;\n"
            "      end else begin\n"
            "        iter_c <= iter_c + 1;\n"
            "      end\n"
            "    end\n"
            "  end\n"
            "  assign q = neg_w;\n"
            "  assign busy_o = run_f;\n"
            "endmodule\n"
        )
        ff_mid = local_opt.drop_redundant_or_flag(ff_src, "ff_prune_probe")
        assert "wire run_f = |iter_c;" in ff_mid, ff_mid
        ff_out = local_opt.drop_neg_sign_ext_msb(ff_mid, "ff_prune_probe")
        assert "_opt_lo_neg_w" in ff_out and "{|_opt_lo_neg_w, _opt_lo_neg_w}" in ff_out, ff_out
        ffdir = os.path.join(td, "v11_ff_probe")
        os.makedirs(ffdir, exist_ok=True)
        ff_base, ff_cand = os.path.join(ffdir, "base.v"), os.path.join(ffdir, "cand.v")
        open(ff_base, "w", encoding="utf-8").write(ff_src)
        open(ff_cand, "w", encoding="utf-8").write(ff_out)
        ffeq = eda.check_equivalence(
            gold_rtl=ff_base, opt_rtl=ff_cand, top="ff_prune_probe",
            equiv_dir=os.path.join(ffdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert ffeq["status"] == "PASS", f"ff prune equiv failed: {ffeq}"
        print(f"  - src-drop-or-flag + src-drop-neg-msb: {ffeq['status']} ({ffeq['evidence']})")

        # 6) structural hints & dead-register warning in weighted full_sta prompts
        h_src = (
            "module h_probe(input clk, input rst, input go, input s, input [7:0] a, input [7:0] b, output [7:0] y);\n"
            "  reg [3:0] iter_c;\n"
            "  reg run_f;\n"
            "  reg [7:0] sh;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) begin iter_c <= 0; run_f <= 1'b0; sh <= 8'd0; end\n"
            "    else if (!run_f && go) begin iter_c <= 1; run_f <= 1'b1; sh <= a; end\n"
            "    else if (run_f) begin\n"
            "      if (iter_c[3]) begin iter_c <= 0; run_f <= 1'b0; end\n"
            "      else begin iter_c <= iter_c + 1; sh <= {sh[6:0], 1'b0}; end\n"
            "    end\n"
            "  end\n"
            "  wire [7:0] n0 = s ? ~a + 1'b1 : a;\n"
            "  wire [7:0] n1 = s ? ~b + 1'b1 : b;\n"
            "  assign y = n0 ^ n1 ^ sh;\n"
            "endmodule\n"
        )
        cls_h = classifier.classify_circuit(
            rtl_source=h_src, circuit_type="seq", top_cells=[], total_area=200.0, depth=20, ltp_steps=[]
        )
        assert "iter_multi_twos_comp" in cls_h.get("structural_hints", []), cls_h
        h_prompt = prompts.build_init_prompt({
            "eval_mode": "full_sta",
            "score_mode": "weighted",
            "circuit_type": "seq",
            "archetype_summary": "方向 E",
            "archetype_tags": ["E"],
            "structural_hints": cls_h["structural_hints"],
            "base_summary": "delay_ps: 500.00 ps",
            "baseline_rtl": h_src,
            "strategy": "langgraph_sta",
        })
        assert "禁止把轮次浪费在仅删除死寄存器上" in h_prompt, h_prompt
        print("  - structural_hints & dead-reg anti-waste prompt guidance: PASS")
        print("[PASS] v11 generic upgrades: ALL PASSED!")

        # ===== v12 generic upgrades =====
        print("\n=== [v12] 通用改造单测（comm-arith-cse / carry-fuse-prefix / 8-bit进位收窄 / 双向OR前缀 / 分层早停）===")
        assert "comm-arith-cse" in local_opt.RTLIL_ARITH_RULES
        assert "carry-fuse-prefix-bk" in local_opt.RTLIL_ARITH_RULES
        assert "carry-fuse-prefix-ks" in local_opt.RTLIL_ARITH_RULES

        # 1) comm-arith-cse merges commutative `a+b` / `b+a` and identical-input mux directly on RTLIL JSON
        cse_doc = {
            "modules": {
                "cse_probe": {
                    "ports": {
                        "sel": {"direction": "input", "bits": [2]},
                        "a": {"direction": "input", "bits": [3, 4, 5, 6]},
                        "b": {"direction": "input", "bits": [7, 8, 9, 10]},
                        "s0": {"direction": "output", "bits": [11, 12, 13, 14]},
                        "s1": {"direction": "output", "bits": [15, 16, 17, 18]},
                        "m": {"direction": "output", "bits": [19, 20, 21, 22]},
                    },
                    "cells": {
                        "$add_ab": {
                            "type": "$add",
                            "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": 4, "B_WIDTH": 4, "Y_WIDTH": 4},
                            "port_directions": {"A": "input", "B": "input", "Y": "output"},
                            "connections": {"A": [3, 4, 5, 6], "B": [7, 8, 9, 10], "Y": [11, 12, 13, 14]},
                        },
                        "$add_ba": {
                            "type": "$add",
                            "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": 4, "B_WIDTH": 4, "Y_WIDTH": 4},
                            "port_directions": {"A": "input", "B": "input", "Y": "output"},
                            "connections": {"A": [7, 8, 9, 10], "B": [3, 4, 5, 6], "Y": [15, 16, 17, 18]},
                        },
                        "$mux_dup": {
                            "type": "$mux",
                            "parameters": {"WIDTH": 4},
                            "port_directions": {"A": "input", "B": "input", "S": "input", "Y": "output"},
                            "connections": {"A": [11, 12, 13, 14], "B": [11, 12, 13, 14], "S": [2], "Y": [19, 20, 21, 22]},
                        },
                    },
                    "netnames": {},
                }
            }
        }
        assert local_opt.apply_comm_arith_cse(cse_doc, "cse_probe") is True
        cse_cells = cse_doc["modules"]["cse_probe"]["cells"]
        assert cse_cells["$add_ba"]["type"] == "$pos" and cse_cells["$add_ba"]["connections"]["A"] == [11, 12, 13, 14]
        assert cse_cells["$mux_dup"]["type"] == "$pos" and cse_cells["$mux_dup"]["connections"]["A"] == [11, 12, 13, 14]
        cse_src = (
            "module cse_probe(input sel, input [3:0] a, input [3:0] b, output [3:0] s0, output [3:0] s1, output [3:0] m);\n"
            "  assign s0 = a + b;\n  assign s1 = b + a;\n  assign m = sel ? s0 : s0;\nendmodule\n"
        )
        csedir = os.path.join(td, "v12_cse_probe")
        os.makedirs(csedir, exist_ok=True)
        cse_base = os.path.join(csedir, "base.v")
        open(cse_base, "w", encoding="utf-8").write(cse_src)
        print("  - comm-arith-cse: RTLIL commutative $add + duplicate $mux folded cleanly")

        # 2) carry-fuse-prefix-bk equivalence
        cfp_src = (
            "module cfp_probe(input [11:0] a, input [11:0] b, input cin, output [11:0] y);\n"
            "  wire [11:0] s = a + b;\n"
            "  assign y = s + cin;\n"
            "endmodule\n"
        )
        cfpdir = os.path.join(td, "v12_cfp_probe")
        os.makedirs(cfpdir, exist_ok=True)
        cfp_base = os.path.join(cfpdir, "base.v")
        open(cfp_base, "w", encoding="utf-8").write(cfp_src)
        cfp_cand = local_opt._generate_arith_candidate(cfp_src, cfp_src, "cfp_probe", "carry-fuse-prefix-bk", os.path.join(cfpdir, "gen"))
        assert cfp_cand, "carry-fuse-prefix-bk produced no candidate"
        cfp_cand_p = os.path.join(cfpdir, "cand.v")
        open(cfp_cand_p, "w", encoding="utf-8").write(cfp_cand)
        cfp_eq = eda.check_equivalence(
            gold_rtl=cfp_base, opt_rtl=cfp_cand_p, top="cfp_probe",
            equiv_dir=os.path.join(cfpdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="comb",
            enable_formal=True, formal_timeout=10,
        )
        assert cfp_eq["status"] == "PASS", f"carry-fuse-prefix-bk equiv failed: {cfp_eq}"
        print(f"  - carry-fuse-prefix-bk: {cfp_eq['status']} ({cfp_eq['evidence']})")

        # 3) bidirectional cond-negate + 8-bit adder narrowing via drop_neg_sign_ext_msb
        nar_src = (
            "module nar_probe(input clk, input rst, input sgn, input [7:0] x, input [7:0] acc, output [7:0] q, output co_o, output [8:0] sum_o);\n"
            "  reg [8:0] neg_r;\n"
            "  always @(posedge clk) begin\n"
            "    if (rst) neg_r <= 9'd0;\n"
            "    else neg_r <= (sgn & x[7]) ? {1'b1, x} : ~{1'b0, x} + 9'd1;\n"
            "  end\n"
            "  wire co_w;\n"
            "  wire [8:0] sum_w;\n"
            "  assign {co_w, sum_w} = {1'b0, acc} + neg_r;\n"
            "  assign co_o = co_w;\n"
            "  assign sum_o = sum_w;\n"
            "  assign q = (sgn) ? x : (~x + 8'd1);\n"
            "endmodule\n"
        )
        nar_mid = local_opt.narrow_sign_ext_msb_add(
            local_opt.drop_neg_sign_ext_msb(nar_src, "nar_probe"), "nar_probe"
        )
        assert "_opt_c_neg_r" in nar_mid and "(|_opt_lo_neg_r) & _opt_c_neg_r" in nar_mid, nar_mid
        nar_out = local_opt.conditional_negate_chain(nar_mid, "nar_probe")
        assert "_opt_orp_q" in nar_out, nar_out
        nardir = os.path.join(td, "v12_nar_probe")
        os.makedirs(nardir, exist_ok=True)
        nar_base, nar_cand = os.path.join(nardir, "base.v"), os.path.join(nardir, "cand.v")
        open(nar_base, "w", encoding="utf-8").write(nar_src)
        open(nar_cand, "w", encoding="utf-8").write(nar_out)
        nar_eq = eda.check_equivalence(
            gold_rtl=nar_base, opt_rtl=nar_cand, top="nar_probe",
            equiv_dir=os.path.join(nardir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="seq",
            enable_formal=True, formal_timeout=10,
        )
        assert nar_eq["status"] == "PASS", f"v12 nar_probe equiv failed: {nar_eq}"
        print(f"  - v12 reverse OR-prefix + 8-bit adder narrowing: {nar_eq['status']} ({nar_eq['evidence']})")

        # 4) unresolved_structural_hints + tiered R1 early-stop + R0>=0.08 repair gate
        unr = graph._compute_unresolved_hints(
            ["pipelined_multi_op_add", "redundant_ctrl_or_wide_reg", "serial_arith_into_acc"],
            ["preadd-retime", "src-combo"],
        )
        assert unr == ["serial_arith_into_acc"], unr
        # Tiered R1 early stop: local_weighted >= 0.08 without high-leverage hints stops R1
        st_sat = dict(early_state)
        st_sat.update({
            "eval_mode": "full_sta", "score_mode": "weighted",
            "base_area": 100.0, "best_area": 84.0, "base_delay_ps": 100.0, "best_delay_ps": 95.0,
            "best_round": 0, "accepted": True, "structural_hints": ["cascaded_cmp_sub"],
        })
        upd_sat = graph.evaluate_node(st_sat)
        assert upd_sat["stop_reason"] == "r1_early_stop_local_saturated", upd_sat
        # R1 breakthrough with cur_weighted >= 0.06 stops R1 immediately
        st_brk = dict(st_sat)
        st_brk.update({
            "candidate_ok": True, "candidate_rtl": "module dummy; endmodule\n",
            "baseline_rtl": "module dummy; endmodule\n",
            "last_error": "__xl_polished__:carry-fuse-prefix-bk",
            "best_area": 90.0, "best_delay_ps": 90.0,
            "candidate_area": 85.0, "candidate_delay_ps": 90.0, "candidate_depth": 10,
            "candidate_summary": "ok", "equiv_status": "PASS", "candidate_equiv_evidence": "VERIFIED-INDUCT",
            "best_round": 1, "structural_hints": ["serial_arith_into_acc"],
        })
        upd_brk = graph.evaluate_node(st_brk)
        assert upd_brk["stop_reason"] == "r1_early_stop_llm_breakthrough", upd_brk
        # Strong R0 (W >= 0.08) blocks expensive repair on equiv failure
        st_rep = dict(st_sat)
        st_rep.update({
            "candidate_ok": False, "fail_stage": "equiv", "last_error": "mismatch",
            "candidate_path": "", "max_repairs": 2, "repair_idx": 0, "history": [],
            "work_dir": td, "baseline_path": cse_base,
        })
        upd_rep = graph.verify_node(st_rep)
        assert upd_rep["should_repair"] is False, upd_rep
        print("  - unresolved_hints + tiered R1 early-stop + R0>=0.08 repair gate: PASS")

        # 5) Associative carry-in fusion: acc + ({3'b000, mag} + {11'b0, cin}) -> single fused add mod 2^W
        acf_src = (
            "module acf_probe(input [11:0] acc, input [8:0] mag, input cin, output [11:0] y);\n"
            "  wire [11:0] t = {3'b000, mag} + {11'b0, cin};\n"
            "  assign y = acc + t;\n"
            "endmodule\n"
        )
        acfdir = os.path.join(td, "v12_acf_probe")
        os.makedirs(acfdir, exist_ok=True)
        acf_base = os.path.join(acfdir, "base.v")
        open(acf_base, "w", encoding="utf-8").write(acf_src)
        acf_doc = local_opt._elaborate_json(
            acf_src, "acf_probe", os.path.join(acfdir, "elab"),
            opts="opt_expr -keepdc\nopt_dff\nopt_merge\nopt_clean",
        )
        assert acf_doc is not None and local_opt.apply_carry_in_add_fusion(acf_doc, "acf_probe") is True
        acf_json_p = os.path.join(acfdir, "cand.json")
        acf_cand_p = os.path.join(acfdir, "cand.v")
        with open(acf_json_p, "w", encoding="utf-8") as f:
            json.dump(acf_doc, f)
        acf_ok, acf_log = local_opt._run_yosys(
            f"read_json {acf_json_p.replace(os.sep, '/')}\n"
            f"write_verilog -noattr {acf_cand_p.replace(os.sep, '/')}",
            os.path.join(acfdir, "emit"),
            name="emit_acf",
            timeout=45,
        )
        assert acf_ok and os.path.isfile(acf_cand_p), acf_log
        acf_eq = eda.check_equivalence(
            gold_rtl=acf_base, opt_rtl=acf_cand_p, top="acf_probe",
            equiv_dir=os.path.join(acfdir, "equiv"), tb_file="",
            equiv_tb_mode="auto", timeout=60, circuit_type="comb",
            enable_formal=True, formal_timeout=10,
        )
        assert acf_eq["status"] == "PASS", f"associative carry-in fusion equiv failed: {acf_eq}"
        print(f"  - associative carry-in fusion: {acf_eq['status']} ({acf_eq['evidence']})")

        # 6) serial_arith_into_acc suppresses conflicting B/C card warnings in compact prompt
        prev_cp2 = os.environ.get("OPTI_COMPACT_PROMPT")
        prev_bp2 = os.environ.get("OPTI_BARE_PROMPT")
        try:
            os.environ["OPTI_COMPACT_PROMPT"] = "1"
            os.environ["OPTI_BARE_PROMPT"] = "0"
            bc_hint = prompts.format_tactical_hints({
                "eval_mode": "full_sta",
                "score_mode": "weighted",
                "circuit_type": "seq",
                "archetype_tags": ["B", "C"],
                "structural_hints": ["mutex_addsub_zero_check", "serial_arith_into_acc"],
                "baseline_rtl": "module dummy(input clk, output reg q); endmodule\n",
                "strategy": "langgraph_sta",
            })
            assert "首拍清零下推" not in bc_hint and "保留显式的首拍旁路" not in bc_hint, bc_hint
            assert "单器融合" not in bc_hint, bc_hint
            assert "无需再保留独立" in bc_hint, bc_hint
        finally:
            if prev_cp2 is None:
                os.environ.pop("OPTI_COMPACT_PROMPT", None)
            else:
                os.environ["OPTI_COMPACT_PROMPT"] = prev_cp2
            if prev_bp2 is None:
                os.environ.pop("OPTI_BARE_PROMPT", None)
            else:
                os.environ["OPTI_BARE_PROMPT"] = prev_bp2
        print("  - conflict-free serial_arith_into_acc prompt (B/C warnings suppressed): PASS")

        # 7) _has_microarch_potential saturated gate (best_w >= 0.10 vs < 0.10 + area>1.15x rail)
        mp_sat_state = {
            "eval_mode": "full_sta", "score_mode": "weighted",
            "base_area": 100.0, "best_area": 80.0,
            "base_seq_area": 20.0, "best_seq_area": 20.0,
            "base_delay_ps": 100.0, "best_delay_ps": 90.0,  # best_w = 0.5*0.2 + 0.3*0.1 = 0.13 >= 0.10
        }
        assert graph._has_microarch_potential(
            {"area": 95.0, "seq_area": 20.0, "delay_ps": 89.0}, mp_sat_state
        ) is False  # raw_w = 0.058 < 0.13 - 0.05 = 0.08
        assert graph._has_microarch_potential(
            {"area": 88.0, "seq_area": 20.0, "delay_ps": 90.0}, mp_sat_state
        ) is True   # raw_w = 0.09 >= 0.08
        assert graph._has_microarch_potential(
            {"area": 116.0, "seq_area": 20.0, "delay_ps": 50.0}, mp_sat_state
        ) is False  # area > 1.15x base with no FF cut
        mp_low_state = {
            "eval_mode": "full_sta", "score_mode": "weighted",
            "base_area": 100.0, "best_area": 94.0,
            "base_seq_area": 20.0, "best_seq_area": 20.0,
            "base_delay_ps": 100.0, "best_delay_ps": 97.0,  # best_w = 0.039 < 0.10
        }
        assert graph._has_microarch_potential(
            {"area": 97.0, "seq_area": 20.0, "delay_ps": 99.0}, mp_low_state
        ) is True   # tolerant trigger when best_w < 0.10
        print("  - _has_microarch_potential saturated gate: PASS")
        print("[PASS] v12 generic upgrades: ALL PASSED!")

    print("\n========================================================")
    print("全部 11 项 LangGraph 闭环验收测试通过（0 Token 消耗）！")
    print("========================================================")


if __name__ == "__main__":
    test_scenarios()
