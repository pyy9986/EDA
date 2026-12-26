#!/usr/bin/env python3
"""Reproduce v5 ablation and v5_core acceptance tables from experiments/results.csv.

Three explicitly-labelled scoring views are reported (none is claimed to be the
private official course normalisation):
  1. Original Proxy: area 16% / depth 8% targets, token 30k, runtime 300s,
     positive-gain base a=0.35 public / 0.45 hidden.
  2. WideCap: same cost terms, wider area 60% / depth 20% targets,
     accepted=0 -> 0, accepted uses the same (1-a)S_opt+a*100 base bonus.
  3. Cohort Min-Max: for each case inside an explicit comparison cohort, invert
     min-max normalise area, depth, token and runtime to 0..100, then apply the
     course weights; accepted=0 -> 0. This is the nearest rank-style proxy.
"""

from __future__ import annotations

import argparse
import csv
import os
from typing import Any, Iterable

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_CSV = os.path.join(ROOT, "experiments", "archive", "results.csv")

AREA_TARGET_PCT = 16.0
DEPTH_TARGET_PCT = 8.0
WIDE_AREA_TARGET_PCT = 60.0
WIDE_DEPTH_TARGET_PCT = 20.0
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


def _base_weight(row: dict[str, str]) -> float:
    return A_HIDDEN if row["case"].startswith("hidden") else A_PUBLIC


def _components(row: dict[str, str], area_target: float, depth_target: float) -> dict[str, float]:
    area_gain = max(0.0, -float(row["area_delta_pct"]))
    depth_gain = max(0.0, -float(row["depth_delta_pct"]))
    s_area = min(100.0, area_gain / area_target * 100.0)
    s_delay = min(100.0, depth_gain / depth_target * 100.0)
    tokens = int(row["total_tokens"])
    elapsed = float(row["elapsed_sec"])
    s_token = max(0.0, min(100.0, (1.0 - tokens / TOKEN_CAP) * 100.0))
    s_runtime = max(0.0, min(100.0, (1.0 - elapsed / RUNTIME_CAP) * 100.0))
    s_opt = 0.5 * s_area + 0.3 * s_delay + 0.1 * s_token + 0.1 * s_runtime
    return {
        "S_area": s_area, "S_delay": s_delay, "S_token": s_token,
        "S_runtime": s_runtime, "S_opt": s_opt,
    }


def proxy_scores(row: dict[str, str]) -> dict[str, float]:
    """Original 16/8 proxy: rejected cases still receive their S_opt (no base bonus)."""
    out = _components(row, AREA_TARGET_PCT, DEPTH_TARGET_PCT)
    a = _base_weight(row)
    accepted = int(row["accepted"]) == 1
    out["S_i"] = (1.0 - a) * out["S_opt"] + a * 100.0 if accepted else out["S_opt"]
    out["S30"] = 0.3 * out["S_i"]
    return out


def widecap_scores(row: dict[str, str]) -> dict[str, float]:
    """Wide 60/20 targets with accepted=0 -> zero; accepted keeps positive base a."""
    out = _components(row, WIDE_AREA_TARGET_PCT, WIDE_DEPTH_TARGET_PCT)
    a = _base_weight(row)
    accepted = int(row["accepted"]) == 1
    out["S_i"] = (1.0 - a) * out["S_opt"] + a * 100.0 if accepted else 0.0
    out["S30"] = 0.3 * out["S_i"]
    return out


def summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    n = len(rows)
    if not n:
        return {"n": 0}
    accepted = sum(int(r["accepted"]) for r in rows)
    base_area = sum(float(r["base_area"]) for r in rows)
    opt_area = sum(float(r["opt_area"]) for r in rows)
    base_depth = sum(int(r["base_depth"]) for r in rows)
    opt_depth = sum(int(r["opt_depth"]) for r in rows)
    proxy = [proxy_scores(r) for r in rows]
    wide = [widecap_scores(r) for r in rows]
    return {
        "n": n,
        "accepted": accepted,
        "avg_area_delta": sum(float(r["area_delta_pct"]) for r in rows) / n,
        "avg_depth_delta": sum(float(r["depth_delta_pct"]) for r in rows) / n,
        "total_area_delta": (opt_area - base_area) / base_area * 100.0 if base_area else 0.0,
        "total_depth_delta": (opt_depth - base_depth) / base_depth * 100.0 if base_depth else 0.0,
        "total_tokens": sum(int(r["total_tokens"]) for r in rows),
        "total_elapsed": sum(float(r["elapsed_sec"]) for r in rows),
        "llm_calls": sum(int(r["llm_calls"]) for r in rows),
        "S_opt_proxy": sum(s["S_opt"] for s in proxy) / n,
        "S30_proxy": sum(s["S30"] for s in proxy) / n,
        "S_opt_widecap": sum(s["S_opt"] for s in wide) / n,
        "S30_widecap": sum(s["S30"] for s in wide) / n,
    }


def cohort_minmax(
    rows: list[dict[str, str]],
    specs: list[tuple[str, list[str], set[str] | None]],
) -> dict[str, dict[str, Any]]:
    """Per-case inverse Min-Max over one explicit cohort; rejected case -> 0."""
    by_name: dict[str, dict[str, dict[str, str]]] = {}
    raw_rows: dict[str, list[dict[str, str]]] = {}
    for name, tags, cases in specs:
        selected = select_rows(rows, tags, cases)
        raw_rows[name] = selected
        by_name[name] = {row["case"]: row for row in selected}
    all_cases = sorted({case for mapping in by_name.values() for case in mapping})
    accum: dict[str, list[float]] = {name: [] for name in by_name}
    for case in all_cases:
        participants = [
            (name, by_name[name][case]) for name in by_name if case in by_name[name]
        ]
        utility: dict[str, dict[str, float]] = {name: {} for name, _ in participants}
        for key, field in (
            ("area", "opt_area"), ("delay", "opt_depth"), ("token", "total_tokens"),
            ("runtime", "elapsed_sec"),
        ):
            values = {name: float(row[field]) for name, row in participants}
            best = min(values.values())
            worst = max(values.values())
            for name, value in values.items():
                utility[name][key] = (
                    100.0 if worst == best else (worst - value) / (worst - best) * 100.0
                )
        for name, row in participants:
            u = utility[name]
            s_opt = 0.5 * u["area"] + 0.3 * u["delay"] + 0.1 * u["token"] + 0.1 * u["runtime"]
            accum[name].append(0.3 * s_opt if int(row["accepted"]) else 0.0)
    out: dict[str, dict[str, Any]] = {}
    for name, selected in raw_rows.items():
        base = summarize(selected)
        vals = accum[name]
        base["S30_cohort_minmax"] = sum(vals) / len(vals) if vals else 0.0
        out[name] = base
    return out


SPECS: list[tuple[str, list[str], set[str] | None]] = [
    ("v4b_public", ["v4b_cross_layer"], None),
    ("v4e_public", ["v4e_hybrid_compact"], None),
    ("v5a_public", ["v5a_local_only"], None),
    ("v5c_public", ["v5c_ares_sched"], None),
    ("v5_core_local8", ["v5_core_local"], None),
    ("v5_core_public", ["v5_core_pub"], None),
    ("v5_core_b_public", ["v5_core_b_pub"], None),
    ("v4b_blind", ["v4b_blind"], None),
    ("v4e_blind", ["v4e_blind_compact"], None),
    ("v5a_blind", ["v5a_local_blind"], None),
    ("v5c_blind", ["v5c_ares_blind"], None),
    ("v5_core_blind", ["v5_core_blind"], None),
    ("v5_core_b_blind", ["v5_core_b_blind"], None),
    ("v4e_sub4", ["v4e_hybrid_compact"], {"case3", "case5", "case7", "case8"}),
    ("v5b_sub4", ["v5b_sub"], {"case3", "case5", "case7", "case8"}),
    ("v4e_hidden1", ["v4e_blind_compact"], {"hidden_sim_01"}),
    ("v5b_hidden1", ["v5b_blind"], {"hidden_sim_01"}),
    ("v4e_e5", ["v4e_hybrid_compact", "v4e_blind_compact"],
     {"case3", "case5", "case6", "hidden_sim_01", "hidden_sim_02"}),
    ("v5e_off", ["v5e_skill_off"], None),
    ("v5e_always", ["v5e_skill_always"], None),
    ("v5e_stall", ["v5e_skill_stall"], None),
    ("v6a_local_pub", ["v6a_local_pub"], None),
    ("v6b_local_pub", ["v6b_local_pub"], None),
    ("v6c_local_pub", ["v6c_local_pub"], None),
    ("v6a_local_blind", ["v6a_local_blind"], None),
    ("v6c_local_blind", ["v6c_local_blind"], None),
    ("v6d_local_blind", ["v6d_local_blind"], None),
    ("v6d_local_case5", ["v6d_local_case5"], {"case5"}),
    ("v6d_full_pub", ["v6d_full_pub"], None),
    ("v6d_full_blind", ["v6d_full_blind"], None),
    ("v6d_var2", ["v6d_var2"], None),
    ("v6d_var3", ["v6d_var3"], None),
    ("v6_core_local", ["v6_core_local"], None),
    ("v6_core_local_blind", ["v6_core_local_blind"], None),
    ("v6_core_pub", ["v6_core_pub"], None),
    ("v6_core_blind", ["v6_core_blind"], None),
]

COHORTS: list[tuple[str, list[tuple[str, list[str], set[str] | None]]]] = [
    ("public_core_vs_plus_b", [
        ("v4e_baseline", ["v4e_hybrid_compact"], None),
        ("v5_core_local", ["v5_core_local"], None),
        ("v5_core", ["v5_core_pub"], None),
        ("v5_core_plus_b", ["v5_core_b_pub"], None),
    ]),
    ("blind_core_vs_plus_b", [
        ("v4e_baseline", ["v4e_blind_compact"], None),
        ("v5_core", ["v5_core_blind"], None),
        ("v5_core_plus_b", ["v5_core_b_blind"], None),
    ]),
    ("variance_case6", [
        ("v4e_baseline", ["v4e_hybrid_compact"], {"case6"}),
        ("v5_core_main", ["v5_core_pub"], {"case6"}),
        ("v5_core_var2", ["v5_core_var2"], {"case6"}),
        ("v5_core_var3", ["v5_core_var3"], {"case6"}),
        ("v5_core_plus_b_main", ["v5_core_b_pub"], {"case6"}),
        ("v5_core_plus_b_var2", ["v5_core_b_var2"], {"case6"}),
        ("v6d_main", ["v6d_full_pub"], {"case6"}),
        ("v6d_var2", ["v6d_var2"], {"case6"}),
        ("v6d_var3", ["v6d_var3"], {"case6"}),
    ]),
    ("variance_hidden1", [
        ("v4e_baseline", ["v4e_blind_compact"], {"hidden_sim_01"}),
        ("v5_core_main", ["v5_core_blind"], {"hidden_sim_01"}),
        ("v5_core_var2", ["v5_core_var2"], {"hidden_sim_01"}),
        ("v5_core_var3", ["v5_core_var3"], {"hidden_sim_01"}),
        ("v5_core_plus_b_main", ["v5_core_b_blind"], {"hidden_sim_01"}),
        ("v5_core_plus_b_var2", ["v5_core_b_var2"], {"hidden_sim_01"}),
        ("v6d_main", ["v6d_full_blind"], {"hidden_sim_01"}),
        ("v6d_var2", ["v6d_var2"], {"hidden_sim_01"}),
        ("v6d_var3", ["v6d_var3"], {"hidden_sim_01"}),
    ]),
    ("v6_public_core_local", [
        ("v5_core_local", ["v5_core_local"], None),
        ("v6a_local_pub", ["v6a_local_pub"], None),
        ("v6b_local_pub", ["v6b_local_pub"], None),
        ("v6c_local_pub", ["v6c_local_pub"], None),
    ]),
    ("v6_blind_local", [
        ("v5_core_blind", ["v5_core_blind"], None),
        ("v6a_local_blind", ["v6a_local_blind"], None),
        ("v6c_local_blind", ["v6c_local_blind"], None),
    ]),
    ("v6_final_public", [
        ("v4e_hybrid_compact", ["v4e_hybrid_compact"], None),
        ("v5_core_pub", ["v5_core_pub"], None),
        ("v6d_full_pub", ["v6d_full_pub"], None),
    ]),
    ("v6_final_blind", [
        ("v4e_blind_compact", ["v4e_blind_compact"], None),
        ("v5_core_blind", ["v5_core_blind"], None),
        ("v6d_full_blind", ["v6d_full_blind"], None),
    ]),
    ("v6_core_public", [
        ("v4e_hybrid_compact", ["v4e_hybrid_compact"], None),
        ("v5_core_pub", ["v5_core_pub"], None),
        ("v6d_full_pub", ["v6d_full_pub"], None),
        ("v6_core_pub", ["v6_core_pub"], None),
    ]),
    ("v6_core_blind", [
        ("v4e_blind_compact", ["v4e_blind_compact"], None),
        ("v5_core_blind", ["v5_core_blind"], None),
        ("v6d_full_blind", ["v6d_full_blind"], None),
        ("v6_core_blind", ["v6_core_blind"], None),
    ]),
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
    cohorts = {
        cohort_name: cohort_minmax(rows, cohort_specs)
        for cohort_name, cohort_specs in COHORTS
    }
    if args.json:
        import json
        print(json.dumps({"specs": results, "cohorts": cohorts}, ensure_ascii=False, indent=2))
        return
    print("| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt原代理 | S30原代理 | S_opt宽上限 | S30宽上限 |")
    print("| :--- | :---: | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for name, tags, cases in SPECS:
        s = summarize(select_rows(rows, tags, cases))
        print(
            f"| `{name}` | {s['accepted']}/{s['n']} | {s['avg_area_delta']:+.2f}% "
            f"| {s['avg_depth_delta']:+.2f}% | {s['total_tokens']:,} | {s['total_elapsed']:.2f} "
            f"| {s['S_opt_proxy']:.2f} | {s['S30_proxy']:.2f} "
            f"| {s['S_opt_widecap']:.2f} | {s['S30_widecap']:.2f} |"
        )
    print("\nCohort Min-Max（逐用例同组归一化、失败0分）")
    for cohort_name, cohort in cohorts.items():
        print(f"\n### {cohort_name}")
        for name, s in cohort.items():
            print(
                f"- {name}: accepted={s['accepted']}/{s['n']}, "
                f"S30_cohort={s['S30_cohort_minmax']:.2f}, "
                f"tokens={s['total_tokens']}, elapsed={s['total_elapsed']:.2f}s"
            )


if __name__ == "__main__":
    main()
