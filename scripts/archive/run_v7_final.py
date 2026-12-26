#!/usr/bin/env python3
"""
scripts/run_v7_final.py —— v7 终版默认配置一键全量验收（公开 8 例 + 盲测 2 例）

直接以子进程调用 `run_agent.py` 的默认配置（full_sta + local-full + ARES 门控默认开 +
精简 Prompt + Mini Cross-Layer Rescue + llm-samples=1 + max-rounds=2），
结果写入独立台账 `experiments/results_sta_v7_final.csv`，绝不触碰冻结文件。
"""

from __future__ import annotations

import argparse
import csv
import os
import socket
import subprocess
import sys
import urllib.parse

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from agent import llm_client  # noqa: E402

V7_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "results_sta_v7_final.csv")
OLD_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "results_sta.csv")


def _check_api_reachable(model: str) -> None:
    cfg = llm_client.resolve_llm_config(env_file=os.path.join(ROOT_DIR, ".env"), model=model)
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


def _run_cli(cmd: list[str]) -> None:
    print(f"\n>>> {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=ROOT_DIR)
    if proc.returncode != 0:
        sys.exit(proc.returncode)


def _print_summary() -> None:
    if not os.path.isfile(V7_CSV):
        return
    with open(V7_CSV, encoding="utf-8-sig", newline="") as fh:
        v7_rows = list(csv.DictReader(fh))
    old_map: dict[str, dict[str, str]] = {}
    if os.path.isfile(OLD_CSV):
        with open(OLD_CSV, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                if r.get("exp_tag") in ("sta_final_core_pub", "sta_final_core_blind"):
                    old_map[r["case"]] = r

    pub_names = {f"case{i}" for i in range(1, 9)}
    blind_names = {"hidden_sim_01", "hidden_sim_02"}

    def _agg(label: str, rows: list[dict[str, str]]) -> None:
        if not rows:
            return
        n = len(rows)
        acc = sum(int(r["accepted"]) for r in rows)
        avg_a = sum(float(r["area_delta_pct"]) for r in rows) / n
        avg_d = sum(float(r["delay_delta_pct"]) for r in rows) / n
        d_area = sum(float(r["base_area"]) - float(r["opt_area"]) for r in rows)
        b_area = sum(float(r["base_area"]) for r in rows)
        calls = sum(int(r["llm_calls"]) for r in rows)
        ptok = sum(int(r["prompt_tokens"]) for r in rows)
        ctok = sum(int(r["completion_tokens"]) for r in rows)
        ttok = sum(int(r["total_tokens"]) for r in rows)
        sec = sum(float(r["elapsed_sec"]) for r in rows)
        print(
            f"  {label:28s} | acc={acc:2d}/{n:2d} | avgA={avg_a:+6.2f}% avgD={avg_d:+6.2f}% "
            f"| dArea={d_area:7.3f}/{b_area:8.3f} ({-d_area/b_area*100:+6.2f}%) "
            f"| calls={calls:2d} tok={ttok:6d} (in={ptok}, out={ctok}) | {sec:6.1f}s"
        )

    print("\n================ v7 终版全量验收汇总 ================")
    _agg("v7_final 公开 8 例", [r for r in v7_rows if r["case"] in pub_names])
    _agg("v7_final 盲测 2 例", [r for r in v7_rows if r["case"] in blind_names])
    _agg("v7_final 全量 10 例", v7_rows)
    if old_map:
        old_all = [old_map[r["case"]] for r in v7_rows if r["case"] in old_map]
        _agg("旧版 sta_final_core 10 例", old_all)

    print("\n逐例对比 (旧版 -> v7 终版):")
    for r in v7_rows:
        o = old_map.get(r["case"], {})
        print(
            f"  {r['case']:13s} | OLD({o.get('area_delta_pct','-'):>6s}%/{o.get('delay_delta_pct','-'):>6s}%, tok={o.get('total_tokens','-'):>5s}) "
            f"-> v7({r['area_delta_pct']:>6s}%/{r['delay_delta_pct']:>6s}%, tok={r['total_tokens']:>5s}, "
            f"{float(r['elapsed_sec']):5.1f}s) | {r['equiv_evidence']:16s} | {r['stop_reason']}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="v7 终版默认配置一键全量验收（10 例）")
    ap.add_argument("--model", default="deepseek-flash", help="锁定 LLM 模型（默认 deepseek-flash）")
    ap.add_argument("--summary-only", action="store_true", help="仅汇总已有 results_sta_v7_final.csv")
    args = ap.parse_args()

    if args.summary_only:
        _print_summary()
        return

    _check_api_reachable(args.model)
    if os.path.isfile(V7_CSV):
        os.remove(V7_CSV)

    py = sys.executable
    run_agent = os.path.join(ROOT_DIR, "run_agent.py")

    # 1. Public 8 cases via default CLI
    _run_cli([
        py, run_agent,
        "--all-cases",
        "--model", args.model,
        "--exp-tag", "v7_final_pub",
        "--csv-path", V7_CSV,
    ])

    # 2. Blind 2 cases via default CLI
    for cname, rel_path in (
        ("hidden_sim_01", os.path.join("test", "hidden_sim_01_fifo_mac.v")),
        ("hidden_sim_02", os.path.join("test", "hidden_sim_02_iter_alu.v")),
    ):
        _run_cli([
            py, run_agent,
            "--baseline", os.path.join(ROOT_DIR, rel_path),
            "--case-name", cname,
            "--equiv-tb", "auto",
            "--model", args.model,
            "--exp-tag", "v7_final_blind",
            "--csv-path", V7_CSV,
        ])

    _print_summary()


if __name__ == "__main__":
    main()
