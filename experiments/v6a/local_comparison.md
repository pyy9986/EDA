# v6a 0-Token 本地消融对比报告

分支：`exp/v6a-local-rescue-fast`（基于 `main` @ `92bb45d`）

## 1. 公共 8 例：v6a_local_pub vs v5_core_local

| 用例 | 基线面积 | 基线ltp | v5面积 | v5ltp | v5接受 | v5证据 | v5耗时(s) | v6a面积 | v6altp | v6a接受 | v6a证据 | v6a耗时(s) | 耗时变化(s) |
| :--- | ---: | ---: | ---: | ---: | :---: | :---: | ---: | ---: | ---: | :---: | :---: | ---: | ---: |
| case1 | 44.688 | 3 | 40.964 | 3 | PASS | VERIFIED-SAT | 9.32 | 40.964 | 3 | PASS | VERIFIED-SAT | 9.59 | +0.27 |
| case2 | 88.046 | 11 | 88.046 | 11 | FALLBACK | BASELINE | 8.90 | 88.046 | 11 | FALLBACK | BASELINE | 5.30 | -3.60 |
| case3 | 426.132 | 32 | 409.108 | 32 | PASS | VERIFIED-SAT | 22.74 | 409.108 | 32 | PASS | VERIFIED-SAT | 10.50 | -12.24 |
| case4 | 794.010 | 61 | 715.008 | 59 | PASS | SIM-TB | 75.55 | 715.008 | 59 | PASS | SIM-TB | 58.43 | -17.12 |
| case5 | 76.342 | 51 | 73.682 | 51 | PASS | VERIFIED-INDUCT | 11.91 | 63.042 | 51 | PASS | VERIFIED-INDUCT | 12.05 | +0.14 |
| case6 | 111.986 | 16 | 111.986 | 16 | FALLBACK | BASELINE | 1.06 | 111.986 | 16 | FALLBACK | BASELINE | 1.19 | +0.13 |
| case7 | 485.716 | 68 | 480.130 | 56 | PASS | VERIFIED-INDUCT | 18.16 | 480.130 | 56 | PASS | VERIFIED-INDUCT | 12.66 | -5.50 |
| case8 | 238.602 | 80 | 227.962 | 70 | PASS | VERIFIED-INDUCT | 22.84 | 222.376 | 76 | PASS | VERIFIED-INDUCT | 26.35 | +3.51 |

### 汇总

| 指标 | v5_core_local | v6a_local_pub | 变化 |
| :--- | ---: | ---: | ---: |
| 接受数 | 6/8 | 6/8 | +0 |
| 总 Token | 0 | 0 | +0 |
| 总耗时 (s) | 170.48 | 136.07 | -34.41 (-20.18%) |
| 平均面积变化 | -3.92% | -5.96% | -2.04 pp |
| 平均深度变化 | -4.18% | -3.24% | +0.94 pp |

逐例最终配方路径（仅列 PASS NEW BEST）：

- case1: v5=['src-const-mux-spec'] → v6a=['src-const-mux-spec']
- case2: v5=['(none)'] → v6a=['(none)']
- case3: v5=['xsafe-level-aig', 'xsafe-dc2-bal-rw', 'xsafe-depth-bal-rw'] → v6a=['xsafe-level-aig', 'xsafe-dc2-bal-rw', 'xsafe-depth-bal-rw']
- case4: v5=['hybrid-cmp-sub', 'xsafe-dc2-bal-rw'] → v6a=['hybrid-cmp-sub', 'xsafe-dc2-bal-rw']
- case5: v5=['xsafe-share'] → v6a=['xsafe-share', 'xsafe-level-aig__near', 'xsafe-resyn2rs__near']
- case6: v5=['(none)'] → v6a=['(none)']
- case7: v5=['xsafe-dc2-bal-rw'] → v6a=['xsafe-level-aig', 'xsafe-dc2-bal-rw']
- case8: v5=['src-cond-negate', 'xsafe-share'] → v6a=['src-cond-negate', 'xsafe-share', 'xsafe-share__baseline']

## 2. 盲测 2 例（0-Token）

| 用例 | 基线面积/ltp | v5a_local_blind 面积/ltp/证据/耗时/Token | v6a_local_blind 面积/ltp/证据/耗时/Token | v5_core_blind（含LLM，参考）面积/ltp/证据/耗时/Token |
| :--- | :---: | :--- | :--- | :--- |
| hidden_sim_01 | 296.058 / 71 | 296.058 / 71 / BASELINE / 19.46s / 0 tok (FALLBACK) | 296.058 / 71 / BASELINE / 10.52s / 0 tok (FALLBACK) | 296.058 / 71 / BASELINE / 38.46s / 8400 tok (FALLBACK) |
| hidden_sim_02 | 242.592 / 86 | 236.208 / 86 / PASS / 26.26s / 0 tok (PASS) | 236.208 / 86 / BOUNDED-6+SIM-AUTO / 10.79s / 0 tok (PASS) | 236.208 / 86 / BOUNDED-6+SIM-AUTO / 31.21s / 3931 tok (PASS) |

## 3. case5 / case8 / hidden_sim_01 重点变化

- **case5**：v5 `73.682µm² @ ltp 51` → v6a `63.042µm² @ ltp 51`（面积 -17.42%）。Phase 1 的 `src-gate-acc` 近解（64.904@54，未做等价验证）被保留为 near seed；Phase 4 仅用 4 条快速压深配方，由 `xsafe-level-aig__near` 压到 63.840@48（PASS, VERIFIED-INDUCT），再由 `xsafe-resyn2rs__near` 到 63.042@51（PASS）。两者均满足 `area<base_area && depth<=base_depth` 后验等价，最终证据 VERIFIED-INDUCT。
- **case8**：v5 `227.962µm² @ ltp 70` → v6a `222.376µm² @ ltp 76`（面积 -6.80%，深度 -5.00%）。`src-cond-negate` 小收益后 Phase 4 仍以 baseline 为第二 seed，`xsafe-share__baseline` 得到 222.376@76 并 PASS（VERIFIED-INDUCT）；面积优于 v5 的 227.962@70，但深度略高于 v5 的 70（仍 <= 基线 80）。
- **hidden_sim_01**：v6a 本地仍安全回滚基线 `296.058µm² @ ltp 71`；耗时 10.52s，较 v5a 本地盲测的 19.46s 降低 8.94s，较含 LLM 的 v5_core_blind（38.46s / 8400 Token）降低 27.94s。该例是 tainted 时序电路（72 tainted bits），所有 ABC 配方仍走四态隔离；本版没有候选同时满足面积下降和深度<=71，故按红线回滚。

## 4. rescue_near_best_with_abc 离线回归（0 Token）

| 用例/输入 | 基线 面积/ltp | near 面积/ltp | 结果 | 配方 | 面积/ltp | 等价 | 耗时(s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | ---: |
| case5 | 76.342/51 | 64.904/54 | RESCUED | xsafe-level-aig | 63.84 / 48 | PASS | 1.89 |
| case8 | 238.602/80 | 227.696/91 | NOT_RESCUED | — | — / — | — | 8.77 |
| case8_near_window | 238.602/80 | 229.026/73 | NOT_RESCUED | — | — / — | — | 8.74 |
| hidden_sim_01 | 296.058/71 | 287.014/74 | NOT_RESCUED | — | — / — | — | 7.51 |
| hidden_sim_01_var3_r2 | 296.058/71 | 275.842/74 | NOT_RESCUED | — | — / — | — | 7.53 |

说明：case5 的 near 解（v5_core_local `local_src-gate-acc`，64.904@54）由升级后的 `xsafe-level-aig` 在 1.89s 内救活为 63.840@48（PASS, VERIFIED-INDUCT）；`xsafe-abc-D1` 先试但仅到 64.638@54（深度仍超 51，按红线不进入等价）。case8 的两个候选（227.696@91 及 229.026@73）在 5 个配方下均未同时满足 area<238.602 且 ltp<=80（最好 ltp 仍为 82，或面积超基线）。hidden_sim_01 的 v5_core_blind round-1 near（287.014@74）中，`xsafe-abc-D1` 已把 ltp 压到 70（<=71），但面积 311.486>296.058，按接受红线安全拒绝；其余配方 ltp 仍 >71。v5_core_var3 round-2 near（275.842@74）亦未救活（各配方 ltp 76–81），因此没有放宽红线。

## 5. 四条红线与专项验证

- 未改动 `agent/eda.py::synthesize_and_profile`（官方 Yosys 评分口径保持原样）；未调用任何真实 LLM API，所有运行 total_tokens=0。
- 接受条件仍为 `equiv==PASS && area<base_area && depth<=base_depth`；另外在 `_eval_and_accept` 显式增加 `area<base_area` 的基线面积护栏。
- 反硬编码：五个受保护 agent 文件（local_opt/classifier/prompts/experience/graph）通过禁用标识符正则审计；新增代码全部为通用电路级描述。
- 四态路径：tainted 的 case2/case3/case6/hidden_sim_01 仍调用 `partition_2state_subcircuit`（专项探针确认 partition_calls>0）；untainted 的 case5/case7/case8/hidden_sim_02 所有配方均直接原位运行（partition_calls=0）；含显式 `'x` 的合成电路候选通过四态等价检查。
- 回归：`python scripts/test_agent_mock.py` 10/10 PASS；`python scripts/test_equiv_v3.py` A/B/C/D/E 全组 PASS（日志见 `experiments/v6a/logs/`）。

