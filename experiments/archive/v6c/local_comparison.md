# v6c 本地消融对比：v5_core_local / v6a / v6b / v6c

分支：`exp/v6c-rtlil-arith-v2`（基于已验证 `exp/v6b-abc-formal` @ `725ebf7`；代码提交 `bd743b6` + `883c02b`）

## 1. 公共 8 例逐例对比（面积 µm² / ltp / 证据）

| 用例 | 基线 | v5_core_local | v6a_local_pub | v6b_local_pub | v6c_local_pub | v6c 面积/深度变化 | v6c 耗时 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | ---: |
| case1 | 44.688 / 3 | 40.964 / 3 / VERIFIED-SAT | 40.964 / 3 / VERIFIED-SAT | 40.964 / 3 / VERIFIED-SAT | 40.964 / 3 / VERIFIED-SAT | -8.33% / +0.00% | 10.09s |
| case2 | 88.046 / 11 | 88.046 / 11 / BASELINE | 88.046 / 11 / BASELINE | 88.046 / 11 / BASELINE | 88.046 / 11 / BASELINE | +0.00% / +0.00% | 5.48s |
| case3 | 426.132 / 32 | 409.108 / 32 / VERIFIED-SAT | 409.108 / 32 / VERIFIED-SAT | 409.108 / 32 / VERIFIED-SAT | 402.990 / 32 / VERIFIED-SAT | -5.43% / +0.00% | 12.08s |
| case4 | 794.010 / 61 | 715.008 / 59 / SIM-TB | 715.008 / 59 / SIM-TB | 715.008 / 59 / VERIFIED-SAT | 715.008 / 59 / VERIFIED-SAT | -9.95% / -3.28% | 33.98s |
| case5 | 76.342 / 51 | 73.682 / 51 / VERIFIED-INDUCT | 63.042 / 51 / VERIFIED-INDUCT | 63.042 / 51 / VERIFIED-INDUCT | 61.978 / 50 / VERIFIED-INDUCT | -18.82% / -1.96% | 11.10s |
| case6 | 111.986 / 16 | 111.986 / 16 / BASELINE | 111.986 / 16 / BASELINE | 111.986 / 16 / BASELINE | 111.986 / 16 / BASELINE | +0.00% / +0.00% | 1.26s |
| case7 | 485.716 / 68 | 480.130 / 56 / VERIFIED-INDUCT | 480.130 / 56 / VERIFIED-INDUCT | 480.130 / 56 / VERIFIED-INDUCT | 479.066 / 56 / VERIFIED-INDUCT | -1.37% / -17.65% | 18.99s |
| case8 | 238.602 / 80 | 227.962 / 70 / VERIFIED-INDUCT | 222.376 / 76 / VERIFIED-INDUCT | 222.376 / 76 / VERIFIED-INDUCT | 227.962 / 70 / VERIFIED-INDUCT | -4.46% / -12.50% | 25.51s |

## 2. 三套代理口径 S_opt / S30（scripts/v5_ablation_analysis.py 风格）

- Original Proxy：area 16% / depth 8% 目标，token 30k、runtime 300s，正收益基线 a=0.35，拒绝仍计原始 S_opt。
- WideCap：area 60% / depth 20% 目标，accepted=0 置零，其余同口径。
- Cohort Min-Max：同一四组 cohort 内逐例 min-max 反归一化四维后加权，失败用例计 0；仅在显式 cohort 内比较，不宣称官方口径。

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt原始 | S30原始 | S_opt宽上限 | S30宽上限 | S30 cohort |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v5_core_local` | 6/8 | -3.92% | -4.18% | 0 | 170.48 | 40.58 | 16.31 | 28.83 | 12.53 | 12.48 |
| `v6a_local_pub` | 6/8 | -5.96% | -3.24% | 0 | 136.07 | 45.12 | 17.20 | 29.26 | 12.61 | 15.38 |
| `v6b_local_pub` | 6/8 | -5.96% | -3.24% | 0 | 116.34 | 45.21 | 17.21 | 29.34 | 12.63 | 15.32 |
| `v6c_local_pub` | 6/8 | -6.04% | -4.42% | 0 | 118.49 | 47.25 | 17.61 | 31.18 | 12.99 | 19.66 |

重点用例逐例代理分（Original Proxy / WideCap）：

| 用例 | 版本 | 面积/ltp | S_opt原始 | S30原始 | S_opt宽上限 | S30宽上限 |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: |
| case5 | `v5_core_local` | 73.682 / 51 | 30.48 | 16.44 | 22.50 | 14.89 |
| case5 | `v6a_local_pub` | 63.042 / 51 | 69.60 | 24.07 | 34.12 | 17.15 |
| case5 | `v6b_local_pub` | 63.042 / 51 | 69.61 | 24.07 | 34.12 | 17.15 |
| case5 | `v6c_local_pub` | 61.978 / 50 | 76.98 | 25.51 | 38.25 | 17.96 |
| case7 | `v5_core_local` | 480.130 / 56 | 52.99 | 20.83 | 46.83 | 19.63 |
| case7 | `v6a_local_pub` | 480.130 / 56 | 53.17 | 20.87 | 47.01 | 19.67 |
| case7 | `v6b_local_pub` | 480.130 / 56 | 53.18 | 20.87 | 47.02 | 19.67 |
| case7 | `v6c_local_pub` | 479.066 / 56 | 53.65 | 20.96 | 46.98 | 19.66 |
| case8 | `v5_core_local` | 227.962 / 70 | 63.18 | 22.82 | 41.71 | 18.63 |
| case8 | `v6a_local_pub` | 222.376 / 76 | 59.12 | 22.03 | 32.29 | 16.80 |
| case8 | `v6b_local_pub` | 222.376 / 76 | 59.03 | 22.01 | 32.20 | 16.78 |
| case8 | `v6c_local_pub` | 227.962 / 70 | 63.09 | 22.80 | 41.62 | 18.62 |

## 3. 重点变化

- **case5**：v6a `63.042@51` → v6c `61.978@50`（面积 -18.82%，深度 -1.96%）；证据 `VERIFIED-INDUCT`，通过 `xsafe-dc2-bal-rw__near`。加权护栏与 `_DROP_UNDEFINED` 流程下，ABC 直接配方产生更优的 61.978@50 并被接受。
- **case7**：v6a `480.130@56` → v6c `479.066@56`（面积 -1.37%）；carry-fuse-bk 产生 405.118@71 候选，面积下降 16.6% 但 ltp 超过基线 68，被安全记录为 near seed 并跳过接受；后续 ABC `xsafe-level-aig` / `xsafe-dc2-bal-rw` 最终接受 `479.066@56`（VERIFIED-INDUCT）。
- **case8**：v6a `222.376@76`（-6.80% / -5.00%） → v6c `227.962@70`；加权护栏拒绝“面积更低但深度回退到 76”的 222.376@76，保留 227.962@70（面积 -4.46%，深度 -12.50%，VERIFIED-INDUCT）。
- **hidden_sim_01**：v6a 本地盲测 `296.058@71` FALLBACK → v6c `294.196@71` PASS / VERIFIED-INDUCT（面积 -0.63%）。fake-taint 修复后直接 ABC 与 RTLIL 规则可在完整 2-state 网络上工作，最终由 `sklansky-arith` 接受（294.196@71）；耗时 10.52s → 22.86s。
- **hidden_sim_02**：v6a `236.208@86` PASS → v6c `242.592@86` FALLBACK；说明：`opt_expr -mux_undef/opt_merge` 直接 ABC 流程使原 xsafe-simple-bal 候选从 236.208@86 变为 236.208@88（depth 超基线 2），按接受红线安全回滚，未放宽。

## 4. 离线救活：case7 R1 near_best 405.650@71

- 输入：`work_agent/v5_core_pub/case7/r1_fix0_cand.v`（405.650µm² / ltp 71，面积相对基线 -16.5%，深度超基线 +3，原始 near_best 缓存上下文 best=480.130@56、base=485.716@68）。
- `rescue_near_best_with_abc` 结果：**未救活（返回 None）**；未产生同时满足 `equiv PASS && area<480.130 && depth<=68` 的候选，因此没有放宽权重护栏或接受红线。

| 救活变体 | 面积 | ltp | 是否满足深度<=68 |
| :--- | ---: | ---: | :---: |
| bk-all12 | 405.384 | 71 | NO |
| bk-widest | 405.384 | 71 | NO |
| xsafe-abc-D1 | 405.118 | 71 | NO |
| xsafe-dc2-bal-rw | 403.256 | 74 | NO |
| xsafe-depth-bal-rw | 400.330 | 74 | NO |
| xsafe-level-aig | 402.192 | 74 | NO |
| xsafe-resyn2rs | 401.926 | 74 | NO |

结论：ABC 五组配方（含直接运行后的新 netlist）与词级 selective Brent-Kung（widest/all12）均无法把该 near_best 的 16/18-bit 分段进位链压到 68 以内；最佳深度仍为 71，未用不可靠结果替换当前 best。

## 5. 回归与溯源

- `python scripts/test_agent_mock.py`：10/10 PASS（含新增 PPA 权重护栏、假污点修复、carry-in fusion / Brent-Kung / abs-diff-add share 单测）。
- `python scripts/test_equiv_v3.py`：A/B/C/D/E/F/G 全组 PASS（宽算术 case4 正样本 PASS+VERIFIED-SAT via formal-abc-sat 0.66s；负样本 FAIL via formal-abc-sat）。
- 0-Token 运行 `v6c_local_pub` / `v6c_local_blind` 均记录 `git_commit=883c02b`；代码先提交再跑 results.csv（先 `bd743b6` 功能提交，再 `883c02b` 修复提交）。

