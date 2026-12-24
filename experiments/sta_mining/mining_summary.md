# 0-Token 离线历史候选淘金实验（full_sta 口径）

生成脚本：`scripts/mine_history_sta.py`；逐候选数据：[`mining_all.csv`](mining_all.csv)（UTF-8 BOM）；可复核中间产物在 `work/`（候选快照、baseline/synth/equiv 日志、缓存、diff），PASS RTL 副本在 `winners/`。
> 口径声明：面积 = Yosys `stat -liberty` 的完整 chip area（`dfflibmap` 后含寄存器面积）；延时 = ABC Liberty `stime -p` 的 `delay_ps` 估算（Nangate45 typical、`WireLoad = none`、`set_driving_cell INV_X1`、`set_load 10` fF）。这是 **ABC 静态时序估算**，不是商业 STA 签核；全程 **0 LLM API 调用**。

## 1. 固定口径与筛选流程

- 综合命令：`synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr experiments/abc_delay/constraints.constr; opt_clean; stat -liberty <lib>; ltp`。实际通过 `agent.eda.synthesize_and_profile(..., eval_mode="full_sta")` 调用（`ltp` 仅作参考，不参与闸门）。
- 范围：`work_agent/**/*_cand.v` 与 `out_agent/**/optimized.v` 中位于 `case1`~`case8` 目录、且顶层模块与对应基线 `case/caseN/rtl.v` 一致的文件；全部 `hidden_sim_*` 盲测跳过，`ext_*/demo` 等非公开 8 例产物不计入。
- 去重键：`(case_name, SHA256(去注释 + 去空白后的源码))`；同一键的全部来源写在 `all_sources`，代表来源 `rep_source` 优先取 `work_agent` 原始候选。
- 流程：`quick_syntax_check` → `synthesize_and_profile(eval_mode="full_sta")` → PPA 闸门 → 仅对“严格双达标候选”与“near-miss Top3”调用 `check_equivalence`（预置 TB `case/tb/<case>_tb.v`、`equiv_tb_mode="file"`、`formal_timeout=12s`、整体 timeout=300s；`--tb-file` 分支不触达 LLM）。
- 严格双达标：`opt_area < base_area - 1e-06` 且 `opt_delay_ps <= base_delay_ps + 1e-06`（与项目 `is_better_candidate` 的 1e-6 容差一致）；满足后记 `verdict=WINNER` 仅当 `equiv == PASS`。
- near-miss：面积严格下降且降幅 ≥ 1.0%，`base_delay < opt_delay_ps <= 1.05 * base_delay`，每例按面积降幅降序取 Top3 做等价性验证；其 `fail_reason` 仍为 `DELAY_PS_OVERRUN`，等价性 PASS 的 `verdict` 记 `NEAR_MISS_PASS`。
- `fail_reason`（每个非 WINNER 候选唯一主要淘汰原因，优先级）：`SYNTH_FAIL` > `AREA_NOT_BETTER` > `DELAY_PS_OVERRUN` > `EQUIV_FAIL`；`EQUIV_FAIL` 只在面积与延时闸门都通过后、因非 PASS（含 FAIL/ERROR/超时）而淘汰时使用。
- 等价证据等级原样记录 `check_equivalence` 的 `evidence`（如 `VERIFIED-SAT`、`VERIFIED-INDUCT`、`BOUNDED-k+SIM-TB`、`SIM-TB`）；`EQUIV_FAIL` 是归并后的淘汰标签，原始状态见 `equiv_status`。

## 2. 扫描总数、去重后总数与总耗时

| 指标 | 数值 |
| :--- | ---: |
| 历史快照文件（work_agent `*_cand.v` + out_agent `optimized.v`） | **416** |
| 其中 `hidden_sim_*` 盲测跳过 | 78 |
| 其中非公开 8 例（`ext_*`/demo 等）跳过 | 74 |
| 纳入公开 8 例的原始文件 | **264** |
| 按 `(case, 归一化源码 SHA256)` 去重后候选 | **150** |
| full_sta 综合成功 / SYNTH_FAIL | 148 / 2 |
| 进入等价性验证（严格双达标 + near-miss Top3） | 16 |
| 严格双赢 WINNER（equiv PASS） | **3** |
| near-miss PASS（equiv PASS，延时超 base 但 ≤ +5%） | 5 |
| 扫描时另排除的同机并发新增文件（`exclude_substrings=['abl_']`） | 16 |

**总墙钟耗时 166.9 s（约 2.8 min）**：基线综合 6.6s + 候选综合 151.6s + 等价性验证 14.8s + 其余开销 0.0s。

- 基线复现核对：与 `experiments/results_sta.csv` 中 `local_sta_pub` 历史行的 `base_area/base_seq_area/base_delay_ps` 一致：**8/8**。

## 3. 逐例结果（case1 ~ case8）

### 3.1 基线与本次最佳严格双赢 PASS 候选

| case | base_area | base_seq_area | base_delay_ps | 最佳 PASS 来源 | opt_area | 面积降幅 | opt_seq_area | opt_delay_ps | 延时变化 | 等价证据 | PASS 数 |
| :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |
| case1 | 45.752 | 0.000 | 203.07 | —（无严格双赢 PASS） | — | — | — | — | — | — | 0 |
| case2 | 114.912 | 0.000 | 771.32 | `out_agent/local_sta_pub/case2/optimized.v` | 113.582 | +1.16% | 0.000 | 715.05 | -7.30% | VERIFIED-SAT | 1 |
| case3 | 493.962 | 0.000 | 1094.68 | `out_agent/local_sta_pub/case3/optimized.v`（共 3 个别名） | 456.722 | +7.54% | 0.000 | 1072.00 | -2.07% | VERIFIED-SAT | 1 |
| case4 | 836.570 | 0.000 | 2748.42 | `out_agent/local_sta_pub/case4/optimized.v` | 807.576 | +3.47% | 0.000 | 2688.65 | -2.17% | VERIFIED-SAT | 1 |
| case5 | 176.624 | 69.160 | 337.61 | —（无严格双赢 PASS） | — | — | — | — | — | — | 0 |
| case6 | 245.784 | 113.050 | 273.98 | —（无严格双赢 PASS） | — | — | — | — | — | — | 0 |
| case7 | 2509.976 | 1915.200 | 592.66 | —（无严格双赢 PASS） | — | — | — | — | — | — | 0 |
| case8 | 415.492 | 149.226 | 543.96 | —（无严格双赢 PASS） | — | — | — | — | — | — | 0 |

> “最佳 PASS”= 所有 `WINNER` 中 `opt_area` 最小者（并列时取 `opt_delay_ps` 更低者，再按源码哈希定序）。面积/延时单位为 µm² / ps；“面积降幅”为正表示变小，“延时变化”为负表示更快。

### 3.2 最佳 near-miss（面积降幅显著，延时超 baseline 但 ≤ +5%）

| case | 最佳 near-miss 来源 | opt_area | 面积降幅 | opt_seq_area | opt_delay_ps | 延时超幅 | 等价证据 / 状态 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| case1 | `work_agent/v5_core_b_pub/case1/r1_fix0_cand.v` | 43.358 | +5.23% | 0.000 | 210.91 | 3.86% | COUNTEREXAMPLE-SAT（status=FAIL）（NEAR_MISS_EQUIV_FAIL） |
| case2 | —（无满足窗口的 near-miss） | — | — | — | — | — | — |
| case3 | `work_agent/v5e_skill_off/case3/r1_fix0_cand.v` | 475.076 | +3.82% | 0.000 | 1098.11 | 0.31% | VERIFIED-SAT（NEAR_MISS_PASS） |
| case4 | `out_agent/v4e_hybrid_compact/case4/optimized.v`（共 11 个别名） | 812.630 | +2.86% | 0.000 | 2880.37 | 4.80% | VERIFIED-SAT（NEAR_MISS_PASS） |
| case5 | `work_agent/v5e_skill_stall/case5/r2_fix0_cand.v` | 169.708 | +3.92% | 69.160 | 345.80 | 2.43% | VERIFIED-INDUCT（NEAR_MISS_PASS） |
| case6 | `work_agent/v5c_ares_sched/case6/r2_fix0_cand.v` | 238.602 | +2.92% | 113.050 | 276.87 | 1.05% | VERIFIED-INDUCT（NEAR_MISS_PASS） |
| case7 | `work_agent/v5b_sub/case7/r1_fix0_cand.v`（共 3 个别名） | 2430.708 | +3.16% | 1883.280 | 597.70 | 0.85% | COUNTEREXAMPLE-BMC（status=FAIL）（NEAR_MISS_EQUIV_FAIL） |
| case8 | —（无满足窗口的 near-miss） | — | — | — | — | — | — |

> 优先展示 near-miss Top3 中 `equiv == PASS` 的最佳者；若该例 Top3 均未通过等价性，则展示其中 `opt_area` 最小者并在状态列标注 `NEAR_MISS_EQUIV_FAIL`。

### 3.3 每例失败候选的主要淘汰原因分布

| case | 去重候选 | WINNER | SYNTH_FAIL | AREA_NOT_BETTER | DELAY_PS_OVERRUN | EQUIV_FAIL | 其中 near-miss PASS |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| case1 | 5 | 0 | 0 | 4 | 1 | 0 | 0 |
| case2 | 7 | 1 | 0 | 6 | 0 | 0 | 0 |
| case3 | 35 | 1 | 0 | 1 | 32 | 1 | 1 |
| case4 | 9 | 1 | 0 | 1 | 7 | 0 | 2 |
| case5 | 24 | 0 | 1 | 4 | 19 | 0 | 1 |
| case6 | 50 | 0 | 0 | 16 | 32 | 2 | 1 |
| case7 | 11 | 0 | 1 | 8 | 2 | 0 | 0 |
| case8 | 9 | 0 | 0 | 8 | 1 | 0 | 0 |
| **合计** | **150** | **3** | **2** | **48** | **94** | **3** | **5** |

> 校验：`去重候选 = WINNER + SYNTH_FAIL + AREA_NOT_BETTER + DELAY_PS_OVERRUN + EQUIV_FAIL`；near-miss PASS 不单列在失败四类之外，其唯一主要淘汰原因仍是 `DELAY_PS_OVERRUN`，已包含在该列中（最右列只是其中等价性 PASS 的细分数）。

### 3.4 本次全部严格双赢 WINNER

| case | candidate_id | 来源 | opt_area | 面积降幅 | opt_seq_area | opt_delay_ps | 延时变化 | 等价证据 |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| case2 | `case2_9ee08a68b918` | `out_agent/local_sta_pub/case2/optimized.v` | 113.582 | +1.16% | 0.000 | 715.05 | -7.30% | VERIFIED-SAT |
| case3 | `case3_72b85c04f7e8` | `out_agent/local_sta_pub/case3/optimized.v` | 456.722 | +7.54% | 0.000 | 1072.00 | -2.07% | VERIFIED-SAT |
| case4 | `case4_ab3fb503720b` | `out_agent/local_sta_pub/case4/optimized.v` | 807.576 | +3.47% | 0.000 | 2688.65 | -2.17% | VERIFIED-SAT |

## 4. 关键模式总结（供重建技能库使用）

### 4.1 结论先行

- **150 个去重候选中，真正通过红线的只有 3 个（2.0%），全部是纯组合电路（base/opt 的 `seq_area` 都是 0）；时序电路 0 个严格 WINNER。** 另有 5 个 near-miss PASS（等价性 PASS、面积下降、延时高于 baseline 但不超过 +5%）。
- **没有任何等价性 PASS 的候选把 `seq_area` 做低。** 3 个 WINNER 的 `seq_area` 与基线持平（均为 0），5 个 near-miss PASS 的 `seq_area` 也全部持平。历史中确实有 24 个候选把 `seq_area` 做低（净少 1 个 `DFF_X1`，或 6 个 `DFFR_X1`），但全部未过红线：17 个延时超 +5%，4 个进入 near-miss Top3 后等价性失败，2 个面积不达标，1 个严格 PPA 双达标却在仿真中出现反例。**本轮历史数据支持的合法降面积仍全部来自组合逻辑；`seq_area` 下降是高风险方向，不能直接写进技能库。**
- 旧 `ltp` 护栏严重失真：按“面积下降且 `ltp` 不增”的旧口径，本次会有 77 个候选看似合格；但 full_sta 下只有 3 个真正双赢，其中 71/77 的 `delay_ps` 高于 baseline（58/77 超 +5%），62 个的主淘汰原因仍是 `DELAY_PS_OVERRUN`。**`ltp` 不能再作为接受护栏，必须用 `delay_ps`。**
- 全部 150 个去重候选的主淘汰原因：`DELAY_PS_OVERRUN` 94、`AREA_NOT_BETTER` 48、`EQUIV_FAIL` 3、`SYNTH_FAIL` 2（WINNER 3）。只看 PPA 会把 3 个严格双达标但等价性失败的候选误收为 WINNER；等价性验证不可省。

### 4.2 真正双赢的改写模式（WINNER 证据）

1. **互补控制分支合并（唯一严格 WINNER 的纯 RTL 改写：面积 −1.16% / 延时 −7.30%，VERIFIED-SAT）。**
   两条互斥控制分支的输出只差一个符号位/极性、且由同一个控制位区分时，可合并成一个公共谓词：用模式位与符号位异或（或公共与/或项）生成同一表达式，替代两套独立 case 译码与选择逻辑。收益来自更少的译码与 MUX，选择深度也缩短，因此面积与延时同降。这是本次最值得复用的 RTL 规则，应抽象为“互补控制分支合并 / 公共谓词共享”。
2. **等价网表回写 / ABC 重构（另外 2 个严格 WINNER：面积 −7.54% / 延时 −2.07%，面积 −3.47% / 延时 −2.17%，均 VERIFIED-SAT）。**
   这两份赢家不是手写 RTL，而是把设计经 Yosys/ABC 等价重构后回写成结构化网表（`Generated by Yosys`），再走同一 full_sta 流程。功能由 SAT 证明不变，但 ABC 的起始 AIG/映射改变，从而同时降面积和延时（分别对应 `xsafe-simple-bal` / `xsafe-resyn2rs` 一类配方）。技能库应把它列为独立的“网表级等价重构”通道，**不要**把其收益误归因为某种手工 RTL 写法；同时回写网表损失可读性，需保留原 RTL 与等价证据。
3. **Near-miss PASS：方向对、时序还差一点（不能当 WINNER 发布，可作下一轮修复素材）。**
   - **符号-幅值分支统一，但保留并行加/减**：把互斥分支里的宽位加、减提取为并行两支，再用同号/大小/零检测统一计算符号与幅值选择（必须覆盖零结果与异号大小比较）。面积 −3.82% / 延时 +0.31%，VERIFIED-SAT。延时只超红线 0.31%，是“安全版”共享；比把加、减融成单器（见 4.3）的延时代价小得多。
   - **比较器与减法器保持并行，只做位宽/符号扩展清理**：删除重复的零扩展、强制类型转换与冗余逻辑，直接复用减法结果作为余数，但比较仍由独立比较器完成。面积 −1.75% / 延时 +4.32%，VERIFIED-SAT；虽不是严格赢家，但证明清理位宽有收益。
   - **删除重复/不可观测的累加寄存器 + 显式保留首拍旁路加载**：源级删除不可观测的重复寄存器不改变综合后的 `seq_area`（Yosys 本来就能优化掉它），但可解除共享/优化障碍；同时把首拍加载与后续累加明确分开，不把门控塞进加法器输入端。面积 −3.92% / 延时 +2.43%，VERIFIED-INDUCT；`seq_area` 不变。相反，把操作数门控送进加法器的版本延时 +34%（见 4.3）。
   - **旧状态单次译码 + 共享 ±1 线网**：把指针/标志的多次阻塞赋值重算改成一次旧状态译码，复用 ±1 结果；保持原更新顺序，不动存储写地址/回绕定义。面积 −2.92% / 延时 +1.05%，VERIFIED-INDUCT；`seq_area` 不变。这是时序电路里相对安全的方向，但延时仍略超 +1%，属于 near-miss PASS。

### 4.3 最容易让 `delay_ps` 爆炸的改写（anti-pattern）

1. **强制把互斥的宽位加/减法合并成单个受控加/减法器（操作数取反 + 进位注入：本次 29 个此类候选，面积 −8%~−44%，延时 +24%~+60%）。**
   做法是把同号分支改成“取反/选择后的一个加法器 + LSB 进位注入”，再把借位/符号/零检测接到该加法器的进位/输出。面积确实大降（本次同类最高 −44.1%），但取反、操作数选择、进位输入都在进位链前面，符号与零检测又依赖进位输出，形成“取反/选择 → 加法器 → 符号/零检测”的长串行路径。本次这类单器融合写法有 29 个去重候选，全部延时超 +24%（最高 +59.6%）。**除非时序余量很大或关键路径不经过该运算器，否则优先保留并行加/减 + 结果选择。**
2. **用减法器的借位/符号/零标志替代独立比较器（比较-减法融合：本次 4 个此类候选，面积 −5%~−21%，延时 +42%~+66%）。**
   在“比较 → 条件减法 → 余数/商选择 → 下一级”的级联数据通路里，把比较换成“先做 x − y，再看符号位/是否为零”。这会省掉比较器、面积大降，但比较结果要等减法进位链结束，然后还要驱动余数 MUX 才能进入下一级；本来并行的两条路径被串成一条。本次这类改写有 4 个延时超 +42%（最高 +66.2%）；仍保留独立比较器的版本为 +4.3%~+4.8%，是 near-miss PASS。**保留独立比较器、只共享减法结果是更安全的做法（4.2 的 near-miss 即如此）。**
3. **用操作数门控/清零基替换首拍加载分支，让每一拍都过加法器（面积 −6.6%，延时 +34.5%）。**
   把“首拍载入、后续累加”的选择从结果侧移到加法器输入侧（首拍把反馈值清 0 后仍送入加法器）可省掉宽位结果 MUX，面积比保留旁路加载的版本多省约 2.7 个百分点；但计数/使能译码 → 操作数门控 → 加法器 → 寄存器成为新的关键路径，延时从 +2.4% 升到 +34.5%。**时序优先时应保留显式的首拍旁路/载入分支，不要把控制门控放到算术进位链前面。**
4. **时序状态改写：组合次态 + 独立时序块、指针 ±1 共享、少映射 1 个 DFF 的“看似双赢”（`seq_area` −4.522 µm²；本次 `seq_area` 下降的 24 个候选中 22 个属于这类）。**
   把阻塞赋值状态机拆成“组合次态 + 单独时序块”并共享指针加减，确实可能删掉 1 个状态触发器（−4.522 µm²）并把组合面积最多降 −14.9%，个别甚至延时 −4.9%，但本次这 24 个候选无一通过红线：17 个延时超 +5%（最高 +61.4%），4 个进入 near-miss 后等价性失败，2 个面积不达标，1 个严格 PPA 双达标却在仿真中首失配。高发语义坑是：指针/状态更新后移或共享后，存储写地址、清空/使能、空/满回绕标志没有同步按新指针/新次态计算；把指针压缩位宽时丢掉空/满边界状态；把更新重算移到旧/新状态不一致的位置。**这类改写不能凭 PPA 直接收；本轮 0 个通过等价性。**
5. **用“拼接/重复进位/重复操作数”替换多操作数加法或压缩进位链（面积 −3.2%、`seq_area` 少 6 个带复位触发器的伪双赢）。**
   例如把三操作数加法改写成两个拼接操作数相加的“进位融合/重复注入”写法，面积和延时表面都好看，但多注入了一次进位/操作数，BMC 直接给出反例。**凡是改变进位、符号、零检测边界定义来省逻辑的改写，等价性风险最高；必须做全输入/多拍证明，不能只看小样本仿真。**
6. **符号-幅值分支统一时丢失符号/零/大小边界（错误合并加、减分支：面积 −23.4%、延时 −2.0% 的严格 PPA 假赢家，SAT 反例）。**
   本次有候选把异号分支的幅值都映射成同一个加法结果、符号判定也做了错误的简化，面积/延时表面双优（−23.4% / −2.0%），却被 SAT 检出反例。泛化：符号-幅值类改写必须逐一覆盖“同号、异号且前者大、异号且后者大、零结果”四类边界；为共享运算器而牺牲符号/幅值语义是最贵的错误。**这类改写即使 PPA 严格双达标也必须先过形式等价。**
7. **纯 PPA 驱动的选择树/掩码/常量折叠局部变形（面积 −5.2%、延时 +3.9% 的近赢，SAT 反例）。**
   只替换几处掩码/选择器的输入或常量绑定，就可能省 5% 面积，但破坏了级联选择网络的中间级连接或进位/极性语义。**等价性验证必须作为最后闸门：本次 16 次等价性验证有 8 次 FAIL（3 个严格 PPA 双达标者被拦下、5 个 near-miss Top3 被拦下），只看 PPA 会误收。**

### 4.4 可直接写入下一版技能库的规则（摘要）

- **收录（按优先级）**：互补控制分支合并（严格赢家，面积/延时同降） > 保留并行算术的符号/分支统一与位宽清理（near-miss，可结合时序修复） > 旧状态单次译码/共享 ±1 的等价安全控制化简（near-miss） > 网表级等价重构通道（ABC 配方，独立于手写 RTL）。
- **降权/默认拒绝**：任何 `seq_area` 下降的改写（本轮 24/24 未过红线）；单器融合（宽位加减、比较-减法）；操作数门控进加法器；指针/状态次态后置或位宽压缩；重复进位/操作数注入类算术改写。
- **流程红线**：先 PPA 后等价性只可用于省时间（只验严格双达标 + near-miss Top3），但**任何要进入 WINNER/技能库的候选必须 `equiv == PASS`**；full_sta 下以 `delay_ps` 为主红线，`ltp` 只作参考。若按旧 `ltp` 判断，本次 77 个“看似合格”中只有 3 个是真赢家，其余大量延时爆炸候选会被误收。

## 5. 复核方式与产物说明

- 逐候选全部指标：`mining_all.csv`（含 `all_sources`、`area_better/delay_ok`、`near_miss_selected`、`equiv_status/evidence`、`verdict`、`fail_reason`、各阶段耗时）。
- 原始日志：`work/baseline/<case>/score_baseline.log`、`work/synth/<case>/score_<candidate_id>.log`、`work/equiv/<case>/<candidate_id>/equiv.log`（及 equiv_agent 的 report/tb/vcd）。
- RTL 副本与 diff：`winners/<case>/<candidate_id>.v`、`winners/near_miss/<case>/<candidate_id>.v`、`winners/index.csv`、`work/diffs/<candidate_id>.diff`。
- 固定候选快照：`work/candidate_manifest.json`（含 416 个历史文件的 264 个公开候选归属、去重来源列表；`--refresh-candidates` 才会重建）。
- 复算命令（PowerShell 5.1）：`python scripts/mine_history_sta.py --refresh-candidates --exclude-substring abl_ --no-cache`；只重渲染本报告与 winners 索引：`python scripts/mine_history_sta.py --summarize-only`。
- 约束：未修改 `agent/`、`prompts/`、`run_agent.py`、`experiments/results.csv`、`experiments/results_sta.csv`、`case/`、`out_agent/`、`work_agent/`、`docs/reports/大作业最终方案报告.md`；本脚本只在 `experiments/sta_mining/` 写文件。

