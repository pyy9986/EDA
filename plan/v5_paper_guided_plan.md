# 基于 7 篇顶会/前沿论文的 `v5` 多方案优化与消融实验规划书

> 基准版本：`v4e_hybrid_compact`（公开集 7/8，平均面积 `-11.02%`，平均深度 `-5.74%`，总 Token `65,727`，总耗时 `254.14s`，归一化分 `20.26/30`；无 TB 盲测集 1/2，平均面积 `-1.32%`，总 Token `16,416`，归一化分 `14.83/30`）。  
> 配套执行指令见：[v5_ai_prompts.md](file:///d:/EDA/project/opti_demo-main/plan/v5_ai_prompts.md)（可直接复制喂给其他 AI 代理分方案实现与跑消融）。  
> 基础交接信息见：[handoff_continue_opt.md](file:///d:/EDA/project/opti_demo-main/plan/handoff_continue_opt.md)。

---

## 一、7 篇论文与本项目约束的适配与甄别

本项目有 5 条不可违背的硬红线：
1. 模型锁定为轻量 **`deepseek-flash`**（低 API 预算）；
2. 官方 Yosys + ABC + Nangate45 综合评分口径不可改动；
3. 严格接受门槛：`equiv == PASS && opt_area < base_area && opt_depth <= base_depth`；
4. 100% 通用泛化、零模块名/用例名硬编码；
5. 隐藏集（30 分）全为**无预置 TB 的复杂时序电路**，且课程评分 $S_{opt} = 0.5 S_{area} + 0.3 S_{delay} + 0.1 S_{token} + 0.1 S_{runtime}$ 强约束 Token 与耗时。

对照 `docs/paper/` 全部 7 篇 PDF 原文，将其方法价值与迁移边界划分如下：

| 论文（原文核对） | 会议/状态 | 对 `v4e → v5` 的核心启发（可直接落地） | 不可直接照搬的边界 |
| :--- | :--- | :--- | :--- |
| **Dr. RTL** (`2604.14989v3.pdf`) | ICCAD 2026 | ① **细粒度关键路径→RTL 定位**（消融第一影响因子：去掉后 WNS 从 `21%→9%`）；② 置信度分级 + 明确 `Avoid` 的匿名技能卡 | 主实验为 Claude Opus + 商业 DC/SEC；Fig. 8 显示弱模型（8B/Haiku）收益骤降且 SEC 通过率暴跌 |
| **ARES** (`2607.27879v2.pdf`) | ASP-DAC 2027 | ① **加权 patience 计数器**（`stall +1`，`fail +w (w≈2.8–4)`，小增益不完全清零）驱动“廉价起步→停滞升级”；② **等成本记忆消融**：工程化记忆在等成本下未必优于无记忆，须实证 | `deepseek-flash` 无 Opus 式多档 reasoning effort，需映射为系统级计算阶梯；不可把“记忆无用”泛化为绝对结论 |
| **REFORGE** (`2611.33748v1.pdf`) | DATE 2027 | ① **有界形式化 BMC**（步长 $k$ 随状态位宽自适应）+ 分级验证证据（`VERIFIED > BOUNDED-k > UNCHECKED`）；② **结构化阻塞门诊断**；③ **同 PPA 综合后真去重**（408/408 同 PPA 对全等价）；④ 按电路画像投影**正交变换轴** | 原文是 Bug/CWE 修复器，非 PPA 优化器；工具链重，仅抽取轻量诊断/BMC/去重机制 |
| **Dr. RTL Invited** (`2611.13713v1.pdf`) | ASP-DAC 2027 Invited | RTL 优化后继续做**综合层优化**可叠加收益（Yosys+ABC 算法演化平均面积 `-10.6%`、延时 `-9.1%`） | 代码演化综合算法成本高、DC 调优平均面积 `+1.6%` 触面积红线；转为 **Post-LLM 0-Token ABC 精炼** |
| **Bottleneck Co-Opt** (`2611.29582v1.pdf`) | arXiv 预印本 | ① **算术进位链改 RTL/RTLIL、控制译码改 ABC** 的区域协同（Fig. 1）；② **整设计 PPA 贪心整合**（消融第一影响因子：去掉后面积由 `-1.23%` 恶化为 `+1.91%`） | GNN + GP/BO + 改写 ABC C++ 源码太重且无成本报告；蒸馏为 **0-Token DAG 关键锥分区 + 多起点竞争** |
| **RTL-BenchLS** (`2606.08976v2.pdf`) | arXiv 预印本 v2 | 证明强模型在多模块/长上下文下性能断崖（`74.2→20.8`），支撑对 `deepseek-flash` 坚持 **局部补丁 + 局部聚焦**；可用于构建更多自测盲测样例思路 | 纯生成/补全/调试基准，**不是 PPA 优化方法，也不是无 TB 形式化验证方法** |
| **QiMeng-TheoremV** (`2611.36857v3.pdf`) | arXiv 预印本 v3 | 保留 word-level 信号与层次可降低形式化复杂度（呼应 Phase 2/3 RTLIL 词级改写） | Lean 4 单证明耗时 6.8–29.6h、2.4M–63.6M tokens，不支持 X/Z，当前预算下**不可落地**，仅写长期展望 |

---

## 二、5 套正交、可独立消融的 `v5` 优化方案

为了便于分发给不同 AI 并严格做消融归因，将优化方向拆为 **5 套彼此解耦的独立方案**（其中方案 A、D 为 **0-Token 纯本地离线方案**，完全不花 DeepSeek API 额度）：

### 方案 A（P0 · 0 Token）：本地跨层深度救活 + 多起点竞争 + 关键锥分区（`v5a_local_coopt`）
- **理论来源**：*Bottleneck Co-Opt*（Fig. 1 算术/控制分工 + Sec. IV-B 整设计贪心整合）+ *Dr. RTL Invited*（跨层叠加）。
- **直击代码痛点**：
  1. `agent/local_opt.py` 的 `rescue_near_best_with_abc()` 目前只跑 3 条纯门级 AIG 配方，**从未调用已有的 Phase 2/3 RTLIL 并行前缀（`sklansky-arith` / `cmp-sub-all-sklansky`）来拉回 `near_best` 的进位链深度**；
  2. `run_local_cross_layer()` 串行用 Phase 1 结果覆盖 Phase 4 种子，导致 `case8` 被 `src-cond-negate`（`-1.78%`）劫持，错失直进 Phase 4 的 `-6.80%`；
  3. `partition_2state_subcircuit()` 把整个 2-state 组合逻辑切为单块并施以单一 ABC 配方，导致 `case1`（`xsafe-deepsyn -15.5%, ltp=4>3`）与 `hidden_sim_02`（`xsafe-share -6.8%, ltp=97>86`）因关键路径超深而被整体淘汰。
- **核心改动**：
  1. **多起点竞争进 Phase 4**：保留 `{baseline, phase1_best, phase2_3_best}`（按结构摘要去重，最多 3 个种子）共同竞争 Phase 4，按整设计官方口径择优；
  2. **两段式 `near_best` 0-Token 救活**：`rescue_near_best_with_abc` 升级为 `rescue_near_best_cross_layer`，先尝试 `RTLIL Sklansky/cmp-sub` 压缩算术深度 → 再接扩展的深度优先 ABC 配方（如 `balance; rewrite -l; refactor -l; balance; rewrite -z -l; balance`、`&get -n; &st; &dch -f; &if -K 4; &put` 等）；
  3. **0-Token 关键锥/非关键锥分区混合配方**：在 Yosys JSON 2-state DAG 上计算各单元前向/反向拓扑层级，按 slack 拆成 `critical_cone`（保留结构或跑深度优先 ABC）与 `off_critical_cone`（跑 `xsafe-deepsyn` / `share -aggressive` 压面积）。
- **主要靶心**：`case8`（`-4.46%→-6.80%`）、`case5`（救活 `-15.3%, ltp 53→51`）、`hidden_sim_01`（救活 `-4.8%, ltp 76→71`，盲测 `1/2→2/2`）、`case1`/`case4`/`hidden_sim_02` 突破面积-深度权衡。
- **API 成本**：纯本地测试 **0 Token**；接全流程验证约 `~65k` Token（与 `v4e` 持平或更低）。

---

### 方案 B（P0/P1 · 低 Token）：0-Token 关键路径→RTL 源码定位 + 结构化反例诊断 + 正交变换轴（`v5b_path_diag`）
- **理论来源**：*Dr. RTL*（Sec. 4.1.2 & Sec. 5.5 关键路径反馈消融第一名）+ *REFORGE*（Sec. III-B 结构化阻塞门诊断 + 正交探索轴）。
- **直击代码痛点**：
  1. `agent/eda.py` 当前只把 `ltp` 截成前 3 步+后 2 步的内部 `$abc$...` 门名，`classifier.py` 甚至 `del ltp_steps`，导致弱模型 `deepseek-flash` 在 `depth_fix` 和 `refine` 时只能“猜哪段代码超深”；
  2. `prompts/rtl_repair.md` 只塞 900 字原始日志截断，未结构化提炼失败阶段、失配周期/阶段、输出差异位掩码 `gold^opt`；
  3. R2 `refine` 仅靠一句“不要重复历史”，`deepseek-flash` 仍容易在同一种思路上打转。
- **核心改动**：
  1. **0-Token Path-to-RTL 定位器**（`agent/eda.py`）：提取 `ltp` 真实起点信号→终点信号、路径上残留的 RTL 信号名与门类型统计（`XOR/MUX/AOI` 占比），并回溯定位原始 RTL 对应 3–8 行源码片段，注入 `BEST_SUMMARY` / `NEAR_SUMMARY`；
  2. **结构化修复诊断**（`agent/eda.py` & `prompts/rtl_repair.md`）：将失败反馈固定为 4 槽位：`[阻塞门类型]` + `[首次失配周期/阶段（复位/保持/计算）与输入向量]` + `[差异位掩码 gold^opt]` + `[若连续同失败签名，强制切换修复假设]`；
  3. **画像投影正交变换轴**（`agent/classifier.py` & `agent/prompts.py`）：按静态画像自动激活适用轴集合（如 `arith_share` / `carry_prefix` / `decode_flatten` / `reg_prune` / `mux_spec`），记录已尝试轴，R2 与 Portfolio 分支强制选未探索轴。
- **主要靶心**：提升 `deepseek-flash` 单次改写与修复成功率（直接缓解 *Dr. RTL* Fig. 8 弱模型 SEC 通过率低的问题），重点改善 `case3`/`case5`/`case7`/`hidden_sim_01`。
- **API 成本**：单次仅增 ~80–120 prompt tokens，全集 8 用例约 `~55k–68k` Token。

---

### 方案 C（P1 · 降本增效）：ARES 风格双向自适应成本调度 + 按需 Portfolio + Post-LLM 0-Token 精炼（`v5c_ares_schedule`）
- **理论来源**：*ARES*（Sec. 3.1 & 3.3 加权 patience 升级与成本意识）+ *REFORGE*（Sec. V-C/D 综合后同 PPA 去重与前缀缓存）+ *Dr. RTL Invited*（RTL 后叠加综合精炼）。
- **直击代码痛点**：
  1. `results.csv` 显示 `v4e` 的 **10/10 用例全部跑满 `max_rounds=2`**（因 `patience=2 == max_rounds=2`），在 `case1`/`case2`/`case4`/`case7`/`hidden_sim_02` 上浪费了约 30%–45% 的 Token 与运行时间；
  2. `case3` 在 `v3` 靠 2 路 Portfolio 拿到 SAT 证明的 **`-8.74%, ltp=28`**，而 `v4e` 关闭了默认 Portfolio 仅剩 `-0.94%`；
  3. Portfolio 当前未做 1s PPA 预筛与综合后去重，且 LLM 拿到 `NEW BEST` 后未触发 0-Token `xsafe-ABC` 免费叠加精炼。
- **核心改动**：
  1. **ARES 风格双向调度器**（`agent/graph.py`）：维护加权停滞计数 $C$（`PRESCREEN_SKIP`/`DUP_SKIP`/无增益 `+1`，`SYNTH_FAIL`/`EQUIV_FAIL` `+2`，显著新最优清零）：
     - **早停省成本**：若本地 0-Token 已显著接受（如面积已降 $\ge 2\%$ 或深度已压低）且 R1 LLM 为 `PRESCREEN_SKIP` / `DUP_SKIP` / 无增量（且无 `near_best`），R1 后直接早停；对小规模近最优电路（如 `case2` 特征：纯组合、面积 `<120`、本地 0 收益且 R1 无改善且无 `near_best`）同样 1 轮早停；
     - **精准升级**：当 `circuit_type == "comb"` 且含 `C`/`D` 标签、本地收益 `<2%` 时，放行 1 次 2 路正交 Portfolio（且内部补入 **1s Yosys PPA 预筛 + `(area, depth, cell_counts)` 综合后去重**，仅对优于当前最优/near_best 的分支跑等价检查！）；
  2. **Post-LLM 0-Token 跨层精炼**：当 LLM 产生 `NEW BEST` 时，对其紧凑 RTL 自动跑 2–3 条快速 `xsafe-ABC`（`~3s, 0 Token`），更优且等价 PASS 则直接叠加；
  3. **固定前缀缓存优化**（`agent/llm_client.py` & `agent/prompts.py`）：拆分为稳定 `system` 前缀 + 动态 `user` 尾段，提升服务端 Prompt Cache 命中率。
- **主要靶心**：总 Token 压低 **30%–45%**（`65k → ~38k–45k`）、总耗时压低 **25%–35%**，同时在 `case3` 冲击 **`-8.74%`**、在 `case6`/其他 LLM 胜出用例上 0-Token 叠加额外面积/深度收益。

---

### 方案 D（P1 · 0 Token · 30 分隐藏集护城河）：时序有界形式化 L1c BMC + 分级证据链（`v5d_seq_bmc_equiv`）
- **理论来源**：*REFORGE*（Sec. III-A/C 有界模型检查 `k = min(64, 2w+d)` 与 `VERIFIED > BOUNDED-k > UNCHECKED` 证据分级）。
- **直击代码痛点**：
  - 当前 `equiv_agent.py` 对时序电路只跑无界 `equiv_induct -seq 10`（对迭代 FSM/FIFO 几乎必未决），然后完全依赖 L2 随机仿真。在**无预置 TB 的 30 分隐藏集**上，一旦随机激励漏掉复位/边界/corner 周期 Bug，线上被官方 TB 判 `FAIL` 会直接 0 分！
- **核心改动**：
  1. 在 `equiv_agent.py` 的 `run_formal_equiv()` 中，当 `equiv_induct` 未决且识别出单时钟 + 复位信号时，增补 **L1c 轻量有界时序 SAT（BMC，3–5s 硬超时）**：用 Yosys `miter -equiv -flatten -ignore_gold_x` + `sat -seq K -set-at 1 <rst>=<active> -set-at 2..K <rst>=<inactive> -prove trigger 0`（自适应 $K \in [6, 12]$）；
     - 若找到反例 → **立刻判定 FAIL** 并解析精确周期与输入/输出反例向量（可直接反哺方案 B 的结构化诊断！）；
     - 若无反例/超时 → 无缝继续执行 L2 增强仿真（绝不把 `BOUNDED-k` 误当完整无界证明单独放行）；
  2. **分级验证证据记录**（`equiv_agent.py` / `agent/report.py`）：在日志、`report.md` 与 `results.csv` 区分 `VERIFIED-SAT`、`VERIFIED-INDUCT`、`BOUNDED-k+SIM`、`SIM-TB`、`SIM-AUTO`，杜绝只记模糊的 `PASS`。
- **主要靶心**：把隐藏时序盲测的假阳性（漏检 Bug）概率压到接近零；强化 `scripts/test_equiv_v3.py`（可新增 C 组隐蔽 corner-case 注入 Bug 验证 BMC 拦截率）。
- **API 成本**：**0 Token**。

---

### 方案 E（P1/P2 · 专项科学消融）：脱敏置信度技能库 + ARES 式等成本三组对照消融（`v5e_skill_ablation`）
- **理论来源**：*Dr. RTL*（Sec. 4.2 & 6.1 匿名 `Pattern–Strategy–Avoid` + 置信度）与 *ARES*（Sec. 3.2 等成本记忆消融的正面交锋！）。
- **直击代码痛点**：
  - 当前 `experiments/v4_skills.json` 含具体信号名（`SP`、`FULL`、`dividend_save`、`dataOut`）和无意义十六进制反例；
  - *Dr. RTL* 声称技能库显著提分（WNS `14%→21%`，SEC `78%→86%`），而 *ARES* 声称等成本下工程化记忆无可靠收益。**到底在 `deepseek-flash + Yosys` 下哪种结论成立？这是大作业报告极有学术深度的消融亮点！**
- **核心改动**：
  1. 清洗 `experiments/v4_skills.json` 为 100% 匿名通用的短条目（高置信 `skills` + 明确 `avoid` 反模式，单条 ≤60 字），并在 `agent/experience.py` 的写入函数加反泄漏过滤（禁止写入具体端口/信号名与十六进制常量）和置信度/通过率字段；
  2. 为 `run_agent.py` / `agent/prompts.py` 增加 `--skill-mode off|always|on_stall` 开关，做严格 3 组对照实验：
     - `v5e_skill_off`（禁用经验库）
     - `v5e_skill_always`（每轮注入脱敏精简库）
     - `v5e_skill_stall`（仅在 R1 停滞/失败后注入，省首轮 Token）
  3. 按课程完整公式 $S_{opt}$ 计算净收益，用真实数据决定主流程默认开/关/按需模式。

---

## 三、消融实验执行矩阵（控制变量，唯一事实来源 `experiments/results.csv`）

建议每个方案都在**独立 git 分支**或独立 `--exp-tag` 下验证，最后按实测净分筛选胜出模块合体为 `v5_final`：

| 实验标签 (`--exp-tag`) | 对应方案 | 控制变量（相对 `v4e_hybrid_compact`） | 预计 API Token | 验证核心假设 |
| :--- | :---: | :--- | :---: | :--- |
| `v5a_local_only` / `v5a_blind_only` | **方案 A** | 仅跑 `--max-rounds 0`（多起点 + 跨层救活 + 关键锥分区） | **0** | 0-Token 下限能否从 `v4b` 的 `18.51/30` 跃升至 `>20/30`，盲测能否突破？ |
| `v5a_hybrid` / `v5a_blind` | **方案 A** | 方案 A + 原 `v4e` LLM 闭环 | ~65k / ~16k | `case5` 与 `hidden_sim_01` 的 `near_best` 能否被 0-Token 跨层救活？ |
| `v5d_equiv_bench` | **方案 D** | 仅改 `equiv_agent.py` + 跑 `test_equiv_v3.py`（+新增隐蔽时序 Bug） | **0** | L1c BMC 能否拦截纯随机仿真漏检的时序 corner Bug 且耗时可控（<4s）？ |
| `v5b_path_diag` / `v5b_blind` | **方案 B** | 仅合入 Path-to-RTL 定位 + 结构化诊断 + 正交轴 | ~60k / ~15k | 细粒度关键路径反馈能否显著提高 `deepseek-flash` 有效改写率与 `depth_fix` 成功率？ |
| `v5c_ares_sched` / `v5c_blind` | **方案 C** | 仅合入 ARES 双向调度 + 按需 Portfolio + Post-LLM 精炼 | **~40k** / **~10k** | 能否在压降 30%–45% Token/耗时的同时收复 `case3 -8.74%`？ |
| `v5e_skill_off` / `always` / `stall` | **方案 E** | 脱敏技能库三档对比（公开 + 盲测） | 3 组对照 | 在 `deepseek-flash` 上验证 *Dr. RTL* vs *ARES* 关于长期记忆的实证分歧 |
| `v5_final` / `v5_final_blind` | **合体版** | 合入所有**实测正收益**方案，禁用负收益项 | 目标 `<45k` | 冲击公开集 **7/8 或 8/8、面积 `-13%~-16%`、归一化分 `>23/30`**；盲测 **2/2** |

---

## 四、大作业报告写作时的论文引用避坑清单（防误用核对）

给后续写报告的 AI（或你自己）务必遵守以下边界：
1. **作者与状态准确**：
   - ARES 作者为 **Stef Cuyckens, Mihaela Jivanescu, Jun Yin, Chao Fang, Marian Verhelst**（KU Leuven & Nokia Bell Labs，ASP-DAC 2027），不要误写错作者。
   - 权威正式录用三篇：**Dr. RTL (ICCAD 2026)**、**ARES (ASP-DAC 2027)**、**REFORGE (DATE 2027)**；`2611.13713v1` 是 Dr. RTL 团队的 ASP-DAC 2027 Invited Paper（作补充引用，不算独立新方法）；其余三篇（Bottleneck Co-Opt、RTL-BenchLS、QiMeng-TheoremV）均须标明 **arXiv 预印本**。
2. **禁止跨模型/跨工具直比百分比**：
   - 不把 Dr. RTL（Opus + DC，WNS +21.3%）、ARES（Opus 4.6/GPT-5.5 + DC/PrimeTime，FoM 降 22–34%）、Bottleneck Co-Opt（ASAP7，负 slack 跨零 WNS +103%）的绝对数字直接和本项目的 Yosys+Nangate45 面积/深度百分比横向比较；只引用其**方法机制与消融结论**。
3. **禁止张冠李戴**：
   - 不把 **REFORGE** 说成 PPA 优化器；不把 **RTL-BenchLS** 说成无 TB 形式化验证方法；不把 **BOUNDED-k** 写成无界完备证明；不把 **QiMeng-TheoremV** 或 **GNN+GP/BO** 写成当前已落地模块（仅写入“局限与未来展望”）。
