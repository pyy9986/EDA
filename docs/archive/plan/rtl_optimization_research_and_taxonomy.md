# RTL 自动优化前沿调研与题型分类优化战术手册

> **文档定位**：在不改动任何业务代码的前提下，基于本项目 `v1_baseline` 实测综合日志、8 个公开用例源码，以及 2024–2026 年前沿论文与开源仓库调研结果，系统回答三个核心问题：
> 1. 为什么当前 `v1_baseline` 只有 **1/8** 拿到正收益？
> 2. 学术界与开源界是怎么把 RTL 面积/延时降下来的？哪些方法适合本项目？
> 3. 我们的数据集属于哪几类题型？如何针对不同方向做通用、可迁移到 Hidden Case 的定向优化？

---

## 第一章：根因诊断 —— 为什么当前 `v1_baseline` 仅 1/8 正收益？

根据 [results.csv](file:///D:/EDA/project/opti_demo-main/experiments/results.csv) 与 [batch_summary.md](file:///D:/EDA/project/opti_demo-main/out_agent/v1_baseline/batch_summary.md) 的实测结果，8 个公开用例中仅有 `case3`（`fixed_point_subtractor`）被接受（面积 `-16.67%`、深度 `-28.12%`），其余 7 个全部 `FALLBACK`。

逐一对照 `work_agent/v1_baseline/case*/score_baseline.log`、`out_agent/v1_baseline/case*/report.md` 和候选 RTL 源码，可以提炼出 **4 大核心瓶颈**：

### 1.1 `ltp` 护栏导致“临门一脚”被直接丢弃，且缺乏深度修复闭环

多个用例实际上**已经成功大幅降低了面积**，只是逻辑深度 (`ltp`) 比基线略超 1–4 级，结果被 `is_better_candidate()` 一刀切丢弃、直接回滚基线，下一轮又回到原点重复盲改：

| 用例 | 基线面积 (µm²) | 候选面积 (µm²) | 面积变化 | 基线 `ltp` | 候选 `ltp` | 失败原因 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `case1` `barrel_shifter` | 44.688 | **39.368** | **-11.90%** | 3 | 4 | `depth_exceeds_baseline (4 > 3)`，连续 2 轮重复输出同构方案 |
| `case4` `div_16bit` | 794.010 | **759.696** | **-4.32%** | 61 | 62 | `R2-fix1` 等价 PASS，仅深度超 1 级被丢弃；`R1`/`R2` 初稿面积甚至降到 `559.664`/`582.008`（-26%～-30%）但因 `EQUIV_FAIL` 失败 |
| `case5` `verified_accu` | 76.342 | **74.480** | **-2.44%** | 51 | 55 | 连续 2 轮等价 PASS，但 `ltp` 从 51 升到 55 被丢弃 |

**核心问题**：状态机只有 `Best-so-far`（要求严格满足 `ltp <= base_depth`），没有 **Pareto 次优解缓存**，也没有针对“面积已大幅下降但 `ltp` 略超”的 **Depth-Fix（定向压深度）模式**。

### 1.2 无效的“表面优化”与复读机现象

- **`case5` (`verified_accu`)**：LLM 在 [r1_fix0_cand.v](file:///D:/EDA/project/opti_demo-main/work_agent/v1_baseline/case5/r1_fix0_cand.v) 中删掉了看似冗余的 `data_out_reg`，但实际上 Yosys 的 `opt_clean` 在基线综合中**早已把未驱动输出的寄存器自动清除了**，所以删它本身对综合面积没有任何贡献。
- **`case2` (`fp_rounding`)、`case7` (`verified_adder_64bit`)、`case8` (`verified_radix2_div`)**：由于当前 [rtl_optimize_v2.md](file:///D:/EDA/project/opti_demo-main/prompts/rtl_optimize_v2.md) 只给了泛泛的“挖掘 CSE / 合并寄存器”建议，且**强制禁止任何思考/分析文字**（只允许输出一个代码块），模型在缺乏战术锚点时退化为“保守照抄”或“语义不变但网表一模一样的等价改写”：
  - `case2` 两轮都是 `88.046 / ltp=11`；
  - `case7` 两轮都是 `485.716 / ltp=68`（甚至 [r1_fix0_cand.v](file:///D:/EDA/project/opti_demo-main/work_agent/v1_baseline/case7/r1_fix0_cand.v) 与基线几乎逐字一致）；
  - `case8` 两轮都是 `238.602`（第 1 轮 `ltp` 还恶化到 `86`）。

### 1.3 等价性失败集中在细微语义陷阱

- **`case4` (`div_16bit`)**：原代码比较条件写的是严格小于 `b_reg < candidate`（而非通常教科书里的 `<=`），LLM 在重写“简化版除法器”时习惯性改成了 `>=` / `<=`，直接触发 `EQUIV_FAIL`。
- **`case6` (`LIFObuffer`)**：原代码在 `always @(posedge clk)` 时序块中通篇使用了**阻塞赋值 `=`**，且存在非常规语义：
  - `Rst == 1` 时**不复位 `FULL`**，保持原值；
  - `Rst == 0` 时先默认 `dataOut = 4'hx`，且 push 分支修改 `SP` 后用新 `SP` 立即更新 `FULL`/`EMPTY` 与 `stack_mem[SP]`。
  - LLM 按常规教材重写成非阻塞赋值 `<=` 或清零 `FULL` 后，立刻导致 `EQUIV_FAIL`。
- **`case3` (`fixed_point_subtractor`)**：虽然 `v1_baseline` 中唯一通过了测试并降了 `-16.67%`，但其 [optimized.v](file:///D:/EDA/project/opti_demo-main/out_agent/v1_baseline/case3/optimized.v) 第 28 行仍保留了一个隐藏缺陷风险——原代码用 `res[N-2:0] == 0`（即 `sum_ab == 0`，当 `mag_a + mag_b` 发生 31 位回绕溢出为 0 时为真）判断符号位，而 `optimized.v` 改成了 `eq`（`mag_a == mag_b`）。这说明**纯仿真 Testbench 存在漏检隐患**，后续加强形式化等价检查（L1）至关重要。

### 1.4 当前 Yosys 评分脚本的底层机制特征（关键 EDA 发现）

检查 [eda.py](file:///D:/EDA/project/opti_demo-main/agent/eda.py#L141-L146) 与 `score_baseline.log`，当前综合脚本为：

```tcl
read_verilog -sv <rtl>;
read_liberty -lib <lib>;
hierarchy -top <top>; proc; opt; techmap; opt;
abc -liberty <lib>; stat -liberty <lib>; ltp
```

这一命令链有 **2 个直接影响所有策略评估的底层特征**：

1. **未执行 `flatten`（保留子模块层级边界）**：
   - 如 `case1`（`barrel_shifter`），24 个 `mux2X1` 子模块独立综合，每个映射为 1 个 `MUX2_X1`（1.862 µm²），总面积 `44.688 µm²`，`ltp = 3`（因为 `ltp` 统计顶层只看到 3 个子模块实例）。
   - 未展平导致 Yosys 无法跨边界把 `in1=1'b0` 传播到 `mux2X1` 内部，但也让 24 个 `MUX2_X1` 天然形成了极低的基线 `ltp = 3`。如果 LLM 把它展平成普通门级逻辑，哪怕面积下降，级数也很容易从 3 变成 4。
2. **未执行 `dfflibmap`（触发器未映射到工艺库）**：
   - 时序电路（`case5`–`case8`）中的所有寄存器保持为 Yosys 内部原语 `$_DFF_*` / `$_DFFE_*` / `$_SDFF*`，在 `stat -liberty` 中面积显示为 `unknown`（计为 `0.000`）。
   - 因此当前报告里的 `Chip area` **几乎 100% 反映组合逻辑（数据通路、译码、控制与 MUX）面积**；
   - 同时，Yosys 的 `ltp` 在面对未映射寄存器时会穿透 FF 引脚，出现非常高的伪关键路径长度（如 `case7` 4 级流水加法器 `ltp = 68`，恰好是 4 × 17 级串行累加；`case5` 甚至出现循环警告后给出 `ltp = 51`；`case8` 给出 `ltp = 80`）。

> [!IMPORTANT]
> **工程原则（严守真实硬件 PPA 优先 + 双口径兼容）**：
> 我们的优化策略绝不依赖“钻当前 Yosys 脚本未加 `dfflibmap`/`flatten` 的空子”。所有改写都必须遵循**真实数字 IC 综合原理**：
> 1. 主攻组合算术/译码/MUX 逻辑的面积与深度压缩（在当前口径和 `dfflibmap` 口径下都能实打实受益）；
> 2. 兼顾精简无效或冗余寄存器与使能控制逻辑（一旦评测端启用 `dfflibmap`，同样能吃到大幅触发器面积收益）；
> 3. 尽量保持结构清晰、层级克制，确保在 `flatten` 与非 `flatten` 下都表现稳健。

---

## 第二章：前沿论文与开源项目调研（2024–2026）及可行性评估

针对“LLM + EDA 闭环降面积/延时”，目前最具代表性的 6 项工作与开源项目如下：

### 2.1 代表性论文与开源仓库一览

| 项目 / 论文 | 机构 / 年份 | 核心机制 | 论文报道收益 | 开源地址 |
| :--- | :--- | :--- | :--- | :--- |
| **RTLRewriter** (`arXiv:2409.11414`) | CUHK (2024–2025) | 电路划分 + 多模态/图结构分析 + **优化模式 RAG 知识库** + **Cost-aware MCTS (C-MCTS)** | Large Benchmark 相对 Yosys 面积几何平均 **0.81x (-19%)**、延时 **0.96x**；Small Benchmark 单元数 **0.77x**、线数 **0.69x** | [RTLRewriter-Bench](https://github.com/yaoxufeng/RTLRewriter-Bench) |
| **SymRTLO** | 神经符号路线 (2025) | **AST 模板 RAG** + **符号级 FSM 状态合并/化简**（处理不完全指定状态机）+ **仿真+形式化两步验证** | 在 RTL-Rewriter 基准上显著压低单元数、线数与面积（可对接 Yosys 与 DC） | [NellyW8/SymRTLO](https://github.com/NellyW8/SymRTLO) |
| **ROVER** (E-Graph) | Imperial College & Intel | 将数据通路转成 **E-Graph（等价饱和图）**，应用人类专家代数/混合精度重写规则，再用 **ILP** 提取面积或延时最优解 + 形式化等价证明 | 算术数据通路面积降幅常达 **30%–60%**，且无语义破坏风险 | 论文见 `arXiv`（搜 `ROVER E-Graph RTL`） |
| **VeriOpt** | 多角色 Agent (2025) | 拆分 **Planner / Programmer / Reviewer / Evaluator** 多角色，先诊断瓶颈并规划改造路径，再写代码并评审 | 显著提升 PPA 优化命中率与语法/功能一次通过率 | [llmveriopt-AE](https://github.com/carrotProgrammer/llmveriopt-AE) |
| **RTLScout** | Huawei CSL (2026) | 自主 Agent 代码优化 + 局部综合引导（如对子电路触发 ABC 优化）+ **算术微架构库扫描（Adder/Multiplier 前缀树与压缩树选型）** + **Elite Pool（精英池）迭代**，闭环对接 Yosys/ABC/OpenROAD | 在 ASAP7 等节点上超越常规工具基线，兼顾面积与延时 | [rtlscout](https://github.com/huawei-csl/rtlscout) / [task-level-optimization](https://github.com/huawei-csl/task-level-optimization) |
| **MasterRTL / RTL-Timer** & **Alpha-RTL** | HKUST (2024–2025) / CAS (2026) | **MasterRTL/RTL-Timer**：预综合 SOG 算子图快速 PPA/时序代理评估；**Alpha-RTL**：Test-Time Training (TTT) 用综合反馈在线更新 LLM 权重 | 分别解决评估慢与单次采样上限问题（在开源 RISC-V 模块上大幅降 ADP） | [MasterRTL](https://github.com/hkust-zhiyao/MasterRTL) |

### 2.2 结合本项目约束的可行性评估矩阵

本项目有 4 个硬约束：
1. **Token 占性能分 10%、Runtime 占 10%**（严禁盲目暴力采样）；
2. **DeepSeek 课程预算 50 元**（高峰期额度紧张）；
3. **单机 Yosys+ABC 综合极快（< 1s/次）**（不需要预综合 ML 代理模型！）；
4. **Hidden Case 全为 91–234 行复杂时序电路**（严禁硬编码规则）。

据此对上述论文技术做 ROI 分级：

| 借鉴技术 | 来源 | 适配度 / ROI | 建议态度 | 理由 |
| :--- | :--- | :---: | :---: | :--- |
| **电路类型识别 + 定向优化规则/RAG 卡片注入** | RTLRewriter / SymRTLO | **极高** | **强烈推荐** | 零额外 Token 即可把“泛泛改写”变成“精准外科手术”，直接解决 `case2/5/7/8` 无方向瞎改的问题 |
| **先规划再写码（轻量 Plan-then-Code）** | VeriOpt | **很高** | **强烈推荐** | 允许模型先输出 3–5 行瓶颈分析与改造方案（约 80–150 Token），可大幅降低等价性错误和复读机现象 |
| **算术微架构替换 & 代数重写规则提炼** | RTLScout / ROVER | **很高** | **强烈推荐** | 不必写完整 E-Graph 引擎，直接把高频规则（比较-减法合并、加减复用、CLA/CSA、迟到信号分离）沉淀进战术手册 |
| **精英池 + Pareto 次优解定向压深度（Depth-Fix）** | RTLScout / RTLRewriter | **极高** | **强烈推荐** | 本地 Yosys 只要 0.2s；保留“面积降了但 `ltp` 略超”的合法候选做定向压深度，成本远低于重新搜索 |
| **轻量 2–3 路定向分支探索（Micro-Portfolio）** | 简化版 C-MCTS | **高** | **推荐（限额）** | 只在首轮或卡住时并发/串行试 2 条截然不同的路线（如“资源共享路线”vs“微架构重写路线”），兼顾探索与 Token 成本 |
| **分层验证（形式化优先 + 增强 TB）** | SymRTLO | **极高** | **强烈推荐** | Hidden Case 无预置 TB；且 `case3` 已暴露纯仿真可能漏检溢出符号位 Bug |
| **预综合 ML 代理建模 (MasterRTL/RTL-Timer)** | HKUST | 低 | **暂不引入** | 本项目单个 case 跑真实 Yosys 不到 1 秒，直接拿真实指标比代理模型既准又省事 |
| **大深度 C-MCTS / 暴力多轮采样** | RTLRewriter 原版 | 低 | **不建议** | 会让 Token（10%）和耗时（10%）得分严重失分，且容易撞 50 元预算红线 |
| **Test-Time Training / RL 训练** | Alpha-RTL | 极低 | **不采用** | 需要 GPU 算力与本地权重，与 API 驱动的课程工程约束不匹配 |
| **从零实现 Rust E-Graph 编译器** | ROVER 原版 | 中低 | **不采用** | 工程周期过长、仅覆盖纯数据流子集，对 FSM/控制逻辑无效；提炼其代数重写规则更具性价比 |

---

## 第三章：题目数据集全景分析与 5 大电路类型分类

### 3.1 公开用例 `case1`–`case8` 全景盘点

| 用例 | 模块名 | 类型 | 行/端口 | 基线面积 (µm²) | 基线 `ltp` | 面积占比 Top 单元（来自 `score_baseline.log`） | `v1` 表现与根因 | 潜在降幅预估 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- | :---: |
| `case1` | `barrel_shifter` | 组合 | 44 / 3 | 44.688 | 3 | `MUX2_X1 x24` (100%) | 降到 `39.368 (-11.9%)` 但 `ltp 3→4` 被丢弃 | **-15% ～ -40%**（取决于保 `ltp<=3` 下的门级/MUX 合并） |
| `case2` | `fp_rounding` | 组合 | 46 / 8 | 88.046 | 11 | `XNOR2 x13` (20.7), `NOR4 x10` (13.3), `XOR2 x7` (11.2), `NOR2 x10` (8.0) | 连续 2 轮无变化（未拆解加 1 链路与 Don't-Care） | **-10% ～ -25%** |
| `case3` | `fixed_point_subtractor` | 组合 | 50 / 3 | 426.132 | 32 | `XNOR2 x52` (83.0), `XOR2 x29` (46.3), `NAND2 x49` (39.1), `OAI21 x36` (38.3), `MUX2 x19` (35.4) | **唯一 PASS：355.110 (-16.67%), ltp 23**（但 `eq` 有潜在溢出等价隐患） | **-35% ～ -55%**（单算子复用 `a + (sub ? ~b : b) + sub`） |
| `case4` | `div_16bit` | 组合 | 92 / 4 | 794.010 | 61 | `XNOR2 x69` (110.1), `MUX2 x52` (96.8), `NOR2 x112` (89.4), `AOI21 x66` (70.2), `OAI21 x64` (68.1) | 初稿面积降到 `559.664 (-29.5%)` 但 `<` 写成 `<=` 失败；修复后 `759.696 / ltp 62` 仅超 1 级被丢弃 | **-20% ～ -35%**（比较-减法合并 + 保 `<` 语义） |
| `case5` | `verified_accu` | 时序 | 76 / 6 | 76.342 | 51* | `XNOR2 x8` (12.8), `OAI21 x9` (9.6), `INV x17` (9.0), `AOI21 x8` (8.5)；13 个 FF | 只删了无效的 `data_out_reg`；另一轮降到 `74.480` 但 `ltp 51→55` | **-15% ～ -30%**（加法加载 MUX 门控化 + 计数器简化） |
| `case6` | `LIFObuffer` | 时序 | 51 / 7 | 111.986 | 16 | `NOR2 x30` (23.9), `AOI21 x18` (19.2), `AOI211 x12` (16.0), `INV x18` (9.6)；24 个 FF | 初稿面积暴降至 `47.614 (-57.5%)` 但因阻塞赋值/`FULL` 复位语义错导致 `EQUIV_FAIL` | **-25% ～ -50%**（单次 `next_sp` 计算消除级联译码） |
| `case7` | `verified_adder_64bit` | 时序 | 194 / 7 | 485.716 | 68* | `XOR2 x105` (167.6), `XNOR2 x69` (110.1), `AND2 x58` (61.7), `AOI21 x31` (33.0)；360 个 FF | 连续 2 轮几乎照抄原代码，零收益 | **-15% ～ -35%**（三操作数加法合并 + 紧凑全加器/CLA；若开 `dfflibmap` 还有额外 FF 压缩空间） |
| `case8` | `verified_radix2_div` | 时序 | 83 / 7 | 238.602 | 80* | `XNOR2 x26` (41.5), `MUX2 x18` (33.5), `AND2 x30` (31.9), `XOR2 x13` (20.7)；33 个 FF | 第 1 轮 `ltp 80→86` 恶化，第 2 轮照抄无变化 | **-25% ～ -45%**（跨周期复用空闲 8-bit 加/取反器） |

> *注：带 `*` 的 `ltp` 受当前脚本未做 `dfflibmap` 导致穿透未映射 FF 引脚影响，详见 1.4 节。*

### 3.2 面向泛化的 5 大通用电路方向（Archetypes）

为了**严禁针对公开用例过拟合**，并有效覆盖未知的 **`hidden_001`–`hidden_004`（91–234 行、7–21 端口、全为时序电路）**，我们将公开与潜在隐藏电路统一抽象为 **5 大通用方向**：

| 方向编号 | 电路类型（Archetype） | 典型公开对应 | 高概率 Hidden Case 形态 | 核心优化抓手 |
| :---: | :--- | :--- | :--- | :--- |
| **A** | **结构化多路选择与位路由类** | `case1` `barrel_shifter` | 交叉开关 (Crossbar)、总线仲裁选通、多级移位/对齐、优先级编码器 | 常量传播消除退化 MUX、级序重排压深度、无子模块边界扁平化重构 |
| **B** | **控制译码 + 增量/累加混合类** | `case2` `fp_rounding`、`case5` `verified_accu` | 带标志/饱和/舍入的累加器、校验和、CRC/计数器控制、握手使能生成 | Don't-Care 化简、迟到信号解耦、操作数门控替代加载 MUX、模 $2^k$ 计数器简化 |
| **C** | **互斥条件算术与符号-幅值数据通路** | `case3` `fixed_point_subtractor` | ALU、条件加减/绝对值/比较选择、多分支数据通路 | 单算子加减复用、消除重复比较/减法、解耦符号/零检测主链 |
| **D** | **级联与流水线宽位算术数据通路** | `case4` `div_16bit`、`case7` `verified_adder_64bit` | 多级流水加/乘/除/MAC、宽位点积/滤波器、展开式迭代算术 | 比较-减法合并（Trial Sub）、三操作数加法合并、算术微架构选型（CLA/CSA/FA）、流水寄存器精简 |
| **E** | **迭代 FSM 数据通路与存储/缓冲控制类** | `case6` `LIFObuffer`、`case8` `verified_radix2_div` | **Hidden Case 最大概率形态**：FIFO/LIFO/环缓/RAM 控制、迭代乘除/开方、UART/SPI/DMA 等多周期 FSM 控制器 | 多周期空闲算术单元复用、单次 `next_state`/`next_ptr` 译码、冗余中间锁存消除、符号/标志提前计算 |

---

## 第四章：分方向优化战术手册（Optimization Playbook）

下面为 5 大方向逐一给出**可直接转化为 Agent 静态分类器 + 定向 Prompt 卡片**的四段式战术：

---

### 方向 A：结构化多路选择与位路由类（`barrel_shifter` 类）

1. **零 Token 静态识别信号**
   - `MUX2_X1` 面积占比 > 60%，且几乎无 `XOR/XNOR/FA` 算术单元；
   - 源码中大量实例化 `mux2x1` 类子模块，或出现连续多级 `assign y = sel ? shifted : x` / `>>` / `<<` 结构。
2. **Yosys+ABC 默认综合的盲区**
   - 未执行 `flatten` 时，子模块封装阻断了 `in1=1'b0` / `in1=1'b1` 的常量折叠（如 `mux(a, 0, sel)` 实际上只需 1 个 `AND2_X1 = 1.064 µm²`，比 `MUX2_X1 = 1.862 µm²` 省 **42.9%** 面积！）；
   - 即使扁平化，机械的 `4 -> 2 -> 1` 级联对某些 MSB/LSB 仍保留多余 MUX。
3. **核心 RTL 重写手法**
   - **恒零/恒一输入退化消除**：将所有 `in1 == 1'b0` 的位直接写成 `in0 & ~sel`，`in1 == 1'b1` 的位写成 `in0 | sel`，可把原本 24 个 `MUX2_X1` 中含常量的 7 个瞬间缩减；
   - **扁平化与逻辑重构**：去掉冗余的单门子模块包装，或只针对确实需要 2 选 1 的内部位保留紧凑表达式；
   - **级序重排与公共项吸收**：在 `ltp` 极紧张（如基线 `ltp=3`）时，尝试把 `4-bit` 大跨度移位放到末级（利用更多 `1'b0` 输入直接在输出级退化为 `AND2`/`NOR2`）并显式使用低有效控制信号 `ctrl_n = ~ctrl` 吸收反相器。
4. **等价性与 `ltp` 护栏防坑点**
   - **严格警惕 `ltp` 暴涨**：基线保留了 `mux2X1` 边界，`ltp` 只有 `3`！如果全改写成行为级 `in >> ctrl`，Yosys 展开成 `AND/OR/NAND` 多级门后极易变成 `ltp=4` 或 `5`。
   - **技巧**：必要时用“紧凑门级表达式”（例如直接映射到 `NOR2`/`AOI22`/`OAI22` 等单级复门）或保留平衡 2–3 级子结构，确保 `ltp <= base_depth` 且面积显著下降。

---

### 方向 B：控制译码 + 增量/累加混合类（`fp_rounding`、`verified_accu` 类）

1. **零 Token 静态识别信号**
   - 面积以 `XNOR2/XOR2`（增量/加法链）+ `NOR4/NAND4/AOI/OAI`（译码与零检测）为主；
   - 源码包含 `case (...)` 模式译码驱动 1-bit 控制信号（如 `round_up`、`load_en`、`end_cnt`），该 1-bit 信号又作为宽位 `+ 1` / `+ data_in` 的输入或条件。
2. **Yosys+ABC 默认综合的盲区**
   - `default: round_up = 1'bx` 虽给了一些 Don't-Care，但在带 `+` 算术运算和零检测的混合块中，ABC 无法重排“控制译码 → 宽位增量器”的全局结构，常常把迟到的 `round_up` 挂在关键路径最底端；
   - 在 `always @(posedge clk)` 里写 `if (count == 0) acc <= data_in; else acc <= acc + data_in;` 会综合出宽位 `MUX2` 再加 `adder`，其实可以改成 `acc <= (count == 0 ? 0 : acc) + data_in` 即 `acc <= (acc & {W{count!=0}}) + data_in`（**AND 门控比 MUX 更小更快**）。
3. **核心 RTL 重写手法**
   - **迟到信号与前缀进位链解耦（`case2` 核心）**：
     - 传统写法 `abs_value_i + round_up` 会把 `round_up` 的译码延迟直接串联到 24-bit 进位链上；
     - 可改为**并行预计算进位传播前缀**（半加器思想：`carry[i] = &abs_value_i[i-1:0]`，或分块 4-bit 预计算 `all_ones`），让 `round_up` 只在最后一级以 `^` 和 `&` 注入！同时把 `exact_zero_o = ~(|abs_value_i) & ~(|round_sticky_bits_i)` 显式写成平衡规约或复用 `round_sticky_bits_i` 的公共或门 `sticky_or = |round_sticky_bits_i`。
   - **Don't-Care 显式布尔最简式**：对 3-bit `rnd_mode_i` 等小位宽 `case`，人工/LLM 用卡诺图写出无冗余的最小积之和（如 `rnd_mode_i[2]`、`rnd_mode_i[1]` 直接切分，利用 `default: x` 合法值域 `000~100` 消掉不必要的比较位！）；
   - **操作数门控替代加载 MUX（`case5` 核心）**：
     ```verilog
     // 改前：宽位加法器输入 + 宽位 2:1 MUX
     if (add_cnt && count == 0) data_out <= data_in;
     else if (add_cnt)          data_out <= data_out + data_in;

     // 改后：消除宽位 MUX，改为 1 组轻量 AND 门控清零累加反馈
     wire [9:0] acc_base = (count == 2'd0) ? 10'd0 : data_out; // 或 data_out & {10{|count}}
     if (add_cnt) data_out <= acc_base + {2'b00, data_in};
     ```
   - **去多余 `count == 2'd3` 比较器与寄存器清理**：利用 `count[1] & count[0]` 直接判定满计数，消除冗余 `reg`（即便 Yosys 会自动优化无用 reg，源码清理也有助于后续逻辑合并）。
4. **等价性与 `ltp` 护栏防坑点**
   - 当原代码包含 `default: 1'bx` 时，必须确认在合法输入空间内结果严格一致，在未定义 `rnd_mode` 下不要无故引入额外 `else` 分支反而增大面积；
   - **时序 `case` 切记保持 `ltp <= base_depth`**：例如 `case5` 在 `v1` 中改写后 `ltp` 从 51 涨到 55，很可能是改动了 `data_out` 的使能/反馈结构导致 `abc` 重新拆分了 `count`/`data_out` 的映射边界，需要通过保持 `ready_add`/`end_cnt` 表达式简洁或显式将 `count != 0` 提取成单 bit `wire` 避免反馈路径变长。

---

### 方向 C：互斥条件算术与符号-幅值数据通路（`fixed_point_subtractor` 类）

1. **零 Token 静态识别信号**
   - 出现多个 `if / else if` 分支，各自包含宽位 `+` 或 `-`（如同时有 `a+b`、`a-b`、`b-a`）或宽位比较器 `a > b`；
   - 综合结果中同时存在大量 `XOR2/XNOR2`（多套并行加减器）和 `MUX2`（分支结果选择）。
2. **Yosys+ABC 默认综合的盲区**
   - Yosys 不会自动把“互斥分支里的加法 `a+b` 和减法 `a-b`”合并成一个受控加减器，因此经常综合出 **2~3 套全宽位加法器 + 1 套全宽位比较器 + 宽位结果 MUX**。
3. **核心 RTL 重写手法**
   - **单算子受控加减复用（核心大杀器）**：
     ```verilog
     // 互斥计算：same_sign 时做 mag_a - mag_b；diff_sign 时做 mag_a + mag_b
     wire same_sign = (sa == sb);
     wire [N-2:0] b_operand = same_sign ? ~mag_b : mag_b;
     wire [N-2:0] mag_res   = mag_a + b_operand + same_sign;
     ```
     仅这一步，就把两套 31-bit 加减法器 + 一套 31-bit `MUX2` 压成 **1 套受控加减法器 + 31 个 XOR/XNOR**，理论面积直接再降 **30%–45%**！
   - **零检测与符号判定彻底共享**：
     - 如果需要判断 `mag_a > mag_b`，**不要**单独例化宽位比较器再去算一次 `mag_a - mag_b`！
     - 如果是符号-幅值加法/减法，直接用减法结果的符号/借位或必要时才保留单次比较；
     - **⚠️ `case3` 专项纠偏**：原代码第 31/40 行判断的是 `res[N-2:0] == 0`（即 **`mag_res == 0`**，而非 `mag_a == mag_b`），因此复用后的符号逻辑必须写成基于 `mag_res == 0` 的判断：
       ```verilog
       wire mag_zero = (mag_res == {(N-1){1'b0}});
       wire gt       = (mag_a > mag_b); // 注意：若原代码异号分支做的是 sum_ab，这里不能随意用 diff 借位替除非严格等价！
       wire sign_res = same_sign ? sa : (mag_zero ? 1'b0 : (gt ? sa : ~sa));
       ```
       这样既严格数学等价（连 31 位加法溢出回绕到 0 的边界都 100% 一致），又把两路互斥算术彻底合并！
4. **等价性与 `ltp` 护栏防坑点**
   - 千万不要用“语义近似”替换原代码溢出边界（如把 `sum_ab == 0` 误写成 `mag_a == mag_b`）；
   - 复用单算子时注意 `+ same_sign` 的 `cin` 在部分情况下可能略微增加进位链级数，可对比“直接 `a + (same_sign ? ~b : b) + same_sign`”与“显式 `~b`”在 Yosys 下的 `ltp`。

---

### 方向 D：级联与流水线宽位算术数据通路（`div_16bit`、`verified_adder_64bit` 类）

1. **零 Token 静态识别信号**
   - 源码行数较长（80–200+ 行），或包含展开的多级算术级联（`candidate7..candidate0`、多级 `remainder`、多级 `stage1..stage4`）；
   - 面积 Top 单元由极高比例的 `XOR2/XNOR2` + `AOI/OAI/NAND/NOR`（展开后的行波/前缀加法器或减法器）主导，`ltp` 普遍 > 40。
2. **Yosys+ABC 默认综合的盲区**
   - **盲区 1（`case4` 典型）：独立比较器 + 减法器双倍开销**。源码写 `gt = (b < cand); rem = gt ? (cand - b) : cand;`，Yosys 会同时综合出 **1 套 9-bit 比较器 + 1 套 9-bit 减法器**，连续展开 8 级就是 **8 套重复的比较器**！
   - **盲区 2（`case7` 典型）：三操作数加法 `a + b + c` 拆成两级加法器**。Yosys 处理 `a2_ff1 + b2_ff1 + c1` 时往往不能将其无缝融进单一进位输入 `cin` 的全加器链；同时 Yosys 默认 `techmap` 对 16-bit 加法器会映射成**冗长的 Brent-Kung / ripple-carry 混杂网表**，消耗大量 `XOR2/XNOR2`。
   - **盲区 3：位宽未裁剪与重复比较**：如 `case4` 中 `initial_gt` 未被使用、`odd` 高 8 位恒 0、`result` 高 7 位恒 0，但级联中间信号仍被扩展到多余位宽参与运算。
3. **核心 RTL 重写手法**
   - **手法 D1：Trial Subtraction（试减法，比较-减法二合一）**：
     ```verilog
     // 改前（2 套算术器）：
     wire gt  = (9'(b) < cand);                 // 严格小于！
     wire q   = gt;
     wire rem = gt ? (cand - 9'(b)) : cand[7:0];

     // 改后（1 套算术器，且严格等价于 b < cand，即 cand - b >= 1）：
     // 用 diff = {1'b0, cand} - {1'b0, b} - 1 或者判断借位与非零：
     wire [8:0] diff_m1 = cand - {1'b0, b} - 9'd1; // 等价于 cand > b <=> ~borrow
     wire gt = ~borrow_out;                        // 只需一次 9-bit 减法！
     // 或者：wire [9:0] sub = {1'b0, cand} - {2'b0, b};
     //       wire gt  = (~sub[9]) && (|sub[8:0]); // 若为 >= 则是 ~sub[9]；严格 > 需同时非零！
     //       wire [7:0] rem = gt ? sub[7:0] : cand[7:0];
     ```
     这一步在 8 级级联中直接砍掉 **8 个完整的 9-bit 比较器**！
     *(特别提示：如果直接用 `sub = cand - b`，对 `gt` 判 `~sub[9] && |sub[8:0]` 可能增加一条 `OR` 树，需评估是否影响 `ltp`；也可以进一步利用 `cand - b - 1` 的借位直接判 `>`，再通过 `rem = diff_m1[7:0] + 1` 或保留 `sub` 按 `ltp` 实测择优。)*
   - **手法 D2：三操作数加法与全加器/CLA 微架构替换（`case7` 核心，借鉴 RTLScout）**：
     - 对于 `a + b + c`（其中 `c` 为 1-bit `cin`），在 Verilog 中明确写成 **1-bit 进位输入的结构化加法器函数/模块**（例如 4-bit 一组的超前进位 CLA 或紧凑行波/进位选择全加器），**把两级加法彻底融成单级 `g/p` 生成 + `c` 传播**：
       - 在面积上，Nangate45 的 `FA`/手动共享 `p = a ^ b`、`g = a & b` 可以明显减少多余的 `XOR2/XNOR2` 和冗余中间节点；
       - 在延时（`ltp`）上，4×4-bit CLA 或 16-bit Brent-Kung/Kogge-Stone/Carry-Skip 会直接把每级 16-bit 的 `ltp` 从 **17 级大幅压到 8–11 级**，4 级流水总 `ltp` 有望从 **68 压到 35–45**，同时面积显著低于默认映射！
   - **手法 D3：流水线冗余寄存器清理（双口径收益）**：
     - 在 `verified_adder_64bit` 中，`a4`、`b4` 延迟 3 拍，`s1` 延迟 3 拍，共有 `360` 个 FF。虽然当前无 `dfflibmap` 时 FF 面积计为 0，但在真实 ASIC 或开启 `dfflibmap` 后，通过消除不必要的输入保持条件（去掉 `else c1 <= c1;` 冗余赋值或压缩未使用的控制位）和检查使能扇出也能带来可观 PPA 收益。**注意：绝不能改动流水线总拍数（4 拍）与 `o_en` 节拍！**
4. **等价性与 `ltp` 护栏防坑点**
   - **严格区分 `<` 与 `<=`**（`case4` 的头号死因！）。在重写任何除法器、饱和比较器前，必须先逐字确认不等号是否带等号；
   - **注意无符号扩展与位宽截断**：`case4` 中 `initial_remainder` 是 8-bit，`candidate7..0` 是 9-bit，第 1 级和后续 8 级的边界条件不同，切勿盲目用统一 `for` 循环覆盖首级导致 `q8` 算错。

---

### 方向 E：迭代 FSM 数据通路与存储/缓冲控制类（`LIFObuffer`、`verified_radix2_div` 及 Hidden Case 主战场）

1. **零 Token 静态识别信号**
   - 典型时序模块，包含 `cnt` / `SP` / `state` / `valid` / `ready` / `EN` / `RW` / `start` 等控制寄存器；
   - 出现多个互斥状态/分支各自执行 `+`、`-`、`~x + 1` 取补、或对 `reg_mem[addr]` 的多路读写；
   - `stat` 中 `NOR2/NAND2/AOI/OAI/MUX2` 与 `XNOR2/XOR2` 混合占比高，且存在较长控制到数据通路路径。
2. **Yosys+ABC 默认综合的盲区**
   - **盲区 1（`case8` 典型）：多周期空闲算术单元不共享**。在 `verified_radix2_div` 中，模块里有 **5 处独立加/减/取反**：
     1. 入口求绝对值 `~dividend + 1'b1`（仅 `start` 拍有效）
     2. 入口求负除数 `~{1'b0, divisor} + 1'b1`（仅 `start` 拍有效）
     3. 迭代试减 `{1'b0, REMAINER} + NEG_DIVISOR`（仅 `start_cnt` 拍有效）
     4. 输出求余数绝对值 `~REMAINER + 1'b1`（仅 `res_valid` 拍有效）
     5. 输出求商绝对值 `~QUOTIENT + 1'b1`（仅 `res_valid` 拍有效）
     **Yosys 绝对不会自动跨周期复用它们**，会老老实实综合出 **4 套取反加一器 + 1 套 9-bit 加法器**！
   - **盲区 2（`case6` 典型）：阻塞赋值导致的级联重复译码**。原代码在一个时钟块内 3 次改写 `SP`，每次改写后都重复算一遍 `FULL = SP ? 0 : 1; EMPTY = SP[2];`，Yosys 展开出大量重复的 `NOR2`/`AOI21`/`AOI211` 译码与嵌套写使能。
   - **盲区 3（Hidden Case 高频问题）：FSM 冗余状态与冗余译码**（对应 **SymRTLO** 核心优势）：
     - 存在可合并的等价状态、重叠条件、或未利用 `case` Don't-Care；
     - 在多个分支内重复计算相同的地址偏移、指针 `+1/-1`、或满空比较标志。
3. **核心 RTL 重写手法**
   - **手法 E1：跨互斥周期的算术资源复用（`case8` 大杀器）**：
     - 把**入口预处理（`~dividend + 1`、`~divisor + 1`）**和**迭代主循环（`REMAINER + NEG_DIVISOR`）**以及**出口符号恢复**梳理出时间互斥关系：
       - **复用主加法器**：`~x + 1` 本质就是 `0 + ~x + 1`，与 `REMAINER + NEG_DIVISOR` 都是 8/9-bit 加法！在 `~start_cnt` 空闲拍，可复用同一套 9-bit 加法器计算 `NEG_DIVISOR`（甚至在迭代完成前就完成余数/商的符号预处理，或者共享一个统一的 `neg_unit`）；
       - **注意 `divident_abs` 复用权衡**：如果复用 `~dividend+1` 与 `~divisor+1` 可能多加一层 `MUX2`，要结合 Nangate45 面积核算（1 个 8-bit `MUX2` = 14.9 µm²，而 1 个 8-bit 取反加一约 14–18 µm²），因此**把 3 个 `~x + 1` 与主 9-bit 加法器统一复用，或者至少消除 1~2 组并行取反加一 + 利用 `divisor_save` 符号位简化**（如 `case8` 里其实 `divisor_save` 只用了最高位 `divisor_save[7]`！其余 7 位全是死寄存器，直接删除！）；
       - **化简 `cnt[3]` 结束条件与 `NEG_DIVISOR` 符号位逻辑**，减少 `MUX2` 与 `XNOR2` 数量。
   - **手法 E2：先算 `next_sp` 单次译码 + 规约写使能（`case6` 大杀器）**：
     ```verilog
     // 保持严格一致的阻塞语义与 Rst==1 不改 FULL 的原行为！
     wire do_push = EN && !Rst && !SP[0]... // 严格基于当拍旧 SP 算出 do_push / do_pop
     wire [2:0] sp_next = do_push ? (SP - 3'd1) :
                          do_pop  ? (SP + 3'd1) : SP;
     // 关键：FULL / EMPTY / stack_mem 写使能只基于 sp_next 译码一次！
     ```
     - 将 3 套重复的 `FULL/EMPTY` 判断合并为 1 套基于 `sp_next` 的组合逻辑（在 `Rst==0` 分支内赋值）；
     - 显式抽取 `push_en = EN & ~Rst & (|SP) & ~RW` 与 `pop_en = EN & ~Rst & ~SP[2] & RW`，把原本嵌套的 4 层 `if-else` 展平为**两层平铺控制逻辑**，大幅压缩 `NOR2/AOI211` 面积与关键路径级数！
     - 注意：`Rst == 1` 时原代码**没有更新 `FULL`**，重写时必须在 `Rst==1` 下保持 `FULL <= FULL`！
   - **手法 E3：FSM 符号化精简（通用 Hidden Case 武器，吸收 SymRTLO 思想）**：
     - 检查状态变量位宽与死状态、将 `state == A || state == B` 等复合条件化简为单 bit 译码线并复用；
     - 识别“仅使用其中 1 位”的多位宽保存寄存器（如 `case8` 中 `divisor_save[7:0]` 仅用 `[7]`，以及 `dividend_save[7:0]` 仅用 `[7]`，实际可从 16 bit 压缩为 2 bit，省去 **14 个 FF**！）；
     - 检查是否存在互斥分支中的多个 `+1/-1` 计数器或地址运算，合并为一个 `addr + (inc ? 1 : -1)`。
4. **等价性与 `ltp` 护栏防坑点**
   - **时序块阻塞赋值 `=` 陷阱**：凡是原代码在 `always @(posedge clk)` 里混用 `=` 的（如 `case6`），在动手改写前必须**逐行展开成“旧寄存器值 → 组合 `*_next` → 新寄存器值”的数据流图**，确保每一拍边界的读写顺序与原代码分毫不差；
   - **复位与使能陷阱**：逐项核对 `Rst`/`rst_n` 是否影响每个输出寄存器（有没有故意漏复位的寄存器！如 `case6` 的 `FULL`）、同步复位还是异步复位、以及 `EN==0` 时所有寄存器是否保持不变；
   - **X 态陷阱**：`case6` 在 `Rst==0` 且不 pop 时把 `dataOut` 赋为 `4'hx`，需要确认仿真 TB 比对规则下是否要求保留 `4'hx` 或是否触发 Don't-Care 优化。

---

## 第五章：整体可行性结论与下一阶段（`v2`）建议路线图

### 5.1 明确回答：“可行吗？”

**非常可行。**

理由有两点：
1. **文献数据支撑充分**：`RTLRewriter`（平均面积 `-19%`）、`SymRTLO`、`RTLScout` 等近两年工作已经证明，**即使在 Yosys+ABC 已经做完标准门级优化之后，源级 RTL 重写依然有 15%–45% 的结构性降面积空间**；
2. **本项目用例空间真实巨大**：我们逐一拆解 `case1`–`case8` 的网表与源码后确认，**8 个公开用例中有至少 7–8 个都存在明确、可泛化的结构冗余**（退化 MUX、未合并的比较-减法、未共享的互斥加减/取反器、未合并的三操作数加法、重复的 `FULL/EMPTY` 译码、只用了 1 位的 8-bit 寄存器等），完全不需要靠微调模型或暴力 MCTS 堆算力就能拿下来。

### 5.2 面向 `v2` 的高性价比升级建议（按优先级排序）

> 以下为架构与策略建议，本会话严格不改任何代码；后续开发时可按 P0 → P1 → P2 顺序推进并记录进 `experiments/results.csv`。

#### P0：立刻能把正收益率从 `1/8` 拉升到 `6/8～8/8`（低 Token、高 ROI）

1. **增加零 Token 静态电路特征分类器 + 5 方向定向战术卡**
   - 在 `analyze_node` 中不调 LLM，仅用正则/AST + Yosys `stat` 单元分布自动判定电路属于方向 **A/B/C/D/E**（可多标签复合，例如同时命中 D 和 E），只把**对应的 1–2 张战术卡**（约 200–350 字）注入 Prompt，而不是给所有电路塞同一段泛泛建议。
   - **严禁基于模块名/case 号匹配**，全部基于通用信号特征（如 `MUX2` 占比、多分支 `+/-`、`<`+`-` 成对出现、阻塞赋值、重复 `~x+1` 等），保证对 Hidden Case 100% 通用。

2. **引入 Pareto 次优解缓存 + `depth_fix`（定向压深度）模式**
   - 修改评估逻辑：除了保存严格合法的 `best_rtl`（`equiv=PASS && ltp <= base_depth`），再额外保存一个 `best_area_near_rtl`（`equiv=PASS && area < base_area && ltp <= base_depth + 4`）。
   - 一旦某轮产出“面积显著下降但 `ltp` 略超基线”的合法候选（直接命中 `case1`、`case4`、`case5`），下一轮**不再回滚基线盲改**，而是切到 **`depth_fix` 模式**，把该候选代码和其 `ltp` 关键路径摘要喂给 LLM，明确要求：“保持当前面积优势结构，专攻压缩这几级关键路径（如把 1 级比较改并行、将常零 MUX 改为 AND、优化加法器树）”。

3. **开启轻量级 `Plan-then-Code`（借鉴 VeriOpt）**
   - 取消“严禁输出任何分析文字”的过死限制，改为要求模型先输出 **3–5 行极简结构改造计划（≤150 Token）**，包括：准备动哪块冗余、为什么能降面积、如何保等价（`<` vs `<=`、复位/使能语义）、如何不恶化 `ltp`；然后再输出 ```verilog 代码块。
   - 只需增加约 100 输出 Token，却能大幅抑制“原样照抄”和“语义粗心翻车”。

4. **分级路由模型策略（控制 Token 与 50 元预算）**
   - 首轮结构性重构（或 `depth_fix` 攻坚）可以评估使用推理更强的模型（或合理提升推理能力），而语法/提取报错修复（`repair`）继续用低成本轻量模型，在 **“面积/延时（80%）”** 与 **“Token/耗时（20%）”** 之间取最优解。

#### P1：守住 Hidden Case（30 分）与评测公平性的生命线

5. **升级分层等价验证（L1 形式化 + L2 增强 TB，借鉴 SymRTLO）**
   - 组合电路优先用 Yosys `equiv_make` + `equiv_simple` / `sat -verify`（设超时如 15s），**彻底消灭像 `case3` 那种仿真漏检溢出符号位 Bug 的隐患**；
   - 时序电路尝试轻量 `equiv_induct`（短超时），失败则无缝回退增强版 `gen_auto_tb`（精准识别 `rst`/`rst_n`/同步异步复位/使能信号 + 边界值 + 随机多周期激励）。

6. **核查评测端 Yosys 口径 & 搭建本地 Hidden 盲测集**
   - 确认课程最终评分脚本是否会加上 `dfflibmap` 或 `flatten`；
   - 自己构造或挑选 2–3 个 150–230 行、未见过的复杂时序 Verilog 模块（如带使能的 FIFO/环形缓冲、迭代乘法器/平方根、带状态的仲裁器/控制器），在**禁用预置 TB** 的条件下做盲测，验证系统泛化稳定性。

#### P2：冲刺高分与撰写 10 分方案报告的亮点

7. **轻量 2 路定向组合探索（Micro-Portfolio，简化版 C-MCTS）**
   - 由于本地 Yosys+ABC 单次综合不到 1 秒，对困难/高分权重用例（如 Hidden Case 与大面积算术模块），可在第 1 轮探索 **2 条正交策略分支**：
     - 分支 1：**资源共享 / 控制化简路线**（偏向面积最小）
     - 分支 2：**算术微架构 / 关键路径平衡路线**（偏向延时最优）
   - 两路都在本地经过真实 Yosys + 等价验证筛选，取最优进入第 2 轮 `refine` 或 `depth_fix`。既不会像大深度 MCTS 那样炸 Token，又能产生非常漂亮的消融实验数据写进最终 10 分方案报告。

8. **基于 `experiments/results.csv` 的消融实验设计（直接服务方案报告）**
   - 建议规划 4 组可对比实验版本：
     - `v1_baseline`：当前已跑完（1/8 正收益，平均 `-2.08%`）
     - `v2_taxonomy_prompt`：仅加「5 方向静态分类 + 战术卡 + 轻量 Plan-then-Code」
     - `v3_depth_fix`：在 `v2` 上增加「Pareto 次优解 + `depth_fix` 定向压深度」
     - `v4_portfolio_equiv`：在 `v3` 上增加「2 路定向分支 + 分层形式化验证」
   - 每组保留面积降幅、深度变化、等价通过率、总 Token、总耗时 5 维对比曲线，直接支撑方案报告中的创新点与合理性论证。
