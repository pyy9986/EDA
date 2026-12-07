#!/usr/bin/env python3
"""
scripts/smoke_test.py —— 零 API 消耗的本地冒烟测试

验证项目基础链路是否完好（不调用任何 LLM API）：
  1. 核心模块导入与工具路径配置检查
  2. Yosys + Nangate45 工艺库综合与面积/逻辑深度提取
  3. equiv_agent 自等价验证（gold == opt，覆盖端口提取 + iverilog + vvp + VCD 比对）

用法：
  python scripts/smoke_test.py               # 快速冒烟（仅测 case1，约 2~3 秒）
  python scripts/smoke_test.py --all-cases   # 测全部 case1~case8 并输出基线摸底表
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import run_demo  # noqa: E402
import tools  # noqa: E402


def check_config() -> tuple[str, str, str, str]:
    yosys_bin = tools.get("YOSYS_BIN")
    lib_file = tools.get("LIB_FILE")
    iverilog_bin = tools.get("IVERILOG_BIN", "iverilog")
    vvp_bin = tools.get("VVP_BIN", "vvp")

    problems = []
    if not yosys_bin or not os.path.isfile(yosys_bin):
        problems.append(f"YOSYS_BIN 无效: {yosys_bin!r}")
    if not lib_file or not os.path.isfile(lib_file):
        problems.append(f"LIB_FILE 无效: {lib_file!r}")
    if not os.path.isfile(iverilog_bin):
        problems.append(f"IVERILOG_BIN 无效: {iverilog_bin!r}")
    if not os.path.isfile(vvp_bin):
        problems.append(f"VVP_BIN 无效: {vvp_bin!r}")

    if problems:
        for p in problems:
            print(f"[FAIL] 配置检查: {p}", file=sys.stderr)
        sys.exit(1)

    print(f"[PASS] 工具配置检查通过 (yosys={os.path.basename(yosys_bin)}, lib={os.path.basename(lib_file)})")
    return yosys_bin, lib_file, iverilog_bin, vvp_bin


def smoke_case(case_name: str, yosys_bin: str, lib_file: str, iverilog_bin: str, vvp_bin: str) -> dict:
    rtl = os.path.join(ROOT, "case", case_name, "rtl.v")
    top = run_demo.detect_top(rtl)
    tb = run_demo.resolve_tb_file(rtl)
    t0 = time.time()

    with tempfile.TemporaryDirectory(prefix=f"smoke_{case_name}_") as td:
        area, depth = run_demo.score_design(yosys_bin, lib_file, rtl, top, td, "smoke")
        if not area or not depth:
            raise RuntimeError(f"{case_name} 未提取到面积或逻辑深度 (area={area!r}, depth={depth!r})")

        env = os.environ.copy()
        env["IVERILOG_BIN"] = iverilog_bin
        env["VVP_BIN"] = vvp_bin
        eq_cmd = [
            sys.executable,
            os.path.join(ROOT, "equiv_agent.py"),
            "--gold", rtl,
            "--opt", rtl,
            "--top", top,
            "--outdir", os.path.join(td, "equiv"),
        ]
        if tb:
            eq_cmd.extend(["--tb-file", tb])
        else:
            eq_cmd.append("--no-llm")

        p = subprocess.run(eq_cmd, capture_output=True, text=True, env=env)
        if p.returncode != 0:
            raise RuntimeError(f"{case_name} 自等价验证失败 (rc={p.returncode}):\n{p.stderr[-400:]}")

    return {
        "case": case_name,
        "top": top,
        "area": area,
        "depth": depth,
        "tb": "file" if tb else "auto",
        "sec": round(time.time() - t0, 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="opti_demo 零 API 消耗本地冒烟测试")
    ap.add_argument("--all-cases", action="store_true", help="测试 case1~case8 全部用例")
    ap.add_argument("--case", default="case1", help="指定单个用例名（默认 case1）")
    args = ap.parse_args()

    yosys_bin, lib_file, iverilog_bin, vvp_bin = check_config()

    if args.all_cases:
        cases = [f"case{i}" for i in range(1, 9)]
    else:
        cases = [args.case]

    rows = []
    failed = []
    for c in cases:
        try:
            r = smoke_case(c, yosys_bin, lib_file, iverilog_bin, vvp_bin)
            rows.append(r)
            print(
                f"[PASS] {r['case']:<6} top={r['top']:<24} "
                f"area={r['area']:<10} depth={r['depth']:<4} tb={r['tb']:<4} ({r['sec']}s)"
            )
        except Exception as e:  # noqa: BLE001
            failed.append((c, str(e)))
            print(f"[FAIL] {c}: {e}", file=sys.stderr)

    print()
    if failed:
        print(f"冒烟测试失败：{len(failed)}/{len(cases)} 个用例未通过。")
        sys.exit(1)
    print(f"冒烟测试全部通过（{len(rows)}/{len(cases)}），未消耗任何 LLM API 额度。")


if __name__ == "__main__":
    main()
