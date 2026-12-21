#!/usr/bin/env python3
"""Reproduce v5 ablation tables from experiments/results.csv (report-only helper).

The course formula is S_opt = 0.5*S_area + 0.3*S_delay + 0.1*S_token +
0.1*S_runtime.  The repository does not record the official sub-score
normalisation constants, so this helper labels its transparent proxy explicitly:
  area target 16% -> 100; depth target 8% -> 100;
  per-case token budget 30000; per-case runtime scale 300s;
  acceptance base a=0.35 public / 0.45 hidden for S_i=(1-a)S_opt+a*100.
These proxy scores are for within-run relative comparison, not official scores.
"""

from __future__ import annotations

import argparse
import csv
import os
from typing import Any, Iterable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CSV = os.path.join(ROOT, "experiments", "results.csv")

AREA_TARGET_PCT = 16.0
DEPTH_TARGET_PCT = 8.0
TOKEN_CAP = 30000.0
RUNTIME_CAP = 300.0
A_PUBLIC = 0.35
A_HIDDEN = 0.45


def load_rows(path: str = DEFAULT_CSV) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def select_rows(
    rows: list[dict[str, str]],
    tags: Iterable[str],
    cases: set[str] | None = None,
) -> list[dict[str, str]]:
    wanted = set(tags)
    return [
        row for row in rows
        if row["exp_tag"] in wanted and (cases is None or row["case"] in cases)
    ]


def proxy_scores(row: dict[str, str]) -> dict[str, float]:
    area_gain = max(0.0, -float(row["area_delta_pct"]))
    depth_gain = max(0.0, -float(row["depth_delta_pct"]))
    s_area = min(100.0, area_gain / AREA_TARGET_PCT * 100.0)
    s_delay = min(100.0, depth_gain / DEPTH_TARGET_PCT * 100.0)
    tokens = int(row["total_tokens"])
    elapsed = float(row["elapsed_sec"])
    s_token = max(0.0, min(100.0, (1.0 - tokens / TOKEN_CAP) * 100.0))
    s_runtime = max(0.0, min(100.0, (1.0 - elapsed / RUNTIME_CAP) * 100.0))
    s_opt = 0.5 * s_area + 0.3 * s_delay + 0.1 * s_token + 0.1 * s_runtime
    a = A_HIDDEN if row["case"].startswith("hidden") else A_PUBLIC
    s_i = (1.0 - a) * s_opt + a * 100.0 if int(row["accepted"]) else s_opt
    return {
        "S_area": s_area, "S_delay": s_delay, "S_token": s_token,
        "S_runtime": s_runtime, "S_opt": s_opt, "S_i": s_i, "S30": 0.3 * s_i,
    }


def summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {"n": 0}
    accepted = sum(int(r["accepted"]) for r in rows)
    area_deltas = [float(r["area_delta_pct"]) for r in rows]
    depth_deltas = [float(r["depth_delta_pct"]) for r in rows]
    base_area = sum(float(r["base_area"]) for r in rows)
    opt_area = sum(float(r["opt_area"]) for r in rows)
    base_depth = sum(int(r["base_depth"]) for r in rows)
    opt_depth = sum(int(r["opt_depth"]) for r in rows)
    scores = [proxy_scores(r) for r in rows]
    return {
        "n": n,
        "accepted": accepted,
        "avg_area_delta": sum(area_deltas) / n,
        "avg_depth_delta": sum(depth_deltas) / n,
        "total_area_delta": (opt_area - base_area) / base_area * 100.0 if base_area else 0.0,
        "total_depth_delta": (opt_depth - base_depth) / base_depth * 100.0 if base_depth else 0.0,
        "total_tokens": sum(int(r["total_tokens"]) for r in rows),
        "total_elapsed": sum(float(r["elapsed_sec"]) for r in rows),
        "llm_calls": sum(int(r["llm_calls"]) for r in rows),
        "S_opt_proxy": sum(s["S_opt"] for s in scores) / n,
        "S30_proxy": sum(s["S30"] for s in scores) / n,
    }


def row_md(name: str, rows: list[dict[str, str]]) -> str:
    s = summarize(rows)
    return (
        f"| `{name}` | {s['accepted']}/{s['n']} | {s['avg_area_delta']:+.2f}% "
        f"| {s['avg_depth_delta']:+.2f}% | {s['total_tokens']:,} "
        f"| {s['total_elapsed']:.2f} | {s['S_opt_proxy']:.2f} | {s['S30_proxy']:.2f} |"
    )


SPECS: list[tuple[str, list[str], set[str] | None]] = [
    ("v4b_public", ["v4b_cross_layer"], None),
    ("v4e_public", ["v4e_hybrid_compact"], None),
    ("v5a_public", ["v5a_local_only"], None),
    ("v5c_public", ["v5c_ares_sched"], None),
    ("v4b_blind", ["v4b_blind"], None),
    ("v4e_blind", ["v4e_blind_compact"], None),
    ("v5a_blind", ["v5a_local_blind"], None),
    ("v5c_blind", ["v5c_ares_blind"], None),
    ("v4e_sub4", ["v4e_hybrid_compact"], {"case3", "case5", "case7", "case8"}),
    ("v5b_sub4", ["v5b_sub"], {"case3", "case5", "case7", "case8"}),
    ("v4e_hidden1", ["v4e_blind_compact"], {"hidden_sim_01"}),
    ("v5b_hidden1", ["v5b_blind"], {"hidden_sim_01"}),
    ("v4e_e5", ["v4e_hybrid_compact", "v4e_blind_compact"],
     {"case3", "case5", "case6", "hidden_sim_01", "hidden_sim_02"}),
    ("v5e_off", ["v5e_skill_off"], None),
    ("v5e_always", ["v5e_skill_always"], None),
    ("v5e_stall", ["v5e_skill_stall"], None),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default=DEFAULT_CSV)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    rows = load_rows(args.csv)
    results = {
        name: summarize(select_rows(rows, tags, cases))
        for name, tags, cases in SPECS
    }
    if args.json:
        import json
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return
    print("| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt代理 | S30代理 |")
    print("| :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: |")
    for name, tags, cases in SPECS:
        print(row_md(name, select_rows(rows, tags, cases)))


if __name__ == "__main__":
    main()
