#!/usr/bin/env python3
"""
scripts/run_v9_final.py —— v9 全量四维协同终版一键验收（公开 8 例 + 盲测 2 例）

调用 `run_agent.py` 默认配置（full_sta + score-mode=weighted + local-full +
ABC9/4-LUT 协同配方 + Brent-Kung/Kogge-Stone/Sklansky 并行前缀族 + 8 线程并行预筛 +
全用例必跑 LLM 闭环 + 精简去重 Prompt + Mini Cross-Layer Rescue + max-rounds=2），
结果写入独立台账 `experiments/results_sta_v9_final.csv`，绝不触碰任何冻结文件。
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

V9_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "results_sta_v9_final.csv")
V8_CSV = os.path.join(ROOT_DIR, "experiments", "archive", "results_sta_v8_final.csv")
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


def _row_metrics(r: dict[str, str]) -> tuple[float, float, float]:
    ba = float(r["base_area"])
    oa = float(r["opt_area"])
    bd = float(r["base_delay_ps"])
    od = float(r["opt_delay_ps"])
    da = (oa - ba) / ba * 100.0 if ba > 0 else 0.0
    dd = (od - bd) / bd * 100.0 if bd > 0 else 0.0
    w = 0.5 * (-da) + 0.3 * (-dd)
    return da, dd, w


def _print_summary() -> None:
    if not os.path.isfile(V9_CSV):
        return
    with open(V9_CSV, encoding="utf-8-sig", newline="") as fh:
        v9_rows = list(csv.DictReader(fh))
    v8_map: dict[str, dict[str, str]] = {}
    if os.path.isfile(V8_CSV):
        with open(V8_CSV, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                v8_map[r["case"]] = r
    v7_map: dict[str, dict[str, str]] = {}
    if os.path.isfile(V7_CSV):
        with open(V7_CSV, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                v7_map[r["case"]] = r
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
        metrics = [_row_metrics(r) for r in rows]
        avg_a = sum(m[0] for m in metrics) / n
        avg_d = sum(m[1] for m in metrics) / n
        avg_w = sum(m[2] for m in metrics) / n
        d_area = sum(float(r["base_area"]) - float(r["opt_area"]) for r in rows)
        b_area = sum(float(r["base_area"]) for r in rows)
        d_seq = sum(float(r["base_seq_area"]) - float(r["opt_seq_area"]) for r in rows)
        calls = sum(int(r["llm_calls"]) for r in rows)
        ptok = sum(int(r["prompt_tokens"]) for r in rows)
        ctok = sum(int(r["completion_tokens"]) for r in rows)
        ttok = sum(int(r["total_tokens"]) for r in rows)
        sec = sum(float(r["elapsed_sec"]) for r in rows)
        print(
            f"  {label:28s} | acc={acc:2d}/{n:2d} | avgA={avg_a:+6.2f}% avgD={avg_d:+6.2f}% avgW={avg_w:+5.2f} "
            f"| dArea={d_area:7.3f}/{b_area:8.3f} ({-d_area/b_area*100:+6.2f}%) dSeq={d_seq:7.3f} "
            f"| calls={calls:2d} tok={ttok:6d} (in={ptok}, out={ctok}) | {sec:6.1f}s"
        )

    print("\n================ v9 终版全量验收汇总 ================")
    _agg("v9_final 公开组合 4 例", [r for r in v9_rows if r["case"] in {"case1", "case2", "case3", "case4"}])
    _agg("v9_final 公开时序 4 例", [r for r in v9_rows if r["case"] in {"case5", "case6", "case7", "case8"}])
    _agg("v9_final 公开 8 例", [r for r in v9_rows if r["case"] in pub_names])
    _agg("v9_final 盲测 2 例", [r for r in v9_rows if r["case"] in blind_names])
    _agg("v9_final 全量 10 例", v9_rows)
    if v8_map:
        _agg("v8_final 公开 8 例", [v8_map[r["case"]] for r in v9_rows if r["case"] in pub_names and r["case"] in v8_map])
        _agg("v8_final 全量 10 例", [v8_map[r["case"]] for r in v9_rows if r["case"] in v8_map])
    if v7_map:
        _agg("v7_final 全量 10 例", [v7_map[r["case"]] for r in v9_rows if r["case"] in v7_map])
    if old_map:
        _agg("旧版 sta_final_core 10 例", [old_map[r["case"]] for r in v9_rows if r["case"] in old_map])

    print("\n逐例对比 (v8 -> v9 终版):")
    for r in v9_rows:
        o = v8_map.get(r["case"], {})
        da9, dd9, w9 = _row_metrics(r)
        if o:
            da8, dd8, w8 = _row_metrics(o)
            v8_s = f"{da8:+6.2f}%/{dd8:+6.2f}% (W={w8:+5.2f}, tok={o.get('total_tokens','-'):>5s})"
        else:
            v8_s = "-"
        print(
            f"  {r['case']:13s} | v8({v8_s}) -> v9({da9:+6.2f}%/{dd9:+6.2f}% (W={w9:+5.2f}, "
            f"tok={r['total_tokens']:>5s}, {float(r['elapsed_sec']):5.1f}s)) | {r['equiv_evidence']:16s} | {r['stop_reason']}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="v9 四维协同终版一键全量验收（10 例）")
    ap.add_argument("--model", default="deepseek-flash", help="锁定 LLM 模型（默认 deepseek-flash）")
    ap.add_argument("--summary-only", action="store_true", help="仅汇总已有 results_sta_v9_final.csv")
    ap.add_argument("--resume", action="store_true", help="断点续跑：跳过已在 results_sta_v9_final.csv 中的用例")
    args = ap.parse_args()

    if args.summary_only:
        _print_summary()
        return

    _check_api_reachable(args.model)
    done_cases: set[str] = set()
    if args.resume and os.path.isfile(V9_CSV):
        with open(V9_CSV, encoding="utf-8-sig", newline="") as fh:
            done_cases = {r["case"] for r in csv.DictReader(fh) if r.get("case")}
    elif os.path.isfile(V9_CSV):
        os.remove(V9_CSV)

    py = sys.executable
    run_agent = os.path.join(ROOT_DIR, "run_agent.py")

    # 1. Public 8 cases via default CLI (score-mode=weighted, all-LLM)
    rem_pub = [f"case{i}" for i in range(1, 9) if f"case{i}" not in done_cases]
    if rem_pub:
        pub_flag = ["--all-cases"] if len(rem_pub) == 8 else ["--cases", ",".join(rem_pub)]
        _run_cli([
            py, run_agent,
            *pub_flag,
            "--model", args.model,
            "--score-mode", "weighted",
            "--exp-tag", "v9_final_pub",
            "--csv-path", V9_CSV,
        ])

    # 2. Blind 2 cases via default CLI (all-LLM, auto TB)
    for cname, rel_path in (
        ("hidden_sim_01", os.path.join("test", "hidden_sim_01_fifo_mac.v")),
        ("hidden_sim_02", os.path.join("test", "hidden_sim_02_iter_alu.v")),
    ):
        if cname in done_cases:
            continue
        _run_cli([
            py, run_agent,
            "--baseline", os.path.join(ROOT_DIR, rel_path),
            "--case-name", cname,
            "--equiv-tb", "auto",
            "--model", args.model,
            "--score-mode", "weighted",
            "--exp-tag", "v9_final_blind",
            "--csv-path", V9_CSV,
        ])

    _print_summary()


if __name__ == "__main__":
    main()
