# Step 3 消融实验报告：Prompt 精简、双向跨层回灌与 ARES 门控预算重分配

- **生成时间**：2026-12-25
- **基准代码**：`d05dee2` + Step 1/2/3 优化（统一 `full_sta` 评测口径：`synth -flatten; dfflibmap; abc -constr; stat -liberty`；`Nangate45 typical`，`INV_X1 / 10 fF / WireLoad=none`）
- **真实 API 模型**：全部 LLM 实验锁定 **`deepseek-flash`**（严守课程预算；Step 3 全套 Exp-4 + Exp-3 + Exp-2 合计 `123,947` Token）
- **独立台账**：[`experiments/ablation_step3_llm.csv`](ablation_step3_llm.csv)（40 行；未触碰冻结文件 `experiments/results.csv`、`experiments/results_sta.csv`、`case/`、`out_agent/v6_core_pub/`）
- **对应论文依据**：
  - **Exp-4** ← *Dr. RTL (ICCAD'26)* + *REFORGE (DATE'27)*（精简去重 Prompt vs 冗余约束 vs 裸 Prompt）
  - **Exp-3** ← *Bottleneck Co-Opt*（单向 LLM vs 双向 `LLM → Mini Cross-Layer Rescue` 跨层回灌）
  - **Exp-2** ← *ARES (ASP-DAC'27)*（0-Token 代理预筛跳过门控 + 难例 Best-of-3 预算重分配）

---

## 0. Step 1 → Step 2 → Step 3 全链路演进总览

| 阶段 / 配置 | 套件 | 接受率 | 平均面积变化 | 平均延时变化 (`delay_ps`) | 总面积降幅 (µm²) | LLM 调用 / 总 Token | 端到端耗时 (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 旧版基线 `sta_final_core_pub` (`results_sta.csv`) | 公开 8 例 | 7/8 | -5.65% | -6.90% | 510.986 (-10.56%) | 8 / 31,176 | 402.4 |
| 旧版基线 `sta_final_core_blind` (`results_sta.csv`) | 盲测 2 例 | 2/2 | -4.20% | -6.83% | 40.964 (-3.58%) | 3 / 14,997 | 130.1 |
| **旧版基线 `sta_final_core` 合计** | **全量 10 例** | **9/10** | **-5.36%** | **-6.89%** | **551.950 (-9.22%)** | **11 / 46,173** | **532.5** |
| Step 2 `loo_full_v2`（0-Token 本地） | 全量 10 例 | 9/10 | -5.15% | -7.74% | 544.502 (-9.10%) | 0 / 0 | 174.2 |
| Step 3 `s3_local_v2_tuned`（0-Token + Exp-1 反哺） | 公开 8 例 | 7/8 | **-5.67%** | **-7.42%** | **514.178 (-10.63%)** | 0 / 0 | **143.8** |
| Step 3 `s3_local_v2_tuned`（0-Token，微调 `timing` 剪枝前） | 全量 10 例 | 9/10 | -5.15% | -8.15% | 545.034 (-9.11%) | 0 / 0 | 184.7 |
| **Step 3 `s3_exp2_ares_bon3`（ARES 门控 + Best-of-3）** | **公开 8 例** | **7/8** | **-5.67%** | **-7.42%** | **514.178 (-10.63%)** | **6 / 20,527 (-34.2%)** | **185.7 (2.17×)** |
| **Step 3 `s3_exp2_ares_bon3`（ARES 门控 + Best-of-3）** | **盲测 2 例** | **2/2** | **-3.09%** | **-11.86%** | **31.122 (-2.72%)** | **3 / 13,012 (-13.2%)** | **78.0 (1.67×)** |
| **Step 3 `s3_exp2_ares_bon3` 合计** | **全量 10 例** | **9/10** | **-5.16%** | **-8.31%** | **545.300 (-9.11%)** | **9 / 33,539 (-27.4%)** | **263.7 (2.02×)** |

> **关键发现与诚实说明**：
> 1. **公开 8 例全面超越旧版**：`s3_local_v2_tuned` 仅用 **0 Token、143.8s（提速 2.80×）** 就在公开 8 例上全面超越旧版 LLM 方案 `sta_final_core_pub`（面积 `-5.67%` vs `-5.65%`、延时 `-7.42%` vs `-6.90%`、总降面积 `514.178` vs `510.986 µm²`）。其中 `case4` 凭借 Exp-1 反哺的 **`baseline` 免剪枝**策略刷新历史纪录至 **`-4.10% 面积 / -7.36% 延时`**（`xsafe-gates-mfs__baseline`），`case7` 刷新至 **`-16.13% 面积 / -6.26% 延时`**（`preadd-retime + xsafe-gates-mfs`）。
> 2. **盲测 2 例的 Pareto 偏移说明**：`s3_exp2_ares_bon3` 在全量 10 例上耗时减半（`532.5s → 263.7s`，**2.02×**）、总 Token 下降 **27.4%**、平均延时额外改善 **+1.42 个百分点**（`-6.89% → -8.31%`），总面积降幅略低于旧版 `6.65 µm²`（`545.300` vs `551.950 µm²`），原因完全来自 `hidden_sim_02` 在加权排序（`0.5×Δarea + 0.3×Δdelay`）下自动选择了更高综合收益的 **`-4.88% 面积 / -16.63% 延时`**（旧版为 `-7.12% 面积 / -8.14% 延时`），属于显式多目标权衡而非能力退化。
> 3. **盲测 `hidden_sim_01` 两次刷新纪录**：
>    - 0-Token 侧：将 Phase-4 `timing` 辅助种子剪枝比由 `1.01` 放宽至 `1.04` 后，`sklansky-arith + xsafe-gates-mfs` 命中 **`-1.30% 面积 / -7.10% 延时 / ltp 91→83`**（`VERIFIED-INDUCT`）；
>    - LLM + 跨层回灌侧：在 `Exp-4` 与 `Exp-3` 中，LLM 改写经 **Mini Cross-Layer Rescue** 分别救活至 **`-3.30% 面积 / -0.86% 延时`**（`kogge-stone-arith`，`VERIFIED-INDUCT`）与 **`-2.19% 面积 / -0.07% 延时`**（`xsafe-resyn2rs`），面积降幅达到纯本地的 **2.54×**。

---

## 1. Exp-4：Prompt 精简去重 vs 旧冗余 vs Bare Prompt 消融

**实验设置**：关闭本地优化（`local_mode=none`），在 4 个代表性算例（`case2`、`case5`、`case8`、`hidden_sim_01`）上运行 1 轮 `deepseek-flash`（`max_rounds=1, max_repairs=1`，开启 `OPTI_MINI_RESCUE=1`），对比：
- `s3_exp4_verbose`：`OPTI_COMPACT_PROMPT=0`（原始多段重复注入反面案例的 Prompt）
- `s3_exp4_compact`：`OPTI_COMPACT_PROMPT=1`（去重后的精简诊断 Prompt）
- `s3_exp4_bare`：`OPTI_BARE_PROMPT=1`（剥离静态诊断与硬性编码护栏的最小 Prompt）

### 1.1 汇总对比

| 配置 | 调用次数 | 输入 `prompt_tokens` | 输出 `completion_tokens` | 总 `total_tokens` | 相对 `verbose` 输入节省 | 相对 `verbose` 总 Token 变化 | `EQUIV_FAIL` 次数 | `near_best` 命中 | 最终接受 | 总耗时 (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `s3_exp4_verbose` | 4 | 11,677 | 3,715 | 15,392 | 基线 | 基线 | 0 | 2 (`case5`, `hidden_sim_01`) | 0/4 | 43.8 |
| **`s3_exp4_compact`** | **4** | **9,350** | **3,721** | **13,071** | **-19.93%** | **-15.08%** | **0** | **1 (`case5` -5.9%)** | **0/4** | **31.2 (-28.8%)** |
| `s3_exp4_bare` | 5 | 9,096 | 4,707 | 13,803 | -22.10% | -10.32%（反高于 `compact` +5.6%） | **1 (`case8`)** | 1 (`hidden_sim_01` -3.3%) | **1/4**（救活） | 41.1 |

### 1.2 逐例详情

| 算例 | `verbose` (in / out / tot, 结果) | `compact` (in / out / tot, 结果) | `bare` (in / out / tot, 结果) |
| :--- | :--- | :--- | :--- |
| `case2` | 2,209 / 725 / 2,934（area 117.040 跳过） | **1,868** / 721 / **2,589**（-15.4% 输入） | 1,494 / 867 / 2,361（area 117.040 跳过） |
| `case5` | 2,599 / 615 / 3,214（`near_best` -2.9%, 345.80ps） | **1,997** / 652 / **2,649**（**`near_best` -5.9%**, 367.69ps） | 1,519 / 640 / 2,159（area 177.156 未降面积） |
| `case8` | 3,249 / 1,068 / 4,317（area 426.132 跳过） | **2,557** / 1,003 / **3,560**（-21.3% 输入） | **3,846 / 1,957 / 5,803**（**`EQUIV_FAIL` 触发修复返工!**） |
| `hidden_sim_01` | 3,620 / 1,307 / 4,927（`near_best` -7.6%, 1006.74ps） | **2,928** / 1,345 / **4,273**（-19.1% 输入） | 2,237 / 1,243 / 3,480（**`kogge-stone-arith` 救活至 -3.30% / -0.86%!**） |

### 1.3 结论（呼应 Dr. RTL + REFORGE）
1. **精简去重收益明确**：`compact` 在保持输出长度一致（`3,721` vs `3,715`）且 **0 等价性破坏**的前提下，将单次输入 Token 稳定削减 **19.93%**（总 Token **-15.08%**，总耗时 **-28.8%**），并在 `case5` 上生成了比 `verbose` 更优的减面积候选（`-5.9%` vs `-2.9%`）。
2. **裸 Prompt 存在等价性返工风险**：`bare` 虽在首轮输入更短，但在复杂时序 FSM（`case8`）上因缺失显式宽度/复位/等价约束而触发 `EQUIV_FAIL` 并消耗额外修复轮，导致单例飙升至 `5,803` Token，4 例总消耗（`13,803`）反而高于 `compact`（`13,071`）；且在 `case5` 上失去结构诊断后未能产生任何减面积候选。
3. **意外正向发现**：`bare` 在 `hidden_sim_01` 上产生了幅度适中（`-3.3%`）且延时仅轻微超标（`917.93 > 869.13 ps`）的 RTL 改写，恰好被新加入的 **`kogge-stone-arith` 词级前缀树救活**，刷新盲测面积纪录至 **`-3.30% / -0.86%`（`VERIFIED-INDUCT`）**。

---

## 2. Exp-3：单向 LLM vs 双向 `LLM + Mini Cross-Layer Rescue` 消融

**实验设置**：关闭本地优化（`local_mode=none`），在 4 个难例（`case3`、`case5`、`case6`、`hidden_sim_01`）上运行 2 轮 `deepseek-flash`（`max_rounds=2, max_repairs=1`，开启 `OPTI_COMPACT_PROMPT=1`），对比：
- **纯单向 LLM 反事实基准（0 Rescue）**：直接统计 Exp-4 + Exp-3 共 **20 次真实 LLM 独立运行**中，未经跨层救活前能直接通过 `full_sta` 硬护栏（`area < base_area && delay_ps <= base_delay_ps`）的比例；
- **`s3_exp3_no_rescue`**（代码开关 `OPTI_MINI_RESCUE=0`）：保留旧版 4 配方 ABC 救活，关闭扩展 STA 配方与词级前缀救活；
- **`s3_exp3_mini_rescue`**（代码开关 `OPTI_MINI_RESCUE=1`）：启用完整并行 **Mini Cross-Layer Rescue**（10 套 ABC 配方含 CMOS4/MFS/synch2 + 3 套词级前缀变换 `kogge-stone-arith` / `bk-widest` / `bk-all12`）。

### 2.1 三级对比结果

| 对比层级 | 接受数 | 平均面积变化 | 平均延时变化 | 总降面积 (µm²) | 总 Token | 关键救活记录 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| 纯单向 LLM（无任何救活，Exp-4+Exp-3 共 20 次运行反事实） | **0 / 20 (0.0%)** | +0.00% | +0.00% | 0.000 | — | 全部 9 次减面积 RTL 候选均因 `delay_ps` 超标（`+0.8% ~ +16.4%`）而被直接拒收 |
| `s3_exp3_no_rescue`（`OPTI_MINI_RESCUE=0`，仅旧版 4 配方 ABC 救活） | 1 / 4 | -2.18% | -0.03% | 15.428 (-0.96%) | 20,931 | `case5` 经 `xsafe-level-aig` 救活至 `-8.73% / -0.12%` |
| **`s3_exp3_mini_rescue`（`OPTI_MINI_RESCUE=1`，完整跨层回灌）** | **3 / 4** | **-3.63%** | **-0.30%** | **48.412 (-3.01%)** | 27,211 | `case3` `-3.61%/-0.81%`、`case5` **`-8.73%/-0.31%`**、`hidden_sim_01` **`-2.19%/-0.07%`** |

### 2.2 逐例详情（`s3_exp3_mini_rescue`）

| 算例 | LLM 原始 `near_best` 候选 | 救活手段 | 救活后最终结果 | 验证证据 | 历史意义 |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `case3` | `469.756` (-4.9%), `delay=1154.70 > 1094.68 ps` | `xsafe-resyn2rs` | **`476.140` (-3.61%), `1085.86 ps` (-0.81%)** | `VERIFIED-SAT` | 证明纯 LLM 组合算术改写需门级映射兜底 |
| `case5` | `159.334` (-9.8%), `delay=392.79 > 337.61 ps` | `xsafe-level-aig` | **`161.196` (-8.73%), `336.58 ps` (-0.31%)** | `VERIFIED-INDUCT` | **刷新 `case5` 历史最佳**（超 0-Token 本地 `-7.08%` 达 `+1.65pp`） |
| `case6` | R1 `EQUIV_FAIL` ×2 | — | 基线 (`+0.00%`) | `BASELINE` | 状态机/指针控制类仍以本地 0-Token 引擎占优（`-8.87%`） |
| `hidden_sim_01` | `650.370` (-6.2%), `delay=954.97 > 869.13 ps` | `xsafe-resyn2rs` | **`678.300` (-2.19%), `868.48 ps` (-0.07%)** | `BOUNDED-6+SIM-AUTO` | 盲测面积降幅达纯本地（`-1.30%`）的 **1.68×** |

> **方法论诚实披露**：`s3_exp3_no_rescue` 与 `s3_exp3_mini_rescue` 为两次独立在线采样（`T=0.20`），`case3` 与 `hidden_sim_01` 的首轮 LLM 生成本身存在采样波动；因此，**最具因果说服力的证据**在于：（1）跨 20 次真实运行的 **0/20 单向直接通过率 vs 5/9 跨层救活成功率**；（2）Exp-4 `hidden_sim_01` 中，由 `OPTI_MINI_RESCUE=1` 独占引入的词级前缀救活 `kogge-stone-arith` 直接产出 **`-3.30% / -0.86%` (`VERIFIED-INDUCT`)** 全场盲测新纪录。

---

## 3. Exp-2：ARES 0-Token 门控 + 难例 Best-of-3 预算重分配（全量 10 例）

**实验设置**：在全量 10 例（公开 8 例 + 盲测 2 例）上运行完整闭环 `s3_exp2_ares_bon3`：
- Phase 0：完整 0-Token 本地跨层引擎（含 Step 2/3 所有新配方与 `baseline` 免剪枝、`timing` 1.04 剪枝）；
- **ARES 0-Token Skip-LLM Gate**（`--ares-skip-llm`）：小规模组合电路（`< 60 µm²`）本地零收益饱和，或本地已取得双优收益（`area_gain ≥ 3%` 且 `delay_gain ≥ 2%`）时，直接 0 Token 结束；
- **难例 Best-of-3**（`--llm-samples 3`）：对未触发跳过的难例集中投放 3 路多温度（`T=0.25 / 0.50 / 0.70`）并行探索，经 Yosys 快速预筛去重后仅对最优候选做等价性验证。

### 3.1 全量 10 例逐例对比（vs `sta_final_core` 旧版基线）

| 算例 | 套件 | 旧版 `sta_final_core` (面积 / 延时 / Token) | 新版 `s3_exp2_ares_bon3` (面积 / 延时 / Token) | 耗时 (s) | 验证证据 | ARES 门控决策 / 停止原因 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `case1` | 公开 | `+0.00% / +0.00%` / 3,390 | **`+0.00% / +0.00%` / 0** | 5.8 | `BASELINE` | **0-Token 跳过** (`ares_skip_small_comb_saturated`) |
| `case2` | 公开 | `-1.16% / -7.30%` / 3,704 | `-1.16% / -7.30%` / 9,769 | 20.7 | `VERIFIED-SAT` | 触发 Best-of-3（3 路均未超本地 `-1.16%`） |
| `case3` | 公开 | `-7.54% / -2.07%` / 2,872 | **`-7.54% / -2.07%` / 0** | 16.6 | `VERIFIED-SAT` | **0-Token 跳过** (`ares_skip_local_strong`) |
| `case4` | 公开 | `-4.04% / -3.31%` / 5,442 | **`-4.10% / -7.36%` / 0** | 48.7 | `VERIFIED-SAT` | **0-Token 跳过**（`xsafe-gates-mfs__baseline` 创新高） |
| `case5` | 公开 | `-7.08% / -4.67%` / 3,599 | **`-7.08% / -4.67%` / 0** | 12.8 | `VERIFIED-INDUCT` | **0-Token 跳过** (`ares_skip_local_strong`) |
| `case6` | 公开 | `-8.87% / -11.64%` / 3,320 | **`-8.87% / -11.64%` / 0** | 9.1 | `VERIFIED-INDUCT` | **0-Token 跳过** (`ares_skip_local_strong`) |
| `case7` | 公开 | `-16.02% / -6.21%` / 4,595 | **`-16.13% / -6.26%` / 0** | 26.6 | `VERIFIED-INDUCT` | **0-Token 跳过**（`preadd-retime + xsafe-gates-mfs` 创新高） |
| `case8` | 公开 | `-0.51% / -20.03%` / 4,254 | `-0.51% / -20.03%` / 10,758 | 45.5 | `BOUNDED-6+SIM-TB` | 触发 Best-of-3（`s3` 产出 `412.832 / 544.76ps`，距基线仅差 `0.80ps`） |
| `hidden_sim_01` | 盲测 | `-1.27% / -5.52%` / 10,698 | **`-1.30% / -7.10%`** / 13,012 | 64.7 | `VERIFIED-INDUCT` | 触发 Best-of-3（`s3` 产出 `VERIFIED-INDUCT` `-4.0%` 候选 `665.798 / 934.29ps`） |
| `hidden_sim_02` | 盲测 | `-7.12% / -8.14%` / 4,299 | **`-4.88% / -16.63%` / 0** | 13.3 | `BOUNDED-6+SIM-AUTO` | **0-Token 跳过** (`ares_skip_local_strong`，高延时收益点) |
| **全量 10 例合计** | — | **9/10, -5.36% / -6.89%, 46,173 tok, 532.5s** | **9/10, -5.16% / -8.31%, 33,539 tok (-27.4%), 263.7s (2.02×)** | **263.7** | **7 形式化 + 2 BMC+Sim** | **7/10 算例 0 Token 跳过；预算 100% 聚焦 3 个真难例** |

### 3.2 关键观察与后续可探索点
1. **门控精准度**：ARES 门控精准跳过全部 7 个高收益或已饱和算例，省下 `27,517` Token（占旧版总 Token 的 **59.6%**），即使对剩余 3 个真难例投入 **3 倍采样（Best-of-3）**，全局总消耗仍比旧版低 **27.4%**，耗时减半（**2.02× 提速**）。
2. **多温度采样的有效性（Best-of-3 内部分布）**：在 `case8` 与 `hidden_sim_01` 上，低温度 `s1 (T=0.25)` 均退化或结构重复（`DUP_SKIP` / `+0.1%` 面积），反而是高温度 **`s3 (T=0.70)`** 分别发现了更低面积的候选（`case8` `412.832 µm²` 仅超 `0.80 ps`；`hidden_sim_01` `665.798 µm² (-4.0%, VERIFIED-INDUCT)`），实证了 Best-of-N 温度梯度的探索价值。
3. **Pareto 门限的启示（`hidden_sim_01`）**：当本地 0-Token 已将延时压低 `-7.10%`（`807.41 ps`）时，后续 LLM 跨层救活即便产出面积更优 `-3.30%` 但延时 `-0.86%`（`861.68 ps`）的合法解，也会因加权目标中延时回退权重而未覆盖当前最优；未来可按应用场景（面积优先 vs 延时优先）提供可配权重或保留双 Pareto 前沿。

---

## 4. 证据边界声明

- 本报告中全部 `delay_ps` 均为 **ABC Liberty 静态时序估算**（`Nangate45 typical`、`WireLoad = "none"`、`set_driving_cell INV_X1`、`set_load 10 fF`），未包含布图布线互连寄生、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核；
- 等价性证明严格区分 `VERIFIED-SAT` / `VERIFIED-INDUCT`（完全形式化）与 `BOUNDED-6+SIM-TB` / `BOUNDED-6+SIM-AUTO`（6 周期 BMC + 定向/随机仿真）；
- 所有结果均可在 `experiments/ablation_step3_llm.csv` 与 `out_agent/s3_*` 目录完整复现。
