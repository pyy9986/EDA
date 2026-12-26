# v6_core 终版验收报告（证据驱动拆件合入）

- 分支：`feat/v6-core`（基于 `exp/v6d-seq-stability` @ c4a44b4）
- 代码提交：`10b5b91 feat(v6_core): assemble winner stack with opt-in v6d sampling switches`
- 模型：`--model deepseek-flash`；thinking disabled、max_tokens=4096 护栏不变；官方综合评分与接受红线不变。
- 终版真实消耗：`v6_core_pub` 50,617 + `v6_core_blind` 12,190 + `run_demo` 冒烟 3,265 = **66,072 tokens**（估算约 5.5–6.5 万，实际约 6.61 万；远低于 25 万软预算）。
- CSV 行 `git_commit=10b5b91`（全部 v6_core 真实与本地行）；`run_demo` 不写 CSV（确认 demo 行数=0）。
- 默认开关：`--seq-portfolio`（`enable_seq_portfolio`）默认 False；`--bonus-round`（`allow_bonus_round`）默认 False；`llm_agent.py` 同步默认 False；组合 C/D 轻量 Portfolio 仍默认开启。

## 1. 公开 8 例逐例明细（v4e vs v5_core vs v6d vs v6_core）

| 用例 | 基线 area/ltp | v4e area/ltp | v5_core area/ltp | v6d area/ltp | v6_core area/ltp | v6_core Δarea | v6_core Δdepth | v6_core Token | v6_core 耗时 |
| :--- | :---: | :---: | :---: | :---: | :---: | ---: | ---: | ---: | ---: |
| case1 | 44.688 / 3 | 40.964 / 3 | 40.964 / 3 | 40.964 / 3 | 40.964 / 3 | -8.33% | +0.00% | 3,556 | 15.73s |
| case2 | 88.046 / 11 | 88.046 / 11 | 88.046 / 11 | 88.046 / 11 | 88.046 / 11 | +0.00% | +0.00% | 2,309 | 9.69s |
| case3 | 426.132 / 32 | 422.142 / 32 | 371.602 / 29 | 379.316 / 28 | 371.602 / 28 | -12.80% | -12.50% | 7,311 | 34.21s |
| case4 | 794.010 / 61 | 715.008 / 59 | 715.008 / 59 | 715.008 / 59 | 715.008 / 59 | -9.95% | -3.28% | 5,242 | 47.86s |
| case5 | 76.342 / 51 | 73.682 / 51 | 73.682 / 51 | 61.978 / 50 | 61.978 / 50 | -18.82% | -1.96% | 2,931 | 18.28s |
| case6 | 111.986 / 16 | 44.954 / 14 | 59.318 / 16 | 111.986 / 16 | 58.254 / 15 | -47.98% | -6.25% | 7,883 | 23.20s |
| case7 | 485.716 / 68 | 480.130 / 56 | 480.130 / 56 | 479.066 / 56 | 479.066 / 56 | -1.37% | -17.65% | 17,521 | 54.35s |
| case8 | 238.602 / 80 | 227.962 / 70 | 227.962 / 70 | 227.962 / 70 | 227.962 / 70 | -4.46% | -12.50% | 3,864 | 45.13s |

### 公开证据等级与升级

| 用例 | v4e | v5_core | v6d | v6_core | v6_core 相对 v5_core |
| :--- | :---: | :---: | :---: | :---: | :--- |
| case1 | 未记录 | VERIFIED-SAT | VERIFIED-SAT | VERIFIED-SAT | 不变 |
| case2 | 未记录 | BASELINE | BASELINE | BASELINE | 不变 |
| case3 | 未记录 | VERIFIED-SAT | VERIFIED-SAT | VERIFIED-SAT | 不变 |
| case4 | 未记录 | SIM-TB | VERIFIED-SAT | VERIFIED-SAT | 升级 SIM-TB→VERIFIED-SAT |
| case5 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |
| case6 | 未记录 | SIM-TB | BASELINE | SIM-TB | 不变 |
| case7 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |
| case8 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |

- 关键证据升级：**case4 `SIM-TB` → `VERIFIED-SAT`**（`formal-abc-sat` 无界证明）；case1/3 `VERIFIED-SAT`、case5/7/8 `VERIFIED-INDUCT` 保持；case2 回滚；case6 以 `SIM-TB` 接受。v4e 旧报告不含证据字段，按“未记录”保留。

### 公开 8 例汇总与三套代理口径

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | S_opt 宽上限 | S30 宽上限 | S30 Cohort |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v4e_hybrid_compact` | 7/8 | -11.02% | -5.74% | 65,727 | 254.14 | 46.30 | 18.45 | 34.00 | 15.38 | 15.21 |
| `v5_core_pub` | 7/8 | -10.90% | -5.35% | 46,550 | 238.01 | 51.80 | 19.54 | 34.18 | 15.39 | 17.89 |
| `v6d_full_pub` | 6/8 | -6.74% | -5.99% | 47,948 | 259.32 | 50.59 | 18.18 | 31.52 | 13.20 | 20.58 |
| `v6_core_pub` | 7/8 | -12.96% | -6.77% | 50,617 | 248.45 | 60.41 | 21.22 | 37.81 | 16.10 | 22.92 |

- v6_core 公开 **7/8 接受**（v6d 6/8），平均面积 **-12.96%**（v5_core -10.90%，v6d -6.74%），平均深度 **-6.77%**（v5 -5.35%，v6d -5.99%）；S_opt 60.41（v5 51.80）、S30 21.22（v5 19.54）、WideCap S30 16.10（v5 15.39）、Cohort 22.92（v5 17.89）四组均领先。
- 成本：公开 Token 50,617 vs v5 46,550（+8.74%）、vs v6d 47,948（+5.57%）；耗时 248.45s vs v5 238.01s（+4.39%）、vs v6d 259.32s（-4.19%）。
- 关键变化：case6 由 v6d 的回滚 `111.986@16` 恢复为接受 `58.254@15`（-47.98%，深度 -6.25%）；case4 为 `715.008@59`，证据由 `SIM-TB` 升级为 `VERIFIED-SAT`。

## 2. 自建盲测 2 例（v4e vs v5_core vs v6d vs v6_core）

| 用例 | 基线 area/ltp | v4e | v5_core | v6d | v6_core | v6_core Token/耗时 |
| :--- | :---: | :--- | :--- | :--- | :--- | ---: |
| hidden_sim_01 | 296.058 / 71 | FALLBACK 296.058@71 未记录 | FALLBACK 296.058@71 BASELINE | PASS 294.196@71 VERIFIED-INDUCT | PASS 291.270@71 VERIFIED-INDUCT | 8,490 / 52.86s |
| hidden_sim_02 | 242.592 / 86 | PASS 236.208@86 未记录 | PASS 236.208@86 BOUNDED-6+SIM-AUTO | PASS 236.208@86 BOUNDED-6+SIM-AUTO | PASS 236.208@86 BOUNDED-6+SIM-AUTO | 3,700 / 20.10s |

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | S_opt 宽上限 | S30 宽上限 | S30 Cohort |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v4e_blind_compact` | 1/2 | -1.31% | +0.00% | 16,416 | 59.40 | 20.38 | 11.21 | 17.37 | 8.28 | 12.04 |
| `v5_core_blind` | 1/2 | -1.31% | +0.00% | 12,331 | 69.67 | 20.89 | 11.27 | 17.88 | 8.39 | 13.41 |
| `v6d_full_blind` | 2/2 | -1.63% | +0.00% | 16,776 | 84.12 | 20.90 | 16.95 | 17.16 | 16.33 | 22.30 |
| `v6_core_blind` | 2/2 | -2.12% | +0.00% | 12,190 | 72.96 | 23.39 | 17.36 | 18.52 | 16.56 | 28.91 |

- 盲测 **2/2 接受**：hidden_sim_01 为 `291.270@71` **VERIFIED-INDUCT**（v5_core 回滚 296.058@71，v6d 为 294.196@71）；hidden_sim_02 为 `236.208@86` BOUNDED-6+SIM-AUTO。
- 盲测 Token 12,190（v5 12,331，-1.14%；v6d 16,776，-27.35%），耗时 72.96s（v5 69.67s，+4.72%；v6d 84.12s，-13.27%）。
- v6_core 盲测四组口径：S_opt 23.39（v5 20.89）、S30 17.36（v5 11.27）、WideCap S30 16.56（v5 8.39）、Cohort 28.91（v5 13.41）全部领先。

## 3. 0-Token 本地复核（v6_core_local / v6_core_local_blind）

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | S_opt 宽上限 | S30 宽上限 |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v6_core_local` | 6/8 | -6.04% | -4.42% | 0 | 160.34 | 47.08 | 17.58 | 31.01 | 12.95 |
| `v6_core_local_blind` | 2/2 | -1.63% | +0.00% | 0 | 52.79 | 24.21 | 17.50 | 20.48 | 16.88 |

- `v6_core_local` 逐例 PPA 与 `v6c_local_pub` 完全一致（6/8 接受，平均 -6.04% / -4.42%）；v6_core 的两个默认关闭开关不改变 0-Token 底座。
- `v6_core_local_blind` 2/2 PASS：hidden_sim_01 `294.196@71` VERIFIED-INDUCT、hidden_sim_02 `236.208@86` BOUNDED-6+SIM-AUTO；与 v6d_local_blind 逐例 PPA 完全一致。

## 4. `v6a → v6b → v6c → v6d → v6_core` 演进消融总表

| 阶段 | 模型 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | 改动与保留理由 |
| :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `v5_core_local` | local | 6/8 | -3.92% | -4.18% | 0 | 170.48 | 40.58 | 16.31 | v5_core 本地底座（v6 前） |
| `v6a_local_pub` | local | 6/8 | -5.96% | -3.24% | 0 | 136.07 | 45.12 | 17.20 | v6a：非 taint 直通、双种子+local_near_best、升级 rescue、deepsyn 默认关 |
| `v6b_local_pub` | local | 6/8 | -5.96% | -3.24% | 0 | 116.34 | 45.21 | 17.21 | v6b：L1b-ABC FRAIG-SAT 组合无界证明（含显式 x 守卫），SMTBMC 默认关 |
| `v6c_local_pub` | local | 6/8 | -6.04% | -4.42% | 0 | 118.49 | 47.25 | 17.61 | v6c：0.5:0.3 PPA 权重护栏、假污点修复、RTLIL 算术 v2、simple-bal 时序预通道修复 |
| `v6d_full_pub` | deepseek-flash | 6/8 | -6.74% | -5.99% | 47,948 | 259.32 | 50.59 | 18.18 | v6d：叠加 B1 诊断与 B2 时序 Portfolio/+1 奖励轮（默认开启） |
| `v6_core_local` | local | 6/8 | -6.04% | -4.42% | 0 | 160.34 | 47.08 | 17.58 | v6_core：整合赢家；B2 两个采样开关默认关闭 |
| `v6_core_pub` | deepseek-flash | 7/8 | -12.96% | -6.77% | 50,617 | 248.45 | 60.41 | 21.22 | v6_core 终版：B2 默认关，保留 B1 零额外成本修复 |

盲测演进：

| 阶段 | 模型 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | 说明 |
| :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `v5_core_blind` | deepseek-flash | 1/2 | -1.31% | +0.00% | 12,331 | 69.67 | 20.89 | 11.27 | v5_core 盲测底座 |
| `v6d_full_blind` | deepseek-flash | 2/2 | -1.63% | +0.00% | 16,776 | 84.12 | 20.90 | 16.95 | v6d：B2 开启 |
| `v6_core_local_blind` | local | 2/2 | -1.63% | +0.00% | 0 | 52.79 | 24.21 | 17.50 | v6_core 0-Token 本地盲测 |
| `v6_core_blind` | deepseek-flash | 2/2 | -2.12% | +0.00% | 12,190 | 72.96 | 23.39 | 17.36 | v6_core 终版：B2 默认关 |

保留/关闭结论：
- **保留 v6a**（默认）：非 taint 直通、双种子 + `local_near_best` 透传、`xsafe-deepsyn` 默认关闭、升级 `rescue_near_best_with_abc`；v6a_local_pub 0-Token S_opt 45.12 高于 v5_core_local 40.58，且是后续盲测与近最优恢复底座。
- **保留 v6b**（默认）：`yosys-abc` FRAIG-SAT 组合无界证明（gold/opt 显式 `'x` 双重守卫），`--smt-bmc` 默认关闭；将 case4 证据从 SIM-TB 提升为 VERIFIED-SAT，v6b_local_pub S_opt 45.21 高于 v6a 45.12。
- **保留 v6c**（默认）：0.5:0.3 PPA 权重护栏、假污点修复、RTLIL 算术 v2、`xsafe-simple-bal` 时序预通道修复；v6c_local_pub S_opt 47.25 高于 v6b 45.21，隐藏本地盲测由 1/2→2/2。
- **保留 v6d-B1**（默认，零额外 API 成本）：L2 分档 VCD 诊断、`build_repair_prompt` 700 字符摘要保留、仅 `depth_fix` 极简关键路径提示；降低错误修复定位成本并改善验证可解释性。
- **默认关闭 v6d-B2**（保留 `--seq-portfolio` / `--bonus-round` 开关与全部代码以便消融复现）：v6d_full_pub 6/8、平均面积 -6.74%、S_opt 50.59，低于 v5_core；case6 主跑回滚；方差虽从 27.15pp 降到 7.13pp 但均值变差。v6_core 关闭后公开 7/8、平均面积 -12.96%、S_opt 60.41（较 v6d 提升显著），同时盲测仍 2/2（hidden_sim_01 `291.270@71`）。

## 5. 官方入口 `run_demo.py` 冒烟

- 命令：`python run_demo.py --case case1 --model deepseek-flash --outdir out_agent/v6_core_demo_case1`
- 结果：通过；case1 面积 44.688→40.964（-8.33%），ltp 3→3，等价验证 PASS，证据 VERIFIED-SAT，Token 3,265；日志确认引擎为 v6_core（`llm_agent.py` 默认 `enable_seq_portfolio=False`, `allow_bonus_round=False`）。
- 未污染主台账：results.csv 中 demo 相关行数 = 0；报告与输出在 `out_agent/v6_core_demo_case1/`。

## 6. 结论

v6_core 达到验收目标：公开 7/8、平均面积 -12.96%、平均深度 -6.77%、盲测 2/2、四组代理口径均超过 v4e / v5_core / v6d；全部 v6_core 真实运行可追溯到 `10b5b91`，真实消耗 66,072 tokens。**建议经人工复核后合入 main**；本次不自行合并，等待用户确认。

