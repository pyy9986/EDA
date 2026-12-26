#!/usr/bin/env python3
"""
scripts/run_step2_ablations.py —— Step 2 零 Token 消融实验套件（Exp-1 + Exp-6）

严格隔离正式台账（不触碰 experiments/results.csv 与 experiments/results_sta.csv）：
  - Exp-1 : 跨层本地引擎组件留一法（LOO）+ 单层拆解 + 新旧 full_sta ABC 配方对比
            -> experiments/ablation_local_loo.csv（10 组 × 10 例 = 100 行）
  - Exp-6A: 外部 OOD 基准 outer_testbench/bench/ 9 例无预置 TB（--equiv-tb auto）全量评测
            -> experiments/ablation_outer_ood.csv（9 行）
  - Exp-6B: 验证器 4 档证据强度 × 14 个负样本漏检率与耗时消融（呼应 REFORGE）
            -> experiments/ablation_verifier_tiers.csv（4 × 14 = 56 行）

用法示例：
  python scripts/run_step2_ablations.py --exp exp1
  python scripts/run_step2_ablations.py --exp exp6
  python scripts/run_step2_ablations.py --exp all
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import tempfile
import time
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import eda, graph  # noqa: E402
from agent.state import OptState  # noqa: E402
from scripts import test_equiv_v3  # noqa: E402

LOO_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "ablation_local_loo.csv")
OOD_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "ablation_outer_ood.csv")
VERIFIER_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "ablation_verifier_tiers.csv")

PUB_AND_BLIND_CASES: list[tuple[str, str, str, str]] = [
    ("pub", f"case{i}", os.path.join(ROOT_DIR, "case", f"case{i}", "rtl.v"), "file")
    for i in range(1, 9)
] + [
    ("blind", "hidden_sim_01", os.path.join(ROOT_DIR, "test", "hidden_sim_01_fifo_mac.v"), "auto"),
    ("blind", "hidden_sim_02", os.path.join(ROOT_DIR, "test", "hidden_sim_02_iter_alu.v"), "auto"),
]

EXP1_CONFIGS: list[tuple[str, str, str, str]] = [
    # (exp_tag, local_mode, OPTI_LOCAL_ABLATION, desc)
    ("loo_full_v2",        "full",  "",                "完整终版（含 3 条 full_sta 感知 ABC 配方 + 泛化 preadd-retime）"),
    ("loo_wo_sta_recipes", "full",  "no_sta_recipes",  "去掉 3 条 full_sta 感知配方（退回旧 7 条 unit-delay ABC 配方）"),
    ("loo_wo_src",         "full",  "no_src",          "留一：去掉 Phase 1 通用源码重写"),
    ("loo_wo_drop_sweep",  "full",  "no_drop_sweep",   "留一：去掉 Phase 2/3 cmp-sub-drop-sweep"),
    ("loo_wo_timing_seeds","full",  "no_timing_seeds", "留一：去掉 Phase 4 timing-favorable 种子传播"),
    ("loo_wo_xlift",       "full",  "no_xlift",        "留一：去掉显式 X Lifting 细粒度可达性分区"),
    ("loo_wo_preadd",      "full",  "no_preadd",       "留一：去掉 preadd-retime 流水线前移预加"),
    ("loo_only_src",       "src",   "",                "单层：仅 Phase 1 源码重写"),
    ("loo_only_rtlil",     "rtlil", "",                "单层：仅 Phase 2/3 RTLIL 算术重构"),
    ("loo_only_abc",       "abc",   "",                "单层：仅 Phase 4 X-safe ABC 精炼"),
]

OUTER_OOD_CASES: list[tuple[str, str]] = [
    ("ood_accu",       "outer_testbench/bench/accu/accu.v"),
    ("ood_adder64",    "outer_testbench/bench/adder64/adder64_pipe.v"),
    ("ood_barrel",     "outer_testbench/bench/barrel/barrel_mux.v"),
    ("ood_div16",      "outer_testbench/bench/div16/div16.sv"),
    ("ood_div8",       "outer_testbench/bench/div8/div8.sv"),
    ("ood_fixed_sub",  "outer_testbench/bench/fixed_sub/fixed_sub.v"),
    ("ood_fp_round",   "outer_testbench/bench/fp_round/fp_round.v"),
    ("ood_lifo",       "outer_testbench/bench/lifo/lifo.v"),
    ("ood_radix2_div", "outer_testbench/bench/radix2_div/radix2_div.v"),
]


def _run_zero_token_case(
    case_name: str,
    rtl_path: str,
    exp_tag: str,
    local_mode: str,
    equiv_tb_mode: str,
    csv_path: str,
    work_root: str,
    out_root: str,
) -> dict[str, Any]:
    init: OptState = {
        "case_name": case_name,
        "baseline_path": os.path.abspath(rtl_path),
        "top": "",
        "outdir": os.path.join(out_root, exp_tag, case_name),
        "work_dir": os.path.join(work_root, exp_tag, case_name),
        "tb_file": "",
        "equiv_tb_mode": equiv_tb_mode,
        "env_file": os.path.join(ROOT_DIR, ".env"),
        "backend": "",
        "model_override": "",
        "exp_tag": exp_tag,
        "strategy": "langgraph_sta",
        "max_rounds": 0,
        "max_repairs": 0,
        "patience": 2,
        "max_total_tokens": 0,
        "temperature": 0.2,
        "llm_timeout": 300,
        "eda_timeout": 120,
        "mock_mode": "",
        "enable_portfolio": True,
        "enable_seq_portfolio": False,
        "allow_bonus_round": False,
        "enable_formal": True,
        "formal_timeout": 12,
        "local_mode": local_mode,
        "deep_local": False,
        "experience_db": "",
        "skill_mode": "off",
        "record_csv": True,
        "eval_mode": "full_sta",
        "constr_path": "",
        "csv_path": csv_path,
        "start_time": time.time(),
    }
    return dict(graph.run_single_case(init))


def run_exp1(reset_csv: bool = True) -> None:
    print("============================================================")
    print("Exp-1: 0-Token 跨层组件留一法 (LOO) + 单层拆解 + 新旧 ABC 配方消融")
    print("============================================================")
    if reset_csv and os.path.isfile(LOO_CSV):
        os.remove(LOO_CSV)

    prev_abl = os.environ.get("OPTI_LOCAL_ABLATION")
    t_all = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="exp1_loo_work_") as tmp_work:
            out_root = os.path.join(tmp_work, "out")
            work_root = os.path.join(tmp_work, "work")
            for exp_tag, local_mode, abl_flag, desc in EXP1_CONFIGS:
                if abl_flag:
                    os.environ["OPTI_LOCAL_ABLATION"] = abl_flag
                else:
                    os.environ.pop("OPTI_LOCAL_ABLATION", None)
                t_cfg = time.time()
                print(f"\n--- [{exp_tag}] mode={local_mode} abl='{abl_flag}' ({desc}) ---", flush=True)
                pub_acc = 0
                blind_acc = 0
                pub_da: list[float] = []
                pub_dd: list[float] = []
                blind_da: list[float] = []
                blind_dd: list[float] = []
                for suite, cname, rtl_p, tb_mode in PUB_AND_BLIND_CASES:
                    st = _run_zero_token_case(
                        cname, rtl_p, exp_tag, local_mode, tb_mode,
                        LOO_CSV, work_root, out_root,
                    )
                    ba = float(st["base_area"])
                    oa = float(st["best_area"])
                    bd = float(st["base_delay_ps"])
                    od = float(st["best_delay_ps"])
                    da = (oa - ba) / ba * 100.0 if ba > 0 else 0.0
                    dd = (od - bd) / bd * 100.0 if bd > 0 else 0.0
                    if suite == "pub":
                        pub_da.append(da)
                        pub_dd.append(dd)
                        if st.get("accepted"):
                            pub_acc += 1
                    else:
                        blind_da.append(da)
                        blind_dd.append(dd)
                        if st.get("accepted"):
                            blind_acc += 1
                print(
                    f"==> [{exp_tag}] pub={pub_acc}/8 (area {sum(pub_da)/len(pub_da):+.2f}%, "
                    f"delay {sum(pub_dd)/len(pub_dd):+.2f}%) | "
                    f"blind={blind_acc}/2 (area {sum(blind_da)/len(blind_da):+.2f}%, "
                    f"delay {sum(blind_dd)/len(blind_dd):+.2f}%) | "
                    f"elapsed={time.time()-t_cfg:.1f}s",
                    flush=True,
                )
    finally:
        if prev_abl is None:
            os.environ.pop("OPTI_LOCAL_ABLATION", None)
        else:
            os.environ["OPTI_LOCAL_ABLATION"] = prev_abl

    print(f"\n[Exp-1 DONE] CSV written to {LOO_CSV} (total {time.time() - t_all:.1f}s)")


def run_exp6a(reset_csv: bool = True) -> None:
    print("\n============================================================")
    print("Exp-6A: 外部 OOD 基准 outer_testbench/bench/ 9 例无预置 TB 评测")
    print("============================================================")
    if reset_csv and os.path.isfile(OOD_CSV):
        os.remove(OOD_CSV)

    prev_abl = os.environ.get("OPTI_LOCAL_ABLATION")
    os.environ.pop("OPTI_LOCAL_ABLATION", None)
    t_all = time.time()
    try:
        with tempfile.TemporaryDirectory(prefix="exp6_ood_work_") as tmp_work:
            out_root = os.path.join(tmp_work, "out")
            work_root = os.path.join(tmp_work, "work")
            acc = 0
            das: list[float] = []
            dds: list[float] = []
            for cname, rel_p in OUTER_OOD_CASES:
                rtl_p = os.path.join(ROOT_DIR, rel_p)
                st = _run_zero_token_case(
                    cname, rtl_p, "ood_full_v2_auto", "full", "auto",
                    OOD_CSV, work_root, out_root,
                )
                ba, oa = float(st["base_area"]), float(st["best_area"])
                bd, od = float(st["base_delay_ps"]), float(st["best_delay_ps"])
                da = (oa - ba) / ba * 100.0 if ba > 0 else 0.0
                dd = (od - bd) / bd * 100.0 if bd > 0 else 0.0
                das.append(da)
                dds.append(dd)
                if st.get("accepted"):
                    acc += 1
                print(
                    f"  {cname:14s} ({st.get('top',''):22s}, {st.get('circuit_type',''):4s}): "
                    f"area {ba:8.3f}->{oa:8.3f} ({da:+6.2f}%) | "
                    f"delay {bd:7.2f}->{od:7.2f} ({dd:+6.2f}%) | "
                    f"equiv={st.get('best_equiv')} ({st.get('best_equiv_evidence')}) | "
                    f"{float(st.get('elapsed_sec',0)):.2f}s",
                    flush=True,
                )
            print(
                f"==> [Exp-6A OOD 9例] accepted={acc}/9 | avg_area={sum(das)/len(das):+.2f}% | "
                f"avg_delay={sum(dds)/len(dds):+.2f}% | total={time.time()-t_all:.1f}s",
                flush=True,
            )
    finally:
        if prev_abl is not None:
            os.environ["OPTI_LOCAL_ABLATION"] = prev_abl
    print(f"[Exp-6A DONE] CSV written to {OOD_CSV}")


def _build_negative_samples(td: str) -> list[dict[str, str]]:
    """Build 14 negative bug samples matching test_equiv_v3 (B/C/D/H groups)."""
    samples: list[dict[str, str]] = []
    comb_cases = {"case1", "case2", "case3", "case4"}

    # B-group: 8 injected bugs on public cases
    for i in range(1, 9):
        cname = f"case{i}"
        gold = os.path.join(ROOT_DIR, "case", cname, "rtl.v")
        top = eda.detect_top(gold)
        src = open(gold, encoding="utf-8").read()
        ctype = "comb" if cname in comb_cases else "seq"
        bug_src, desc = test_equiv_v3._make_buggy_variant(cname, src)
        bug_p = os.path.join(td, "neg", f"B_{cname}.v")
        os.makedirs(os.path.dirname(bug_p), exist_ok=True)
        open(bug_p, "w", encoding="utf-8").write(bug_src)
        samples.append({
            "group": "B_public", "sample": f"B_{cname}", "top": top,
            "circuit_type": ctype, "gold": gold, "opt": bug_p, "desc": desc,
        })

    # B-extra: real v1_baseline/case3 overflow bug
    c3_v1 = os.path.join(ROOT_DIR, "out_agent", "v1_baseline", "case3", "optimized.v")
    if os.path.isfile(c3_v1):
        samples.append({
            "group": "B_real_llm", "sample": "B_case3_v1_overflow",
            "top": "fixed_point_subtractor", "circuit_type": "comb",
            "gold": os.path.join(ROOT_DIR, "case", "case3", "rtl.v"),
            "opt": c3_v1, "desc": "真实 v1 LLM 溢出符号位 Bug",
        })

    # C-group: 2 blind sequential bugs
    blind_specs = [
        ("C_hidden_sim_01", "hidden_sim_01_fifo_mac.v",
         "if (acc_en && count == 2'd0)", "if (acc_en && count == 2'd1)", "累加首拍计数条件偏移"),
        ("C_hidden_sim_02", "hidden_sim_02_iter_alu.v",
         "wire [7:0] final_rem = (sign_mode & a_save[7]) ? (~rem_reg + 8'd1) : rem_reg;",
         "wire [7:0] final_rem = rem_reg;", "删去有符号余数符号恢复"),
    ]
    for sid, fname, old_s, new_s, desc in blind_specs:
        gold = os.path.join(ROOT_DIR, "test", fname)
        top = eda.detect_top(gold)
        src = open(gold, encoding="utf-8").read()
        bug_src = src.replace(old_s, new_s, 1)
        bug_p = os.path.join(td, "neg", f"{sid}.v")
        open(bug_p, "w", encoding="utf-8").write(bug_src)
        samples.append({
            "group": "C_blind_seq", "sample": sid, "top": top,
            "circuit_type": "seq", "gold": gold, "opt": bug_p, "desc": desc,
        })

    # D-group: 2 subtle sequential BMC bugs (missed by pure L2 auto sim)
    d_specs = [
        (
            "D_bmc_rare_seq",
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
            "罕见三拍序列弱化为两拍",
        ),
        (
            "D_bmc_reset_bound",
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
            "复位释放首拍后互补边界与罕见 tag 联合触发 Bug",
        ),
    ]
    for sid, top, gold_src, old_s, new_s, desc in d_specs:
        gp = os.path.join(td, "neg", f"{sid}_gold.v")
        bp = os.path.join(td, "neg", f"{sid}_bug.v")
        open(gp, "w", encoding="utf-8").write(gold_src)
        open(bp, "w", encoding="utf-8").write(gold_src.replace(old_s, new_s, 1))
        samples.append({
            "group": "D_subtle_seq", "sample": sid, "top": top,
            "circuit_type": "seq", "gold": gp, "opt": bp, "desc": desc,
        })

    # H-group: explicit 'x introduced in opt
    hx_gold = os.path.join(td, "neg", "H_optx_gold.v")
    hx_opt = os.path.join(td, "neg", "H_optx_bug.v")
    open(hx_gold, "w", encoding="utf-8").write("module optx_probe(input a, output y); assign y = 1'b0; endmodule\n")
    open(hx_opt, "w", encoding="utf-8").write("module optx_probe(input a, output y); assign y = a ? 1'b0 : 1'bx; endmodule\n")
    samples.append({
        "group": "H_four_state", "sample": "H_opt_explicit_x", "top": "optx_probe",
        "circuit_type": "comb", "gold": hx_gold, "opt": hx_opt,
        "desc": "opt 违规引入显式 1'bx 未知态",
    })
    return samples


def run_exp6b(reset_csv: bool = True) -> None:
    print("\n============================================================")
    print("Exp-6B: 验证器 4 档证据强度 × 14 负样本漏检率与耗时消融 (REFORGE)")
    print("============================================================")
    tiers = [
        # (tier_name, enable_formal, no_bmc_env, smt_bmc)
        ("T1_L2_auto_only",         False, "0", False),
        ("T2_L1_no_bmc_plus_L2",    True,  "1", False),
        ("T3_Full_L0_L1_BMC_L2",    True,  "0", False),
        ("T4_Full_plus_SMTBMC",     True,  "0", True),
    ]
    rows: list[dict[str, Any]] = []
    prev_no_bmc = os.environ.get("EQUIV_NO_BMC")
    try:
        with tempfile.TemporaryDirectory(prefix="exp6b_verif_") as td:
            samples = _build_negative_samples(td)
            for tier_name, en_formal, no_bmc_val, use_smt in tiers:
                os.environ["EQUIV_NO_BMC"] = no_bmc_val
                caught = 0
                escaped = 0
                tot_sec = 0.0
                escaped_names: list[str] = []
                for s in samples:
                    t0 = time.time()
                    eq = eda.check_equivalence(
                        gold_rtl=s["gold"],
                        opt_rtl=s["opt"],
                        top=s["top"],
                        equiv_dir=os.path.join(td, tier_name, s["sample"]),
                        tb_file="",
                        equiv_tb_mode="auto",
                        timeout=60,
                        circuit_type=s["circuit_type"],
                        enable_formal=en_formal,
                        formal_timeout=10,
                        smt_bmc=use_smt,
                    )
                    dt = time.time() - t0
                    tot_sec += dt
                    is_caught = (eq["status"] == "FAIL")
                    if is_caught:
                        caught += 1
                    else:
                        escaped += 1
                        escaped_names.append(s["sample"])
                    rows.append({
                        "tier": tier_name,
                        "group": s["group"],
                        "sample": s["sample"],
                        "circuit_type": s["circuit_type"],
                        "verdict": eq["status"],
                        "caught": 1 if is_caught else 0,
                        "false_pass": 1 if eq["status"] == "PASS" else 0,
                        "tb_source": eq.get("tb_source", ""),
                        "evidence": eq.get("evidence", ""),
                        "elapsed_sec": f"{dt:.2f}",
                        "desc": s["desc"],
                    })
                print(
                    f"  [{tier_name:22s}] caught={caught}/{len(samples)} | "
                    f"false_pass={escaped} ({escaped_names}) | total={tot_sec:.2f}s",
                    flush=True,
                )
    finally:
        if prev_no_bmc is None:
            os.environ.pop("EQUIV_NO_BMC", None)
        else:
            os.environ["EQUIV_NO_BMC"] = prev_no_bmc

    os.makedirs(os.path.dirname(VERIFIER_CSV), exist_ok=True)
    fields = [
        "tier", "group", "sample", "circuit_type", "verdict", "caught",
        "false_pass", "tb_source", "evidence", "elapsed_sec", "desc",
    ]
    with open(VERIFIER_CSV, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"[Exp-6B DONE] CSV written to {VERIFIER_CSV} ({len(rows)} rows)")


def main() -> None:
    ap = argparse.ArgumentParser(description="Step 2 zero-token ablation runner (Exp-1 & Exp-6)")
    ap.add_argument("--exp", default="all", choices=["exp1", "exp6a", "exp6b", "exp6", "all"])
    args = ap.parse_args()
    if args.exp in ("exp1", "all"):
        run_exp1()
    if args.exp in ("exp6a", "exp6", "all"):
        run_exp6a()
    if args.exp in ("exp6b", "exp6", "all"):
        run_exp6b()


if __name__ == "__main__":
    main()
