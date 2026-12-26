#!/usr/bin/env python3
"""Read-only consistency check for the v6_core acceptance report.

Checks the v6_core numbers in docs/reports/大作业最终方案报告.md against
experiments/results.csv and experiments/v6_core/scoring_three_views.json.
This script never calls an LLM, never writes any file and never edits the CSV.
"""

from __future__ import annotations

import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORT = os.path.join(ROOT, "docs", "reports", "archive", "大作业最终方案报告.md")
SCORING = os.path.join(ROOT, "experiments", "archive", "v6_core", "scoring_three_views.json")
CSV = os.path.join(ROOT, "experiments", "archive", "results.csv")
sys.path.insert(0, os.path.join(ROOT, "scripts", "archive"))
import v5_ablation_analysis as va  # noqa: E402

checks = 0


def ok(cond: bool, msg: str) -> None:
    global checks
    if not cond:
        raise AssertionError(msg)
    checks += 1


def fmt_pct(v: float) -> str:
    return f"{v:+.2f}%"


def main() -> None:
    rows = va.load_rows(CSV)
    scoring = json.load(open(SCORING, encoding="utf-8"))
    md = open(REPORT, encoding="utf-8").read()
    acceptance = open(os.path.join(ROOT, "experiments", "archive", "v6_core", "acceptance_report.md"), encoding="utf-8").read()

    # ---- ledger totals ----
    ok(len(rows) == 230, f"CSV rows expected 230, got {len(rows)}")
    deep = [r for r in rows if r["model"] == "deepseek-flash"]
    ok(len(deep) == 131, f"deepseek-flash rows expected 131, got {len(deep)}")
    local = [r for r in rows if r["model"] != "deepseek-flash"]
    ok(len(local) == 99, f"local rows expected 99, got {len(local)}")
    ok(all(r["git_commit"] == "10b5b91" for r in rows if r["exp_tag"] in
           {"v6_core_pub", "v6_core_blind", "v6_core_local", "v6_core_local_blind"}),
       "all v6_core rows must point to code commit 10b5b91")

    # ---- recompute from CSV and compare with scoring JSON ----
    for tag, cohort_name in (
        ("v4e_hybrid_compact", "v6_core_public"),
        ("v5_core_pub", "v6_core_public"),
        ("v6d_full_pub", "v6_core_public"),
        ("v6_core_pub", "v6_core_public"),
        ("v4e_blind_compact", "v6_core_blind"),
        ("v5_core_blind", "v6_core_blind"),
        ("v6d_full_blind", "v6_core_blind"),
        ("v6_core_blind", "v6_core_blind"),
    ):
        selected = va.select_rows(rows, [tag])
        s = va.summarize(selected)
        cohort = va.cohort_minmax(rows, dict(va.COHORTS)[cohort_name])[tag]["S30_cohort_minmax"]
        js = scoring["public"][tag]["summary"] if tag in scoring["public"] else scoring["blind"][tag]["summary"]
        for key in ("accepted", "n", "total_tokens", "total_elapsed", "llm_calls",
                    "S_opt_proxy", "S30_proxy", "S_opt_widecap", "S30_widecap"):
            ok(abs(float(s[key]) - float(js[key])) < 1e-6, f"{tag} JSON {key} mismatch")
        ok(abs(float(s["avg_area_delta"]) - float(js["avg_area_delta"])) < 1e-6, f"{tag} area delta mismatch")
        ok(abs(float(s["avg_depth_delta"]) - float(js["avg_depth_delta"])) < 1e-6, f"{tag} depth delta mismatch")
        ok(abs(float(cohort) - float(js["S30_cohort_minmax"])) < 1e-6, f"{tag} cohort mismatch")

    # v6_core-specific values recomputed independently from CSV columns
    def v6_values(tag: str) -> dict:
        rs = [r for r in rows if r["exp_tag"] == tag]
        return {
            "accepted": sum(int(r["accepted"]) for r in rs),
            "n": len(rs),
            "area": sum(float(r["area_delta_pct"]) for r in rs) / len(rs),
            "depth": sum(float(r["depth_delta_pct"]) for r in rs) / len(rs),
            "tokens": sum(int(r["total_tokens"]) for r in rs),
            "prompt": sum(int(r["prompt_tokens"]) for r in rs),
            "completion": sum(int(r["completion_tokens"]) for r in rs),
            "elapsed": sum(float(r["elapsed_sec"]) for r in rs),
            "rounds": sum(int(r["rounds"]) for r in rs),
            "calls": sum(int(r["llm_calls"]) for r in rs),
        }

    pub = v6_values("v6_core_pub")
    blind = v6_values("v6_core_blind")
    ok(pub["accepted"] == 7 and pub["n"] == 8 and pub["tokens"] == 50617
       and pub["prompt"] == 35590 and pub["completion"] == 15027 and pub["rounds"] == 11
       and pub["calls"] == 14 and round(pub["area"], 2) == -12.96
       and round(pub["depth"], 2) == -6.77 and round(pub["elapsed"], 2) == 248.45,
       f"v6_core_pub summary mismatch: {pub}")
    ok(blind["accepted"] == 2 and blind["n"] == 2 and blind["tokens"] == 12190
       and blind["prompt"] == 9075 and blind["completion"] == 3115 and blind["rounds"] == 3
       and blind["calls"] == 3 and round(blind["area"], 2) == -2.12
       and round(blind["depth"], 2) == 0.0 and round(blind["elapsed"], 2) == 72.96,
       f"v6_core_blind summary mismatch: {blind}")

    # ---- scoring JSON budget and local summaries ----
    ok(scoring["budget"]["total_tokens"] == 66072, "budget total mismatch")
    ok(scoring["public"]["v6_core_pub"]["summary"]["accepted"] == 7, "JSON public accepted")
    ok(round(scoring["public"]["v6_core_pub"]["summary"]["S30_cohort_minmax"], 2) == 22.92, "JSON public cohort")
    ok(scoring["blind"]["v6_core_blind"]["summary"]["accepted"] == 2, "JSON blind accepted")
    ok(round(scoring["blind"]["v6_core_blind"]["summary"]["S30_cohort_minmax"], 2) == 28.91, "JSON blind cohort")
    for tag in ("v6_core_local", "v6_core_local_blind"):
        js = scoring["local"][tag]["summary"]
        s = va.summarize(va.select_rows(rows, [tag]))
        for key in ("accepted", "n", "total_tokens", "total_elapsed",
                    "S_opt_proxy", "S30_proxy", "S_opt_widecap", "S30_widecap"):
            ok(abs(float(s[key]) - float(js[key])) < 1e-6, f"{tag} local {key} mismatch")

    # ---- per-case v6_core rows in CSV vs JSON and report ----
    for tag, group, cases in (
        ("v6_core_pub", "public", [f"case{i}" for i in range(1, 9)]),
        ("v6_core_blind", "blind", ["hidden_sim_01", "hidden_sim_02"]),
    ):
        for case in cases:
            r = next(x for x in rows if x["exp_tag"] == tag and x["case"] == case)
            j = scoring[group][tag]["cases"][case]
            for key in ("area", "depth", "tokens", "elapsed", "accepted"):
                csv_key = {"area": "opt_area", "depth": "opt_depth", "tokens": "total_tokens",
                           "elapsed": "elapsed_sec", "accepted": "accepted"}[key]
                ok(abs(float(r[csv_key]) - float(j[key])) < 1e-6, f"{tag}/{case} JSON {key} mismatch")
            ok(abs(float(r["area_delta_pct"]) - float(j["area_delta_pct"])) < 1e-6,
               f"{tag}/{case} area delta mismatch")
            ok(abs(float(r["depth_delta_pct"]) - float(j["depth_delta_pct"])) < 1e-6,
               f"{tag}/{case} depth delta mismatch")
            if group == "public":
                e = j
                best_round = {
                    "case1": "0（本地）", "case2": "—（R1 快停）", "case3": "1（R1，后接 polish）",
                    "case4": "0（本地）", "case5": "0（本地 near_best 救活）", "case6": "1（R1 init）",
                    "case7": "0（本地）", "case8": "0（本地）",
                }[case]
                ev_label = f"PASS（{j['evidence']}）" if int(r["accepted"]) else "BASELINE（回滚）"
                yes = "是" if int(r["accepted"]) else "否"
                line = (
                    f"| {case} | `{r['top']}` | {float(r['base_area']):.3f} | {float(r['opt_area']):.3f} | "
                    f"{float(r['area_delta_pct']):+.2f}% | {int(r['base_depth'])} | {int(r['opt_depth'])} | "
                    f"{float(r['depth_delta_pct']):+.2f}% | {ev_label} | {yes} | {best_round} |"
                )
                ok(line in md, f"public report row mismatch for {case}: {line}")
            else:
                lines = [ln for ln in md.splitlines() if ln.startswith(f"| `{case}`（")]
                ok(len(lines) == 1, f"blind report row missing/ambiguous for {case}")
                line = lines[0]
                ok(f"{float(r['area_delta_pct']):+.2f}%" in line, f"blind area delta missing for {case}")
                ok(f"{float(r['depth_delta_pct']):+.2f}%" in line, f"blind depth delta missing for {case}")
                ok(f"{int(r['total_tokens']):,}" in line, f"blind tokens missing for {case}")
                ok(f"{float(r['elapsed_sec']):.2f}" in line, f"blind elapsed missing for {case}")
                ok(j["evidence"] in line, f"blind evidence missing for {case}")
            # token/time detail table row (5-3)
            if group == "public":
                line = (
                    f"| {case} | `{r['stop_reason']}` | {int(r['rounds'])} | {int(r['llm_calls'])} | "
                    f"{int(r['prompt_tokens']):,} | {int(r['completion_tokens']):,} | "
                    f"{int(r['total_tokens']):,} | {float(r['elapsed_sec']):.2f} |"
                )
                ok(line in md, f"token table row mismatch for {case}: {line}")
            else:
                ok(f"| `{case}`（" in md, f"blind table row missing for {case}")
                ok(f"{int(r['total_tokens']):,} | {float(r['elapsed_sec']):.2f} |" in md,
                   f"blind token/time row missing for {case}")

    # ---- public summary and blind summary rows in report ----
    for tag in ("v4e_hybrid_compact", "v5_core_pub", "v6d_full_pub", "v6_core_pub"):
        s = scoring["public"][tag]["summary"]
        line = (
            f"| `{tag}` | {s['accepted']}/{s['n']} | {s['avg_area_delta']:+.2f}% | {s['avg_depth_delta']:+.2f}% | "
            f"{s['total_tokens']:,} | {s['total_elapsed']:.2f} | {s['S_opt_proxy']:.2f} | {s['S30_proxy']:.2f} | "
            f"{s['S_opt_widecap']:.2f} | {s['S30_widecap']:.2f} | {s['S30_cohort_minmax']:.2f} |"
        )
        ok(line in acceptance, f"public summary row mismatch for {tag}: {line}")
    for tag in ("v4e_blind_compact", "v5_core_blind", "v6d_full_blind", "v6_core_blind"):
        s = scoring["blind"][tag]["summary"]
        line = (
            f"| `{tag}` | {s['accepted']}/{s['n']} | {s['avg_area_delta']:+.2f}% | {s['avg_depth_delta']:+.2f}% | "
            f"{s['total_tokens']:,} | {s['total_elapsed']:.2f} | {s['S_opt_proxy']:.2f} | {s['S30_proxy']:.2f} | "
            f"{s['S_opt_widecap']:.2f} | {s['S30_widecap']:.2f} | {s['S30_cohort_minmax']:.2f} |"
        )
        ok(line in acceptance, f"blind summary row mismatch for {tag}: {line}")
    for tag in ("v6_core_local", "v6_core_local_blind"):
        s = scoring["local"][tag]["summary"]
        line = (
            f"| `{tag}` | {s['accepted']}/{s['n']} | {s['avg_area_delta']:+.2f}% | {s['avg_depth_delta']:+.2f}% | "
            f"{s['total_tokens']:,} | {s['total_elapsed']:.2f} | {s['S_opt_proxy']:.2f} | {s['S30_proxy']:.2f} | "
            f"{s['S_opt_widecap']:.2f} | {s['S30_widecap']:.2f} |"
        )
        ok(line in acceptance, f"local summary row mismatch for {tag}: {line}")

    # ---- public split table 5-4 ----
    comb = [r for r in rows if r["exp_tag"] == "v6_core_pub" and r["case"] in {"case1", "case2", "case3", "case4"}]
    seq = [r for r in rows if r["exp_tag"] == "v6_core_pub" and r["case"] in {"case5", "case6", "case7", "case8"}]
    ok("| 平均面积变化率 | -7.77% | -18.16% | -12.96% |" in md, "split area row missing")
    ok("| 平均深度变化率 | -3.94% | -9.59% | -6.77% |" in md, "split depth row missing")
    ok("| 总 Token | 18,418 | 32,199 | 50,617 |" in md, "split token row missing")
    ok("| 平均单用例耗时 (s) | 26.87 | 35.24 | 31.06 |" in md, "split time row missing")

    # ---- evidence and honesty markers ----
    ok("`case4` 相对 `v5_core` 的 `SIM-TB` 升级为 `VERIFIED-SAT`" in md, "case4 evidence upgrade sentence missing")
    ok("hidden_sim_01" in md and "291.270@71" in md and "VERIFIED-INDUCT" in md,
       "hidden_sim_01 VERIFIED-INDUCT / result missing")
    ok("6/8" in md and "v6d_full_pub" in md and "27.15pp" in md and "7.13pp" in md, "v6d negative findings missing")
    ok("v6_core_pub" in md and "7/8" in md and "-12.96%" in md, "v6_core final public row missing")
    ok("50,617" in md and "248.45" in md and "12,190" in md and "72.96" in md, "headline numbers missing")
    ok("66,072" in acceptance, "acceptance total real tokens missing")
    ok("21.22" in md and "16.10" in md and "22.92" in md and "28.91" in md, "three-view scores missing")
    ok("case6" in md and "SIM-TB" in md and "case7" in md and "405.650@71" in md, "case6/case7 limitations missing")

    print(f"REPORT_VERIFICATION_OK: {checks} checks passed (read-only; no API call)")
    print("CSV sha256 source:", os.path.getsize(CSV), "bytes; scoring JSON:", os.path.getsize(SCORING), "bytes")


if __name__ == "__main__":
    main()
