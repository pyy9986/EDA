# 下载论文阅读备注（供人和 AI 查阅）

> 核对日期：2026-12-21。对应本文件夹里的 7 份 PDF，内容以实际下载的 PDF 为准。
> 用途：快速判断“每篇大概讲什么、能支撑项目的哪一点、哪些结论不能直接搬”。
> 给 AI 的规则：这是二次整理的中文摘要，不是原文。写正式报告或代码注释时，请打开对应 PDF 核对原句、数字和条件；不要把这些摘要当作论文原文引用。

## 0. 先看哪几篇

| 文件名 | 简称 | 类型与状态 | 一句话 | 与本项目的关系 |
| :--- | :--- | :--- | :--- | :--- |
| [2604.14989v3.pdf](2604.14989v3.pdf) | **Dr. RTL** | ICCAD 2026 正式论文 | 用工具反馈做多智能体 RTL 时序优化，并把成功/失败经验蒸馏成技能库 | **最优先读**：细粒度关键路径反馈、并行改写、免训练技能复用 |
| [2607.27879v2.pdf](2607.27879v2.pdf) | **ARES** | ASP-DAC 2027 已接收（to appear） | 把每次调用的美元成本和 PPA 一起计量，用 patience 计数器决定何时升级推理解题强度 | **成本调度最相关**：直接对应项目的 Token/运行时间压力；注意它并不支持“复杂记忆一定有用” |
| [2611.33748v1.pdf](2611.33748v1.pdf) | **REFORGE** | DATE 2027 已接收 | 多轮生成 RTL 修复候选，用语法/仿真/形式化/安全/PPA 多级证据决定是否接受 | 用于**验证证据链和修复闭环**，不是 PPA 优化器 |
| [2611.13713v1.pdf](2611.13713v1.pdf) | **Dr. RTL 后续（ASP-DAC Invited）** | ASP-DAC 2027 Invited Paper | 回顾 Dr. RTL，并把智能体优化扩展到综合脚本调优和综合算法发现 | 引用 Dr. RTL 方法以 ICCAD 主论文为准；这篇看**综合层扩展和技能跨设计迁移** |
| [2611.29582v1.pdf](2611.29582v1.pdf) | **Bottleneck Co-Opt** | arXiv 预印本，PDF 未注明录用会议 | 按电路区域判断该改 RTL 还是改综合算法，两种 worker 做协同优化 | 可借鉴“先诊断瓶颈再路由”；系统重（GP/BO/GNN/改 ABC），且没看到成本报告 |
| [2606.08976v2.pdf](2606.08976v2.pdf) | **RTL-BenchLS** | arXiv 预印本 v2，未注明录用会议 | 17K+ cases、12 个任务的 RTL 推理/实现大基准，含项目级和 round-trip 任务 | **基准不是优化方法**；可用于说明评测空白，不能拿来证明 PPA 优化收益 |
| [2611.36857v3.pdf](2611.36857v3.pdf) | **QiMeng-TheoremV** | arXiv 预印本 v3，未注明录用会议 | 用 Lean 4 agent + 推测中间模型做大规模 RTL 端到端定理证明，并反哺修 Bug | 形式保证很强但**极贵**（单证明数百万到数千万 Token、数小时到数十小时），只适合长期方向 |

**权威性优先的三篇**：Dr. RTL（ICCAD 2026）、ARES（ASP-DAC 2027）、REFORGE（DATE 2027）。Dr. RTL 的 ASP-DAC 2027 后续是 Invited Paper，适合当补充，不要当成第二篇独立新方法。

## 1. Dr. RTL（ICCAD 2026）

- **PDF**：[2604.14989v3.pdf](2604.14989v3.pdf)（9 页，arXiv v3，2026-12-07）
- **全名**：*Dr. RTL: Autonomous Agentic RTL Optimization through Tool-Grounded Self-Improvement*
- **作者/单位**：Wenji Fang, Yao Lu, Shang Liu, Jing Wang, Ziyan Guo, Junxian He, Fengbin Tu, Zhiyao Xie；HKUST。
- **发表信息**：ICCAD 2026，DOI `10.1145/3831252.3833975`。这是正式会议论文，不是只挂 arXiv 的预印本。
- **关键词**：RTL timing optimization、multi-agent、commercial EDA feedback、sequential equivalence checking、group-relative skill learning。

**一句话**：不让模型只凭源码“猜怎么优化”，而是让它像工程师一样读关键路径报告、并行提出等价 RTL 改写、调用商业 EDA 验证和测 PPA，再把同一组候选中的相对优劣蒸馏成可复用技能。

**它想解决的问题**

- 以前很多 LLM RTL 优化在人工注水的坏代码、小模块和弱开源工具上评测；在真正写得不错的人工 RTL 和强商业综合工具前，收益可能被综合器吸收。
- 设计级粗粒度反馈不够；需要寄存器/关键路径级反馈。
- 每轮试错经验没有沉淀，换个设计又从零开始。

**核心方法**

1. **Orchestrator + 三个角色**：timing analysis agent 读时序报告找关键路径；optimization agent 并行改写多个 RTL 候选；evaluation agent 只负责跑 EDA、返回 PPA/SEC 结果，不参与决策。
2. **真实评测环境**：20 个人工编写的开源 RTL（128–4615 行，平均 812 行、3 个模块），用商业综合和 sequential equivalence checking（SEC，能覆盖时序改写），不是只看组合等价或仿真。
3. **Group-relative skill learning**：同一父设计同一轮并行产生的 N 个候选是一组，不看绝对 PPA，而看组内相对优势 `A_i=(score_i-μ)/σ`；Skill Learning Agent 把轨迹抽象成 `pattern–strategy` 技能（如 deep decode / 高扇出 / 宽比较 / MUX-heavy → 条件预计算、寄存器复制、选择性插寄存器等），并按 pass 率积累置信度。
4. **技能库规模 47 条**：12 条高置信、16 条中置信、6 条低置信、13 条明确不用的 avoid 策略。它不更新模型权重，靠外部可读技能库实现测试时自我改进。

**关键结果**（PDF p.1、p.6 Table 2、p.7–8）

- 相对商业综合基线，20 个设计平均 **WNS +21.3%、TNS +16.9%、面积 −5.8%**；20/20 时序改善，平均 SEC pass rate **86%**。
- 9/20 实现时序和面积同时改善（Pareto），8/20 面积代价小于 5%。
- 消融：去掉技能库，WNS/TNS 从 21%/17% 降到 14%/11%，SEC 通过率 86%→78%；去掉寄存器级 slack 反馈降到 9%/9%；改成单 agent 降到 10%/7%。
- 成本：20 个设计共约 **一周 wall-clock、约 50 美元 LLM 费用**（EDA 时间是主导，每轮可并行综合）。

**对 opti_demo-main 最有用的地方**

- “关键路径/失败证据 → 局部改写 → 工具验证 → 保留最好候选”的闭环。
- 只接收通过等价且 PPA 更优的改动入库，并保留 `avoid` 反模式；技能可作为 JSON 外部资料，不改模型权重。
- 消融支持“细粒度反馈和并行候选”比单纯堆 prompt 更关键。

**不能直接照搬的地方**

- 主实验 backbone 是 **Claude Opus**，不是 `deepseek-flash`。论文自己报的 scaling：Qwen Coder 8B 1%/0%、Claude Haiku 3%/2%、Sonnet 12%/9%、Opus 21%/17%（WNS/TNS）；弱模型上收益大幅缩水。
- 用 Synopsys DC + 商业 SEC，项目是 Yosys/ABC/Nangate45；绝对百分比不可直接对比。
- 主要目标是 timing，面积作为约束/权衡，**不含 power**；也不是按项目的面积/深度硬门槛验收。
- 并行多候选和每轮商业 EDA 很贵，移植到 1 秒级 Yosys 预筛必须重新做预算控制。

## 2. ARES（ASP-DAC 2027）

- **PDF**：[2607.27879v2.pdf](2607.27879v2.pdf)（8 页，arXiv v2，2026-10-22）
- **全名**：*ARES: Adaptive Reasoning-Effort Steering for PPA- and Cost-Aware RTL Optimization with LLM Agents*（PDF 标题排版为 Ares）
- **作者/单位**：Stef Cuyckens, Mihaela Jivanescu, Jun Yin, Chao Fang, Marian Verhelst；KU Leuven 与 Nokia Bell Labs。**原调研报告写的“Robin Geens et al.”是错的。**
- **发表信息**：ASPDAC ’27，Tokyo，2027-01-25～28，DOI `10.1145/3840404.3848175`。KU Leuven 课题组页面写 to appear。
- **关键词**：cost-aware RTL optimization、normalized dollar cost、adaptive reasoning effort、patience counter、agent memory。

**一句话**：RTL 智能体不仅要比最终 PPA，还应比“花多少钱得到这个 PPA”；ARES 计量每次调用成本，并在低价推理停滞时再用 patience 计数器升级到高推理强度。

**核心做法**

1. **联合看质量与成本**：FoM = 归一化 `area × power × delay`（相对初始设计，越低越好）；每次 LLM 调用按 OpenRouter 的输入/缓存读/缓存写/输出单价折算美元成本，用设计自身的 high-effort 调用均价归一化成 `high-calls`。不是只数调用次数或总 Token。
2. **迭代流程**：给 running-best RTL、当前会话和跨设计长期记忆；候选先过随机 testbench + SEC，再商业综合、网表复验、测 area/power/delay；只有 FoM 更低才成为新 best；累计成本到预算就停。
3. **自适应推理强度**：所有设计从 medium 开始。停滞（候选有效但不降 FoM）计数器 +1，失败（编译/综合/等价失败）+w，有实际改善则按相对 FoM 增益放电；达到阈值 p 后下一次升到 high，再重置。参数在 21 个训练设计上拟合后固定。
4. **记忆消融**：同一经验池做成无长期记忆、朴素拼接、精心工程化记忆三种。等成本比较下，工程化记忆相对朴素拼接**没有可靠收益**，与无记忆相比也增益很小；作者认为质量/成本主要由“推理预算花在何时”决定。

**关键结果**（PDF p.1、p.4–7）

- 21 个训练设计 + 3 个未见测试设计（tv80、uart、controller），模型是 **Claude Opus 4.6 与 GPT-5.5**。
- 等归一化成本下，自适应策略相对固定强度取得更低 FoM：Opus 4.6 上降 **22–28%**，GPT-5.5 上降 **18–34%**，优于最佳固定 effort。
- 在 controller 上达到比 Dr. RTL **低约 5% 的 FoM、约 35% 的成本**（摘要口径）。
- 在 MX 乘加单元上，从 LLM 草稿到手工优化版本的差距平均补上 91%，最佳 run 追平。

**对 opti_demo-main 最有用的地方**

- “先便宜尝试，停滞后再升级/换策略”的 patience 思想和按调用成本记账的口径，和项目的 Token、runtime 10% 权重方向一致。
- 不要把“记忆/技能库越精致越好”当定论：ARES 的实证提醒应先做等成本消融，验证技能库是否真带来净收益。

**边界与误用风险**

- 实验是 Opus 4.6 / GPT-5.5，不是 `deepseek-flash`；它调的是 API 的 reasoning effort，轻量闭源模型是否有可调档位要看实际接口。
- 用商业 Synopsys/PrimeTime 流程与 area×power×delay 的 FoM；项目是 Yosys/ABC+Nangate45，按面积/深度硬门槛 + Token/runtime 评分，不能直接套 22–28% 或 35% 这些数字。
- “记忆构建不重要”是在其固定经验池、模型和成本口径下的受控结果，只能说明需要实证，不能泛化为所有技能库都没用。

## 3. REFORGE（DATE 2027）

- **PDF**：[2611.33748v1.pdf](2611.33748v1.pdf)（7 页，arXiv v1，2026-11-25，initial author version）
- **全名**：*REFORGE: LLM-Assisted RTL Bug Repair with Structured Context and Verification Feedback*
- **作者/单位**：Tanvir Hossain, Sudipta Paria, Aidan Gleason Myers, Swarup Bhunia, Tamzidul Hoque；University of Kansas 与 University of Florida。
- **发表信息**：PDF 首页写明 accepted for publication at **DATE 2027**。正式卷页可能随后更新。
- **关键词**：RTL bug repair、verification-guided diagnosis、structured evidence、security re-scan、candidate diversity。

**一句话**：LLM 只负责提出完整 RTL 修复候选，是否“算修好”由独立工具链的多种证据决定；每轮把阻塞门（失败原因）反馈给下一轮，并保留证据强度不同的候选。

**核心方法**

1. **先画像再生成**：分析时钟、复位、计数器、FSM、memory、算术、handshake、层次、安全资产；候选沿 architecture/control/datapath/coding style/security hardening 等方向做差异化探索（最大最小 Hamming + Thompson sampling），不是让模型反复自由发挥。
2. **多级验证**：syntax gate（最多 3 次语法修复）→ 功能仿真/修复验证 → behavior preservation（含 off-trigger）→ formal proof / bounded model checking → 安全差分重扫 → 面积/延时/功耗的 cost gate。证据分级 `VERIFIED > BOUNDED-k > UNCHECKED`，缺失必检项就不能算完整接受。
3. **反馈驱动**：上一轮被哪个 gate 挡住、哪段代码/反例/预期与实际行为，形成 diagnosis 注入下一轮 prompt。
4. **证据优先的多样性选择**：按源码、AST、网表、翻转活动、PPA 相似度选不同候选；最后即使 RTL 文本不同，也可能综合成同一硬件。

**关键结果**（PDF p.1、p.5–7）

- 实验：3 个 LLM backend × 3 个 benchmark suite，共 288 runs；prompt 分 bare / unguided / guided。
- CirFix 上至少交付一个 checked repair 的 run 从 bare **32/63 → unguided 45/63 → guided 51/63**；所有配置都修好 Hack@DAC OpenTitan 的那个 bug。
- guided 在 CirFix 上比 bare 多用 **47% 新 Token**：反馈有用但不是免费的。
- 只靠 testbench 判“修复成功”会报出比全量适用检查多 **3.9 倍**的修复；例如 199 个安全候选缺少功能复验，不能算功能修好。
- 629 个候选里，功能复验留下 430，真正 unbounded VERIFIED 只有 140；408 对同 PPA 候选被证明功能相同，提示不能把不同源码当不同硬件。

**对 opti_demo-main 最有用的地方**

- 给项目现有的等价 PASS/失败记录设计**结构化证据字段**：语法、仿真、SAT/形式证明、反例、PPA、成本、证明深度；不要只存一个 `PASS/FAIL`。
- 把“卡在哪一个检查、反例是什么”作为下一轮修复 diagnosis；防止弱模型盲目重写。
- 最终去重要考虑综合后结构/指标，而不只是文本 hash；不过项目是否接受“有界证明”需按官方验收口径决定，不能把 BOUNDED 当 VERIFIED。

**边界**

- 这是 **Bug 修复/安全修复**，不是 RTL 性能优化器；不能引用它证明 PPA 收益。
- 工具链很重（iverilog、Verilator、Yosys、SymbiYosys、Conformal、Genus/ABC/OpenSTA 等），Token 与运行成本明显；项目应只抽取证据模型，不是全套复现。
- 安全检测只覆盖其配置规则/断言/信息流定义内的已知 CWE，不等于没有未知漏洞；论文也承认多次 CLI 调用耗时费 Token。

## 4. Dr. RTL 后续论文：Toward Autonomous RTL and Synthesis Optimization（ASP-DAC 2027 Invited）

- **PDF**：[2611.13713v1.pdf](2611.13713v1.pdf)（9 页，arXiv v1，2026-11-10）
- **全名**：*Toward Autonomous RTL and Synthesis Optimization: Benchmarking and Self-Improving Agents*
- **作者/单位**：Wenji Fang, Yao Lu, Jinghua Wang, Zhiyao Xie；HKUST。
- **发表信息**：PDF 标 Invited Paper，ASP-DAC ’27，DOI `10.1145/3840404.3860924`。
- **关键词**：agentic design automation、realistic benchmark、RTL-OPT、Dr. RTL、synthesis script tuning、algorithm discovery。

**一句话**：这是一篇定位/回顾型的 Invited Paper：先讲怎样更真实地评测 RTL 优化，再回顾 Dr. RTL，最后展示把 agent 用到综合脚本和综合算法本身也能继续拿收益。

**三块内容**

1. **评测视角**：对比 reference-based 的 RTL-OPT 与 open-ended 的 Dr. RTL；强调人工退化 RTL、弱开源综合可能夸大收益，应在真实人写 RTL 和商业流程上看是否还能超过综合器。
2. **Dr. RTL 回顾**：再次报告 20 个设计平均 WNS/TNS +21.3%/+16.9%、面积 −5.8%、SEC 86%；补充四折跨设计技能迁移（15 训练/5 未见）与 47 条技能的解释性。
3. **新的综合层优化（这篇的价值）**：
   - **商业 DC 脚本调优**：RTL 固定，agent 调 `group_path`、`optimize_registers` 等策略；8 个设计平均 WNS/TNS **+7.4%/+11.1%**，但平均面积代价约 **1.6%**。
   - **设计专属综合算法发现**：在 Yosys+ABC 上让 agent 改可执行综合程序（IR、technology-independent、technology mapping 三层），每个程序对原 RTL 生成网表并做等价/PPA 检验；8 个设计平均 **面积 −10.6%、延时 −9.1%、ADP −18.7%**，7/8 面积和延时同时改善。
   - 两者均用 Nangate 45nm；脚本调优是接在 Dr. RTL 已优化 RTL 之后再跑。

**怎么用**

- 若只引用 Dr. RTL 的方法、47 条技能、ICCAD 结果，优先引 [2604.14989v3.pdf](2604.14989v3.pdf)。
- 若讨论“RTL 优化后还能不能再调综合脚本/算法”“跨设计技能迁移”“未来跨层 agent”，引这篇。
- 这是一篇 Invited 定位论文，部分内容是已有工作重述；不要把它算成第二个独立的全新优化器。

**边界**

- DC 调优绑商业工具；算法发现实验是 Yosys+ABC 但需要多次代码演化+综合，成本/时延不适合直接塞进单批低 runtime 的课程流程。
- 综合调优的平均面积是增加的，若项目有 `area < base_area` 硬门槛，不可只看 WNS/TNS 收益。

## 5. LLM-Assisted Co-Optimization of RTL and Synthesis Algorithms via Bottleneck Analysis

- **PDF**：[2611.29582v1.pdf](2611.29582v1.pdf)（8 页，arXiv v1，2026-11-22）
- **作者/单位**：Yikang Ouyang, Yang Luo, Dongsheng Zuo, Xiaoxiao Liang, Yuzhe Ma；HKUST（广州）与 CUHK。
- **状态**：PDF 首页只有 arXiv 标识，未见录用/期刊标注，按**预印本**对待。
- **关键词**：RTL–synthesis co-optimization、regional bottleneck、CDFG + AIG、GP/BO、LLM Router、ABC heuristics。

**一句话**：同一个设计里，有的区域改 RTL 更值，有的区域改综合算法更值；它按区域做瓶颈分析，把区域路由给 RTL worker 或 SYN worker，再把各自局部收益贪心整合成整设计收益。

**核心方法**

1. 把 RTL 片段及其对应 CDFG/AIG 子图定义为 region；用 GNN embedding + 高斯过程 GP 从历史 PPA 反馈预测每个 `(region, RTL/SYN)` 分支的增益与不确定性，再用 Bayesian optimization 给候选打分。
2. LLM Router 结合 GP/BO 数值建议与区域电路语义，决定该区域交 RTL worker（改源码）还是 SYN worker（调用顺序/ABC pass 内启发式代码）。
3. Worker 是自改进的：Reviewer 按每轮 PPA 结果用自然语言修订 worker 的知识，保留有效策略、压制无效策略。
4. 每个区域候选先做等价检查再综合；多个正向局部改动按收益从高到低逐个尝试整合，只有**整设计** PPA 分数变好才接受，避免局部好但组合后互相抵消。

**关键结果**（PDF p.1、p.5–6）

- 16 个 RTL 设计，平均约 1000 行；ABC 综合、ASAP7、商业工具评估 PPA；10 轮。
- **默认 backbone 是 `DeepSeek-V4.1-Flash-1017`**，RTLScout、Dr. RTL、Self-Evolved ABC 等基线也统一用该模型。这比 Opus 更接近“轻量 Flash”设定，但仍不等于本项目的 `deepseek-flash` 接口/版本。
- 相对初始配置平均：WNS 改善 103.27%、TNS 87.63%、面积 −1.23%、功耗 −13.26%；WNS/TNS 基数是有符号负 slack，跨零时百分比会很大，不要和项目的面积/深度变化直接对比。
- 与 RTLScout、Dr. RTL、Self-Evolved ABC 三个方向的最强基线比，平均四项都最好（但个别设计存在面积/功耗取舍）。
- 消融：去掉 LLM Router，WNS 改善 103.27%→73.69%；去掉 active learning→72.00%；去掉贪心整合会明显伤 TNS/WNS 并让面积由降转升。

**怎么用**

- 只用它的**高层思想**：按瓶颈/区域决定“改源码还是改综合配方”，局部候选一定要在整设计指标上复验；可以用便宜的分类器/trace 规则实现轻量版，不必搬 GP/BO/GNN。
- 它的 Router 结合预测和电路语义，不是简单的固定阈值；可给项目“后置 ABC 精炼救活 near_best”提供动机。

**边界与风险**

- 预印本，未见同行评审录用；系统重（GNN、GP、BO、多个 LLM worker、改 ABC 源码、商业 PPA 评估、10 轮），**没有看到 Token/美元成本报告**，与课程 50 元预算和短 runtime 不相容。
- 使用了 open-source ABC+ASAP7、并由商业工具评 PPA，和项目 Yosys+ABC+Nangate45、硬验收面积/深度不完全一致。
- 不能写“DeepSeek-Flash 已被证明有效”；准确说法是论文在其环境用 DeepSeek-V4.1-Flash-1017 配置做了实验。

## 6. RTL-BenchLS（v2）

- **PDF**：[2606.08976v2.pdf](2606.08976v2.pdf)（28 页含附录；arXiv v2，2026-12-03）
- **v2 PDF 题名**：*RTL-BenchLS: A Large-Scale Benchmark for Agentic RTL Reasoning and Implementation*。注：arXiv API 的旧元数据仍显示 v1 题名 “…RTL Reasoning and Generation with Large Language Models”，检索时两个题名都可能遇到。
- **作者/单位**：Jing Wang, Shang Liu, Wenji Fang, Yuchao Wu, Yugao Zhu, Zhiyao Xie；HKUST。
- **状态**：PDF 自述 RTL-BenchLS v1.0，将持续更新；未见录用会议标注，按**预印本/基准论文**对待。
- **关键词**：RTL benchmark、project-level、module-level、generation/completion/debugging、round-trip protocol、formal verification。

**一句话**：现有 RTL 基准对强 agent 太简单、范围太窄、规模太小；它构建 17K+ cases、12 tasks 的大基准，把评测从模块级扩展到项目级，并增加“先写中间表示再由其恢复/调试 RTL”的 round-trip 任务。

**核心内容**

- **规模**：17K+ cases 来自 9000+ RTL designs；其中 16K+ module-level cases 来自 9K+ modules，2000+ project-level cases 来自 70+ 项目。
- **三任务类型**：Generation（从规范写 RTL）、Completion（按上下文补全缺失逻辑/模块）、Debugging（按规范或 issue 修正 RTL）。
- **两任务范围**：module-level 偏单模块逻辑；project-level 要读项目上下文、调工具、迭代改代码，更接近 agentic。
- **两协议**：Direct 给定规范/上下文/issue 直接做；Round-trip 先生成 RTL 的中间表示，再由中间表示恢复或调试 RTL。中间表示不得泄漏 Verilog/VHDL 代码且有长度上限；正式 verify 时用参考 RTL/形式验证或 testbench，从而减少人工写规范/testbench 的成本。

**关键结果**（PDF p.7–9）

- 测了 8 个模型/配置（GPT-5.6 Sol、GPT-5.4、Claude Sonnet/Haiku 4.5、DeepSeek V3.2、Mistral Large、Qwen3.5、Llama3.3 等），每任务重复 3 次。
- GPT-5.6 Sol 总体最强；Direct module-level generation 为 74.2，但同一模型在 project-level generation 只有 20.8（testpoint pass rate）。
- 项目级任务和 round-trip generation/completion 普遍更难；RTL-specific fine-tuned coder 在 round-trip 上接近零，说明“会写 RTL”不等于“会用中间表示推理”。
- 验证采用形式验证 + 有 testbench 时复用仿真；round-trip 任务适合用等价检查扩展规模。

**怎么用，以及不能怎么用**

- 只能用来论证：RTL 评测存在真实/项目级/可验证基准缺口，或作为未来评测/benchmark 设计参考。
- **它不是 RTL PPA 优化方法，也不是“无手工 TB 形式化等价验证”的论文**。原调研报告把它写成“10,000+ 形式化验证设计…推动等价验证转向 CEC/SEC”是把覆盖/验证方式混成全文主旨，应改为上面的准确概述。
- 它评的是生成/补全/调试的正确性，不是综合后面积/深度增益；不要把榜单 pass 率当项目优化成功率。

## 7. QiMeng-TheoremV（v3）

- **PDF**：[2611.36857v3.pdf](2611.36857v3.pdf)（9 页，arXiv v3，2026-12-14）
- **全名**：*QiMeng-TheoremV: Agentic Theorem Proving with Speculated IRs for Large-Scale RTL Formal Verification*
- **作者/单位**：Chenrui Cao 等；中国科学院计算技术研究所、中国科学院大学、中国科学技术大学、Cambricon 等。
- **状态**：PDF 未见录用会议标注，按**预印本**对待；arXiv v3 很新。
- **关键词**：Lean 4、agentic theorem proving、Speculated IRs、RTL-to-Lean compiler、RTL–reference equivalence、RTL bug repair。

**一句话**：用 Lean 4 定理证明来证明复杂 RTL 与高层参考模型端到端等价；关键是让 LLM agent 提出/差分仿真筛选/按证明反馈修订中间模型（Speculated IR），把跨抽象层次的证明拆小，同时把 RTL 编译到保留层次和字级语义的 Lean 模型。

**核心方法**

1. **Speculated IRs**：LLM 提议候选高层/单周期中间模型，先快速差分仿真筛掉错的，再用 proof feedback 修订；把 DUV→REF 的直接证明拆成相邻接口之间的小引理。
2. **RTL-to-Lean 编译器**：基于 Yosys RTLIL/RTL 前端，保留 word-level 信号和模块层次避免全局 flatten，端口级依赖分析消除伪组合环，生成可执行纯函数 Lean 状态机。
3. **证明→定位→修复→再证明**：证明子目标失败提供反例/失败证据，用来诊断真实 RTL bug；自动修 RTL 后重编译并复用 IR 链，再完成端到端证明。

**关键结果**（PDF p.1、p.6–8，时间/Token 是 Table II）

- 6 个基准全部闭合端到端证明，参考模型分别是 SoftFloat、NVDLA C++ 参考、RISC-V Sail：fadd、fmul、fdiv、fma、NVDLA int8 CMAC、PicoRV32。
- LLM 配置：Claude Code v2.1.319 + **DeepSeek-V4.1-Flash-1017**，最多 5 个并行 subagent，Xeon 服务器，Lean 4.29。
- 代价极高：fadd 8h03m/2.39M tokens；fmul 7h58m/6.94M；fdiv 10h46m/12.42M；fma 29h39m/63.61M；CMAC 6h48m/9.31M；PicoRV32 12h59m/19.05M（token 是各 agent 输入+输出总）。
- 证明规模从 1,826 到 170,923 行 Lean 不等；商业 HEC 在 fadd 25s 成功，但其余算术超过24h超时或对 PicoRV32 不支持。
- 发现 PicoRV32 的 FENCE 规范违背 bug；在乱序双发射 RISC-V RIDECORE 上发现并自动修复 **10 个硬件 bug**，最后给出修补后设计满足 Sail 规范的机器检查证明。
- 局限：只针对同步单时钟可综合 RTL，不支持多时钟/门控时钟/tristate/inout/x-z；Speculated IR 有时增加 Token；时间与成本远超项目预算。

**怎么用，以及不能怎么用**

- 只能作为“长期/强形式保证方向”或“proof feedback 引导修复”的参考，**不适合**拿来直接改造当前低成本 `deepseek-flash` 8 用例流程。
- 证明时间与 Token 比项目整套预算大几个数量级；它是全量定理证明，不等同于项目 L1 的 Yosys 等价检查/PASS 护栏。
- 不要写成“已落地可用”的近期方案；原报告给“中低适配度/工程周期长”的判断，读 PDF 后应加强为“当前资源约束下不可行，只能长期展望”。

## 8. 跨论文对照（给 AI 的防误用速查）

### 8.1 它们各自能支持什么论点

| 想支持的论点 | 优先引用 | 不要拿来支持的 |
| :--- | :--- | :--- |
| 细粒度工具反馈 + 多候选探索 + 可复用技能能提高 RTL 时序/面积 | Dr. RTL（ICCAD 2026） | 不要说它证明 `deepseek-flash` 或 Yosys 上同样有效 |
| 成本应和 PPA 一起计量；便宜尝试停滞后再升级推理强度 | ARES（ASP-DAC 2027） | 不要说它证明技能库/长期记忆一定有效；它反而发现工程化记忆在等成本下收益不可靠 |
| LLM 修复需要多级、可检查的验证证据和反馈，而非只看 testbench | REFORGE（DATE 2027） | 不能说它是 PPA 优化器，也不能把 bounded 当完整证明 |
| RTL 之外还可以调综合脚本/算法，且跨设计技能可迁移 | Dr. RTL 后续（ASP-DAC 2027 Invited）+ 主论文 | 不要把 Invited 后续当独立新系统；DC 结果面积代价 1.6% |
| 按区域选“改 RTL 还是改综合算法”可能比单层优化好 | Bottleneck Co-Opt（预印本） | 预印本且系统重；无成本报告；百分比不可跨环境直接比 |
| 现有 RTL 基准太简单，需要项目级/生成-补全-调试/round-trip 评测 | RTL-BenchLS（预印本） | 它不是 PPA 优化方法，也不是纯等价验证论文 |
| 大规模 RTL 可以做端到端 Lean 形式证明并反哺修 Bug | QiMeng-TheoremV（预印本） | 不要建议当前预算内采用；数小时~数十小时/数百万~数千万 Token |

### 8.2 与 `opti_demo-main` 硬约束对照

- 项目约束（来自原调研报告）：模型锁定轻量 `deepseek-flash`；本地 Yosys/ABC/Nangate45、无 GPU、低 Token；验收要等价 PASS、`opt_ratio < baseline` 且 `ltp ≤ baseline`；Hidden Case 无预置 Testbench、复杂时序。
- **模型可迁移性**：Dr. RTL 主实验/ARES 是 Claude/GPT 高端模型；Bottleneck 和 TheoremV 用 DeepSeek-V4.1-Flash-1017；没有一篇能证明项目锁定的 `deepseek-flash` 上有效。只能借思想，不能直接引用收益数字当本项目保证。
- **工具/指标可迁移性**：Dr. RTL/ARES 用商业综合、SEC、power；项目是开源 Yosys+ABC+Nangate45 且按面积/深度硬门槛。任何 WNS/TNS/FoM 提升都要换算成项目的实际指标。
- **最值得落地的三个轻量借鉴**：
  1. Dr. RTL：细粒度关键路径反馈、组内相对比较、技能库带置信度/avoid（但不盲信弱 Flash 也能跑出 21%）。
  2. ARES：归一化成本 + patience 触发升级/局部深度优化；先等成本消融再决定是否保留复杂技能库。
  3. REFORGE：失败证据的类型化记录（语法/仿真/SAT/反例/PPA），只把可验证的改动送入下一轮。
- **只做长期背景**：Bottleneck 的 GP/BO/GNN+改 ABC 协同、RTL-BenchLS 的项目级 benchmark、TheoremV 的 Lean 证明。不要在 10 分方案里把它们写成已实现。

