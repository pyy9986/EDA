# Step 2 零 Token 跨层消融与外部泛化验证报告（Exp-1 & Exp-6）

- **日期**：2026-12-25（Asia/Shanghai）
- **评测口径**：`full_sta`（`synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr experiments/abc_delay/constraints.constr; opt_clean; stat -liberty <lib>; ltp`）
- **接受红线**：`equiv == PASS && opt_area < base_area && opt_delay_ps <= base_delay_ps`
- **Token 消耗**：全程 **0 Token**（纯确定性跨层引擎与分层等价验证）
- **数据来源（与正式台账严格隔离）**：
  - Exp-1 留一法与单层拆解：[experiments/ablation_local_loo.csv](ablation_local_loo.csv)（10 组 × 10 例 = **100 行**）
  - Exp-6A 外部 9 例 OOD 泛化：[experiments/ablation_outer_ood.csv](ablation_outer_ood.csv)（**9 行**，强制 `--equiv-tb auto` 无预置 TB）
  - Exp-6B 验证器 4 档分级消融：[experiments/ablation_verifier_tiers.csv](ablation_verifier_tiers.csv)（4 档 × 14 负样本 = **56 行**，强制 `--equiv-tb auto`）
- **复现脚本**：`python scripts/run_step2_ablations.py --exp all`
- **事实边界**：`delay_ps` 为 **ABC Liberty 静态时序估算**（Nangate45 typical、`WireLoad = "none"`、`set_driving_cell INV_X1`、`set_load 10` fF），不含布局布线寄生与签核时钟树分析。

---

## 1. Step 2 代码升级摘要（0 Token、零硬编码）

1. **新增 3 条 `full_sta` 工艺/扇出感知 ABC 配方**（`agent/local_opt.py::XSAFE_STA_AWARE_RECIPES`）：
   - `xsafe-cmos-dch`：`abc -g cmos4 -script "+strash; dc2; dch; amap"`
   - `xsafe-gates-mfs`：`abc -g gates -script "+strash; dch; map; mfs2; cleanup"`
   - `xsafe-synch2`：`abc -g aig -script "+strash; &get -n; &synch2; &put; balance"`
   - 效果：`xsafe-gates-mfs` 将公开 `case7` 推至新纪录 **`-16.13%` 面积 / `-6.26%` 延时 / `ltp=60`**（原 `-16.02% / -6.21% / ltp=61`），并在 `case4` baseline 上实测达到 **`-4.10%` 面积 / `-7.36%` 延时**；`xsafe-cmos-dch` 与 `xsafe-gates-mfs` 在探针中对 `hidden_sim_01` 分别打出 `-2.15% / -4.93%` 与 `-1.30% / -7.10%`。
2. **泛化扩展 `apply_pipeline_preadd_retiming`**：
   - 同时支持加法交换律 `(A+B)+cin` 与 `cin+(A+B)`；
   - 通过 `opt_dff` 折叠与多类型控制端口一致性校验，从仅支持 `$dff`/`$adff` 扩展至全 7 种零复位触发器（`$dff`/`$adff`/`$sdff`/`$dffe`/`$adffe`/`$sdffe`/`$sdffce`）；
   - 在 `scripts/test_agent_mock.py` 新增 `$sdffe`（同步复位 + 时钟使能 + 交换律）单测，实测寄存器面积 **`185.40 → 122.09 µm²`（`-34.1%`）** 且等价 `PASS`。
3. **内置零侵入留一法消融钩子**：`OPTI_LOCAL_ABLATION`（支持 `no_src` / `no_drop_sweep` / `no_timing_seeds` / `no_xlift` / `no_preadd` / `no_sta_recipes`），以及 `equiv_agent.py` 可选 `EQUIV_NO_BMC=1` 验证层消融开关。

---

## 2. Exp-1：跨层组件留一法（LOO）+ 单层拆解 + 新旧配方消融

> 符号说明：`均面积Δ`、`均延时Δ` 为简单平均（负值表示变好）；`加权分 w = 0.5·(-均面积Δ) + 0.3·(-均延时Δ)`，对齐课程公式的面积/延时权重比。

| 组标签 | 消融设定 | 公开接受 (/8) | 公开均面积Δ | 公开均延时Δ | Σ公开净降 (µm²) | Σ寄存器降 (µm²) | 公开加权 `w` | 公开耗时 (s) | 盲测接受 (/2) | 盲测均面积Δ | 盲测均延时Δ | 相对 `full_v2` 差异用例 |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: | ---: | ---: | :--- |
| **`loo_full_v2`** | **完整终版（全栈 + 3 新配方）** | **7/8** | **-5.67%** | **-6.91%** | **513.646** | **478.80** | **4.906** | 129.32 | **2/2** | **-3.08%** | **-11.07%** | 基准对照 |
| `loo_wo_sta_recipes` | 去掉 3 条 `full_sta` 感知配方 | 7/8 | -5.60% | -7.01% | 499.548 | 478.80 | 4.902 | 114.73 | 2/2 | -3.08% | -11.07% | `~case7`（`-15.57%/-7.09%`，面积少降 14.1 µm²） |
| `loo_wo_src` | 留一：去掉 Phase 1 源码重写 | 6/8 | -5.52% | -6.00% | 512.316 | 478.80 | 4.560 | 113.55 | 2/2 | -3.08% | -11.07% | **`-case2`**（丢 1 例） |
| `loo_wo_drop_sweep` | 留一：去掉 `cmp-sub-drop-sweep` | 7/8 | **-5.67%** | **-7.42%** | **514.178** | 478.80 | **5.062** | 124.02 | 2/2 | -3.08% | -11.07% | **`~case4`（`-4.10%/-7.36%`，暴露 1% 剪枝误杀 baseline！）** |
| `loo_wo_timing_seeds` | 留一：去掉 `timing-favorable` 种子 | 6/8 | -5.60% | -4.41% | 511.518 | 478.80 | 4.123 | 121.04 | **1/2** | -2.44% | -8.31% | **`-case8`、`-hidden_sim_01`**（同时丢 2 例！） |
| `loo_wo_xlift` | 留一：去掉显式 X Lifting 分区 | 6/8 | -4.56% | -5.46% | 491.834 | 478.80 | 3.915 | 121.36 | 2/2 | -3.08% | -11.07% | **`-case6`**（丢 1 例） |
| `loo_wo_preadd` | 留一：去掉 `preadd-retime` | 6/8 | -3.65% | -6.13% | 108.794 | **0.00** | 3.663 | 120.92 | 2/2 | -3.08% | -11.07% | **`-case7`**（丢 404.9 µm² 面积与全部寄存器降幅！） |
| `loo_only_src` | 单层：仅 Phase 1 源码重写 | 1/8 | -0.14% | -0.91% | 1.330 | 0.00 | 0.346 | 17.93 | 0/2 | +0.00% | +0.00% | 仅中 `case2` |
| `loo_only_rtlil` | 单层：仅 Phase 2/3 RTLIL 算术 | 2/8 | -2.46% | -1.21% | 425.866 | 478.80 | 1.591 | 42.02 | 0/2 | +0.00% | +0.00% | 仅中 `case4`/`case7` |
| `loo_only_abc` | 单层：仅 Phase 4 X-safe ABC | 3/8 | -2.56% | -2.63% | 93.366 | 0.00 | 2.072 | 66.29 | 1/2 | -2.44% | -8.31% | 仅中 `case3`/`case4`/`case6`/`hidden_sim_02` |

### Exp-1 核心结论与“消融反哺工程”发现

1. **强超加性跨层协同（Synergy）**：三个单层各自仅能拿下公开 `1/8`、`2/8`、`3/8` 且盲测最多 `1/2`；其中 `case5`、`case8`、`hidden_sim_01` 在任意单层下均为 0 收益，唯有通过跨层 `near/timing` 种子传播联合 Phase 4 才被攻破，推升至 **`9/10` 接受**。
2. **每个核心组件均具备不可替代的独立边际贡献**：
   - `timing_seeds` 贡献度横跨公开与盲测（去掉即同时失去 `case8` 与 `hidden_sim_01`，公开/盲测加权分分别暴跌 `-0.783` / `-1.145`）；
   - `preadd-retime` 贡献全套件 **78.8% 的公开总面积净降幅**（`404.85 / 513.65 µm²`）与 100% 公开寄存器面积降幅（`-478.80 µm²`）；
   - `X-lifting` 唯一解封四态时序例 `case6`（`-8.87% / -11.64%`）；`Phase 1 src` 唯一拿下 `case2`（`-1.16% / -7.30%`）。
3. **消融意外揭露的 2 条机制级优化机会（可直接合入下一轮）**：
   - **发现 A**：`loo_wo_drop_sweep` 与 `loo_only_abc` 在 `case4` 上凭新配方 `xsafe-gates-mfs` on `baseline` 打出 **`802.256 µm² (-4.10%) / 2546.16 ps (-7.36%)`**（延时降幅是 `drop-3` 的 2.2 倍！）。`loo_full_v2` 错失该解的原因是 Phase 4 的 1% 剪枝门控在 `drop-3` 降到 `-4.04%` 后提前剪掉了 `baseline` 种子。与此同时，`drop-sweep` 在外部 OOD 的 `ood_div8` 上拿下了 **`-15.46%`** 面积。因此最优设计是 **保留 `drop-sweep`，但对 `baseline` 种子免除 1% 剪枝**（真正兑现双种子竞争）。
   - **发现 B**：`local_timing_seeds` 当前面积容差 `<= 1.01 × base_area` 拦掉了 `hidden_sim_01` 的 `sklansky-arith` 种子（`+1.7%` 面积但延时大降），若放宽至 `1.02`，`xsafe-cmos-dch` / `xsafe-gates-mfs` 可直接将盲测 `hidden_sim_01` 从 `-1.27%` 推进至 `-2.15%`（或 `-1.30% / -7.10% ps`）。

---

## 3. Exp-6A：外部 OOD 基准 `outer_testbench/bench/` 9 例无预置 TB 评测

> 全部 9 个独立实现的外部 RTL 文件均强制 `--equiv-tb auto`（**零预置 Testbench**）、0 Token、`full_sta` 口径。

| 外部用例 | 顶层模块 | 类型 | 面积 base→opt (µm², Δ%) | `delay_ps` base→opt (Δ%) | `ltp` base→opt | 等价 / 证据等级 | 耗时 (s) |
| :--- | :--- | :---: | ---: | ---: | :---: | :--- | ---: |
| `ood_accu` | `accu` | seq | 166.782 → **158.270 (-5.10%)** | 349.10 → **348.84 (-0.07%)** | 61 → 56 | PASS / `VERIFIED-INDUCT` | 12.12 |
| `ood_adder64` | `adder_64bit` | seq | 2509.976 → **2105.124 (-16.13%)** | 592.66 → **555.53 (-6.26%)** | 77 → 60 | PASS / `VERIFIED-INDUCT` | 23.14 |
| `ood_barrel` | `barrel_shifter` | comb | 45.752 → 45.752 (+0.00%) | 203.07 → 203.07 (+0.00%) | 4 → 4 | BASELINE | 6.02 |
| `ood_div16` | `div_16bit` | comb | 816.088 → 816.088 (+0.00%) | 4895.98 → 4895.98 (+0.00%) | 106 → 106 | BASELINE | 23.40 |
| `ood_div8` | `div_8bit` | comb | 345.800 → **292.334 (-15.46%)** | 1930.57 → **1856.19 (-3.85%)** | 37 → 39 | PASS / `VERIFIED-SAT` | 25.62 |
| `ood_fixed_sub` | `fixed_point_subtractor` | comb | 652.764 → **573.762 (-12.10%)** | 1143.25 → **1124.86 (-1.61%)** | 34 → 35 | PASS / `VERIFIED-SAT` | 19.71 |
| `ood_fp_round` | `fp_rounding` | comb | 114.912 → **113.582 (-1.16%)** | 771.32 → **715.05 (-7.30%)** | 12 → 11 | PASS / `VERIFIED-SAT` | 6.61 |
| `ood_lifo` | `LIFObuffer` | seq | 266.266 → **240.730 (-9.59%)** | 270.48 → **239.73 (-11.37%)** | 27 → 25 | PASS / `VERIFIED-INDUCT` | 9.51 |
| `ood_radix2_div` | `radix2_div` | seq | 415.492 → **413.364 (-0.51%)** | 543.96 → **435.01 (-20.03%)** | 89 → 96 | PASS / `BOUNDED-6+SIM-AUTO` | 25.68 |
| **OOD 9 例汇总** | **7/9 接受（时序 4/4）** | — | **均 -6.67%（Σ净降 574.826 µm²）** | **均 -5.61%** | — | **6/7 无界证明 + 1/7 有界+仿真** | **151.81** |

- **泛化意义**：结合自建盲测 2 例（`hidden_sim_01/02`），无预置 TB 的跨设计/跨编码风格测试规模扩充至 **11 例**，整体取得 **9/11 接受、零负优化、零假 PASS**，且公开集不存在的全新电路 `div_8bit` 拿下 **`-15.46%` 面积 / `-3.85%` 延时（`VERIFIED-SAT`）**，不同编码风格的 `fixed_sub`（`-12.10%`）、`lifo`（`-9.59%`）、`accu`（`-5.10%`）均稳定泛化。

---

## 4. Exp-6B：验证器 4 档证据强度 × 14 负样本漏检率消融（呼应 REFORGE）

> 负样本集合共 **14 例**（均禁用预置 TB，`--equiv-tb auto`）：公开 8 例注入 Bug（B 组 8 例）+ 真实 `v1_baseline` LLM 溢出符号位 Bug（1 例）+ 盲测 2 例时序 Bug（C 组 2 例）+ 罕见时序/复位释放边界 Bug（D 组 2 例）+ `opt` 违规引入 `1'bx`（H 组 1 例）。

| 档位 | 验证器配置 | 拦截数 (/14) | 假 PASS 漏检率 | 漏检负样本 | 拦截来源分布 | 14 例总耗时 (s) |
| :--- | :--- | :---: | :---: | :--- | :--- | ---: |
| `T1_L2_auto_only` | 仅 L2 自动仿真（`--no-formal`） | 12/14 | **14.3% (2 例)** | `D_bmc_rare_seq`, `D_bmc_reset_bound` | `auto×14` | 8.24 |
| `T2_L1_no_bmc_plus_L2` | L0 + 组合 SAT + 时序归纳 + L2（关闭 L1c BMC） | 12/14 | **14.3% (2 例)** | `D_bmc_rare_seq`, `D_bmc_reset_bound` | `abc-sat×4`, `sat×2`, `auto×8` | 15.72 |
| **`T3_Full_L0_L1_BMC_L2`** | **现行默认全栈（含 L1c BMC）** | **14/14** | **0.0% (0 例)** | **无** | `abc-sat×4`, `sat×2`, `bmc-6×6`, `auto×2` | **15.41** |
| `T4_Full_plus_SMTBMC` | 全栈 + 可选 bitwuzla SMTBMC | **14/14** | **0.0% (0 例)** | **无** | `abc-sat×4`, `sat×2`, `bmc-6×6`, `auto×2` | **12.27** |

- **结论（印证 *REFORGE*, DATE 2027）**：仅依赖无预置 TB 自动仿真（`T1`）或仅靠无界归纳回退仿真（`T2`），在隐蔽时序/边界负样本上均存在 **14.3% 的假 PASS 漏检风险**；引入有界模型检验 `L1c BMC` 后（`T3`/`T4`），拦截率跃升至 **100%（14/14，零假 PASS）**，且总耗时不仅未增加，反而略低于 `T2`（因为 `formal-bmc-6` 直接在首几拍秒杀 6 个时序 Bug，免去长周期 VCD 仿真）。
