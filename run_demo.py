#!/usr/bin/env python3
"""
run_demo.py —— opti_demo 跨平台入口（Windows / Linux 通用，功能与 run_demo.sh 一致）

闭环流程：
  1) 基线评分：yosys 综合 -> abc+liberty 映射 -> 面积(µm²) 与逻辑深度(ltp)
  2) LLM 生成：调用 llm_agent.py 生成优化后 RTL
  3) 等价性验证：equiv_agent.py（激励 testbench -> iverilog 仿真 -> VCD 波形比对）
  4) 优化评分：对优化后 RTL 重跑 (1)
  5) 汇总报告：<outdir>/report.md

用法：
  python run_demo.py                           # 交互式配置（一路回车用默认）
  python run_demo.py --baseline case/case1/rtl.v
  python run_demo.py --no-equiv
"""

import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import llm_agent  # noqa: E402
import tools  # noqa: E402
import ui_text as ui  # noqa: E402

PREFIX_DEMO = ui.get("prefix.demo", "[demo]")
PREFIX_ERR = ui.get("prefix.demo_err", "[demo][ERROR]")


def log(msg: str, **kw) -> None:
    text = ui.fill(msg, **kw) if kw else msg
    if ui.VERBOSE:
        print(f"{PREFIX_DEMO} {ui.loc(2)} > {text}", flush=True)
    else:
        print(f"{PREFIX_DEMO} {text}", flush=True)


def err(msg: str, **kw) -> None:
    text = ui.fill(msg, **kw) if kw else msg
    if ui.VERBOSE:
        print(f"{PREFIX_ERR} {ui.loc(2)} > {text}", file=sys.stderr, flush=True)
    else:
        print(f"{PREFIX_ERR} {text}", file=sys.stderr, flush=True)


def prompt_choice(prompt: str, default: str) -> str:
    sys.stderr.write(f"{prompt} [{default}]: ")
    sys.stderr.flush()
    try:
        ans = input().strip()
    except EOFError:
        ans = ""
    return ans if ans else default


def interactive_config() -> dict:
    rtl_dir = os.path.join(SCRIPT_DIR, "case")
    print(ui.get("demo.interactive.banner"))
    print(ui.get("demo.interactive.hint"))
    print()
    print(ui.get("demo.interactive.case_menu"))
    idx = prompt_choice(ui.get("demo.interactive.choice_prompt"), "1")
    if idx in ("1", "2", "3", "4", "5", "6", "7", "8"):
        baseline = os.path.join(rtl_dir, f"case{idx}", "rtl.v")
    elif idx == "9":
        sys.stderr.write(ui.get("demo.interactive.case_path_prompt"))
        sys.stderr.flush()
        baseline = input().strip()
    else:
        print(ui.t("demo.invalid_choice", choice=idx), file=sys.stderr)
        sys.exit(1)

    print()
    print(ui.get("demo.interactive.tb_menu"))
    m = prompt_choice(ui.get("demo.interactive.choice_prompt"), "1")
    tb_map = {"1": "file", "2": "llm", "3": "auto"}
    if m not in tb_map:
        print(ui.t("demo.invalid_choice", choice=m), file=sys.stderr)
        sys.exit(1)
    equiv_tb = tb_map[m]

    print()
    print(ui.get("demo.interactive.equiv_menu"))
    e = prompt_choice(ui.get("demo.interactive.choice_prompt"), "1")
    equiv_enable = e != "2"

    print()
    top = prompt_choice(ui.get("demo.interactive.top_prompt"), "")
    default_out = os.path.join(
        SCRIPT_DIR, "out", os.path.basename(os.path.dirname(os.path.abspath(baseline)))
    )
    outdir = prompt_choice(ui.get("demo.interactive.outdir_prompt"), default_out)
    print(ui.get("demo.interactive.footer"))
    print()
    return {
        "baseline": baseline,
        "equiv_tb": equiv_tb,
        "equiv_enable": equiv_enable,
        "top": top,
        "outdir": outdir,
    }


def detect_top(rtl_path: str) -> str:
    text = open(rtl_path, encoding="utf-8", errors="replace").read()
    m = re.search(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M)
    return m.group(1) if m else ""


def resolve_tb_file(baseline: str) -> str:
    d = os.path.dirname(baseline)
    name = os.path.basename(d)
    for c in (
        os.path.join(SCRIPT_DIR, "case", "tb", f"{name}_tb.v"),
        os.path.join(d, f"{name}_tb.v"),
    ):
        if os.path.isfile(c):
            return c
    return ""


def score_design(
    yosys_bin: str,
    lib_file: str,
    rtl_file: str,
    top: str,
    work_dir: str,
    tag: str,
    eval_mode: str = "full_sta",
    constr_path: str = "",
) -> dict:
    from agent import eda

    rtl_p = tools.posix_path(rtl_file)
    lib_p = tools.posix_path(lib_file)
    if eval_mode == "full_sta":
        resolved_constr = eda.ensure_constr_file(constr_path)
        constr_p = tools.posix_path(resolved_constr)
        ys_cmd = (
            f"read_verilog -sv {rtl_p}; "
            f"read_liberty -lib {lib_p}; "
            f"synth -top {top} -flatten; "
            f"dfflibmap -liberty {lib_p}; "
            f"abc -liberty {lib_p} -constr {constr_p}; "
            f"opt_clean; stat -liberty {lib_p}; ltp"
        )
    else:
        ys_cmd = (
            f"read_verilog -sv {rtl_p}; "
            f"read_liberty -lib {lib_p}; "
            f"hierarchy -top {top}; proc; opt; techmap; opt; "
            f"abc -liberty {lib_p}; stat -liberty {lib_p}; ltp"
        )
    log_path = os.path.join(work_dir, f"score_{tag}.log")
    yosys_tmp = os.path.join(work_dir, f"_yosys_tmp_{tag}")
    try:
        proc = subprocess.run(
            [yosys_bin, "-p", ys_cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=tools.yosys_env(yosys_bin, tmp_dir=yosys_tmp),
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        err(f"Yosys 综合超时 (>180s): tag={tag}")
        sys.exit(1)
    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write(proc.stdout)
    if proc.returncode != 0:
        err(ui.get("demo.yosys_fail"), tag=tag, log=log_path)
        sys.exit(1)

    areas = re.findall(r"Chip area for (?:top )?module '[^']*': ([0-9.]+)", proc.stdout)
    depths = re.findall(r"\(length=([0-9]+)\)", proc.stdout)
    seqs = re.findall(r"of which used for sequential elements:\s*([0-9.]+)", proc.stdout)
    delays = [float(x) for x in re.findall(r"Delay\s*=\s*([0-9.]+)\s*ps", proc.stdout)]
    return {
        "area": areas[-1] if areas else "",
        "seq_area": seqs[-1] if seqs else "0.000",
        "depth": depths[-1] if depths else "",
        "delay_ps": f"{max(delays):.2f}" if delays else "",
    }


def build_report(
    out: str,
    baseline: str,
    top: str,
    base_metrics: dict,
    opt_metrics: dict,
    equiv: str,
    resp: str,
    eqlog: str,
    equiv_tb: str,
    eval_mode: str = "full_sta",
) -> str:
    def fnum(x: str):
        try:
            return float(x)
        except Exception:
            return None

    def delta(b: str, o: str) -> str:
        bf, of = fnum(b), fnum(o)
        if bf is None or of is None or bf == 0:
            return "n/a"
        return f"{(of - bf) / bf * 100:+.2f}%"

    ba, bd = base_metrics["area"], base_metrics["depth"]
    oa, od = opt_metrics["area"], opt_metrics["depth"]
    b_seq, o_seq = base_metrics.get("seq_area", "0.000"), opt_metrics.get("seq_area", "0.000")
    b_ps, o_ps = base_metrics.get("delay_ps", ""), opt_metrics.get("delay_ps", "")

    ba_f, oa_f = fnum(ba), fnum(oa)
    bd_f, od_f = fnum(bd), fnum(od)
    bp_f, op_f = fnum(b_ps), fnum(o_ps)
    area_ok = ba_f is not None and oa_f is not None and oa_f < ba_f
    if eval_mode == "full_sta" and bp_f is not None and op_f is not None:
        timing_ok = op_f <= bp_f + 1e-6
    else:
        timing_ok = bd_f is not None and od_f is not None and od_f <= bd_f
    accepted = equiv == "PASS" and area_ok and timing_ok

    rows = [
        ui.fill(ui.get("report.row_area"), base=ba, opt=oa, delta=delta(ba, oa)),
    ]
    if eval_mode == "full_sta":
        rows.append(f"| 其中寄存器面积 (µm²) | {b_seq} | {o_seq} | {delta(b_seq, o_seq) if fnum(b_seq) else '+0.00%'} |")
        rows.append(f"| ABC 静态时序延时 (ps, 估算) | {b_ps} | {o_ps} | {delta(b_ps, o_ps)} |")
        rows.append(f"| 逻辑深度 (`ltp`, 仅作参考) | {bd} | {od} | {delta(bd, od)} |")
    else:
        rows.append(ui.fill(ui.get("report.row_depth"), base=bd, opt=od, delta=delta(bd, od)))

    L = [
        ui.get("report.title") + "\n",
        ui.fill(ui.get("report.generated_at"), ts=f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}") + "  ",
        ui.fill(ui.get("report.baseline_line"), baseline=baseline, top=top) + "\n",
        f"评测口径: `{eval_mode}`\n",
        ui.get("report.section_scores") + "\n",
        ui.get("report.table_header"),
        ui.get("report.table_sep"),
        *rows,
        ui.fill(ui.get("report.row_equiv"), equiv=equiv) + "\n",
        ui.get("report.section_conclusion") + "\n",
    ]
    if equiv == "SKIP":
        L.append(ui.get("report.skip_warning"))
        L.append(
            ui.fill(
                ui.get("report.skip_state"),
                area_state=ui.get("report.area_down") if area_ok else ui.get("report.area_not_down"),
                depth_state=ui.get("report.depth_ok") if timing_ok else ui.get("report.depth_bad"),
            )
        )
    elif accepted:
        L.append(ui.get("report.accept") if eval_mode != "full_sta" else "- ✅ **接受**：功能等价，完整面积下降，ABC 静态时序延时（ps）未恶化。")
    else:
        r = []
        if equiv != "PASS":
            r.append(ui.get("report.reason_equiv"))
        if not area_ok:
            r.append(ui.get("report.reason_area"))
        if not timing_ok:
            r.append("ABC 静态时序延时恶化" if eval_mode == "full_sta" else ui.get("report.reason_depth"))
        L.append(ui.get("report.reject_prefix") + ui.get("report.reject_sep").join(r) + ui.get("report.reject_suffix"))

    if eval_mode == "full_sta":
        L.append("- 说明：采用 `synth -flatten; dfflibmap -liberty; abc -liberty -constr; opt_clean; stat -liberty`（`INV_X1 / 10 fF / WireLoad=none`）；延时为 ABC 静态时序估算，不含布局布线寄生与签核时钟树分析；`ltp` 仅作逻辑级数参考。")
    else:
        L.append(ui.get("report.note_ltp"))
    if equiv != "SKIP":
        src_used = equiv_tb
        token = ui.get("equiv.source_token")
        try:
            for ln in open(eqlog, encoding="utf-8"):
                if token in ln:
                    src_used = ln.split(token)[1].split()[0]
                    break
        except Exception:
            pass
        L.append(ui.fill(ui.get("report.equiv_note"), src=src_used, eqlog=eqlog))
    L.append("\n" + ui.fill(ui.get("report.raw_note"), resp=resp) + "\n")

    content = "\n".join(L)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(content)
    return content


def main() -> None:
    os.chdir(SCRIPT_DIR)

    if len(sys.argv) == 1:
        cfg = interactive_config()
        baseline = cfg["baseline"]
        top = cfg["top"]
        outdir = cfg["outdir"]
        equiv_enable = cfg["equiv_enable"]
        equiv_tb = cfg["equiv_tb"]
        tb_file = ""
        model = ""
        eval_mode = "full_sta"
        constr_path = ""
    else:
        ap = argparse.ArgumentParser(
            description="opti_demo —— LLM 辅助 RTL 优化的最小闭环（跨平台入口）",
            add_help=False,
        )
        ap.add_argument("--baseline", default=os.path.join(SCRIPT_DIR, "case", "case1", "rtl.v"))
        ap.add_argument("--case", default="", help="公开用例名（如 case1），等价于传 --baseline case/<case>/rtl.v")
        ap.add_argument("--model", default="", help="覆盖 LLM 模型名（原样传给 llm_agent.py）")
        ap.add_argument("--top", default="")
        ap.add_argument("--outdir", default="")
        ap.add_argument("--no-equiv", action="store_true")
        ap.add_argument("--equiv-tb", default=os.environ.get("EQUIV_TB", "file"))
        ap.add_argument("--tb-file", default="")
        ap.add_argument("--eval-mode", default="full_sta", choices=["full_sta", "demo"])
        ap.add_argument("--constr", default="")
        ap.add_argument("-v", "--verbose", action="store_true")
        ap.add_argument("-h", "--help", action="store_true")
        args, unknown = ap.parse_known_args()
        if args.help:
            print(ui.get("demo.help"))
            sys.exit(0)
        if unknown:
            print(ui.t("demo.unknown_arg", arg=unknown[0]), file=sys.stderr)
            sys.exit(1)
        if args.verbose:
            ui.VERBOSE = True
            os.environ["DEMO_VERBOSE"] = "1"
        baseline = args.baseline
        if args.case:
            baseline = os.path.join(SCRIPT_DIR, "case", args.case, "rtl.v")
        top = args.top
        outdir = args.outdir
        equiv_enable = (not args.no_equiv) and (os.environ.get("EQUIV_ENABLE", "1") != "0")
        equiv_tb = args.equiv_tb
        tb_file = args.tb_file
        model = args.model
        eval_mode = args.eval_mode
        constr_path = args.constr

    if equiv_tb not in ("file", "llm", "auto"):
        print(ui.t("demo.invalid_equiv_tb", value=equiv_tb), file=sys.stderr)
        sys.exit(1)

    if not os.path.isfile(baseline):
        baseline = os.path.join(SCRIPT_DIR, baseline)
    if not os.path.isfile(baseline):
        print(ui.t("demo.baseline_missing", path=baseline), file=sys.stderr)
        sys.exit(1)
    baseline = os.path.abspath(baseline)

    if not top:
        top = detect_top(baseline)
    if not top:
        print(ui.get("demo.top_autodetect_failed"), file=sys.stderr)
        sys.exit(1)

    if not outdir:
        outdir = os.path.join(SCRIPT_DIR, "out", os.path.basename(os.path.dirname(baseline)))
    outdir = os.path.abspath(outdir)
    work_dir = os.path.join(SCRIPT_DIR, "work", os.path.basename(outdir))
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    if equiv_enable and equiv_tb == "file" and not tb_file:
        tb_file = resolve_tb_file(baseline)
        if not tb_file:
            log(ui.get("demo.tb_degrade_auto"))
            equiv_tb = "auto"
        else:
            log(ui.get("demo.tb_preset"), path=tb_file)

    yosys_bin = tools.get("YOSYS_BIN")
    lib_file = tools.get("LIB_FILE")
    iverilog_bin = tools.get("IVERILOG_BIN", "iverilog")
    vvp_bin = tools.get("VVP_BIN", "vvp")
    prompt_file = os.path.join(SCRIPT_DIR, "prompts", "rtl_optimize.md")

    if not yosys_bin:
        err(ui.get("tools.unset"), key="YOSYS_BIN")
        sys.exit(1)
    if not os.path.isfile(yosys_bin) and not shutil.which(yosys_bin):
        err(ui.get("demo.yosys_missing"), path=yosys_bin)
        sys.exit(1)
    if not lib_file:
        err(ui.get("tools.unset"), key="LIB_FILE")
        sys.exit(1)
    if not os.path.isfile(lib_file):
        err(ui.get("demo.liberty_missing"), path=lib_file)
        sys.exit(1)
    if not os.path.isfile(prompt_file):
        err(ui.get("demo.prompt_missing"), path=prompt_file)
        sys.exit(1)
    if equiv_enable and not (os.path.isfile(iverilog_bin) or shutil.which(iverilog_bin)):
        err(ui.get("demo.iverilog_missing"))
        sys.exit(1)

    child_env = os.environ.copy()
    child_env["IVERILOG_BIN"] = iverilog_bin
    child_env["VVP_BIN"] = vvp_bin
    child_env["DEMO_VERBOSE"] = "1" if ui.VERBOSE else "0"
    child_env["EQUIV_TB"] = equiv_tb
    if tb_file:
        child_env["EQUIV_TB_FILE"] = tb_file

    log(ui.get("demo.tools_info"), yosys=yosys_bin, liberty=lib_file)
    log(ui.get("demo.case_info"), baseline=baseline, top=top, outdir=outdir)

    # ---- 1. 基线评分 ----
    log(ui.get("demo.step"), n=1, total=5, title=ui.get("demo.step1_title"))
    base_metrics = score_design(yosys_bin, lib_file, baseline, top, work_dir, "baseline", eval_mode=eval_mode, constr_path=constr_path)
    log(ui.get("demo.baseline_result"), area=base_metrics["area"], depth=base_metrics["depth"])

    # ---- 2. LLM 生成优化 RTL ----
    optimized = os.path.join(outdir, "optimized.v")
    llm_response = os.path.join(outdir, "llm_response.md")
    log(ui.get("demo.step"), n=2, total=5, title=ui.get("demo.step2_title"))
    llm_cmd = [
        sys.executable,
        os.path.join(SCRIPT_DIR, "llm_agent.py"),
        "--baseline", baseline,
        "--prompt", prompt_file,
        "--top", top,
        "--out", optimized,
        "--raw", llm_response,
        "--env-file", os.path.join(SCRIPT_DIR, ".env"),
        "--eval-mode", eval_mode,
    ]
    if constr_path:
        llm_cmd.extend(["--constr", constr_path])
    if model:
        llm_cmd.extend(["--model", model])
    llm_rc = subprocess.run(llm_cmd, env=child_env).returncode
    if llm_rc == llm_agent.NOT_IMPLEMENTED_EXIT:
        log(ui.get("demo.llm_not_implemented"))
        sys.exit(0)
    if llm_rc != 0:
        sys.exit(llm_rc)

    # ---- 3. 等价性验证 ----
    log(ui.get("demo.step"), n=3, total=5, title=ui.get("demo.step3_title"))
    eqlog = os.path.join(work_dir, "equiv", "equiv.log")
    if equiv_enable:
        equiv_cmd = [
            sys.executable,
            os.path.join(SCRIPT_DIR, "equiv_agent.py"),
            "--gold", baseline,
            "--opt", optimized,
            "--top", top,
            "--outdir", os.path.join(work_dir, "equiv"),
            "--prompt", os.path.join(SCRIPT_DIR, "prompts", "equiv_tb.md"),
            "--raw", os.path.join(outdir, "equiv_tb_response.md"),
            "--env-file", os.path.join(SCRIPT_DIR, ".env"),
        ]
        if equiv_tb == "auto":
            equiv_cmd.append("--no-llm")
        elif equiv_tb == "file":
            equiv_cmd.extend(["--tb-file", tb_file])
        eq_rc = subprocess.run(equiv_cmd, env=child_env).returncode
        equiv = "PASS" if eq_rc == 0 else "FAIL"
        log(ui.get("demo.equiv_result"), verdict=equiv, src=equiv_tb)
    else:
        equiv = "SKIP"
        log(ui.get("demo.equiv_disabled"))

    # ---- 4. 优化评分 ----
    log(ui.get("demo.step"), n=4, total=5, title=ui.get("demo.step4_title"))
    opt_metrics = score_design(yosys_bin, lib_file, optimized, top, work_dir, "optimized", eval_mode=eval_mode, constr_path=constr_path)
    log(ui.get("demo.opt_result"), area=opt_metrics["area"], depth=opt_metrics["depth"])

    # ---- 5. 汇总报告 ----
    log(ui.get("demo.step"), n=5, total=5, title=ui.get("demo.step5_title"))
    report_path = os.path.join(outdir, "report.md")
    report_text = build_report(
        report_path, baseline, top, base_metrics, opt_metrics,
        equiv, llm_response, eqlog, equiv_tb, eval_mode=eval_mode,
    )
    print(report_text)

    log(ui.get("demo.report_written"), path=report_path)
    log(ui.get("demo.done"), report=report_path)
    if equiv != "SKIP":
        log(ui.get("demo.tips_eqlog"), eqlog=eqlog)
    log(ui.get("demo.tips"))
    if equiv not in ("PASS", "SKIP"):
        err(ui.get("demo.equiv_reject"))
        sys.exit(4)


if __name__ == "__main__":
    main()
