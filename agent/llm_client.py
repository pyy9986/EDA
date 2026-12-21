"""LLM client wrapper with token accounting, retry logic, and zero-cost mock modes."""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import llm_agent  # noqa: E402


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def resolve_llm_config(
    env_file: str = ".env",
    backend: str = "",
    model: str = "",
    mock_mode: str = "",
) -> dict[str, Any]:
    if mock_mode:
        return {
            "backend": "mock",
            "key": "",
            "base": "mock://local",
            "model": f"mock-{mock_mode}",
            "key_source": "mock",
        }
    cfg = llm_agent.resolve_config(env_file, backend=backend)
    if model:
        cfg["model"] = model
    return cfg


def extract_verilog_safe(text: str, top: str) -> tuple[bool, str, str]:
    """Robustly extract a complete Verilog module block even with Plan-then-Code prose."""
    if not text or not text.strip():
        return False, "", "LLM 响应为空"

    blocks = re.findall(r"```(?:verilog|systemverilog|sv|v)?[^\S\r\n]*\r?\n(.*?)```", text, re.S | re.I)
    src = ""
    if blocks:
        # Prefer the last fenced block containing the target top module definition
        if top:
            top_re = re.compile(r"\bmodule\s+" + re.escape(top) + r"\b")
            for b in reversed(blocks):
                if top_re.search(b):
                    src = b.strip()
                    break
        if not src:
            for b in reversed(blocks):
                if re.search(r"\bmodule\s+[A-Za-z_]", b) and re.search(r"\bendmodule\b", b):
                    src = b.strip()
                    break
        if not src:
            src = blocks[-1].strip()
    else:
        # Unfenced fallback: trim leading/trailing prose around module ... endmodule
        m_start = re.search(r"(?:`timescale[^\n]*\r?\n\s*)?\bmodule\s+[A-Za-z_]", text)
        ends = list(re.finditer(r"\bendmodule\b", text))
        if m_start and ends and ends[-1].end() > m_start.start():
            src = text[m_start.start():ends[-1].end()].strip()
        else:
            src = text.strip()

    if not src or not re.search(r"\bmodule\s+[A-Za-z_]", src):
        return False, "", "LLM 响应中未找到合法的 Verilog module 定义"
    if not re.search(r"\bendmodule\b", src):
        return False, "", "提取的 Verilog 代码缺少 endmodule（可能被截断）"
    if top and not re.search(r"\bmodule\s+" + re.escape(top) + r"\b", src):
        return False, "", f"提取的代码中缺少顶层模块 `module {top}`"
    return True, src, ""


def apply_search_replace_safe(base_rtl: str, text: str, top: str) -> tuple[bool, str, str]:
    """Apply `<<<<<<< SEARCH / ======= / >>>>>>> REPLACE` patches if present, else full Verilog extract."""
    patch_re = re.compile(
        r"<<<<<<<\s*SEARCH\s*\r?\n(.*?)\r?\n=======\s*\r?\n(.*?)\r?\n>>>>>>>\s*REPLACE",
        re.S,
    )
    matches = patch_re.findall(text or "")
    if not matches:
        return extract_verilog_safe(text, top)

    patched = base_rtl
    for idx, (old_blk, new_blk) in enumerate(matches, start=1):
        if not old_blk:
            return False, "", f"补丁块 #{idx} 的 SEARCH 内容为空"
        if old_blk not in patched:
            # Try line-trimmed match fallback for minor whitespace variance
            norm_old = old_blk.replace("\r\n", "\n")
            norm_cur = patched.replace("\r\n", "\n")
            if norm_old in norm_cur:
                patched = norm_cur.replace(norm_old, new_blk.replace("\r\n", "\n"), 1)
                continue
            return False, "", f"补丁块 #{idx} 的 SEARCH 片段未在基准代码中匹配"
        patched = patched.replace(old_blk, new_blk, 1)

    if not re.search(r"\bmodule\s+[A-Za-z_]", patched) or not re.search(r"\bendmodule\b", patched):
        return False, "", "应用补丁后的代码缺少完整 module/endmodule 结构"
    if top and not re.search(r"\bmodule\s+" + re.escape(top) + r"\b", patched):
        return False, "", f"应用补丁后的代码中缺少顶层模块 `module {top}`"
    return True, patched.strip(), ""


def _mock_generate(prompt: str, mock_mode: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """Deterministic zero-cost mock responses for testing every LangGraph branch."""
    top = ctx.get("top", "barrel_shifter")
    baseline_rtl = ctx.get("baseline_rtl", "")
    round_idx = int(ctx.get("round_idx", 1))
    repair_idx = int(ctx.get("repair_idx", 0))

    # A genuinely smaller, functionally equivalent barrel_shifter with ltp == 3
    barrel_opt_rtl = (
        "module barrel_shifter (in, ctrl, out);\n"
        "  input  [7:0] in;\n"
        "  input  [2:0] ctrl;\n"
        "  output [7:0] out;\n"
        "  wire [7:0] x, y;\n"
        "  mask0_cell ins_17 (.d(in[7]), .sel(ctrl[2]), .q(x[7]));\n"
        "  mask0_cell ins_16 (.d(in[6]), .sel(ctrl[2]), .q(x[6]));\n"
        "  mask0_cell ins_15 (.d(in[5]), .sel(ctrl[2]), .q(x[5]));\n"
        "  mask0_cell ins_14 (.d(in[4]), .sel(ctrl[2]), .q(x[4]));\n"
        "  mux2X1     ins_13 (.in0(in[3]), .in1(in[7]), .sel(ctrl[2]), .out(x[3]));\n"
        "  mux2X1     ins_12 (.in0(in[2]), .in1(in[6]), .sel(ctrl[2]), .out(x[2]));\n"
        "  mux2X1     ins_11 (.in0(in[1]), .in1(in[5]), .sel(ctrl[2]), .out(x[1]));\n"
        "  mux2X1     ins_10 (.in0(in[0]), .in1(in[4]), .sel(ctrl[2]), .out(x[0]));\n"
        "  mask0_cell ins_27 (.d(x[7]), .sel(ctrl[1]), .q(y[7]));\n"
        "  mask0_cell ins_26 (.d(x[6]), .sel(ctrl[1]), .q(y[6]));\n"
        "  mux2X1     ins_25 (.in0(x[5]), .in1(x[7]), .sel(ctrl[1]), .out(y[5]));\n"
        "  mux2X1     ins_24 (.in0(x[4]), .in1(x[6]), .sel(ctrl[1]), .out(y[4]));\n"
        "  mux2X1     ins_23 (.in0(x[3]), .in1(x[5]), .sel(ctrl[1]), .out(y[3]));\n"
        "  mux2X1     ins_22 (.in0(x[2]), .in1(x[4]), .sel(ctrl[1]), .out(y[2]));\n"
        "  mux2X1     ins_21 (.in0(x[1]), .in1(x[3]), .sel(ctrl[1]), .out(y[1]));\n"
        "  mux2X1     ins_20 (.in0(x[0]), .in1(x[2]), .sel(ctrl[1]), .out(y[0]));\n"
        "  mask0_cell ins_07 (.d(y[7]), .sel(ctrl[0]), .q(out[7]));\n"
        "  mux2X1     ins_06 (.in0(y[6]), .in1(y[7]), .sel(ctrl[0]), .out(out[6]));\n"
        "  mux2X1     ins_05 (.in0(y[5]), .in1(y[6]), .sel(ctrl[0]), .out(out[5]));\n"
        "  mux2X1     ins_04 (.in0(y[4]), .in1(y[5]), .sel(ctrl[0]), .out(out[4]));\n"
        "  mux2X1     ins_03 (.in0(y[3]), .in1(y[4]), .sel(ctrl[0]), .out(out[3]));\n"
        "  mux2X1     ins_02 (.in0(y[2]), .in1(y[3]), .sel(ctrl[0]), .out(out[2]));\n"
        "  mux2X1     ins_01 (.in0(y[1]), .in1(y[2]), .sel(ctrl[0]), .out(out[1]));\n"
        "  mux2X1     ins_00 (.in0(y[0]), .in1(y[1]), .sel(ctrl[0]), .out(out[0]));\n"
        "endmodule\n"
        "module mask0_cell(input d, input sel, output q);\n"
        "  assign q = ~sel & d;\n"
        "endmodule\n"
        "module mux2X1(input in0, input in1, input sel, output out);\n"
        "  assign out = sel ? in1 : in0;\n"
        "endmodule\n"
    )
    barrel_buggy_equiv_rtl = (
        "module barrel_shifter (in, ctrl, out);\n"
        "  input  [7:0] in;\n"
        "  input  [2:0] ctrl;\n"
        "  output [7:0] out;\n"
        "  assign out = ~(in >> ctrl);\n"
        "endmodule\n"
    )
    syntax_error_rtl = (
        f"module {top} (input a, output b);\n"
        "  assign b = a  // missing semicolon on purpose\n"
        "endmodule\n"
    )

    barrel_near_best_rtl = (
        "module barrel_shifter (in, ctrl, out);\n"
        "  input  [7:0] in;\n"
        "  input  [2:0] ctrl;\n"
        "  output [7:0] out;\n"
        "  assign out = in >> ctrl;\n"
        "endmodule\n"
    )
    good_rtl = barrel_opt_rtl if top == "barrel_shifter" else baseline_rtl
    action_mode = ctx.get("action_mode", "init")
    plan_prefix = ""

    if mock_mode == "normal":
        # Round 1 succeeds with optimal RTL; Round 2+ returns identical RTL -> triggers early stop
        code = good_rtl
    elif mock_mode == "syntax_repair":
        # Round 1 attempt 0 has syntax error; repair 1 fixes it
        code = syntax_error_rtl if (round_idx == 1 and repair_idx == 0) else good_rtl
    elif mock_mode == "equiv_repair":
        # Round 1 attempt 0 fails equivalence; repair 1 fixes it
        if round_idx == 1 and repair_idx == 0:
            code = barrel_buggy_equiv_rtl if top == "barrel_shifter" else syntax_error_rtl
        else:
            code = good_rtl
    elif mock_mode == "degrade_rollback":
        # Round 1 produces real improvement; Round 2+ always fails equivalence -> must rollback to Round 1 best
        if round_idx == 1:
            code = good_rtl
        else:
            code = barrel_buggy_equiv_rtl if top == "barrel_shifter" else syntax_error_rtl
    elif mock_mode == "depth_fix":
        # Round 1 returns lower-area RTL with ltp=4 (>3) -> triggers near_best + depth_fix
        # Round 2 (depth_fix) restores ltp=3 while staying below baseline area -> NEW BEST
        if action_mode == "depth_fix":
            plan_prefix = (
                "优化计划：\n"
                "1. 上轮逻辑级数超出基线，主因是全扁平移位树被拆成 4 级。\n"
                "2. 将恒零输入位封装为单门 mask0_cell，其余位保留平衡 3 级 mux2X1。\n"
                "3. 逐位等价核对完成，确保 ltp 压回 <= 3。\n\n"
            )
            code = good_rtl
        else:
            plan_prefix = (
                "优化计划：\n"
                "1. 原设计子模块边界阻断常量 1'b0 传播。\n"
                "2. 改为直接右移表达式以消除退化选择器并显著降低面积。\n"
                "3. 核对端口方向、位宽及零填充右移语义一致。\n\n"
            )
            code = barrel_near_best_rtl if top == "barrel_shifter" else good_rtl
    elif mock_mode == "portfolio":
        focus = ctx.get("portfolio_focus", "")
        if focus == "area_share":
            # Branch A: valid but worse/no-gain candidate
            code = baseline_rtl
            plan_prefix = "优化计划（分支A-资源共享）：保守保持基线结构。\n\n"
        elif focus == "arch_balance":
            # Branch B: strictly better lower-area ltp=3 candidate
            code = good_rtl
            plan_prefix = "优化计划（分支B-微架构平衡）：退化选择器替换为 mask0 并保持 3 级平衡。\n\n"
        else:
            code = baseline_rtl
    else:
        code = good_rtl

    content = f"{plan_prefix}```verilog\n{code.strip()}\n```"
    p_tok = _estimate_tokens(prompt)
    c_tok = _estimate_tokens(content)
    return {
        "content": content,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": p_tok + c_tok,
        "model": f"mock-{mock_mode}",
    }


def _call_openai_compat(prompt: str, cfg: dict[str, Any], temperature: float, timeout: int) -> dict[str, Any]:
    key = cfg.get("key", "")
    base = cfg.get("base", "").rstrip("/")
    model = cfg.get("model", "")
    if not key or not base or not model:
        raise RuntimeError("custom 后端缺少 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL（请检查 .env）")

    if base.endswith("/chat/completions"):
        url = base
    elif base.endswith("/v1"):
        url = base + "/chat/completions"
    else:
        url = base + "/v1/chat/completions"

    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }
    # Only the DeepSeek family gets its vendor-specific thinking switch; other
    # OpenAI-compatible gateways keep the plain request schema unless opted in.
    if "deepseek" in str(model or "").lower() or bool(cfg.get("disable_thinking")):
        payload["thinking"] = {"type": "disabled"}
    max_output_tokens = int(cfg.get("max_output_tokens", 4096))
    if max_output_tokens > 0:
        payload["max_tokens"] = max_output_tokens
    if temperature is not None:
        payload["temperature"] = temperature

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    last_err: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            p_tok = int(usage.get("prompt_tokens") or _estimate_tokens(prompt))
            c_tok = int(usage.get("completion_tokens") or _estimate_tokens(content))
            t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
            return {
                "content": content,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": t_tok,
                "model": data.get("model") or model,
            }
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:400]
            last_err = RuntimeError(f"LLM API HTTP {e.code}: {body}")
            if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            raise last_err
        except Exception as e:  # noqa: BLE001
            last_err = e
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"LLM API 请求失败: {e}") from e

    raise RuntimeError(f"LLM API 调用失败: {last_err}")


def call_llm_with_usage(
    prompt: str,
    cfg: dict[str, Any],
    temperature: float = 0.2,
    timeout: int = 300,
    mock_mode: str = "",
    mock_ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if mock_mode:
        return _mock_generate(prompt, mock_mode, mock_ctx or {})

    backend = cfg.get("backend", llm_agent.DEFAULT_BACKEND)
    if backend == llm_agent.BACKEND_CUSTOM:
        return _call_openai_compat(prompt, cfg, temperature=temperature, timeout=timeout)

    # Fallback: claude-cli backend
    cfg_run = dict(cfg)
    cfg_run["timeout"] = timeout
    content = llm_agent.call_llm_claude_cli(prompt, cfg_run)
    p_tok = _estimate_tokens(prompt)
    c_tok = _estimate_tokens(content)
    return {
        "content": content,
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "total_tokens": p_tok + c_tok,
        "model": cfg.get("model") or "claude-cli",
    }
