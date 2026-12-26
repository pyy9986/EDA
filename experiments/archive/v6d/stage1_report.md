# v6d Stage 1（0-Token）验收报告

- 分支：`exp/v6d-seq-stability`（基于 `exp/v6c-rtlil-arith-v2` @ `bb8136e`）
- 代码提交：`fdf557d feat(v6d): sequential portfolio, bonus round, and defensive verification polish`
- 本轮未调用任何真实 LLM API，所有本地结果 Token=0。

## 1. 已完成改动

### Part A 防御性收口
- `agent/local_opt.py`：`_generate_xsafe_abc_candidate` 在**时序电路**上对 `xsafe-simple-bal` 保留历史 `opt_expr + opt_clean` 预通道（去掉 `opt_merge`），恢复迭代时序电路 `ltp=86`；组合电路继续使用带 `opt_merge` 的净表规范化。判定完全基于电路是否含时序单元，零硬编码。
- `equiv_agent.py`：`run_formal_equiv` 进入 L1b-ABC 前额外读取 `opt_src`，将门控加严为
  `not _has_explicit_unknown_constant(gold_src) and not _has_explicit_unknown_constant(opt_src) and not _comb_gold_may_output_x(...)`。
  opt 含显式 `'x/'z/?` 时自动回落四态 Yosys SAT，避免二态 AIGER 把错写的 `1'bx` 折叠蒙混。

### Part B 高方差与成本倾斜
- `agent/graph.py`：`_should_trigger_portfolio` 新增 `hard_seq`：`circuit_type=="seq"`、命中 `E` 标签、`local_gain<0.02`、`total_tokens < 0.60*max_tokens`，在 `init` 或停滞的 `refine` 放行一次两路时序正交 Portfolio，仍受 `portfolio_used` 至多一次约束。新增 `_portfolio_branches()`，时序自动选择 `(seq_ctrl_flatten, seq_datapath_balance)`，组合沿用原 `(area_share, arch_balance)`。
- `agent/prompts.py`：`PORTFOLIO_DIRECTIVES` 新增两组通用时序指令：`seq_ctrl_flatten`（组合次态 + 非阻塞寄存器更新、单次译码、保留未复位与显式 `'x`）与 `seq_datapath_balance`（跨互斥分支/周期共享宽运算、操作数门控、控制信号解耦长进位链）。
- `agent/graph.py::evaluate_node`：新增 `allow_bonus_round=True` 参数，仅在 `r_idx==max_rounds` 且 `total_tokens<0.55*max_tokens`、且（高质量未救活 near_best：`near_best_area<=best_area*0.97` 且 `depth_fix_attempts<2`，或“未接受且最后一轮状态可恢复为 EQUIV_FAIL/PRESCREEN_SKIP”）时延 1 轮；`r_idx==max_rounds+1` 必停，R1 早停优先级保留。
- `agent/graph.py` / `agent/state.py`：随 near_best 缓存 `candidate_ltp_steps` / `near_best_ltp_steps`。
- `agent/prompts.py` / `prompts/rtl_depth_fix.md`：仅在 `build_depth_fix_prompt` 注入 ≤3 行关键长链提示（起止端口/寄存器 + 源文件行号；若中间全是 `$abc$` 匿名单元则只保留起止端点与匿名提示），不进入 `init`/`refine`。
- `equiv_agent.py::compare_vcd`：失败时在明细前插入 ≤4 行分档诊断（端口通过率 + 完全一致端口列表、首个失配端口首失配前连续一致事件数/总事件数及一致率、x/z 四态/首事件即差异/仿真极早期复位特征）。
- `agent/eda.py::summarize_error_note`：equiv 阶段优先保留上述分档诊断并放宽到最多 4 行；`agent/prompts.py::build_repair_prompt` 在 equiv 失败时显式注入简化后的高信噪比摘要到 `rtl_repair.md` 的 `{{ERROR_SUMMARY}}`。

## 2. 0-Token 回归

- `python scripts/test_agent_mock.py`：**10/10 PASS**，新增覆盖：时序 Portfolio 触发门控与分支路由/指令、动态 +1 轮边界（可开、禁开、上限、预算边界、可恢复零收益、不可恢复失败）、`depth_fix` 极简关键路径注入且不污染 init/refine、反硬编码审计。
- `python scripts/test_equiv_v3.py`：**A/B/C/D/E/F/G/H 全组 PASS**，新增覆盖：
  - opt 显式 `1'bx` 设计经四态 Yosys SAT 回落 `formal-sat` 判 FAIL（不被二态 AIGER 折叠放行）；
  - 合成 VCD 端口通过率/首失配连续一致率/x-z 与早期复位特征，且摘要保留并注入 repair prompt。
- 日志：`experiments/v6d/logs/test_agent_mock.log`、`experiments/v6d/logs/test_equiv_v3.log`。

## 3. 0-Token 盲测与 case5 复核（提交 `fdf557d` 后执行）

| 用例 | exp_tag | 基线 | 最优 | 变化 | 深度 | 等价证据 | 耗时 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | ---: |
| hidden_sim_01 | v6d_local_blind | 296.058 / 71 | **294.196 / 71** | -0.63% | 持平 | PASS, VERIFIED-INDUCT | 27.01s |
| hidden_sim_02 | v6d_local_blind | 242.592 / 86 | **236.208 / 86** | -2.63% | 持平 | PASS, BOUNDED-6+SIM-AUTO | 10.52s |
| case5 | v6d_local_case5 | 76.342 / 51 | **61.978 / 50** | -18.82% | -1.96% | PASS, VERIFIED-INDUCT | 12.69s |

- **盲测 2/2 PASS**：hidden_sim_01 保持 294.196@71 PASS，hidden_sim_02 恢复 236.208@86 PASS（v6c 曾回落基线）。
- **case5 无退化**：保持 61.978@50，优于 v6a/v6b 的 63.042@51，与 v6c 的 61.978@50 持平。
- results.csv 行 `git_commit=fdf557d`。

## 4. Stage 2 预算估算（待确认后执行）

参照 `v5_core` 在相同 Stage 2 设计上的实际消耗：
- v5_core_pub：46,550 tokens / 14 calls
- v5_core_blind：12,331 tokens / 3 calls
- v5_core_var2 + var3（case6 + hidden_sim_01 各两次）：32,350 tokens / 11 calls
- v5_core 外部 9 例（`v5_core_ext_full` 报告合计）：约 59,165 tokens
- 合计约 150,396 tokens / 约 43 calls（23 个 case-run）。

v6d 将额外增加：`case6` / `hidden_sim_01` 的 2 路时序 Portfolio（每次 init 由 1 次调用变为 2 次）、以及满足条件的 +1 bonus round；预计 Stage 2 总量约 **19 万–26 万 tokens**（约 60–80 calls）。若按单用例默认 `max_tokens=30000` 的硬上限封顶，23 个 case-run 的极端上界约 69 万 tokens。建议批准软预算 **25 万 tokens**，并在运行脚本/手工分段时监控达到预算即停；任何真实 API 命令在收到确认前不执行。
