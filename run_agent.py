#!/usr/bin/env python3
"""
run_agent.py —— 基于 LangGraph 的全自动 RTL 优化 CLI 入口

用法示例：
  # 单用例全自动优化
  python run_agent.py --baseline case/case1/rtl.v --exp-tag v1_test

  # 一键批量跑全部公开用例 (case1~case8)
  python run_agent.py --all-cases --max-rounds 3 --exp-tag v1_all

  # 指定子集运行
  python run_agent.py --cases case1,case2,case5 --exp-tag v1_sub

  # 零成本 Mock 闭环验证
  python run_agent.py --baseline case/case1/rtl.v --mock normal --no-csv

  # 导出 LangGraph 真实 Mermaid 流程图
  python run_agent.py --export-graph docs/archive/plan/agent_graph.mmd
"""

from __future__ import annotations

import argparse
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from agent import eda, graph, report  # noqa: E402
from agent.state import OptState  # noqa: E402


def _resolve_cases(args: argparse.Namespace) -> list[tuple[str, str]]:
    if args.all_cases:
        names = [f"case{i}" for i in range(1, 9)]
        return [(n, os.path.join(SCRIPT_DIR, "case", n, "rtl.v")) for n in names]

    if args.cases:
        out: list[tuple[str, str]] = []
        for raw in args.cases.split(","):
            name = raw.strip()
            if not name:
                continue
            path = os.path.join(SCRIPT_DIR, "case", name, "rtl.v")
            out.append((name, path))
        return out

    baseline = args.baseline
    if not os.path.isfile(baseline):
        baseline = os.path.join(SCRIPT_DIR, baseline)
    baseline = os.path.abspath(baseline)
    case_name = args.case_name or os.path.basename(os.path.dirname(baseline))
    return [(case_name, baseline)]


def main() -> None:
    ap = argparse.ArgumentParser(description="LangGraph 全自动 RTL 优化流水线")
    ap.add_argument("--baseline", default="case/case1/rtl.v", help="基线 RTL 文件路径")
    ap.add_argument("--case-name", default="", help="自定义用例名（默认取基线父目录名）")
    ap.add_argument("--top", default="", help="顶层模块名（留空自动探测）")
    ap.add_argument("--all-cases", action="store_true", help="一键批量运行 case1~case8")
    ap.add_argument("--cases", default="", help="逗号分隔的公开用例名，如 case1,case3,case5")
    ap.add_argument("--outdir", default="", help="单用例输出目录（默认 out_agent/<case>）")
    ap.add_argument("--equiv-tb", default="file", choices=["file", "auto", "llm", "skip"],
                    help="等价性验证激励模式（默认 file，无预置 TB 时自动降级 auto）")
    ap.add_argument("--no-formal", action="store_true", help="跳过 L1 形式化验证，直接执行 L2 仿真")
    ap.add_argument("--formal-timeout", type=int, default=12, help="L1 形式化验证超时秒数（默认 12）")
    ap.add_argument("--portfolio", action="store_true", default=True,
                    help="兼容参数：轻量按需 2 路 Portfolio 默认开启")
    ap.add_argument("--no-portfolio", action="store_true",
                    help="显式关闭轻量按需 Portfolio（消融/排障用）")
    ap.add_argument("--seq-portfolio", action="store_true", default=False,
                    help="开启 hard_seq 时序 2 路正交 Portfolio（v6d-B2 消融开关，默认关闭）")
    ap.add_argument("--bonus-round", action="store_true", default=False,
                    help="开启动态 +1 奖励轮（v6d-B2 消融开关，默认关闭）")
    ap.add_argument("--local-mode", default="full", choices=["none", "src", "rtlil", "abc", "full"],
                    help="0-Token 本地跨层优化模式：none=关闭 / src=仅源码重写 / rtlil=仅RTLIL算术改写 / abc=仅四态隔离ABC / full=全栈")
    ap.add_argument("--deep-local", action="store_true",
                    help="显式启用可选慢速 ABC 配方 xsafe-deepsyn（默认关闭；仅影响 0-Token 本地引擎）")
    ap.add_argument("--ares-skip-llm", action="store_true", default=False,
                    help="可选开启 ARES 0-Token 饱和门控（默认关闭，确保每个算例均执行完整 LLM 闭环）")
    ap.add_argument("--no-ares-skip-llm", action="store_true",
                    help="兼容参数：显式关闭 ARES 0-Token 饱和门控（现已为默认行为）")
    ap.add_argument("--llm-samples", type=int, default=1,
                    help="init/refine 轮 Best-of-N 采样次数（默认 1；配合 1s 预筛仅验证最优候选）")
    ap.add_argument("--experience-db", default=None,
                    help="跨电路经验库 JSON 路径（默认自动加载 experiments/v5_skills_clean.json；传空串可禁用）")
    ap.add_argument("--skill-mode", default="off", choices=["off", "always", "on_stall"],
                    help="技能库注入模式：off=禁用 / always=每轮注入 / on_stall=仅停滞后的后续轮注入")
    ap.add_argument("--tb-file", default="", help="手动指定 testbench 路径（仅单用例有效）")
    ap.add_argument("--env-file", default=os.path.join(SCRIPT_DIR, ".env"), help=".env 配置文件路径")
    ap.add_argument("--backend", default="", choices=["", "custom", "claude-cli"], help="覆盖 LLM 后端")
    ap.add_argument("--model", default="", help="覆盖 LLM 模型名（留空使用 .env 默认）")
    ap.add_argument("--max-rounds", type=int, default=2, help="最大主优化轮数（0=仅跑 0-Token 本地优化，默认 2）")
    ap.add_argument("--max-repairs", type=int, default=1, help="单轮最大自修复次数（默认 1）")
    ap.add_argument("--patience", type=int, default=2, help="连续无改进早停阈值（默认 2）")
    ap.add_argument("--max-tokens", type=int, default=30000, help="单用例总 Token 上限（默认 30000）")
    ap.add_argument("--temperature", type=float, default=0.2, help="LLM 采样温度（默认 0.2）")
    ap.add_argument("--llm-timeout", type=int, default=300, help="单次 LLM 超时秒数")
    ap.add_argument("--eda-timeout", type=int, default=120, help="单次 Yosys/仿真超时秒数")
    ap.add_argument("--eval-mode", default=None, choices=["full_sta", "demo"],
                    help="综合与评估口径：full_sta=完整面积(含dfflibmap寄存器)+ABC Liberty STA(ps，全项目默认) / demo=历史简化口径")
    ap.add_argument("--score-mode", default="weighted", choices=["strict", "weighted"],
                    help="候选接受判定规则：weighted=按 0.5*面积降幅+0.3*延时降幅 综合分高即接受(默认) / strict=硬红线(面积严格降且延时<=基线)")
    ap.add_argument("--constr", default="", help="ABC Liberty 时序约束文件路径（默认 experiments/constraints.constr）")
    ap.add_argument("--csv-path", default="", help="自定义台账 CSV 路径（full_sta 默认写 experiments/results_sta.csv，demo 默认写 experiments/results.csv）")
    ap.add_argument("--exp-tag", default="sta_main", help="实验标签（写入对应口径台账 CSV）")
    ap.add_argument("--strategy", default="langgraph_sta",
                    help="策略名（默认 langgraph_sta；兼容 langgraph_v1/v2/v3/v4）")
    ap.add_argument("--mock", default="",
                    choices=["", "normal", "syntax_repair", "equiv_repair", "degrade_rollback", "depth_fix", "portfolio"],
                    help="零成本 Mock 测试模式")
    ap.add_argument("--no-csv", action="store_true", help="不追加写入实验台账 CSV")
    ap.add_argument("--export-graph", default="", help="仅导出 LangGraph Mermaid 图到指定路径并退出")
    args = ap.parse_args()

    if args.export_graph:
        out_p = args.export_graph
        if not os.path.isabs(out_p):
            out_p = os.path.join(SCRIPT_DIR, out_p)
        mmd = graph.export_mermaid(out_p)
        print(f"[agent] LangGraph Mermaid exported to: {out_p}")
        print(mmd)
        return

    targets = _resolve_cases(args)
    if not targets:
        print("[agent][ERROR] 未指定任何有效测试用例", file=sys.stderr)
        sys.exit(1)

    results: list[dict] = []
    t_all = time.time()
    is_batch = len(targets) > 1

    default_exp_db = os.path.join(SCRIPT_DIR, "experiments", "v5_skills_clean.json")
    if args.skill_mode == "off":
        resolved_exp_db = ""
    elif args.mock and args.experience_db is None:
        resolved_exp_db = ""
    elif args.experience_db is not None:
        resolved_exp_db = args.experience_db
    else:
        resolved_exp_db = default_exp_db if os.path.isfile(default_exp_db) else ""

    eval_mode = args.eval_mode if args.eval_mode is not None else ("demo" if args.mock else "full_sta")
    constr_path = os.path.abspath(args.constr) if args.constr else ""
    csv_path = os.path.abspath(args.csv_path) if args.csv_path else (
        report.STA_CSV_PATH if eval_mode == "full_sta" else report.DEFAULT_CSV_PATH
    )

    for case_name, rtl_path in targets:
        if not os.path.isfile(rtl_path):
            print(f"[agent][ERROR] 找不到基线文件: {rtl_path}", file=sys.stderr)
            sys.exit(1)

        outdir = (
            os.path.abspath(args.outdir)
            if (args.outdir and not is_batch)
            else os.path.join(SCRIPT_DIR, "out_agent", args.exp_tag, case_name)
        )
        work_dir = os.path.join(SCRIPT_DIR, "work_agent", args.exp_tag, case_name)

        init_state: OptState = {
            "case_name": case_name,
            "baseline_path": os.path.abspath(rtl_path),
            "top": args.top if not is_batch else "",
            "outdir": outdir,
            "work_dir": work_dir,
            "tb_file": args.tb_file if not is_batch else "",
            "equiv_tb_mode": args.equiv_tb,
            "env_file": args.env_file,
            "backend": args.backend,
            "model_override": args.model,
            "exp_tag": args.exp_tag,
            "strategy": args.strategy,
            "max_rounds": args.max_rounds,
            "max_repairs": args.max_repairs,
            "patience": args.patience,
            "max_total_tokens": args.max_tokens,
            "temperature": args.temperature,
            "llm_timeout": args.llm_timeout,
            "eda_timeout": args.eda_timeout,
            "mock_mode": args.mock,
            "enable_portfolio": bool(args.portfolio) and not bool(args.no_portfolio),
            "enable_seq_portfolio": bool(args.seq_portfolio),
            "allow_bonus_round": bool(args.bonus_round),
            "enable_formal": not bool(args.no_formal),
            "formal_timeout": int(args.formal_timeout),
            "local_mode": args.local_mode,
            "deep_local": bool(args.deep_local),
            "ares_skip_llm": bool(args.ares_skip_llm) and not bool(args.no_ares_skip_llm),
            "llm_samples": max(1, int(args.llm_samples)),
            "experience_db": resolved_exp_db,
            "skill_mode": args.skill_mode,
            "record_csv": not args.no_csv,
            "eval_mode": eval_mode,
            "score_mode": args.score_mode,
            "constr_path": constr_path,
            "csv_path": csv_path,
            "start_time": time.time(),
        }

        final_state = graph.run_single_case(init_state)
        results.append(dict(final_state))

        if not is_batch:
            print()
            print(final_state.get("report_text", ""))
            print(f"[agent] 最优 RTL: {final_state.get('final_rtl_path')}")
            print(f"[agent] 报告路径: {final_state.get('report_path')}")

    if is_batch:
        summary_path = os.path.join(SCRIPT_DIR, "out_agent", args.exp_tag, "batch_summary.md")
        summary_text = report.write_batch_summary(results, summary_path)
        print()
        print(summary_text)
        print(f"[agent] 批量总耗时: {time.time() - t_all:.2f}s | 汇总报告: {summary_path}")


if __name__ == "__main__":
    main()
