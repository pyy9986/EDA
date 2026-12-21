# 继续优化代码交接文档（`v4e_hybrid_compact` → `v5`）

> 用途：面向后续开新对话继续迭代 RTL 自动优化 Agent 代码（**非**大作业最终报告）。  
> 第一节为可直接复制粘贴的续写提示词，其余章节提供精确代码地图、当前基线成绩与高 ROI 攻关方向。

---

## 一、可直接复制的续写提示词（Copy-Paste Continuation Prompt）

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`（基于 LangGraph + Yosys 0.71+211 + ABC + Nangate45 + Icarus Verilog 的全自动 RTL 优化 Agent），目标是在当前已接入主流程的 `v4e_hybrid_compact` 基础上继续做 **`v5` 代码优化**，进一步提升公开集（尤其 `case5`/`case8`/`case3`）与无预置 TB 时序盲测集（`hidden_sim_01`–`02`）的得分并压低 Token/耗时。

### 动手前必读
1. `plan/handoff_continue_opt.md`（本文件：架构现状、基线成绩与 `v5` 突破口）
2. `docs/reports/消融实验报告.md`（`v1`→`v4e` 完整消融数据与胜出层矩阵）
3. `experiments/results.csv`（89 条真实实验记录，唯一事实来源）
4. 核心代码：`agent/graph.py`、`agent/local_opt.py`、`agent/prompts.py`、`agent/classifier.py`、`agent/experience.py`、`llm_agent.py`、`run_agent.py`、`equiv_agent.py`

### 不可违背的 5 条硬红线
1. **模型锁定为 `deepseek-flash`**（严禁更换大模型，且需注意 API 额度）。
2. **严禁改动官方 Yosys 评分口径**：`read_verilog -sv; read_liberty -lib; hierarchy -top; proc; opt; techmap; opt; abc -liberty; stat -liberty; ltp` 必须与 `run_demo.py` 完全一致。
3. **严格遵守接受红线**：仅输出满足 `equiv == PASS && opt_area < base_area && opt_depth <= base_depth` 的候选，否则安全回滚基线。
4. **100% 通用泛化、零硬编码**：`agent/classifier.py`、`agent/prompts.py`、`agent/local_opt.py`、`agent/experience.py` 严禁出现 `case1`–`case8` 或任何公开模块名（`scripts/test_agent_mock.py` 会自动审计）。
5. **环境规范**：Windows PowerShell 5.1（不用 `&&`/`||`，用 `;`）；0-Token 本地测试走沙盒，仅真实 DeepSeek API 命令提权联网；用中文交互。

### 课程评分公式
- $S_i = (1 - a)\cdot S_{opt} + a\cdot 100$，其中 $S_{opt} = 0.5 S_{area} + 0.3 S_{delay} + 0.1 S_{token} + 0.1 S_{runtime}$。
- 隐藏集（30 分）全部为复杂时序电路且**无预置 TB**，泛化与等价验证可靠性是第一优先级。

### 当前主流程基线（`v4e_hybrid_compact`）
- 公开集 `case1`–`case8`：**7/8 接受，平均面积 `-11.02%`，总面积 `-7.62%`，平均深度 `-5.74%`，总深度 `-8.07%`，总 Token `65,727`，总耗时 `254.14s`，归一化得分 `20.26 / 30`（第一名）**。
- 盲测集 `hidden_sim_01`–`02`（无预置 TB）：**1/2 接受，平均面积 `-1.32%`，总 Token `16,416`，总耗时 `59.40s`，归一化得分 `14.83 / 30`（第一名）**。

### 请优先推进的 `v5` 攻关方向（先小步实验验证、用 `results.csv` 量化对比）
1. **升级 `near_best` 深度救活（高 ROI）**：`case5`（面积 `-15.3%, ltp=53>51`）与 `hidden_sim_01`（面积 `-4.8%, ltp=76>71`）已非常接近基线深度；强化 `agent/local_opt.py` 中 `rescue_near_best_with_abc` 的深度优先配方，或对高质量 `near_best` 放行轻量定向压深。
2. **本地 Phase 4 双种子竞争（低成本高确定性）**：`v4b`/`v4e` 在 `case8` 先吃了 Phase 1 `src-cond-negate`（`-1.78%`）作为种子，结果 Phase 4 仅获 `-4.46%`，而直接从 `baseline` 进 Phase 4 的 `v4a` 获 **`-6.80%`**；建议让 `baseline` 与 Phase 1/2/3 最优解双种子共同竞争 Phase 4。
3. **组合宽位算术按需轻量 Portfolio**：`v3_equiv_opt` 在 `case3` 通过 2 路探索获 SAT 证明的 **`-8.74% / ltp=28`**，而 `v4e` 仅 `-0.94% / ltp=32`；可在 C/D 类组合电路且本地收益微弱（`<2%`）时按需触发 2 路探索。
4. **泛化清洗 `experiments/v4_skills.json`**：当前经验库混入了公开用例的具体信号名（`SP`、`FULL`、`dividend_save`、`dataOut` 等），需抽象为通用 RTL 模式描述后再注入 Prompt。
5. **动态早停压缩 Token/耗时**：对本地已获显著收益且首轮 LLM `PRESCREEN_SKIP`/`DUP_SKIP` 的用例提前早停，避免无效第 2 轮调用；同时排查 `case2`（`fp_rounding`）是否仍有未挖掘空间或直接快停。

### 回归门槛（每次改完必跑）
- `python scripts/test_agent_mock.py`（必须 10/10 PASS）
- `python scripts/test_equiv_v3.py`（禁用预置 TB：必须 A 组 8/8 PASS、B 组 8/8 FAIL、C 组 2/2 PASS/FAIL）
- 新实验使用独立 `--exp-tag`（如 `v5a_dual_seed`）写入 `experiments/results.csv` 对比 `v4e_hybrid_compact`。
```

---

## 二、目前已经干了啥（主流程现状 & 核心文件地图）

### 1. 主流程入口（均已默认接入 `v4e_hybrid_compact`）
- [llm_agent.py](file:///d:/EDA/project/opti_demo-main/llm_agent.py)：供 `run_demo.py` / `run_demo.sh` 调用的核心入口。
  - 新增 `run_v4e_pipeline(args)`（函数内延迟导入 `agent.graph` 防循环依赖），保留 `resolve_config`、`call_llm`、`call_llm_custom`、`extract_verilog`、`NOT_IMPLEMENTED_EXIT` 等全部原有导出符号。
  - 默认参数：`local_mode="full"`、`max_rounds=2`、`max_repairs=1`、自动加载 `experiments/v4_skills.json`、启用网表上下文压缩守卫、`record_csv=False`；工作目录隔离在 `<out_dir>/_agent_work`（不覆盖主流程 `report.md`）；加 `--legacy-single-shot` 可回退原始单轮直出。
- [run_demo.py](file:///d:/EDA/project/opti_demo-main/run_demo.py)：仅透传 `EQUIV_TB` 与 `EQUIV_TB_FILE` 环境变量（3 行改动），评分脚本与验收报告口径完全未改。
- [run_agent.py](file:///d:/EDA/project/opti_demo-main/run_agent.py)：批量/消融 CLI，默认对齐 `v4e_hybrid_compact`（`--max-rounds 2`、默认加载 `experiments/v4_skills.json`、`--exp-tag v4e_main`、`--mock` 时自动置空防污染）。支持 `--local-mode none|src|rtlil|abc|full`、`--portfolio`、`--no-formal`、`--equiv-tb auto`、`--max-rounds 0`（纯 0-Token 本地模式）。

### 2. Agent 核心模块（`agent/`）
| 文件 | 职责 |
| :--- | :--- |
| [agent/graph.py](file:///d:/EDA/project/opti_demo-main/agent/graph.py) | LangGraph 5 节点状态机（`analyze → optimize → verify → evaluate → report`）；含 0-Token 本地入口、`route_after_analyze`、`near_best → depth_fix`、Post-LLM ABC 深度救活、`_is_bloated_netlist` / `_compact_refine_state` 网表上下文压缩守卫、防抄基线与结构摘要去重、50ms 语法快检、1s PPA 预筛、按需 2 路 Portfolio、动态温度（`init/repair=0.2`, `refine/depth_fix=0.5`）。 |
| [agent/local_opt.py](file:///d:/EDA/project/opti_demo-main/agent/local_opt.py) | 0-Token 三层本地跨层引擎：`SOURCE_RULES`（6 条通用源码重写）、`RTLIL_ARITH_RULES`（4 条词级算术重构）、`XSAFE_ABC_RECIPES`（5 条四态污点隔离 ABC 配方，`_tainted_bits` + `partition_2state_subcircuit` 保留 X/Z 与 FF）及 `rescue_near_best_with_abc`。 |
| [agent/classifier.py](file:///d:/EDA/project/opti_demo-main/agent/classifier.py) | 零 Token 通用静态分类器，按语法/Yosys `stat`/`ltp` 识别方向 A–E（支持多标签组合，零模块名硬编码）。 |
| [agent/prompts.py](file:///d:/EDA/project/opti_demo-main/agent/prompts.py) | 5 方向精简战术卡 + 历史轨迹失败原因摘要 + 经验库注入 + 4 套模板渲染（`prompts/rtl_optimize_v2.md`、`rtl_refine.md`、`rtl_repair.md`、`rtl_depth_fix.md`）。 |
| [agent/eda.py](file:///d:/EDA/project/opti_demo-main/agent/eda.py) | 统一调用官方 Yosys 综合口径、提取精简电路画像、`quick_syntax_check`（50ms 快检）、`is_better_candidate` / `is_near_best_candidate`（`NEAR_BEST_DEPTH_MARGIN=6`）、`summarize_error_note`。 |
| [agent/llm_client.py](file:///d:/EDA/project/opti_demo-main/agent/llm_client.py) | `deepseek-flash` 调用与 Token 统计、加固版 `extract_verilog_safe`（支持 `Plan-then-Code` 前缀文字）、`apply_search_replace_safe` 局部补丁应用、全套 Mock 模式。 |
| [agent/experience.py](file:///d:/EDA/project/opti_demo-main/agent/experience.py) | JSON 经验库（`skills` / `anti_patterns`）读写与匹配注入。 |
| [agent/state.py](file:///d:/EDA/project/opti_demo-main/agent/state.py) | LangGraph `OptState` 类型定义（`local_mode` 已包含 `none|src|rtlil|abc|full`）。 |
| [agent/report.py](file:///d:/EDA/project/opti_demo-main/agent/report.py) | 单用例 Markdown 报告、`batch_summary.md`、`experiments/results.csv` 落盘。 |

### 3. 等价性验证与测试资产
- [equiv_agent.py](file:///d:/EDA/project/opti_demo-main/equiv_agent.py)：L0/L1/L2 分层等价验证引擎：
  - **L0**：Yosys 端口名、方向、位宽严格校验；
  - **L1**：组合电路 `equiv_simple -short 10` → `miter + sat -verify -set-def-inputs -prove trigger 0`（曾捕获 `v1_baseline/case3` 真实有符号溢出 Bug：`a=0x7eafab9d, b=0xfeafab9d`）；时序电路 `async2sync` + `equiv_induct -seq 10`（仅 PASS 直通，超时/未决回落 L2）；
  - **L2**：自动识别时钟/复位极性（`rst`/`rst_n`、同步/异步）/纯使能信号 + `xorshift32` PRNG + 边界激励（全 0/全 1/交替位/符号翻转/`a==b`/`a==b+1`/`~a+1`）+ 中途复位脉冲与使能拉低保持检查。
- [scripts/test_agent_mock.py](file:///d:/EDA/project/opti_demo-main/scripts/test_agent_mock.py)：10 项零成本闭环回归测试（含反硬编码审计、代码提取、`depth_fix`、Portfolio、0-Token 本地引擎、`SEARCH/REPLACE`）。
- [scripts/test_equiv_v3.py](file:///d:/EDA/project/opti_demo-main/scripts/test_equiv_v3.py)：禁用预置 TB 的自检（A 组正确改写 8/8 PASS、B 组注入 Bug 8/8 FAIL、C 组盲测 2/2 PASS/FAIL）。
- 未知时序盲测模块（均无预置 TB）：[test/hidden_sim_01_fifo_mac.v](file:///d:/EDA/project/opti_demo-main/test/hidden_sim_01_fifo_mac.v)（`fifo_mac_ctrl`，异步低有效 `rst_n`，基线 `296.058 / ltp=71`）、[test/hidden_sim_02_iter_alu.v](file:///d:/EDA/project/opti_demo-main/test/hidden_sim_02_iter_alu.v)（`iter_signed_alu`，同步高有效 `rst`，基线 `242.592 / ltp=86`）。

---

## 三、当前核心方法栈（`v4e_hybrid_compact`）

1. **Phase 1 通用源码重写（0 Token）**：`src-const-mux-spec`、`src-cond-negate`、`src-counter-wrap`、`src-gate-acc`、`src-shrink-1bit-reg`、`src-merge-case-arms`。
2. **Phase 2/3 RTLIL 词级算术重构（0 Token）**：`addsub-mux-share`、`hybrid-cmp-sub`、`cmp-sub-all-sklansky`、`sklansky-arith`。
3. **Phase 4 四态污点隔离 ABC 精炼（0 Token）**：`xsafe-share`、`xsafe-level-aig`、`xsafe-dc2-bal-rw`、`xsafe-simple-bal`、`xsafe-deepsyn`（纯 2 态子电路提取，X/Z 与 FF 保持不动）。
4. **LLM 混合闭环（`deepseek-flash` × 2 轮 + 1 次 repair）**：零 Token 分类器注入 A–E 战术卡、`Plan-then-Code` + `SEARCH/REPLACE` 局部补丁、`_is_bloated_netlist` 门级网表上下文压缩守卫、`near_best -> depth_fix` + Post-LLM ABC 深度救活、防抄基线/结构去重。
5. **工程护栏**：50ms 语法快检 → 1s Yosys PPA 预筛 → L0/L1/L2 分层等价验证（仅对优于当前最优/near_best 的候选触发）。

---

## 四、当前量化效果基线（源自 `experiments/results.csv`）

### 1. 公开集 `case1`–`case8` 演进与消融总表

| 版本标签 | 接受率 | 平均面积 Δ | 总面积 Δ | 平均深度 Δ | 总深度 Δ | 总 Token | 总耗时 (s) | 归一化分 (/30) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `v1_baseline` | 1/8* | -2.08%* | -3.13%* | -3.52%* | -2.80%* | 46,520 | 98.12 | 0.00* |
| `v2_taxonomy_depthfix` | 2/8 | -0.89% | -0.99% | -0.20% | -0.31% | 91,288 | 127.13 | 2.87 |
| `v3_equiv_opt` | 2/8 | -8.40% | -4.53% | -3.12% | -1.86% | 99,044 | 143.33 | 6.47 |
| `v4_abl_src_only` | 2/8 | -1.26% | -0.35% | -0.47% | -0.93% | 0 | 17.32 | 5.39 |
| `v4_abl_rtlil_only` | 1/8 | -0.49% | -1.36% | +0.00% | +0.00% | 0 | 27.74 | 1.95 |
| `v4a_xsafe_abc` | 5/8 | -2.50% | -3.93% | -3.86% | -6.52% | 0 | 152.28 | 15.18 |
| `v4b_cross_layer` | 6/8 | -3.54% | -4.66% | -4.18% | -7.45% | 0 | 159.53 | 18.51 |
| `v4c_hybrid_patch` | 7/8 | -10.58% | -7.44% | -7.62% | -10.56% | 174,295 | 261.95 | 20.02 |
| **`v4e_hybrid_compact`** | **7/8** | **-11.02%** | **-7.62%** | **-5.74%** | **-8.07%** | **65,727** | **254.14** | **20.26** |

> `*` `v1_baseline` 的 `case3 -16.67%` 经 `formal-sat` 证伪存在有符号溢出 Bug，真实合法接受率为 **0/8**。  
> 盲测集（`hidden_sim_01`–`02`，无预置 TB）：`v3` 0/2（`31,033` tok, `0.00/30`）→ `v4b` 1/2（0 tok, `14.67/30`）→ `v4d_with_skill` 1/2（`43,538` tok, `13.50/30`）→ **`v4e_blind_compact` 1/2（`16,416` tok, `-62.30%`, `14.83/30`）**。

### 2. 逐用例当前成绩与已知剩余空间（`v5` 靶心）

| 用例 | 当前 `v4e` 成绩 | 历史更好/潜力参考 | 主要瓶颈 |
| :--- | :---: | :---: | :--- |
| `case1` (comb, A) | `-8.33%`, `ltp 3→3` | `xsafe-deepsyn` 曾 `-15.5%` 但 `ltp=4>3` | `src-const-mux-spec` 后卡在 `ltp=3` |
| `case2` (comb, B) | `0.00%`, `ltp 11→11` | 全部版本均为 `0.00%` | 46 行浮点舍入，基线近最优，适合快停省 Token |
| `case3` (comb, C) | `-0.94%`, `ltp 32→32` | `v3` Portfolio+SAT 达 **`-8.74%, ltp=28`** | `v4e` LLM 两轮均 `EQUIV_FAIL`，缺少 2 路探索 |
| `case4` (comb, D) | `-9.95%`, `ltp 61→59` | LLM 曾 `-26%` 但 `ltp=79>61` | 深度约束卡在 61，可尝试深度优先 ABC 配方 |
| `case5` (seq, B) | `-3.48%`, `ltp 51→51` | **`v4e` R2 `depth_fix` 已达 `-15.3%, ltp=53`** | 距基线 `51` 仅差 **2 级**！最高 ROI 靶心 |
| `case6` (seq, E) | **`-59.86%`**, `ltp 16→14` | `v4c` 为 `-56.29%, ltp=13` | 已接近最优，注意经验库脱敏 |
| `case7` (seq, D) | `-1.15%`, `ltp 68→56` | LLM 曾 `-19.2%` 但 `ltp=71` & `EQUIV_FAIL` | 64 位流水进位链，LLM 易错且抄基线 |
| `case8` (seq, E/B) | `-4.46%`, `ltp 80→70` | **`v4a` 面积 `-6.80%`**；**`v4c` 深度 `ltp=63`** | Phase 1 种子劫持 Phase 4，双种子竞争可立赢 |
| `hidden_sim_01` (seq) | `0.00%`, `ltp 71→71` | **`v4d` 合法 `near_best -4.8%, ltp=76`** | 距基线 `71` 差 5 级，救活即可盲测 **2/2** |
| `hidden_sim_02` (seq) | `-2.63%`, `ltp 86→86` | `xsafe-share -6.8%` 但 `ltp=97` | 盲测已稳定拿下，可省无效 LLM 调用 |

---

## 五、`v5` 代码优化优先级清单（按 ROI 排序）

1. **`P0` `near_best` 深度救活强化（[agent/local_opt.py](file:///d:/EDA/project/opti_demo-main/agent/local_opt.py) `rescue_near_best_with_abc`）**  
   增加深度优先 ABC/映射配方（如 `balance; rewrite -l; refactor -l; balance`、`if -K 4` 压级变体、或仅针对 `near_best` 放行 1 次轻量 `depth_fix`），直接瞄准 `case5`（`-15.3%, ltp=53→51`）与 `hidden_sim_01`（`-4.8%, ltp=76→71`）。
2. **`P0` 本地 Phase 4 双种子竞争（[agent/local_opt.py](file:///d:/EDA/project/opti_demo-main/agent/local_opt.py) `run_local_cross_layer`）**  
   不再只用 Phase 1/2/3 串行后的 `best["rtl"]` 进 Phase 4；改为同时以 `{baseline_rtl, phase1_2_3_best}` 双种子跑 Phase 4 并按正式指标择优（可额外覆盖 `case8 -4.46% → -6.80%`，0 Token 成本）。
3. **`P1` 组合宽位算术按需轻量 Portfolio（[agent/graph.py](file:///d:/EDA/project/opti_demo-main/agent/graph.py) `_should_trigger_portfolio`）**  
   当 `circuit_type == "comb"` 且含 `C`/`D` 标签、且本地收益 `<2%` 时，放行 1 次 2 路正交探索（瞄准 `case3 -0.94% → -8.74%`）。
4. **`P1` 经验库通用化清洗（[experiments/v4_skills.json](file:///d:/EDA/project/opti_demo-main/experiments/v4_skills.json) & [agent/experience.py](file:///d:/EDA/project/opti_demo-main/agent/experience.py)）**  
   去除 `SP`、`FULL`、`dividend_save`、`dataOut` 等具体信号名与截断报错片段，仅保留抽象通用优化策略（如“保留原有指针宽度与复位语义，避免将未复位寄存器纳入复位清零”“高位仅作符号判定的宽寄存器可裁为 1-bit”）。
5. **`P2` 动态早停进一步压 Token/耗时（[agent/graph.py](file:///d:/EDA/project/opti_demo-main/agent/graph.py) `evaluate_node`）**  
   若本地 0-Token 已显著接受且首轮 LLM 为 `PRESCREEN_SKIP` / `DUP_SKIP`（且未产生 `near_best`），可直接触发早停，省下约 30%–40% 的冗余 Token 与耗时，继续拉升 `S_token` / `S_runtime`。
6. **`P2` `case2`（`fp_rounding`）专项排查**  
   验证是否可通过布尔化简/RNE 判定式合并突破 `88.046 / ltp=11`，若确认已达标准单元下界则靠动态早停省成本。
