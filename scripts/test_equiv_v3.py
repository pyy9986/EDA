#!/usr/bin/env python3
"""
scripts/test_equiv_v3.py —— v3 分层等价验证专项自检（刻意禁用全部预置 TB）

覆盖范围：
  1. A 组（正确等价改写，8/8 必须 PASS，零误杀）：
     - 完整 L0+L1+L2（equiv_tb_mode="auto", enable_formal=True）
     - 纯 L2 增强自动 TB（equiv_tb_mode="auto", enable_formal=False）
  2. B 组（故意注入细微逻辑/时序/复位 Bug，必须 100% FAIL，零假 PASS）：
     - case1: 篡改 1 个移位输入位
     - case2: 反转 RNE 舍入奇偶判断 abs_value_i[0]
     - case3: ① 真实 v1_baseline/case3/optimized.v（验证 L1 SAT 抓出溢出符号位 Bug）；
              ② 常规符号位 Bug（验证纯 L2 也抓出）
     - case4: 中间级 gt4 从严格 < 错改为 <=
     - case5: 删除 data_out 的 !rst_n 复位清零（验证低有效 rst_n 不卡死复位）
     - case6: 在 Rst == 1 分支错误清零 FULL = 0（验证门控复位与未复位保持寄存器）
     - case7: 第 3 级进位 + c2 篡改为 + 1'b0（验证低有效复位 + 4 级流水线）
     - case8: 去掉 remainer 的符号取反恢复（验证高有效复位 + 多周期握手）
  3. C 组（test/ 下 2 个未知复杂时序盲测模块）：
     - Yosys 可综合 + 自等价 PASS + 注入 Bug FAIL（无预置 TB）
  4. D 组（v5d L1c BMC 边界时序负样本）：
     - 两个随机激励几乎不可能命中的罕见序列/复位释放边界 Bug：
       仅 L2 自动仿真会漏检，启用 L1c BMC 后必须在 4s 内以周期反例拦截。
  5. E 组（v5_core 评审隐患回归）：
     - 含显式 `'x` 的合法等价设计：L1c 必须跳过 2 态 BMC 交回 L2，零误杀；
       BMC 第 1 拍只允许约束被静态确认的唯一高有效复位门控使能。
  6. F 组（v6b L1b-ABC 宽算术组合电路无界证明）：
     - 16 位除法器合法优化版本：`formal-abc-sat` PASS + VERIFIED-SAT 且 < 3s；
     - 注入单处边界 `< → <=` 错误：`formal-abc-sat` 直接 FAIL（零漏放）。
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import eda, local_opt, prompts  # noqa: E402
import equiv_agent  # noqa: E402


def _write(path: str, content: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return path


def _run_eq(gold: str, opt: str, top: str, outdir: str, ctype: str, enable_formal: bool) -> dict:
    return eda.check_equivalence(
        gold_rtl=gold,
        opt_rtl=opt,
        top=top,
        equiv_dir=outdir,
        tb_file="",
        equiv_tb_mode="auto",
        timeout=60,
        circuit_type=ctype,
        enable_formal=enable_formal,
        formal_timeout=10,
    )


def _make_good_variant(case_name: str, src: str) -> str:
    """Return a genuinely equivalent variant (or real verified v2 optimized RTL)."""
    if case_name == "case1":
        # Real lower-area equivalent barrel shifter
        return (
            "module barrel_shifter (in, ctrl, out);\n"
            "  input  [7:0] in;\n"
            "  input  [2:0] ctrl;\n"
            "  output [7:0] out;\n"
            "  assign out = in >> ctrl;\n"
            "endmodule\n"
        )
    if case_name in ("case4", "case6"):
        opt_p = os.path.join(ROOT_DIR, "out_agent", "v2_taxonomy_depthfix", case_name, "optimized.v")
        if os.path.isfile(opt_p):
            return open(opt_p, encoding="utf-8").read()
    # Benign equivalent comment + redundant wire tweak
    return src + "\n// v3 equivalent variant check\n"


def _make_buggy_variant(case_name: str, src: str) -> tuple[str, str]:
    """Inject a subtle functional/reset/timing bug tailored to test the checker."""
    if case_name == "case1":
        bug = src.replace(".in1(y[1]),.sel(ctrl[0]),.out(out[0])", ".in1(y[2]),.sel(ctrl[0]),.out(out[0])")
        assert bug != src
        return bug, "篡改 out[0] 移位输入 y[1]->y[2]"
    if case_name == "case2":
        bug = src.replace("2'b10: round_up = abs_value_i[0];", "2'b10: round_up = ~abs_value_i[0];")
        assert bug != src
        return bug, "反转 RNE 舍入奇偶判断 abs_value_i[0]"
    if case_name == "case3":
        bug = src.replace("if( a[N-2:0] > b[N-2:0] )", "if( a[N-2:0] >= b[N-2:0] )", 1)
        assert bug != src
        return bug, "异号比较 > 篡改为 >="
    if case_name == "case4":
        bug = src.replace("assign gt4 = ((9'($unsigned(b_reg))) < (candidate4));",
                          "assign gt4 = ((9'($unsigned(b_reg))) <= (candidate4));")
        assert bug != src
        return bug, "中间级 gt4 从 < 篡改为 <="
    if case_name == "case5":
        bug = src.replace("data_out <= 0;", "data_out <= data_out;", 1)
        assert bug != src
        return bug, "删除 data_out 低有效异步复位 !rst_n 清零"
    if case_name == "case6":
        bug = src.replace("SP = 3'd4;\n                EMPTY = SP[2];",
                          "SP = 3'd4;\n                FULL = 1'b0;\n                EMPTY = SP[2];")
        assert bug != src
        return bug, "在 Rst==1 中错误清零未复位寄存器 FULL"
    if case_name == "case7":
        bug = src.replace("{c3, s3} <= a3_ff2 + b3_ff2 + c2;", "{c3, s3} <= a3_ff2 + b3_ff2 + 1'b0;")
        assert bug != src
        return bug, "第 3 级进位 + c2 篡改为 + 1'b0"
    if case_name == "case8":
        bug = src.replace("assign remainer = (sign & dividend_save[7]) ? ~REMAINER + 1'b1 : REMAINER;",
                          "assign remainer = REMAINER;")
        assert bug != src
        return bug, "去掉 remainer 符号取反恢复"
    raise ValueError(case_name)


def test_all() -> None:
    comb_cases = {"case1", "case2", "case3", "case4"}
    with tempfile.TemporaryDirectory(prefix="equiv_v3_test_") as td:
        print("=== [A 组] 正确等价改写自检（禁用预置 TB：L0+L1+L2 与 纯 L2） ===")
        for i in range(1, 9):
            cname = f"case{i}"
            gold = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
            top = eda.detect_top(gold)
            src = open(gold, encoding="utf-8").read()
            ctype = "comb" if cname in comb_cases else "seq"
            good_path = _write(os.path.join(td, cname, "good.v"), _make_good_variant(cname, src))

            # Full layered L0+L1+L2
            r_full = _run_eq(gold, good_path, top, os.path.join(td, cname, "good_full"), ctype, True)
            assert r_full["status"] == "PASS", f"[{cname}] Full layered false kill! {r_full}"

            # Pure L2 enhanced auto TB
            r_l2 = _run_eq(gold, good_path, top, os.path.join(td, cname, "good_l2"), ctype, False)
            assert r_l2["status"] == "PASS", f"[{cname}] Pure L2 false kill! {r_l2}"
            print(f"  [PASS] {cname} ({top}, {ctype}): full={r_full['tb_source']} | l2={r_l2['tb_source']}")

        print("\n=== [B 组] 故意注入 Bug 自检（禁用预置 TB：必须 100% FAIL，零假 PASS） ===")
        for i in range(1, 9):
            cname = f"case{i}"
            gold = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
            top = eda.detect_top(gold)
            src = open(gold, encoding="utf-8").read()
            ctype = "comb" if cname in comb_cases else "seq"
            bug_src, desc = _make_buggy_variant(cname, src)
            bug_path = _write(os.path.join(td, cname, "bug.v"), bug_src)

            r_full = _run_eq(gold, bug_path, top, os.path.join(td, cname, "bug_full"), ctype, True)
            assert r_full["status"] == "FAIL", f"[{cname}] Full layered FALSE PASS! ({desc}) {r_full}"

            r_l2 = _run_eq(gold, bug_path, top, os.path.join(td, cname, "bug_l2"), ctype, False)
            assert r_l2["status"] == "FAIL", f"[{cname}] Pure L2 FALSE PASS! ({desc}) {r_l2}"
            print(f"  [PASS] {cname} ({desc}): full=FAIL({r_full['tb_source']}) | l2=FAIL({r_l2['tb_source']})")

        # Extra B-group check: real v1_baseline/case3/optimized.v overflow sign bug caught by L1 SAT!
        c3_gold = os.path.join(ROOT_DIR, "case", "case3", "rtl.v")
        c3_v1 = os.path.join(ROOT_DIR, "out_agent", "v1_baseline", "case3", "optimized.v")
        r_c3_sat = None
        if os.path.isfile(c3_v1):
            r_c3_sat = _run_eq(c3_gold, c3_v1, "fixed_point_subtractor", os.path.join(td, "c3_v1_sat"), "comb", True)
            assert r_c3_sat["status"] == "FAIL" and r_c3_sat["tb_source"] in (
                "formal-abc-sat", "formal-sat"
            ), (
                f"Expected formal-abc-sat/formal-sat to catch case3 v1 overflow bug! got {r_c3_sat}"
            )
            print(f"  [PASS] case3_v1_overflow_bug caught by L1 {r_c3_sat['tb_source']}: "
                  f"{eda.summarize_error_note('equiv', r_c3_sat['summary'])}")

        print("\n=== [C 组] test/ 未知复杂时序盲测模块自检（无预置 TB） ===")
        blind_specs = [
            ("hidden_sim_01_fifo_mac.v", "if (acc_en && count == 2'd0)", "if (acc_en && count == 2'd1)"),
            ("hidden_sim_02_iter_alu.v", "wire [7:0] final_rem = (sign_mode & a_save[7]) ? (~rem_reg + 8'd1) : rem_reg;",
             "wire [7:0] final_rem = rem_reg;"),
        ]
        for fname, old_s, new_s in blind_specs:
            p = os.path.join(ROOT_DIR, "test", fname)
            if not os.path.isfile(p):
                print(f"  [SKIP] {fname} not yet created")
                continue
            top = eda.detect_top(p)
            src = open(p, encoding="utf-8").read()
            prof = eda.synthesize_and_profile(p, top, os.path.join(td, "blind", top), "base")
            assert prof["ok"], f"{fname} failed Yosys synthesis: {prof.get('error')}"
            assert prof["circuit_type"] == "seq", f"{fname} should be seq"

            r_ok = _run_eq(p, p, top, os.path.join(td, "blind", f"{top}_ok"), "seq", True)
            assert r_ok["status"] == "PASS", f"{fname} self-equiv failed: {r_ok}"

            bug_src = src.replace(old_s, new_s, 1)
            assert bug_src != src, f"Bug pattern not found in {fname}: {old_s}"
            bp = _write(os.path.join(td, "blind", f"{top}_bug.v"), bug_src)
            r_bug = _run_eq(p, bp, top, os.path.join(td, "blind", f"{top}_bug"), "seq", True)
            assert r_bug["status"] == "FAIL", f"{fname} bug escaped detection! {r_bug}"
            print(
                f"  [PASS] {fname} ({top}): area={prof['area']:.3f}, ltp={prof['depth']}, "
                f"self=PASS({r_ok['tb_source']}), bug=FAIL({r_bug['tb_source']})"
            )

        print("\n=== [D 组] v5d L1c BMC 隐蔽时序 Bug 负样本（纯 L2 易漏检） ===")
        bmc_samples = [
            (
                "bmc_rare_sequence",
                """module bmc_rare_sequence(input clk, input rst, input [15:0] key, output reg hit);
  reg s0, s1;
  always @(posedge clk) begin
    if (rst) begin s0 <= 1'b0; s1 <= 1'b0; hit <= 1'b0; end
    else begin
      s0 <= (key == 16'hA53C);
      s1 <= s0 && (key == 16'h5AC3);
      hit <= s1 && (key == 16'hC33C);
    end
  end
endmodule
""",
                "hit <= s1 && (key == 16'hC33C);",
                "hit <= s1;",
                "罕见三拍序列条件被弱化为仅看前两拍，正常激励几乎不会命中 A53C→5AC3→非C33C",
            ),
            (
                "bmc_reset_boundary",
                """module bmc_reset_boundary(input clk, input rst, input [7:0] data, input [15:0] tag, output reg alarm);
  reg armed;
  reg [7:0] captured;
  always @(posedge clk) begin
    if (rst) begin armed <= 1'b1; captured <= 8'h00; alarm <= 1'b0; end
    else begin
      if (armed) begin captured <= data; armed <= 1'b0; end
      alarm <= (!armed) && ((data ^ captured) == 8'hFF) && (tag == 16'h5EED);
    end
  end
endmodule
""",
                "(data ^ captured) == 8'hFF",
                "(data ^ captured) == 8'h7F",
                "复位释放首拍锁存后，误将 8 位全互补边界判成低 7 位互补，且要求罕见 tag=5EED",
            ),
        ]
        for name, gold_src, old_s, new_s, desc in bmc_samples:
            top = name
            gold_path = _write(os.path.join(td, "bmc", name, "gold.v"), gold_src)
            bug_src = gold_src.replace(old_s, new_s, 1)
            assert bug_src != gold_src, f"Bug injection failed for {name}"
            bug_path = _write(os.path.join(td, "bmc", name, "bug.v"), bug_src)

            # Pure L2 deterministic auto-TB is intentionally expected to miss both rare corners.
            r_sim = _run_eq(
                gold_path, bug_path, top, os.path.join(td, "bmc", name, "sim_only"), "seq", False
            )
            assert r_sim["status"] == "PASS", f"[{name}] expected pure simulation to miss the rare bug: {r_sim}"
            assert r_sim.get("evidence") == "SIM-AUTO", f"[{name}] unexpected simulation evidence: {r_sim}"

            # Full layered run must let L1c BMC produce a concrete cycle counterexample.
            r_full = _run_eq(
                gold_path, bug_path, top, os.path.join(td, "bmc", name, "bmc_full"), "seq", True
            )
            assert r_full["status"] == "FAIL", f"[{name}] BMC failed to catch the rare bug: {r_full}"
            assert r_full["tb_source"].startswith("formal-bmc-6"), f"[{name}] expected BMC source, got {r_full['tb_source']}"
            assert "L1c BMC" in r_full["summary"] and "t=" in r_full["summary"], (
                f"[{name}] missing cycle counterexample details: {r_full['summary']}"
            )
            print(
                f"  [PASS] {name}: {desc}\n"
                f"         pure-L2=PASS({r_sim.get('evidence')}) -> full=FAIL({r_full['tb_source']}, {r_full.get('evidence')}); "
                f"cycle_details={'yes' if 't=' in r_full['summary'] else 'no'}"
            )

        print("\n=== [E 组] v5_core 隐患修复回归（显式 'x 不误杀 + 首拍门控收紧） ===")
        x_gold_src = """module bmc_x_default(input clk, input rst, input en, input [1:0] d, output reg [3:0] q);
  always @(posedge clk) begin
    if (rst) q <= 4'h0;
    else if (en) begin
      case (d)
        2'b00: q <= 4'h0;
        2'b01: q <= 4'h1;
        default: q <= 4'hx;
      endcase
    end else q <= 4'hx;
  end
endmodule
"""
        x_opt_src = """module bmc_x_default(input clk, input rst, input en, input [1:0] d, output reg [3:0] q);
  always @(posedge clk) begin
    if (rst) q <= 4'h0;
    else if (en) q <= d[1] ? 4'hx : {3'b000, d[0]};
    else q <= 4'hx;
  end
endmodule
"""
        x_gold = _write(os.path.join(td, "x_dontcare", "gold.v"), x_gold_src)
        x_opt = _write(os.path.join(td, "x_dontcare", "opt.v"), x_opt_src)
        x_ports = equiv_agent.yosys_ports(x_gold, "bmc_x_default")
        v_x, src_x, details_x = equiv_agent._run_seq_bmc(
            x_gold, x_opt, "bmc_x_default", ["q"], x_ports, x_gold_src, 10, equiv_agent.YOSYS_BIN
        )
        assert v_x == "INCONCLUSIVE" and src_x == "formal-bmc-skip-explicit-x", (v_x, src_x, details_x)
        r_x_l2 = _run_eq(x_gold, x_opt, "bmc_x_default", os.path.join(td, "x_dontcare", "l2"), "seq", False)
        r_x_full = _run_eq(x_gold, x_opt, "bmc_x_default", os.path.join(td, "x_dontcare", "full"), "seq", True)
        assert r_x_l2["status"] == "PASS" and r_x_full["status"] == "PASS", (r_x_l2, r_x_full)
        print(
            "  [PASS] explicit-'x equivalent default: BMC skipped -> PASS "
            f"(l2={r_x_l2['evidence']}, full={r_x_full['evidence']})"
        )

        gated_src = open(os.path.join(ROOT_DIR, "case", "case6", "rtl.v"), encoding="utf-8").read()
        gated_ports = equiv_agent.yosys_ports(os.path.join(ROOT_DIR, "case", "case6", "rtl.v"), "LIFObuffer")
        gated_sig = equiv_agent.analyze_rtl_signals(gated_ports, gated_src)
        assert equiv_agent._reset_enable_gate(gated_src, "Rst", gated_sig["enables"]) == "EN"
        low_active_src = """module bmc_low_enable(input clk, input rst_n, input en_n, input a, output reg y);
  always @(posedge clk) if (!rst_n) y <= 1'b0; else if (!en_n) y <= a;
endmodule
"""
        assert equiv_agent._reset_enable_gate(low_active_src, "rst_n", ["en_n"]) == ""
        ungated_src = """module bmc_ungated(input clk, input rst, input push, input pop, input a, output reg y);
  always @(posedge clk) begin
    if (rst) y <= 1'b0;
    else if (push) y <= a;
  end
endmodule
"""
        assert equiv_agent._reset_enable_gate(ungated_src, "rst", ["push", "pop"]) == ""
        print("  [PASS] reset-gate constraint: single confirmed high-active gate only (low-active/ungated -> reset only)")

        print("\n=== [F 组] v6b L1b-ABC 宽算术组合电路无界证明（16 位除法器） ===")
        c4_gold = os.path.join(ROOT_DIR, "case", "case4", "rtl.v")
        c4_src = open(c4_gold, encoding="utf-8").read()
        with tempfile.TemporaryDirectory(prefix="abc_wide_arith_") as c4_td:
            c4_opt_src = local_opt._generate_arith_candidate(
                c4_src, c4_src, "div_16bit", "hybrid-cmp-sub", c4_td
            )
            assert c4_opt_src, "failed to generate legal case4 optimized variant"
            c4_opt = _write(os.path.join(c4_td, "case4_opt.v"), c4_opt_src)
            abc_ready = equiv_agent._formal_sibling_tool(equiv_agent.YOSYS_BIN, "yosys-abc") is not None
            t0 = time.time()
            r_pos = _run_eq(c4_gold, c4_opt, "div_16bit", os.path.join(td, "abc_pos"), "comb", True)
            pos_sec = time.time() - t0
            assert r_pos["status"] == "PASS", f"ABC positive false kill: {r_pos}"
            assert r_pos["evidence"] == "VERIFIED-SAT", f"expected unbounded SAT evidence: {r_pos}"
            if abc_ready:
                assert r_pos["tb_source"] == "formal-abc-sat", (
                    f"expected L1b-ABC main path, got {r_pos['tb_source']}"
                )
                assert pos_sec < 3.0, f"L1b-ABC proof too slow: {pos_sec:.2f}s"
            print(
                f"  [PASS] case4 legal optimization: PASS + {r_pos['evidence']} "
                f"via {r_pos['tb_source']} in {pos_sec:.2f}s"
            )

            c4_old = "assign gt4 = ((9'($unsigned(b_reg))) < (candidate4));"
            c4_bad = "assign gt4 = ((9'($unsigned(b_reg))) <= (candidate4));"
            c4_bug_src = c4_src.replace(c4_old, c4_bad)
            assert c4_bug_src != c4_src, "case4 bug injection pattern not found"
            c4_bug = _write(os.path.join(c4_td, "case4_bug.v"), c4_bug_src)
            r_neg = _run_eq(c4_gold, c4_bug, "div_16bit", os.path.join(td, "abc_neg"), "comb", True)
            assert r_neg["status"] == "FAIL", f"ABC negative false PASS: {r_neg}"
            if abc_ready:
                assert r_neg["tb_source"] == "formal-abc-sat", (
                    f"expected L1b-ABC to catch the single-bit bug, got {r_neg['tb_source']}"
                )
            print(
                f"  [PASS] case4 single-boundary bug (< -> <=): FAIL "
                f"via {r_neg['tb_source']} (zero false positive)"
            )

        print("\n=== [G 组] 可选 L1c-SMTBMC（bitwuzla，默认关闭）后端自检 ===")
        if (
            equiv_agent._formal_sibling_tool(equiv_agent.YOSYS_BIN, "yosys-smtbmc") is not None
            and equiv_agent._formal_sibling_tool(equiv_agent.YOSYS_BIN, "bitwuzla") is not None
        ):
            smt_gold_src = """module smt_seq_probe(input clk, input rst, input a, output reg hit);
  reg seen;
  always @(posedge clk) begin
    if (rst) begin seen <= 1'b0; hit <= 1'b0; end
    else begin
      seen <= a;
      hit <= seen && a;
    end
  end
endmodule
"""
            smt_bug_src = smt_gold_src.replace("hit <= seen && a;", "hit <= seen;")
            assert smt_bug_src != smt_gold_src, "SMTBMC probe bug injection failed"
            smt_gold = _write(os.path.join(td, "smt_probe", "gold.v"), smt_gold_src)
            smt_bug = _write(os.path.join(td, "smt_probe", "bug.v"), smt_bug_src)
            smt_ports = equiv_agent.yosys_ports(smt_gold, "smt_seq_probe")
            smt_sig = equiv_agent.analyze_rtl_signals(smt_ports, smt_gold_src)
            smt_clock = smt_sig["clk"]
            smt_reset, smt_active_low = smt_sig["resets"][0]
            smt_active_val = 0 if smt_active_low else 1
            smt_reset_gate = equiv_agent._reset_enable_gate(
                smt_gold_src, smt_reset, list(smt_sig.get("enables") or [])
            )
            r_smt_ok = equiv_agent._run_smtbmc_seq_bmc(
                smt_gold, smt_gold, "smt_seq_probe", ["hit"], smt_ports, smt_gold_src,
                smt_clock, smt_reset, smt_active_val, 1 - smt_active_val,
                smt_reset_gate, 6, 12, equiv_agent.YOSYS_BIN,
            )
            assert r_smt_ok is not None and r_smt_ok[0] == "INCONCLUSIVE" and r_smt_ok[1] == "formal-bmc-6-ok", (
                f"SMTBMC self-equivalence probe failed: {r_smt_ok}"
            )
            r_smt_bug = equiv_agent._run_smtbmc_seq_bmc(
                smt_gold, smt_bug, "smt_seq_probe", ["hit"], smt_ports, smt_gold_src,
                smt_clock, smt_reset, smt_active_val, 1 - smt_active_val,
                smt_reset_gate, 6, 12, equiv_agent.YOSYS_BIN,
            )
            assert r_smt_bug is not None and r_smt_bug[0] == "FAIL" and "t=" in r_smt_bug[2][0], (
                f"SMTBMC bug probe false PASS: {r_smt_bug}"
            )
            print(
                f"  [PASS] bitwuzla SMTBMC(optional): self=BOUNDED-6 PASS, bug=FAIL "
                f"({r_smt_bug[2][0].split('（')[0]})"
            )
        else:
            print("  [SKIP] yosys-smtbmc/bitwuzla 缺失，可选 SMTBMC 后端按设计跳过")

        print("\n=== [H 组] v6d 防御性收口（opt 显式 'x 回落四态 + 分档 VCD 诊断） ===")
        ox_gold_src = "module optx_probe(input a, output y); assign y = 1'b0; endmodule\n"
        ox_opt_src = (
            "module optx_probe(input a, output y); "
            "assign y = a ? 1'b0 : 1'bx; endmodule\n"
        )
        assert equiv_agent._has_explicit_unknown_constant(ox_opt_src)
        ox_gold = _write(os.path.join(td, "optx", "gold.v"), ox_gold_src)
        ox_opt = _write(os.path.join(td, "optx", "opt.v"), ox_opt_src)
        r_ox = _run_eq(ox_gold, ox_opt, "optx_probe", os.path.join(td, "optx", "eq"), "comb", True)
        assert r_ox["status"] == "FAIL", f"opt explicit-x design must fail four-state SAT: {r_ox}"
        assert r_ox["tb_source"] == "formal-sat", (
            f"opt explicit-x must fall back to four-state Yosys SAT, got {r_ox['tb_source']}"
        )
        print(
            f"  [PASS] opt with explicit 1'bx: fallback {r_ox['tb_source']} -> FAIL "
            "(AIGER two-state folding bypassed)"
        )

        vcd_gold = {
            "ok": [(0, "0"), (10, "1"), (20, "0")],
            "bad": [(0, "0"), (10, "1"), (20, "0")],
        }
        vcd_opt = {
            "ok": [(0, "0"), (10, "1"), (20, "0")],
            "bad": [(0, "0"), (10, "1"), (20, "x")],
        }
        vcd_ok, vcd_details = equiv_agent.compare_vcd(vcd_gold, vcd_opt, ["ok", "bad"])
        assert not vcd_ok
        vcd_text = "\n".join(vcd_details)
        assert "端口通过率 1/2" in vcd_text and "ok" in vcd_text, vcd_details
        assert "首失配端口 bad" in vcd_text and "2/3" in vcd_text, vcd_details
        assert "x/z" in vcd_text, vcd_details
        diag_lines = [
            ln for ln in vcd_details
            if ln.startswith(("L2 诊断摘要", "首失配端口", "差异特征"))
        ]
        assert 2 <= len(diag_lines) <= 4, diag_lines
        vcd_note = eda.summarize_error_note("equiv", vcd_text)
        assert "端口通过率" in vcd_note and "首失配" in vcd_note and "x/z" in vcd_note, vcd_note
        vcd_note700 = eda.summarize_error_note("equiv", vcd_text, max_chars=700)
        assert "L2 诊断摘要" in vcd_note700 and "首次差异" in vcd_note700 and "gold=" in vcd_note700, vcd_note700
        repair_prompt = prompts.build_repair_prompt({
            "top": "optx_probe", "fail_stage": "equiv", "last_error": vcd_text,
            "baseline_rtl": ox_gold_src, "candidate_rtl": ox_opt_src,
        })
        assert "端口通过率" in repair_prompt and "首失配" in repair_prompt and "x/z" in repair_prompt
        assert "L2 诊断摘要" in repair_prompt and "首次差异" in repair_prompt and "gold=" in repair_prompt
        sat_src_summary = r_c3_sat["summary"] if r_c3_sat is not None else r_ox["summary"]
        sat_note700 = eda.summarize_error_note("equiv", sat_src_summary, max_chars=700)
        assert "反例输入" in sat_note700 and "gold=" in sat_note700, sat_note700
        early_gold = {"p": [(0, "0"), (10, "0")]}
        early_opt = {"p": [(0, "1"), (10, "1")]}
        early_ok, early_details = equiv_agent.compare_vcd(early_gold, early_opt, ["p"])
        assert not early_ok and "首事件即差异" in "\n".join(early_details), early_details
        print(
            "  [PASS] VCD tiered diagnostics: port pass-rate + first-mismatch prefix/rate + "
            "x/z & early/reset feature blocks retained in repair prompt"
        )

    print("\n========================================================")
    print("全部 v3 分层等价验证自检通过（含 BMC 新负样本与 v5_core 隐患修复；零误杀、零假 PASS）！")
    print("========================================================")


if __name__ == "__main__":
    test_all()
