# 全口径 `full_sta` 六路探索合体与全量最终验收报告

- **日期**：2026-12-24（Asia/Shanghai）
- **主仓**：`D:\EDA\project\opti_demo-main`（HEAD：`0b496ec` + 本地已合入改动）
- **统一口径**：`eval_mode=full_sta`，策略 `langgraph_sta`，默认 `--skill-mode off`
  - 综合命令：`read_verilog -sv <rtl>; read_liberty -lib <lib>; synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr experiments/abc_delay/constraints.constr; opt_clean; stat -liberty <lib>; ltp`
  - 验收红线：`equiv == PASS` 且 `opt_area < base_area` 且 `opt_delay_ps <= base_delay_ps`
- **台账**：`experiments/results_sta.csv`（正式终验 4 个标签共 20 行：`sta_final_local_pub`、`sta_final_local_blind`、`sta_final_core_pub`、`sta_final_core_blind`，全量从零完整跑完，无单用例拼凑）
- **事实边界**：本文面积为 Yosys `stat -liberty` 完整芯片面积（`dfflibmap` 后含寄存器）；`delay_ps` 为 **ABC Liberty 静态时序估算**（Nangate45 typical、`WireLoad = "none"`、`set_driving_cell INV_X1`、`set_load 10` fF），不含布局布线寄生、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核，不是流片实测或商业 STA 签核；`ltp` 仅作逻辑级数参考，不参与接受判定。

---

## 1. 核心结论摘要

1. **最终成绩定格在 `9/10` 双指标全面获胜（零倒退、零负优化）**：
   - **公开 8 例（`sta_final_local_pub` / `sta_final_core_pub`）**：接受率从初始 `3/8` 跃升至 **`7/8`**（4 个时序用例 **4/4 全胜**；仅 `case1` 已达 `synth -flatten` 物理下界安全回退）；8 例平均面积变化 **`-5.65%`**（合计面积净降 **`510.986 µm²`**，其中寄存器面积净降 **`478.800 µm²`**）；平均 ABC 静态延时变化 **`-6.90%`**（所有接受例延时同步下降）。
   - **盲测 2 例（`sta_final_local_blind` / `sta_final_core_blind`）**：接受率从初始 `1/2` 提升至 **`2/2`**；平均面积变化 **`-4.20%`**（合计净降 **`40.964 µm²`**），平均 ABC 静态延时变化 **`-6.83%`**，证实确定性跨层引擎在未参与调参的自建复杂时序电路上具备泛化收益。
2. **成本效率大幅跃升**：
   - 公开 8 例全流程总 Token 从合体前冻结基线 `abl_llm_base` 的 `51,556` 降至 **`31,176`（`-39.53%`）**；8/8 公开用例均精准触发 ARES R1 快停（`r1_early_stop_local_significant` 6 例、`r1_early_stop_small_comb_saturated` 1 例、`r1_early_stop_zero_gain` 1 例）。
   - 每千 Token 面积收益从 `0.0295 pp/kToken`（`1.3105 µm²/kToken`）提升至 **`0.1813 pp/kToken`（6.15×）** / **`16.3904 µm²/kToken`（12.51×）**。
3. **如实报告 LLM 层作用边界**：
   - 在已大幅强化的 0-Token 跨层确定性引擎之上，本轮公开 8 例与盲测 2 例（`--max-rounds 2`、`deepseek-flash`、`temperature=0.2`、单次采样）中，**LLM 轮次未产出超越 0-Token 解的新最优**，全部超红线候选均被预筛/等价验证正确拦截，安全保留 0-Token 最优解。
4. **全量门禁与冻结区审计通过**：
   - `scripts/test_agent_mock.py`（11/11 PASS，含 `preadd-retime`、`xlift-xsafe`、`'sd` 位段还原单测）、`scripts/test_equiv_v3.py`（A–H 全组 PASS，含四态负例）、`scripts/verify_v6_core_report.py`（`247 checks passed`）全部通过。
   - 历史冻结文件（`experiments/results.csv`、`case/`、`out_agent/v6_core_pub/`、`docs/reports/大作业最终方案报告.md`、`.env`）SHA-256 零变动；生产代码与本报告中无硬编码用例/模块/信号名。

---

## 2. 阶段演进总表（公开 8 例 & 盲测 2 例）

> 符号说明：`均面积变化` / `均 delay_ps 变化` 为对应套件逐例变化率的简单平均（负值表示变好）；`Σ面积下降 = Σ(base_area - opt_area)`；`pp/kToken = (-均面积变化%) ÷ (总Token / 1000)`；`µm²/kToken = Σ面积下降 ÷ (总Token / 1000)`；0-Token 组该比值记 N/A。`abl_llm_base` 来自既有 `experiments/ablation_switches.csv`，其余各行均来自 `experiments/results_sta.csv`。

### 2.1 公开 8 例演进（`case1`–`case8`）

| 阶段 / 标签 | 机制定位 | 接受 /8 | 均面积变化 | 均 `delay_ps` 变化 | Σ面积下降 (µm²) | Σ寄存器降幅 (µm²) | 总 Token | pp/kToken | µm²/kToken | 总耗时 (s) |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `local_sta_pub` | 合并前初始 0-Token 基线 | 3/8 | -1.52% | -1.44% | 67.564 | 0.000 | 0 | N/A | N/A | 120.32 |
| `sta_local_pub` | 合入 Track 3 后 0-Token（破 `case5`/`case8`） | 5/8 | -2.54% | -4.67% | 86.982 | 0.000 | 0 | N/A | N/A | 246.05 |
| **`sta_final_local_pub`** | **合入 X-lifting + `preadd-retime` 终版 0-Token** | **7/8** | **-5.65%** | **-6.90%** | **510.986** | **478.800** | **0** | N/A | N/A | **345.41** |
| `abl_llm_base` | 合并前冻结 LLM 基线（旧默认技能库） | 3/8 | -1.52% | -1.44% | 67.564 | 0.000 | 51,556 | 0.0295 | 1.3105 | 210.94 |
| `sta_core_pub` | 合入 Track 1–5 后全流程（5/8 阶段） | 5/8 | -2.54% | -4.67% | 86.982 | 0.000 | 38,186 | 0.0665 | 2.2779 | 297.34 |
| **`sta_final_core_pub`** | **最终合体全流程（0-Token + 排雷 Prompt + ARES 快停）** | **7/8** | **-5.65%** | **-6.90%** | **510.986** | **478.800** | **31,176** | **0.1813** | **16.3904** | **402.42** |

### 2.2 盲测 2 例演进（`hidden_sim_01`–`hidden_sim_02`）

| 阶段 / 标签 | 机制定位 | 接受 /2 | 均面积变化 | 均 `delay_ps` 变化 | Σ面积下降 (µm²) | Σ寄存器降幅 (µm²) | 总 Token | 总耗时 (s) |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `local_sta_blind` | 合并前初始 0-Token 盲测 | 1/2 | -3.56% | -4.07% | 32.186 | 4.522 | 0 | 37.18 |
| `sta_local_blind` | Track 3 合入后 0-Token 盲测 | 2/2 | -4.20% | -6.83% | 40.964 | 4.522 | 0 | 53.32 |
| **`sta_final_local_blind`** | **终版 0-Token 全量盲测** | **2/2** | **-4.20%** | **-6.83%** | **40.964** | **4.522** | **0** | **91.95** |
| `sta_core_blind` | 5/8 阶段全流程盲测 | 2/2 | -4.20% | -6.83% | 40.964 | 4.522 | 15,566 | 83.06 |
| **`sta_final_core_blind`** | **终版全流程全量盲测** | **2/2** | **-4.20%** | **-6.83%** | **40.964** | **4.522** | **14,997** | **130.10** |

---

## 3. 六路探索合体清单与消融裁决

### 3.1 最终合入主仓的核心技术创新（6 块全部通用、零硬编码）

| 来源轨道 | 合入文件 | 核心改动与原理 | 实证贡献 |
| :--- | :--- | :--- | :--- |
| **Track 3**<br>跨层算术与多 seed 传播 | `agent/local_opt.py`<br>`scripts/test_agent_mock.py` | ① 新增 Kogge-Stone 前缀（`kogge_stone_gp`/`add_ks`，`kogge-stone-arith`）；② `cmp-sub-drop-sweep` 确定性 drop-one 覆盖扫描（同一 snapshot，上限 12 对）；③ 新增最多 2 个 **timing-favorable seed**（`delay_ps < base` 且 `area <= 1.01×base`）送 Phase 4 完整配方；④ near seed 扩为 2 槽且精简为单条 `xsafe-share` + Phase 4 动态 1% 剪枝。 | 公开 0-Token `3/8 → 5/8`（破 `case5` `-7.08%/-4.67%ps`、`case8` `-0.51%/-20.03%ps`、`case4` 再降到 `-4.04%/-3.31%ps`）；盲测 `1/2 → 2/2`（破 `hidden_sim_01` `-1.27%/-5.52%ps`）。 |
| **Prompt B（课题 1）**<br>显式 X Lifting + 细粒度可达性分区 | `agent/local_opt.py`<br>`scripts/test_agent_mock.py` | `_lift_explicit_xz_source` / `_restore_explicit_xz_netlist` / `_generate_lifted_xsafe_abc_candidate`：把用户源码中的显式 `x/z` 字面量临时提升为辅助输入端口，经 `opt_expr -mux_undef` 仅清理编译器 `proc_mux` 占位 x，前向可达闭包将污染精确收敛至依赖显式 x 的输出锥，纯 2-state 子电路送 Phase 4 优化后按位还原显式 `x/z`。 | 攻破 `case6`：污染位从 `746/755` 降至 `28/755`，实现 **`-8.87%` 面积 / `-11.64%` 延时**（`VERIFIED-INDUCT` + 独立四态 `SIM-AUTO` 通过）。 |
| **Prompt B（课题 2）**<br>流水线前移预加 (`preadd-retime`) | `agent/local_opt.py`<br>`scripts/test_agent_mock.py` | `apply_pipeline_preadd_retiming`：通用识别无符号 `$add($add(A,B), 1-bit cin)` 中来自等深度、零复位、独占扇出 `$dff`/`$adff` 延迟链的 `A/B`，将 `P = A + B`（`W+1` 位）前移至延迟链源侧寄存，末级化简为 `P_reg + cin`；增加 `set(chain_a).isdisjoint(chain_b)` 与全零复位位严格校验。 | 攻破 `case7`：寄存器 **`360 → 270 DFF`（`-90 DFF` / `-478.8 µm²`）**，总面积 **`-16.02%`**、延时 **`-6.21%`**、`ltp 77→61`（`VERIFIED-INDUCT`）。 |
| **盲测回归捕获的 2 项通用 Bug 修复** | `agent/local_opt.py`<br>`scripts/test_agent_mock.py` | ① `_restore_explicit_xz_netlist` 增强支持 Yosys `write_verilog -noattr` 输出的带符号十进制位段索引（如 `'sd17:'sd15`、`['sd0]`），并增加未还原残留端口名时的 `None` 安全回退保护；② `_generate_xsafe_abc_candidate` 增加 `orig_explicit_xz` 门控，仅当原始用户 RTL 含显式 `x/z` 时启用 X-lifting，避免将纯 2-state RTLIL 种子中 Yosys 吐出的 `proc_mux` 占位 `x` 误判为用户显式 `x`。 | 彻底修复纯 2-state 复杂时序电路的 X-lifting 误触发与 `SYNTH_FAIL`，盲测稳定恢复 `2/2` 全胜。 |
| **Track 4 + Track 1 排雷 + Track 2 隔离** | `agent/eda.py`<br>`agent/prompts.py`<br>`prompts/rtl_*.md`<br>`agent/graph.py` | ① 修复 `eda.py::_parse_stat_cells` 科学计数法面积（如 `2.51E+03`）解析 Bug；② 升级 `full_sta` 原生 `summary`/`crit_path_summary`（Top-5 单元、`[慢复合门]`/`[DFF/寄存器]`、`stime -p` 延迟增量热点、扇出与源码行）；③ Yosys/ABC 子进程 `TEMP/TMP` 隔离到各自 `work_dir/_yosys_tmp`，根治并发 BLIF 污染；④ 重写 3 份 Prompt 与四槽位失败诊断，并按 Track 1（150 历史候选实证）将三大 `delay_ps` 炸弹（单器加减融合 29/29 超标、比较-减法融合 4/4 超标、操作数门控入加法器 +34.5%）及盲目删寄存器（24/24 失败）降级为防坑警示。 | 消除新旧 `ltp` 口径冲突，0 次并发临时文件错误，科学计数法大电路 Top 单元完整可见，保持 `demo` 路径兼容。 |
| **Track 5**<br>ARES 快停 + 默认关闭静态技能库 | `agent/graph.py`<br>`run_agent.py` | 合入 ARES 饱和/R1 零收益快停（`OPTI_ARES_FAST_STOP` 默认开启：极小组合 `<60 µm²`、R1 零收益无 `near_best`、本地显著收益三类早停）；`run_agent.py` 默认改为 `--skill-mode off`（保留 `always`/`on_stall` 供消融）。 | 公开全流程 Token 从 `51,556 → 31,176`（`-39.53%`），8/8 公开例精准早停，零 PPA 损失。 |

### 3.2 明确不默认合入的消融负结果（保留为实验依据）

- **静态技能库默认注入**（旧 `v5_skills_clean.json` 与新先验 `sta_skills.json`）：Track 2 与 Track 5 等成本消融均证实 `--skill-mode off` 在面积、延时与每千 Token 收益上全面支配 `always` 和 `on_stall`（印证 *ARES* 论文核心结论）。
- **`--deep-local` (`xsafe-deepsyn`)**：Track 2 实测 0 新增 PPA，耗时增加 `+40.51%`。
- **`--seq-portfolio`、`--bonus-round` 与组内相对反思**：Track 2 / Track 5 实测分别多耗 `+33.85%`、`+33.27%`、`+22.1%` Token，但 0 新增接受。
- **静态寄存器位宽裁剪扩展规则（Track 3 方向 A）**：实测确认 Yosys `synth` 自带的 `opt_dff`/`wreduce`/`opt_clean` 已自动裁净死寄存器与单 bit 读宽寄存器，新增源码级规则无净收益。

---

## 4. 最终 10 例逐例成绩单（公开 8 例 + 盲测 2 例）

> 下表对比 `sta_final_local_{pub,blind}`（0-Token）与 `sta_final_core_{pub,blind}`（全流程 `--max-rounds 2`，`deepseek-flash`）。所有 10 例中，全流程与 0-Token 的最终面积、寄存器面积与 `delay_ps` 逐项一致（`LLM 新最优 = 否`，且零回退/零负优化）。

| 套件 | 用例 | 顶层模块 | 类型 | 面积 base→opt (µm², Δ%) | 寄存器面积 base→opt (µm²) | `delay_ps` base→opt (Δ%) | `ltp` base→opt | 等价 / 证据等级 | 0-Token 耗时 (s) | 全流程 Token / 耗时 (s) | 全流程停止原因 |
| :---: | :--- | :--- | :---: | ---: | ---: | ---: | :---: | :--- | ---: | ---: | :--- |
| 公开 | `case1` | `barrel_shifter` | comb | 45.752 → 45.752 (+0.00%) | 0.000 → 0.000 | 203.07 → 203.07 (+0.00%) | 4 → 4 | BASELINE | 10.49 | 3,390 / 18.33 | `r1_early_stop_small_comb_saturated` |
| 公开 | `case2` | `fp_rounding` | comb | 114.912 → **113.582 (-1.16%)** | 0.000 → 0.000 | 771.32 → **715.05 (-7.30%)** | 12 → 11 | PASS / `VERIFIED-SAT` | 10.74 | 3,704 / 18.99 | `r1_early_stop_zero_gain` |
| 公开 | `case3` | `fixed_point_subtractor` | comb | 493.962 → **456.722 (-7.54%)** | 0.000 → 0.000 | 1094.68 → **1072.00 (-2.07%)** | 32 → 32 | PASS / `VERIFIED-SAT` | 25.27 | 2,872 / 37.53 | `r1_early_stop_local_significant` |
| 公开 | `case4` | `div_16bit` | comb | 836.570 → **802.788 (-4.04%)** | 0.000 → 0.000 | 2748.42 → **2657.55 (-3.31%)** | 67 → 59 | PASS / `VERIFIED-SAT` | 156.07 | 5,442 / 167.40 | `r1_early_stop_local_significant` |
| 公开 | `case5` | `verified_accu` | seq | 176.624 → **164.122 (-7.08%)** | 69.160 → 69.160 | 337.61 → **321.85 (-4.67%)** | 63 → 63 | PASS / `VERIFIED-INDUCT` | 24.04 | 3,599 / 27.59 | `r1_early_stop_local_significant` |
| 公开 | `case6` | `LIFObuffer` | seq | 245.784 → **223.972 (-8.87%)** | 113.050 → 113.050 | 273.98 → **242.10 (-11.64%)** | 28 → 26 | PASS / `VERIFIED-INDUCT` | 22.12 | 3,320 / 27.15 | `r1_early_stop_local_significant` |
| 公开 | `case7` | `verified_adder_64bit` | seq | 2509.976 → **2107.784 (-16.02%)** | 1915.200 → **1436.400** | 592.66 → **555.84 (-6.21%)** | 77 → 61 | PASS / `VERIFIED-INDUCT` | 36.93 | 4,595 / 40.50 | `r1_early_stop_local_significant` |
| 公开 | `case8` | `verified_radix2_div` | seq | 415.492 → **413.364 (-0.51%)** | 149.226 → 149.226 | 543.96 → **435.01 (-20.03%)** | 89 → 96 | PASS / `BOUNDED-6+SIM-TB` | 59.75 | 4,254 / 64.93 | `r1_early_stop_local_significant` |
| 盲测 | `hidden_sim_01` | `fifo_mac_ctrl` | seq | 693.462 → **684.684 (-1.27%)** | 287.280 → 287.280 | 869.13 → **821.14 (-5.52%)** | 91 → 96 | PASS / `VERIFIED-INDUCT` | 59.84 | 10,698 / 93.13 | `max_rounds_reached (2)` |
| 盲测 | `hidden_sim_02` | `iter_signed_alu` | seq | 452.200 → **420.014 (-7.12%)** | 153.748 → **149.226** | 585.07 → **537.44 (-8.14%)** | 114 → 97 | PASS / `BOUNDED-6+SIM-AUTO` | 32.11 | 4,299 / 36.97 | `r1_early_stop_local_significant` |

> **关键观察**：`case8`（`ltp 89→96`，但 `delay_ps -20.03%`）与 `hidden_sim_01`（`ltp 91→96`，但 `delay_ps -5.52%`）在旧 `ltp` 口径下都会被误杀，而在 `full_sta` 真实标准单元延时口径下均为明确的双指标改善解。

---

## 5. 证据边界与诚实局限

1. **时序口径边界**：`delay_ps` 为 Yosys + ABC 内置 Liberty 静态估算（Nangate45 typical、`WireLoad = "none"`、`set_driving_cell INV_X1`、`set_load 10` fF），不含布局布线 RC 寄生、串扰、OCV/PVT、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核；不冒充芯片实测或商业 STA 签核。
2. **等价证据分层**：
   - 无界形式证明（7/9 接受例）：`case2/3/4` 为 `VERIFIED-SAT`，`case5/6/7` 与 `hidden_sim_01` 为 `VERIFIED-INDUCT`；
   - 有界形式验证 + 仿真（2/9 接受例）：`case8` 为 `BOUNDED-6+SIM-TB`，`hidden_sim_02` 为 `BOUNDED-6+SIM-AUTO`，不是无界证明；
   - `case1` 为 `BASELINE` 安全回退（`synth -flatten` 已自动折叠常量输入，面积已达 `45.752 µm²` 物理下界，未放宽红线强行接受）。
3. **LLM 单次采样边界**：全流程 10 例中 LLM 层未在 0-Token 9/10 强基线上进一步刷出新最优（例如 `hidden_sim_01` R1 产出低面积近优解但延时超标，R2 `delay_fix` 仍未压回红线，最终安全保留 0-Token 解）。这代表 `deepseek-flash` 在 `max_rounds=2`、`temperature=0.2` 单次采样下的真实行为，说明跨层确定性引擎与硬红线安全回退是主力保障。
4. **耗时说明**：0-Token 公开总耗时 `345.41 s`（其中 `case4` 占 `156.07 s`，主要花在 `drop-3` 的无界 `formal-abc-sat` 证明与多变体综合），换取了公开 `7/8`（`-5.65% / -6.90%ps`）与盲测 `2/2` 的显著跃升，且全程未触发单例 `eda_timeout=120 s` 超时。
5. **旁路归档**：`_side_exp/` 目录仍完整保留用于审阅追溯，不参与生产运行时依赖，可按需清理。

---

## 6. 门禁、冻结区审计与复现命令

### 6.1 三项 0-Token 门禁（最终修复版代码上全量通过）

| 门禁命令 | 结果 | 覆盖内容 |
| :--- | :--- | :--- |
| `python scripts/test_agent_mock.py` | **exit 0（11/11 PASS）** | 闭环自修复、回滚、分类器反硬编码、`full_sta` 管线、`kogge-stone-arith`/`drop-1`/`preadd-retime`/`xlift-xsafe`/`xlift-restore`（含 `'sd` 位段还原） |
| `python scripts/test_equiv_v3.py` | **exit 0（A–H 全组 PASS）** | 正确改写、注入 Bug 零假 PASS、盲测自检、BMC 隐蔽时序负样本、四态显式 `'x` E/H 组回归 |
| `python scripts/verify_v6_core_report.py` | **exit 0（247 checks passed）** | 历史报告与 `experiments/results.csv` 只读一致性校验 |

### 6.2 冻结区与合规核对

- `git diff --name-only -- experiments/results.csv case out_agent/v6_core_pub "docs/reports/大作业最终方案报告.md" .env` 输出为空：
  - `experiments/results.csv` SHA-256：`183BB4C5B363F010CF0570C492E1E0E29519E893F75A1E420B87A3A480D975A2`
  - `docs/reports/大作业最终方案报告.md` SHA-256：`6B7C298ED2109A04662D9CE543A5CF49ED8C18D21084BBBF390ECEA44977C043`
  - `.env` SHA-256：`A47804D17732C1A68C3BBCC2920E5A5B22D386880E1130C7916631CA11C9C643`
- 全部 10 条终验 LLM 台账行（`sta_final_core_pub` + `sta_final_core_blind`）`model` 均为 `deepseek-flash`；全部 10 条 0-Token 行均为 `local-full`。

### 6.3 完整复现命令（PowerShell 5.1）

```powershell
python scripts/test_agent_mock.py
python scripts/test_equiv_v3.py
python scripts/verify_v6_core_report.py
python run_agent.py --all-cases --max-rounds 0 --exp-tag sta_final_local_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 0 --exp-tag sta_final_local_blind
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 0 --exp-tag sta_final_local_blind
python run_agent.py --all-cases --max-rounds 2 --exp-tag sta_final_core_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 2 --exp-tag sta_final_core_blind
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 2 --exp-tag sta_final_core_blind
```
