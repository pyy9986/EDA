#!/usr/bin/env python3
"""
scripts/run_step3_llm_ablations.py —— Step 3 消融实验套件（0-Token 复核 + 真实 deepseek-flash Exp-2/3/4）

全部结果写入独立台账 experiments/ablation_step3_llm.csv，严禁触碰冻结文件
experiments/results.csv 与正式台账 experiments/results_sta.csv。

阶段说明：
  --stage local0 : 0-Token 全量 10 例复核（含 Exp-1 反哺的 baseline 免剪枝与 timing 1.02 容差）
  --stage exp4   : Prompt 精简去重 vs 旧冗余 vs Bare Prompt（4 例 × 1 轮，呼应 Dr. RTL + REFORGE）
  --stage exp3   : 单向 LLM vs 双向 LLM + Mini Cross-Layer Rescue（4 难例 × 2 轮，呼应 Bottleneck Co-Opt）
  --stage exp2   : ARES 0-Token Skip-LLM Gate + 难例 Best-of-3 预算重分配（全量 10 例，呼应 ARES）
"""

from __future__ import annotations

import argparse
import os
import socket
import sys
import time
import urllib.parse
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import graph, llm_client  # noqa: E402
from agent.state import OptState  # noqa: E402


def _check_api_reachable() -> None:
    cfg = llm_client.resolve_llm_config(env_file=os.path.join(ROOT_DIR, ".env"), model="deepseek-flash")
    base = str(cfg.get("base") or "")
    parsed = urllib.parse.urlparse(base)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        return
    try:
        with socket.create_connection((host, port), timeout=5):
            return
    except OSError as exc:
        print(f"[ERROR] Cannot reach LLM endpoint {host}:{port}: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)

STEP3_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "ablation_step3_llm.csv")

ALL_10_CASES: list[tuple[str, str, str, str]] = [
    ("pub", f"case{i}", os.path.join(ROOT_DIR, "case", f"case{i}", "rtl.v"), "file")
    for i in range(1, 9)
] + [
    ("blind", "hidden_sim_01", os.path.join(ROOT_DIR, "test", "hidden_sim_01_fifo_mac.v"), "auto"),
    ("blind", "hidden_sim_02", os.path.join(ROOT_DIR, "test", "hidden_sim_02_iter_alu.v"), "auto"),
]

CASE_MAP = {c[1]: c for c in ALL_10_CASES}


def _run_case(
    cname: str,
    exp_tag: str,
    *,
    local_mode: str = "full",
    max_rounds: int = 1,
    max_repairs: int = 1,
    ares_skip_llm: bool = False,
    llm_samples: int = 1,
    model: str = "deepseek-flash",
    env_overrides: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    _suite, case_name, rtl_path, tb_mode = CASE_MAP[cname]
    saved_env: dict[str, str | None] = {}
    if env_overrides:
        for k, v in env_overrides.items():
            saved_env[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    try:
        init: OptState = {
            "case_name": case_name,
            "baseline_path": os.path.abspath(rtl_path),
            "top": "",
            "outdir": os.path.join(ROOT_DIR, "out_agent", exp_tag, case_name),
            "work_dir": os.path.join(ROOT_DIR, "work_agent", exp_tag, case_name),
            "tb_file": "",
            "equiv_tb_mode": tb_mode,
            "env_file": os.path.join(ROOT_DIR, ".env"),
            "backend": "",
            "model_override": model if max_rounds > 0 else "",
            "exp_tag": exp_tag,
            "strategy": "langgraph_sta",
            "max_rounds": max_rounds,
            "max_repairs": max_repairs,
            "patience": 2,
            "max_total_tokens": 30000,
            "temperature": 0.2,
            "llm_timeout": 180,
            "eda_timeout": 120,
            "mock_mode": "",
            "enable_portfolio": True,
            "enable_seq_portfolio": False,
            "allow_bonus_round": False,
            "enable_formal": True,
            "formal_timeout": 12,
            "local_mode": local_mode,
            "deep_local": False,
            "ares_skip_llm": ares_skip_llm,
            "llm_samples": llm_samples,
            "experience_db": "",
            "skill_mode": "off",
            "record_csv": True,
            "eval_mode": "full_sta",
            "constr_path": "",
            "csv_path": STEP3_CSV,
            "start_time": time.time(),
        }
        st = dict(graph.run_single_case(init))
        ba, oa = float(st["base_area"]), float(st["best_area"])
        bd, od = float(st["base_delay_ps"]), float(st["best_delay_ps"])
        da = (oa - ba) / ba * 100.0 if ba > 0 else 0.0
        dd = (od - bd) / bd * 100.0 if bd > 0 else 0.0
        print(
            f"  [{exp_tag}] {case_name:13s} | area {ba:8.3f}->{oa:8.3f} ({da:+6.2f}%) | "
            f"delay {bd:7.2f}->{od:7.2f} ({dd:+6.2f}%) | r={st.get('best_round')} "
            f"| acc={int(bool(st.get('accepted')))} | tok={st.get('total_tokens',0)} "
            f"| {float(st.get('elapsed_sec',0)):.1f}s | {st.get('stop_reason')}",
            flush=True,
        )
        return st
    finally:
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev


def run_local0() -> None:
    print("=== [Step 3 - local0] 0-Token 全量 10 例复核（含 baseline 免剪枝 + timing 1.02 容差） ===")
    for _, cname, _, _ in ALL_10_CASES:
        _run_case(cname, "s3_local_v2_tuned", local_mode="full", max_rounds=0, max_repairs=0)


def run_exp4() -> None:
    print("=== [Step 3 - Exp-4] Prompt 精简去重 vs 旧冗余 vs Bare（4 代表例 × 1 轮） ===")
    cases = ["case2", "case5", "case8", "hidden_sim_01"]
    configs = [
        ("s3_exp4_verbose", {"OPTI_COMPACT_PROMPT": "0", "OPTI_BARE_PROMPT": "0", "OPTI_MINI_RESCUE": "1"}),
        ("s3_exp4_compact", {"OPTI_COMPACT_PROMPT": "1", "OPTI_BARE_PROMPT": "0", "OPTI_MINI_RESCUE": "1"}),
        ("s3_exp4_bare",    {"OPTI_COMPACT_PROMPT": "1", "OPTI_BARE_PROMPT": "1", "OPTI_MINI_RESCUE": "1"}),
    ]
    for tag, env_ov in configs:
        print(f"\n--- {tag} ---")
        for cname in cases:
            _run_case(
                cname, tag, local_mode="none", max_rounds=1, max_repairs=1,
                env_overrides=env_ov,
            )


def run_exp3() -> None:
    print("=== [Step 3 - Exp-3] 单向 LLM vs 双向 LLM + Mini Cross-Layer Rescue（4 难例 × 2 轮） ===")
    cases = ["case3", "case5", "case6", "hidden_sim_01"]
    configs = [
        ("s3_exp3_no_rescue",   {"OPTI_COMPACT_PROMPT": "1", "OPTI_BARE_PROMPT": "0", "OPTI_MINI_RESCUE": "0"}),
        ("s3_exp3_mini_rescue", {"OPTI_COMPACT_PROMPT": "1", "OPTI_BARE_PROMPT": "0", "OPTI_MINI_RESCUE": "1"}),
    ]
    for tag, env_ov in configs:
        print(f"\n--- {tag} ---")
        for cname in cases:
            _run_case(
                cname, tag, local_mode="none", max_rounds=2, max_repairs=1,
                env_overrides=env_ov,
            )


def run_exp2() -> None:
    print("=== [Step 3 - Exp-2] ARES Skip-LLM Gate + 难例 Best-of-3 预算重分配（全量 10 例） ===")
    env_ov = {"OPTI_COMPACT_PROMPT": "1", "OPTI_BARE_PROMPT": "0", "OPTI_MINI_RESCUE": "1"}
    for _, cname, _, _ in ALL_10_CASES:
        _run_case(
            cname, "s3_exp2_ares_bon3", local_mode="full", max_rounds=1, max_repairs=1,
            ares_skip_llm=True, llm_samples=3, env_overrides=env_ov,
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="Step 3 ablation suite")
    ap.add_argument("--stage", required=True, choices=["local0", "exp4", "exp3", "exp2"])
    ap.add_argument("--reset-csv", action="store_true")
    args = ap.parse_args()
    if args.reset_csv and os.path.isfile(STEP3_CSV):
        os.remove(STEP3_CSV)
    if args.stage == "local0":
        run_local0()
    elif args.stage == "exp4":
        _check_api_reachable()
        run_exp4()
    elif args.stage == "exp3":
        _check_api_reachable()
        run_exp3()
    elif args.stage == "exp2":
        _check_api_reachable()
        run_exp2()


if __name__ == "__main__":
    main()
