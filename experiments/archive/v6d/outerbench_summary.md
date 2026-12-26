# v6d 外部 9 例旁路泛化参考

运行方式：`--no-csv --equiv-tb auto --model deepseek-flash --exp-tag v6d_ext_full`，输出隔离在 `out_agent/v6d_ext_full/`，未写入 `experiments/results.csv`。

| 用例 | 基线 area/ltp | v5_core 接受/area/ltp/证据 | v6d 接受/area/ltp/证据 | v5 Token/耗时 | v6d Token/耗时 |
| :--- | :---: | :---: | :---: | ---: | ---: |
| ext_accu | 75.810 / 52 | PASS / 62.776 / 44 / VERIFIED-INDUCT | PASS / 61.978 / 46 / VERIFIED-INDUCT | 4,999 / 16.49s | 2,589 / 19.92s |
| ext_adder64 | 485.716 / 68 | PASS / 480.130 / 56 / VERIFIED-INDUCT | PASS / 479.066 / 56 / VERIFIED-INDUCT | 11,397 / 34.65s | 18,877 / 50.17s |
| ext_barrel | 44.688 / 3 | PASS / 40.964 / 3 / VERIFIED-SAT | PASS / 40.964 / 3 / VERIFIED-SAT | 3,686 / 9.89s | 3,172 / 15.13s |
| ext_div16 | 730.436 / 103 | FALLBACK / 730.436 / 103 / BASELINE | FALLBACK / 730.436 / 103 / BASELINE | 8,960 / 33.17s | 11,216 / 34.13s |
| ext_div8 | 363.356 / 31 | FALLBACK / 363.356 / 31 / BASELINE | FALLBACK / 363.356 / 31 / BASELINE | 6,850 / 25.96s | 12,869 / 62.54s |
| ext_fixed_sub | 612.066 / 30 | FALLBACK / 612.066 / 30 / BASELINE | PASS / 609.672 / 30 / VERIFIED-SAT | 8,636 / 34.06s | 18,083 / 89.51s |
| ext_fp_round | 88.046 / 11 | FALLBACK / 88.046 / 11 / BASELINE | FALLBACK / 88.046 / 11 / BASELINE | 2,482 / 10.04s | 2,392 / 15.32s |
| ext_lifo | 97.888 / 17 | PASS / 32.718 / 11 / SIM-AUTO | PASS / 34.580 / 13 / SIM-AUTO | 8,586 / 17.51s | 8,884 / 26.39s |
| ext_radix2_div | 238.602 / 80 | PASS / 227.962 / 70 / VERIFIED-INDUCT | PASS / 227.962 / 70 / VERIFIED-INDUCT | 3,569 / 24.12s | 3,378 / 40.33s |

| 汇总 | 接受 | 平均面积Δ | 平均深度Δ | 总Token | 总耗时 |
| :--- | :---: | ---: | ---: | ---: | ---: |
| v5_core | 5/9 | -10.86% | -8.98% | 59,165 | 205.89s |
| v6d | 6/9 | -10.83% | -7.25% | 81,460 | 353.44s |

- **结论**：v6d 外部接受率 **6/9**，高于 v5_core 的 **5/9**；新增接受的是 `ext_fixed_sub`（609.672@30，-0.39%，VERIFIED-SAT；v5_core 为回滚）。
- 负面/需保留：`ext_lifo` 两者都接受，但 v6d 为 `34.580@13`，不如 v5_core 的 `32.718@11`；`ext_accu` v6d 面积更低但深度 46 比 v5 的 44 高；v6d 外部总 Token 81,460（v5 59,165，+37.7%），总耗时 353.44s（v5 205.89s）。
- `ext_div16` / `ext_div8` / `ext_fp_round` 两者均安全回滚。

