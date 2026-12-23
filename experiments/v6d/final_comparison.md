# v6d 终局集成对比报告（真实 deepseek-flash 消融）

- 分支：`exp/v6d-seq-stability`；全部真实运行代码提交：`2fa7db2`（1-line 700 字符 equiv 摘要修复提交）。
- 模型锁定：`--model deepseek-flash`；thinking disabled、max_tokens=4096 护栏未改动；官方综合评分与接受红线未改动。
- 真实 API 消耗：Phase 2A `119,185` + 外部 9 例 `81,460` = **`200,645` tokens**（软预算 250,000，未超预算）。
- 三套代理口径：Original 16/8、WideCap 60/20、Cohort Min-Max（显式三组同 cohort 逐例反归一化；均非官方私有评分）。

## 1. 公开 8 例逐例明细（`v4e_hybrid_compact` vs `v5_core_pub` vs `v6d_full_pub`）

| 用例 | 基线 area/ltp | v4e area/ltp | v5_core area/ltp | v6d area/ltp | v6d Δarea | v6d Δdepth | v6d Token | v6d 耗时 |
| :--- | :---: | :---: | :---: | :---: | ---: | ---: | ---: | ---: |
| case1 | 44.688 / 3 | 40.964 / 3 | 40.964 / 3 | 40.964 / 3 | -8.33% | +0.00% | 7,289 | 18.87s |
| case2 | 88.046 / 11 | 88.046 / 11 | 88.046 / 11 | 88.046 / 11 | +0.00% | +0.00% | 2,314 | 8.98s |
| case3 | 426.132 / 32 | 422.142 / 32 | 371.602 / 29 | 379.316 / 28 | -10.99% | -12.50% | 5,319 | 30.45s |
| case4 | 794.010 / 61 | 715.008 / 59 | 715.008 / 59 | 715.008 / 59 | -9.95% | -3.28% | 4,751 | 65.64s |
| case5 | 76.342 / 51 | 73.682 / 51 | 73.682 / 51 | 61.978 / 50 | -18.82% | -1.96% | 2,936 | 23.11s |
| case6 | 111.986 / 16 | 44.954 / 14 | 59.318 / 16 | 111.986 / 16 | +0.00% | +0.00% | 13,283 | 29.75s |
| case7 | 485.716 / 68 | 480.130 / 56 | 480.130 / 56 | 479.066 / 56 | -1.37% | -17.65% | 8,198 | 38.27s |
| case8 | 238.602 / 80 | 227.962 / 70 | 227.962 / 70 | 227.962 / 70 | -4.46% | -12.50% | 3,858 | 44.25s |

验证证据等级（v4e 旧报告没有证据等级列，按“未记录”保留，不臆造）：

| 用例 | v4e_hybrid_compact | v5_core_pub | v6d_full_pub | 变化 |
| :--- | :---: | :---: | :---: | :--- |
| case1 | 未记录 | VERIFIED-SAT | VERIFIED-SAT | 不变 |
| case2 | 未记录 | BASELINE | BASELINE | 不变 |
| case3 | 未记录 | VERIFIED-SAT | VERIFIED-SAT | 不变 |
| case4 | 未记录 | SIM-TB | VERIFIED-SAT | 升级 |
| case5 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |
| case6 | 未记录 | SIM-TB | BASELINE | 退化为基线回滚 |
| case7 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |
| case8 | 未记录 | VERIFIED-INDUCT | VERIFIED-INDUCT | 不变 |

- 证据变化：`case4` 由 `SIM-TB` 升级为 `VERIFIED-SAT`；`case1/3/5/7/8` 等级保持；`case2` 双方回滚；`case6` v5 以 `SIM-TB` 接受而 v6d 为 `BASELINE` 回滚。

### 公开 8 例汇总与三套代理口径

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | S_opt 宽上限 | S30 宽上限 | S30 Cohort |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v4e_hybrid_compact` | 7/8 | -11.02% | -5.74% | 65,727 | 254.14 | 46.30 | 18.45 | 34.00 | 15.38 | 15.02 |
| `v5_core_pub` | 7/8 | -10.90% | -5.35% | 46,550 | 238.01 | 51.80 | 19.54 | 34.18 | 15.39 | 17.52 |
| `v6d_full_pub` | 6/8 | -6.74% | -5.99% | 47,948 | 259.32 | 50.59 | 18.18 | 31.52 | 13.20 | 20.78 |

- 诚实解读：v6d 相对 v5_core 公开接受数 **7/8→6/8**、平均面积 **-10.90%→-6.74%**（变差）、平均深度 **-5.35%→-5.99%**（略好）；S_opt 原始 **51.80→50.59**（-1.21）、S30 原始 **19.54→18.18**、WideCap S30 **15.39→13.20** 均下降；只有 Cohort Min-Max **17.52→20.78** 上升（该口径奖励 depth/相对排序）。
- 亮点：case5 61.978@50（相对 v5 73.682@51 明显更好）、case7 479.066@56、case3 深度 29→28（但面积 371.602→379.316 变差）。
- 负面：case6 主跑从 v5 的接受 59.318@16 退化为 v6d 的回滚 111.986@16；case1 的 LLM 补丁首次提取失败，额外多耗 Token；v6d 公开总 Token 47,948（v5 46,550，+3.0%）。

## 2. 自建盲测 2 例（`v4e_blind_compact` vs `v5_core_blind` vs `v6d_full_blind`）

| 用例 | 基线 area/ltp | v4e area/ltp/证据 | v5 area/ltp/证据 | v6d area/ltp/证据 | v6d Token/耗时 |
| :--- | :---: | :---: | :---: | :---: | ---: |
| hidden_sim_01 | 296.058 / 71 | FALLBACK / 296.058 / 71 / 未记录 | FALLBACK / 296.058 / 71 / BASELINE | PASS / 294.196 / 71 / VERIFIED-INDUCT | 13,100 / 63.18s |
| hidden_sim_02 | 242.592 / 86 | PASS / 236.208 / 86 / 未记录 | PASS / 236.208 / 86 / BOUNDED-6+SIM-AUTO | PASS / 236.208 / 86 / BOUNDED-6+SIM-AUTO | 3,676 / 20.94s |

| 实验 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时(s) | S_opt 原始 | S30 原始 | S_opt 宽上限 | S30 宽上限 | S30 Cohort |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `v4e_blind_compact` | 1/2 | -1.31% | +0.00% | 16,416 | 59.40 | 20.38 | 11.21 | 17.37 | 8.28 | 12.04 |
| `v5_core_blind` | 1/2 | -1.31% | +0.00% | 12,331 | 69.67 | 20.89 | 11.27 | 17.88 | 8.39 | 13.41 |
| `v6d_full_blind` | 2/2 | -1.63% | +0.00% | 16,776 | 84.12 | 20.90 | 16.95 | 17.16 | 16.33 | 27.00 |

- 盲测 **2/2 接受**（v5_core_blind 1/2、v4e 1/2）；hidden_sim_01 由回滚提升为 294.196@71 VERIFIED-INDUCT，hidden_sim_02 保持 236.208@86 BOUNDED-6+SIM-AUTO。
- 自建盲测 S30 原始 11.27→16.95，S30 宽上限 8.39→16.33，Cohort S30 13.41→27.00；但 v6d 盲测总 Token 16,776（v5 12,331，+36.0%）、耗时 84.12s（v5 69.67s），成本上升真实保留。

## 3. case6 与 hidden_sim_01 的 n=3 方差对照（样本标准差 n-1）

| 用例 | 版本 | n | 接受 | 面积Δ均值 | 面积Δ样本std | 深度Δ均值 | 深度Δ样本std |
| :--- | :--- | :---: | :---: | ---: | ---: | ---: | ---: |
| case6 | v5_core | 3 | 1/3 | -15.68% | 27.15pp | +0.00% | 0.00pp |
| case6 | v6d | 3 | 1/3 | -4.12% | 7.13pp | -2.08% | 3.61pp |
| hidden_sim_01 | v5_core | 3 | 0/3 | +0.00% | 0.00pp | +0.00% | 0.00pp |
| hidden_sim_01 | v6d | 3 | 3/3 | -0.63% | 0.00pp | +0.00% | 0.00pp |

各次原始明细：

| 用例 | 版本 | 运行 tag | area | ltp | Δarea | Δdepth | 接受 | 证据 | Token | 耗时 |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | :---: | :--- | ---: | ---: |
| case6 | v5_core | `v5_core_pub` | 59.318 | 16 | -47.03% | +0.00% | PASS | SIM-TB | 8,208 | 15.38s |
| case6 | v5_core | `v5_core_var2` | 111.986 | 16 | +0.00% | +0.00% | BASE | BASELINE | 8,878 | 17.02s |
| case6 | v5_core | `v5_core_var3` | 111.986 | 16 | +0.00% | +0.00% | BASE | BASELINE | 7,499 | 18.40s |
| case6 | v6d | `v6d_full_pub` | 111.986 | 16 | +0.00% | +0.00% | BASE | BASELINE | 13,283 | 29.75s |
| case6 | v6d | `v6d_var2` | 98.154 | 15 | -12.35% | -6.25% | PASS | VERIFIED-INDUCT | 12,948 | 30.66s |
| case6 | v6d | `v6d_var3` | 111.986 | 16 | +0.00% | +0.00% | BASE | BASELINE | 15,469 | 40.53s |
| hidden_sim_01 | v5_core | `v5_core_blind` | 296.058 | 71 | +0.00% | +0.00% | BASE | BASELINE | 8,400 | 38.46s |
| hidden_sim_01 | v5_core | `v5_core_var2` | 296.058 | 71 | +0.00% | +0.00% | BASE | BASELINE | 7,754 | 29.59s |
| hidden_sim_01 | v5_core | `v5_core_var3` | 296.058 | 71 | +0.00% | +0.00% | BASE | BASELINE | 8,219 | 38.15s |
| hidden_sim_01 | v6d | `v6d_full_blind` | 294.196 | 71 | -0.63% | +0.00% | PASS | VERIFIED-INDUCT | 13,100 | 63.18s |
| hidden_sim_01 | v6d | `v6d_var2` | 294.196 | 71 | -0.63% | +0.00% | PASS | VERIFIED-INDUCT | 13,077 | 65.95s |
| hidden_sim_01 | v6d | `v6d_var3` | 294.196 | 71 | -0.63% | +0.00% | PASS | VERIFIED-INDUCT | 12,967 | 51.62s |

- **case6**：v5_core 接受 1/3、面积Δ均值 -15.68% ± 27.15pp；v6d 接受 1/3、面积Δ均值 -4.12% ± 7.13pp。
- **hidden_sim_01**：v5_core 接受 0/3、面积Δ均值 +0.00% ± 0.00pp；v6d 接受 3/3、面积Δ均值 -0.63% ± 0.00pp。
- 方差结论：case6 标准差从 27.15pp 降到约 7.13pp（方差显著收窄，但主跑/均值仍变差，接受数仍为 1/3；var3 的 bonus round 仅得到 near_best 后安全回滚）；hidden_sim_01 从 v5 的 0/3 接受（全为基线回滚）变为 v6d 3/3 接受（均 294.196@71、-0.63%、VERIFIED-INDUCT，面积标准差均为 0.00pp）。

## 4. 外部 9 例旁路对照（`--no-csv`，不写入 results.csv）

| 用例 | v5_core 接受/area/ltp/证据 | v6d 接受/area/ltp/证据 | v6d Token/耗时 |
| :--- | :---: | :---: | ---: |
| ext_accu | PASS / 62.776 / 44 / VERIFIED-INDUCT | PASS / 61.978 / 46 / VERIFIED-INDUCT | 2,589 / 19.92s |
| ext_adder64 | PASS / 480.130 / 56 / VERIFIED-INDUCT | PASS / 479.066 / 56 / VERIFIED-INDUCT | 18,877 / 50.17s |
| ext_barrel | PASS / 40.964 / 3 / VERIFIED-SAT | PASS / 40.964 / 3 / VERIFIED-SAT | 3,172 / 15.13s |
| ext_div16 | FALLBACK / 730.436 / 103 / BASELINE | FALLBACK / 730.436 / 103 / BASELINE | 11,216 / 34.13s |
| ext_div8 | FALLBACK / 363.356 / 31 / BASELINE | FALLBACK / 363.356 / 31 / BASELINE | 12,869 / 62.54s |
| ext_fixed_sub | FALLBACK / 612.066 / 30 / BASELINE | PASS / 609.672 / 30 / VERIFIED-SAT | 18,083 / 89.51s |
| ext_fp_round | FALLBACK / 88.046 / 11 / BASELINE | FALLBACK / 88.046 / 11 / BASELINE | 2,392 / 15.32s |
| ext_lifo | PASS / 32.718 / 11 / SIM-AUTO | PASS / 34.580 / 13 / SIM-AUTO | 8,884 / 26.39s |
| ext_radix2_div | PASS / 227.962 / 70 / VERIFIED-INDUCT | PASS / 227.962 / 70 / VERIFIED-INDUCT | 3,378 / 40.33s |

| 汇总 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时 |
| :--- | :---: | ---: | ---: | ---: | ---: |
| v5_core | 5/9 | -10.86% | -8.98% | 59,165 | 205.89s |
| v6d | 6/9 | -10.83% | -7.25% | 81,460 | 353.44s |

- 外部泛化参考：v6d **6/9** 接受率高于 v5_core **5/9**；新增接受 `ext_fixed_sub`（609.672@30，-0.39%，VERIFIED-SAT）；但 `ext_lifo` 虽然两者都接受，v6d 34.580@13 不如 v5 32.718@11；v6d 外部 Token 81,460 vs 59,165（+37.7%）。详见 `experiments/v6d/outerbench_summary.md`。

## 5. 工程建议（诚实结论）

**不建议现在将 v6d 全量直接合入 main；建议保留 `exp/v6d-seq-stability` 分支，先修复时序 Portfolio/奖励轮在公开 case6 上的回退与公开集均值下降，再决定是否合入。**

理由：v6d 在盲测 2/2、外部 6/9、hidden_sim_01 3/3 与 case6 方差收窄上有真实收益，但公开主消融从 v5_core 的 7/8 接受降到 6/8，平均面积改善从 -10.90% 降到 -6.74%，Original S_opt 51.80→50.59、S30 19.54→18.18、WideCap S30 15.39→13.20 均低于 v5_core；只有 Cohort Min-Max 17.52→20.78 上升。把 case6 的 59.318@16 退回 111.986@16 视为阻塞项，不能选择性挑盲测/外测亮点而忽略公开集回归。

### 交付文件
- [final_comparison.md](final_comparison.md) / [final_comparison.json](final_comparison.json)
- [outerbench_summary.md](outerbench_summary.md) / [outerbench_summary.json](outerbench_summary.json)
- [Stage 1 报告](stage1_report.md)

