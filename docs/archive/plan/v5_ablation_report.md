# v5 多方案独立消融实验验收报告

> **日期**：2026-12-21
> **基线**：`main` / `v4e_hybrid_compact`，提交 `a1ce67e`（未改动）
> **结论边界**：本报告只做 `v5a`→`v5e` 的独立实现、控制变量消融与验收建议；**没有执行 `v5_final` 合体，没有改 `main`，没有修改 `llm_agent.py` 或 `run_demo.py` 默认流程**。
> **唯一真实成绩来源**：`experiments/results.csv`（131 条数据行 = 原有 89 条 + 新 42 条，其中新记录含 2 条明确隔离的传输异常行）。
> **复算脚本**：`scripts/v5_ablation_analysis.py`；方案 A 离线救活原始结果：`plan/v5_evidence/a_rescue_probe.json`。

---

## 一、执行摘要

1. **方案 D（L1c BMC + 分级证据链）是首要合入项**。0 Token；新增两个“纯 L2 自动仿真错误放行”的罕见时序 Bug，在完整流程中分别于 `t=5`、`t=4` 被 `formal-bmc-6` 拦截。原有 4 个时序缺陷（公开 2 个、盲测 2 个）也从 L2 仿真优先升级为由 BMC 直接抓到。3 个真实时序样例同命令总耗时仅从 `27.17s` 增至 `27.44s`（`+0.27s`，约 `+1%`），验证结论/接受结果无变化。
2. **方案 E 的脱敏技能库 `always` 在“含正收益基础分”的完整课程代理分上最高**：5 例配对组 `23.14/30`，高于 `on_stall` 的 `21.04`、`off` 的 `14.16`、同 5 例 v4e 的 `16.41`；接受率 `5/5`。若只看不含基础分 `a` 的纯 `S_opt`，`on_stall` 以 `60.70` 对 `60.29` 微弱领先 `0.41`，但多损失的 1 个接受案例与面积优势使完整分转为 `always` 领先 `+2.10`。
3. **方案 B 在 4 靶心 + 盲测 1 号的小步实验中是正向的**：4 例配对 `S_opt` `38.83→53.20`、`S30` `18.07→20.87`；`case3` 从 `-0.94%/ltp32` 提升到 `-10.24%/ltp29`，`hidden_sim_01` 首次由 `0` 变为合法 `-1.62%/ltp69`。但只跑了指定子集，建议**条件合入并补全量复验**，不把它冒充全集结论。
4. **方案 C 整包单次结果不达 v4e 总水准，但子功能价值明确**：Token `65,727→47,817`（`-27.25%`）、耗时 `254.14→204.28s`（`-19.62%`）；`case3` 创下 `-12.80%/ltp29`（`-9.782k Tokens`）。但本次真实采样 `case6` 未取得收益，接受 `6/8`，完整代理分 `18.45→17.25`。因此建议**拆件验收：早停、按需 Portfolio 优先；Post-LLM polish 与 system 前缀条件合入；不整包盲目合入**。
5. **方案 A 是“有小幅 0-Token 正增益、但耗时/复杂度代价明显”的候选**：相对直接基线 v4b，`S_opt 39.43→39.89`、`S30 16.09→16.17`，接受仍 `6/8`、Token=0，但耗时 `159.53→265.92s`（`+66.69%`）。其中新配方 `xsafe-depth-bal-rw` 真赢（`case3 -0.94%→-4.00%`）；`xsafe-cone-split` 仅最终改善 `case4` `0.56pp`，不建议原样合入；升级救活器离线只靠旧 `xsafe-dc2-bal-rw` 救回 `case5`，新算术前缀链和 `hidden_sim_01` 救活均未得到支持。
6. **预算/传输异常如实披露**：正式可用真实 API 新消耗 **226,681 Token**，另有一次已隔离的传输异常 **107,083 Token**，合计 **333,764 Token**，已明显超过 `150,000` 的软控制目标。异常发生在方案 C 首次运行：`deepseek-flash` 当前默认自适应推理把两次响应的 `reasoning` 推到 `65536` 上限且 `content` 为空。已立即终止并改用 `thinking: disabled + max_tokens: 4096` 对齐非思考基线后重跑；异常行保留在 CSV 的独立标签 `v5c_ares_aborted_transport`，**不计入任何正式对照**。

---

## 二、隔离实现、模型与统计口径

### 2.1 Git 分支与提交

| 方案 | 独立分支 | Commit | 改动文件（相对 v4e 基线） | 正式实验标签 | 回归结果 |
| :--- | :--- | :---: | :--- | :--- | :--- |
| A | `exp/v5a` | `6744cd5` | 仅 `agent/local_opt.py` | `v5a_local_only`、`v5a_local_blind` | `test_agent_mock.py` 10/10；`test_equiv_v3.py` A/B/C 全过 |
| D | `exp/v5d` | `113726e` | `equiv_agent.py`、`agent/eda.py`、`agent/report.py`、`scripts/test_equiv_v3.py`，另为证据落盘透传最小修改 `agent/state.py`、`agent/graph.py`、`agent/local_opt.py` | `--no-csv`，验证基准见第五节 | 两项回归均 exit 0；含新增 D 组 2 个负样本 |
| C | `exp/v5c` | `f771558` | `agent/graph.py`、`agent/local_opt.py`、`agent/llm_client.py`、`agent/prompts.py`、`agent/state.py`、`experiments/results.csv` | `v5c_ares_sched`、`v5c_ares_blind`；异常行 `v5c_ares_aborted_transport` | 最终提交上重跑两项回归均 exit 0 |
| B | `exp/v5b` | `f1a57e8` | `agent/eda.py`、`agent/classifier.py`、`agent/prompts.py`、`prompts/rtl_repair.md`、`agent/graph.py`、`agent/state.py`、`scripts/test_agent_mock.py`；另有全 API 分支共用的传输护栏 `agent/llm_client.py` | `v5b_sub`、`v5b_blind` | 两项回归均 exit 0；含路径/四槽位诊断断言 |
| E | `exp/v5e` | `b751d1c` | `agent/experience.py`、`agent/prompts.py`、`agent/graph.py`、`agent/state.py`、`run_agent.py`、`scripts/test_agent_mock.py`、`agent/llm_client.py`、`experiments/v5_skills_clean.json` | `v5e_skill_off`、`v5e_skill_always`、`v5e_skill_stall` | 两项回归均 exit 0；含脱敏/反泄漏/只读断言 |
| 报告 | `report/v5-ablation` | `b8f7257` 起（本报告另提交） | 仅汇总 `experiments/results.csv`、计划文档、本报告、复算脚本与离线证据 | 汇总全部 131 行 | 无生产代码合入 |

> 五个方案分支均直接基于同一个 `a1ce67e` 创建。分支之间没有互相 cherry-pick 实现；报告分支只汇总 CSV 数据行与文档。`main` 仍指向 `a1ce67e`，工作树干净。

### 2.2 模型与传输护栏

- 原 `.env` 的 `LLM_MODEL` 实际为 `deepseek-chat`，但 API `/v1/models` 只返回 `deepseek-flash`、`deepseek-v4-pro`。未修改 `.env`，所有真实运行显式传 `--model deepseek-flash`；CSV `model` 列全部为 `deepseek-flash`，未使用其他模型。
- **真实异常**：首次方案 C 运行未限制自适应推理，2 次请求 `completion_tokens` 分别恰为 `65536`、`37159`，但 `content` 为空（`EXTRACT_FAIL`），耗时 `385.92s + 186.59s`，Token `68,090 + 38,993 = 107,083`，脚本被主动终止。台账两行被重命名为 `v5c_ares_aborted_transport`，不参与任何正式汇总；成本仍保留审计。
- 诊断请求确认锁定模型支持 `thinking.type=disabled`。随后 C/B/E 三个真实 API 分支均加入相同的传输护栏：`thinking={"type":"disabled"}`、`max_tokens=4096`。这是所有真实分支一致的运行控制，不是某一方案的优化因子；模型 ID 始终是 `deepseek-flash`。C 重跑后响应恢复正常，单请求耗时回到数秒级。

### 2.3 评分代理口径（重要限制）

仓库只保留公式结构 `S_i=(1-a)S_opt+a·100`、`S_opt=0.5S_area+0.3S_delay+0.1S_token+0.1S_runtime`，**没有落盘历史 `20.26`、`14.83` 等归一化常数或 `a` 的精确取值**，因此不能诚实地声称复现了历史/官方得分。本报告所有“代理分”均由 `scripts/v5_ablation_analysis.py` 从 CSV 逐用例可复算：

- 面积因子 `S_area = 100·min(1, max(0,-面积Δ%) / 16%)`；深度因子 `S_delay = 100·min(1, max(0,-深度Δ%) / 8%)`；
- 单用例 Token 因子 `S_token = 100·clamp(1 - tokens/30000, 0, 1)`（对应默认单用例预算）；
- 单用例耗时因子 `S_runtime = 100·clamp(1 - elapsed/300s, 0, 1)`；
- `S_opt^proxy = 0.5S_area+0.3S_delay+0.1S_token+0.1S_runtime`，按用例取平均；
- 给正收益基础分做透明示意：公开 `a=0.35`、盲测 `a=0.45`；接受用例用 `S_i=(1-a)S_opt+a·100`，回滚用例用 `S_i=S_opt`；**`S30^proxy = 0.3·mean(S_i)`**。

该代理分只用于**同一口径下相对比较**。所有验收结论同时给出原始接受率、面积/深度、Token、耗时，不依赖代理分单独拍板；历史报告分 `20.26/14.83` 仅作基线档案引用，不与本次代理分混算。

---

## 三、分方案消融总表

### 3.1 公开全集 / 0-Token 对照

| 实验 | 范围 | 接受 | 平均面积 Δ | 平均深度 Δ | 总面积 Δ | 总深度 Δ | 总 Token | 总耗时 (s) | `S_opt` 代理 | `S30` 代理 | 单因素/对照结论 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | ---: | ---: | ---: | ---: | :--- |
| `v4b_cross_layer` | 公开 1–8 | 6/8 | -3.54% | -4.18% | -4.66% | -7.45% | 0 | 159.53 | 39.43 | 16.09 | 0-Token 直接基线 |
| `v4e_hybrid_compact` | 公开 1–8 | 7/8 | -11.02% | -5.74% | -7.62% | -8.07% | 65,727 | 254.14 | 46.30 | 18.45 | 历史主流程基线（报告分 20.26） |
| `v5a_local_only` | 公开 1–8，仅本地 | 6/8 | -4.28% | -3.24% | -5.66% | -5.59% | **0** | 265.92 | 39.89 | 16.17 | vs v4b：`S_opt +0.46`、`S30 +0.08`；面积略好、深度/耗时回退；vs v4e：`-6.41/-2.28` |
| `v5c_ares_sched` | 公开 1–8，开启 `--portfolio` | 6/8 | -5.02% | -5.35% | -6.89% | -8.39% | **47,817** | **204.28** | 45.64 | 17.25 | vs v4e：Token `-27.25%`、耗时 `-19.62%`，但接受 `-1`、`S_opt -0.66`、`S30 -1.20`；本次 `case6` 失败拖累，不能归因于早停（该例未早停） |
| `v5d_seq_bmc_equiv` | 时序验证基准 | 不适用 | 不改 PPA | 不改 PPA | — | — | **0** | +0.27s 验证开销 | — | — | 见第五节；不接受率/面积收益口径评价 |

> `v5a` 是 0-Token 替代方案，直接对照应是 `v4b`；相对完整 `v4e` 仍负分是预期事实，不能据此宣称 A 已超过 Hybrid。`v5c` 是完整 Hybrid 对照，应直接与 `v4e` 比较。

### 3.2 B / E 指定子集与盲测（均与同用例 v4e 配对）

| 实验 | 范围 | 接受 | 平均面积 Δ | 平均深度 Δ | 总 Token | 总耗时 (s) | `S_opt` 代理 | `S30` 代理 | 相对配对基线 Δ(`Sopt`/`S30`) |
| :--- | :---: | :---: | :---: | :---: | ---: | ---: | ---: | ---: | :---: |
| `v4e`（配对基线） | `case3,5,7,8` | 4/4 | -2.51% | -7.54% | 35,805 | 123.02 | 38.83 | 18.07 | — |
| `v5b_sub` | 同 4 例 | **4/4** | **-4.83%** | **-9.88%** | 40,819 | 120.10 | **53.20** | **20.87** | **+14.37 / +2.80** |
| `v4e`（配对基线） | `hidden_sim_01` | 0/1 | 0.00% | 0.00% | 8,409 | 28.49 | 16.25 | 4.87 | — |
| `v5b_blind` | `hidden_sim_01` | **1/1** | **-1.62%** | **-2.82%** | 8,442 | 25.61 | **31.97** | **18.78** | **+15.72 / +13.91** |
| `v4e`（配对基线） | 5 例代表组 | 4/5 | -13.38% | -2.50% | 37,919 | 131.00 | 37.00 | 16.41 | — |
| `v5e_skill_off` | 5 例代表组 | 3/5 | -3.78% | -3.14% | **36,891** | 141.47 | 34.41 | 14.16 | -2.59 / -2.25 |
| `v5e_skill_always` | 5 例代表组 | **5/5** | **-16.94%** | -5.67% | 37,807 | 143.53 | 60.29 | **23.14** | **+23.29 / +6.73** |
| `v5e_skill_stall` | 5 例代表组 | 4/5 | -16.28% | **-6.18%** | 39,645 | **123.96** | **60.70** | 21.04 | **+23.70 / +4.63** |

> B 组 5 例代表组 = `case3,case5,case6,hidden_sim_01,hidden_sim_02`；`always/stall/off` 三段使用同一模型、同一采样参数、同一 `--experience-db experiments/v5_skills_clean.json`，唯一变量是 `--skill-mode`。配对 v4e 行由历史 `v4e_hybrid_compact` 的 `case3/5/6` 与 `v4e_blind_compact` 的两条盲测拼接。

### 3.3 单因素归因结论

- **A（本地跨层，0 Token）**：相对 v4b 仅小幅正代理分（`+0.46`），主要来自 `case3` 的新深度优先 ABC（`-0.94→-4.00%`）、`case4` 的小幅继续下降（`-9.95→-10.45%`）以及 `case8` 的多起点面积恢复（`-4.46→-6.80%`）。代价是 `case8` 深度只有 `76`（v4b 为 `70`）与总耗时 `+66.7%`。**A 的净收益是真实但脆弱的，不可把小面积收益说成全面胜出。**
- **D（时序验证）**：不改变 PPA/Token，不应纳入优化收益排序；其单因素收益是**可靠性提升与固定的低验证开销**，证据及回归见第五节。
- **C（调度/Portfolio/精炼）**：单次全集中 Token/耗时降幅真实，`case3` 突破真实；但 `case6` 从 `-59.86%` 回滚使平均面积与完整分落败。由于 `off` 组同模型同非思考参数下 `case6` 也失败，不能把全部下跌武断归罪于调度；但从“整包一次真实成绩”看只能给**条件合入、拆件验收**。早停覆盖 `case1/2/4/7/8`；`case3` 的 `--portfolio` 两分支均得 `ltp28/-10%左右`，是明确正贡献。
- **B（路径诊断/结构修复/轴）**：相对同 4 例 v4e，接受不变、面积与深度都改善、耗时略降，Token `+14.0%`；代理分正且 `hidden_sim_01` 从失败到接受，是明确正信号。但 `case5`、`case7` 仍只守住本地结果，且只跑了 5 个目标点，**不能外推全集、不能把包内三子机制各自的贡献拆开定量**。
- **E（技能模式）**：相对该分支 `off`，`always` 接受 `3/5→5/5`、`S_opt +25.88`、`S30 +8.98`、Token 仅 `+2.48%`、耗时 `+1.46%`；相对同 5 例 v4e，`always` 接受 `4/5→5/5`、`S_opt +23.29`、`S30 +6.73`。经验证据支持**脱敏置信技能库在 `deepseek-flash + Yosys` 下有正收益**，但需注意单次 5 例、随机采样和 `case5` 主要由 rescue 机制带来的事实。

---

## 四、逐用例明细与靶心突破分析

### 4.1 公开集逐用例矩阵

单元格格式：**面积 Δ / 最终 `ltp` / 总 Token**；“—”=该方案按实验设计未跑该例，未做任何推测。

| 用例 | v4e | v5a | v5c | v5b | E-off | E-always | E-stall |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `case1` | -8.33% / 3 / 7,135 | -8.33% / 3 / 0 | -8.33% / 3 / 4,412 | — | — | — | — |
| `case2` | +0.00% / 11 / 5,279 | +0.00% / 11 / 0 | +0.00% / 11 / 2,456 | — | — | — | — |
| `case3` | -0.94% / 32 / 7,700 | -4.00% / 32 / 0 | **-12.80% / 29 / 9,782** | -10.24% / 29 / 11,000 | -0.94% / 32 / 7,290 | -10.67% / **28** / 5,118 | **-10.80% / 28** / 8,150 |
| `case4` | -9.95% / 59 / 10,082 | **-10.45%** / 59 / 0 | -9.95% / 59 / 5,527 | — | — | — | — |
| `case5` | -3.48% / 51 / 6,377 | -3.48% / 51 / 0 | -3.48% / 51 / 6,555 | -3.48% / 51 / 7,092 | **-15.33% / 43** / 7,488 | -15.33% / 50 / **5,919** | -14.98% / 48 / 5,183 |
| `case6` | **-59.86% / 14** / 7,426 | +0.00% / 16 / 0 | +0.00% / 16 / 6,990 | — | +0.00% / 16 / 6,298 | -53.92% / 14 / 11,111 | -52.97% / 14 / 9,382 |
| `case7` | -1.15% / 56 / 14,038 | -1.15% / 56 / 0 | -1.15% / 56 / 8,464 | -1.15% / 56 / 14,910 | — | — | — |
| `case8` | -4.46% / 70 / 7,690 | **-6.80% / 76** / 0 | -4.46% / 70 / 3,631 | -4.46% / 70 / 7,817 | — | — | — |

### 4.2 盲测集逐用例矩阵

| 用例 | v4e | v5a | v5c | v5b | E-off | E-always | E-stall |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `hidden_sim_01` | +0.00% / 71 / 8,409 | +0.00% / 71 / 0 | +0.00% / 71 / 11,094 | **-1.62% / 69** / 8,442 | +0.00% / 71 / 8,267 | **-2.16% / 70** / 8,206 | +0.00% / 71 / 7,978 |
| `hidden_sim_02` | -2.63% / 86 / 8,007 | -2.63% / 86 / 0 | -2.63% / 86 / 4,166 | — | -2.63% / 86 / 7,548 | -2.63% / 86 / 7,453 | -2.63% / 86 / 8,952 |

### 4.3 重点靶心真实表现与胜出原因

- **`case3`（最大突破点）**
  - v4e 仅 `-0.94%/ltp32`；A 的新深度优先 ABC 在 baseline 种子直接拿到 `-4.00%/32`（`xsafe-depth-bal-rw`）。
  - C 的按需两路 Portfolio 两分支均通过 SAT 且降到 `ltp28`：A 分支 `382.774/-10.0%`，B 分支 `380.646/-10.67%`；随后 Post-LLM `xsafe-dc2-bal-rw` 精炼到 `371.602/-12.80%`，但 `ltp` 从 `28` 变 `29`（仍优于基线）。这是 C 中确凿的正收益，Token `7700→9782` 的代价换来 `+11.86pp` 面积。
  - B 的路径/四槽位诊断把首轮 EQUIV_FAIL 在 R2 修成 `-10.24%/ltp29`；E `always/stall` 在干净技能注入下也分别到 `-10.67%/ltp28`、`-10.80%/ltp28`。多种正向机制在同一题上收敛，说明收益不是单条私有硬编码。
- **`case5`（高面积收益的救活题，必须拆开随机波动）**
  - v4e/A/C/B 均停在本地 `-3.48%/ltp51`；C 的 R1 `near_best` `63.574/-16.7%/ltp54` 未救回。
  - E 分支的 `off/always/stall` 都获得 `-15%` 左右大降面积：`off 64.638/ltp43`、`always 64.638/ltp50`、`stall 64.904/ltp48`。关键：**`off` 也有**，说明主因不是技能库，而是该分支保留了 v4e 的 near-best 救活机制、本次真实采样产生了可被 `xsafe-dc2-bal-rw` 压平的候选。不能在报告里写成“技能库单独救活 case5”。
  - 额外离线复核（0 Token，见 `plan/v5_evidence/a_rescue_probe.json`）：用 E-off 留下的真实 `near_best`（64.904/ltp54）调用 A 升级救活器，7.65s 得到 `64.638/ltp43`，赢家仍是**旧配方 `xsafe-dc2-bal-rw`**；不是新算术前缀链。`hidden_sim_01` 近优 287.014/ltp74 则 11.12s 未救回。因此 A 的救活器升级目前**没有独立的增益证据**；case5 大胜应归功于“near_best 允许后置平衡”这一已有机制与采样方差。
- **`case8`（多起点竞争的真实取舍）**
  - A 的多起点把 baseline 种子直接送入 Phase 4，`xsafe-share@base` 得 `222.376/-6.80%`，修复了 v4b 因 Phase 1 种子导致只有 `-4.46%` 的面积问题；但 `ltp=76` 比 v4b `70` 差 6 级。按平均归一化代理，面积收益并没有抵消深度损失与额外耗时，所以只能算**面积专题收益**，不是无争议胜出。
  - C 在 `case8` R1 为 `PRESCREEN_SKIP` 后早停，保持 `-4.46%/ltp70`，Token `7690→3631`（`-52.8%`）、耗时 `34.39→22.35s`；早停是明确成本赢家。B/E 未改变结果。
- **`case1` / `case2`（近最优快停验证）**
  - `case1` v4e/A/B/C 均稳定 `-8.33%/ltp3`；A 无 Token 但耗时 `13.73s`，C 以 `4,412 Token/11.38s` 早停比 v4e 少 `2,723 Token`。
  - `case2` 所有实际覆盖方案均 `0.00%/ltp11`，没有证据支持进一步强改；C 早停 `2,456 Token/10.17s`，Token `-53.48%`、耗时 `-29.8%`，说明该题正确策略是**快停而非多花 API**。
- **`hidden_sim_01`（盲测突破口）**
  - v4e、A、C、E-off、E-stall 都回滚 `0`；B 得合法 `-1.62%/ltp69`（耗时还少 `2.88s`），E-always 得 `-2.16%/ltp70`。说明路径诊断+B结构化修复和干净技能注入都能提升未知时序的合法收益，但没有一个方案单独稳定征服它（E-stall/B/C 均有失败样本）。
- **`hidden_sim_02`（稳定下限题）**
  - 0-Token `xsafe-simple-bal` 已拿 `-2.63%/ltp86`；A 0 Token 覆盖；C 早停 `4,166 Token/21.61s`（相对 v4e 省 `3,841 Token、9.30s`）；E 三组均守住该结果，差异仅是采样成本。没有证据支持继续在该题堆更贵改写。
- **`case4` / `case6` / `case7`（分别佐证 A、C、B）**
  - `case4` A 靠 Phase2/3 种子 + `xsafe-cone-split` 到 `-10.45%/ltp59`，但增量只有 `0.50pp`，且耗时 `138.93s`，性价比弱。
  - `case6` v4e `-59.86%/ltp14` 仍是最高记录；C 此次 `0`、B 未跑、E-always `-53.92%/14` 与 E-stall `-52.97%/14`。它证明复杂时序强依赖真实采样/语义，技能库能降低失败但不能宣称超过历史 v4e；`case6` 单点方差足以改变整张总表。
  - `case7` B 的定位/诊断本轮仅维持本地 `-1.15%/ltp56`，且 Token `14,910` 比 v4e `14,038` 多；对 64 位深度链没有取得一锤定音收益，不能夸大为 B 全面改善。

---

## 五、方案 D：L1c BMC 与分级验证可靠性专项

### 5.1 实测 Yosys 语法与保护机制

环境实测版本：`Yosys 0.71+211 (git sha1 bc7e35f27)`。核心命令骨架（`K=8` 当输入端口总位宽 ≤16，否则 `K=6`；BMC 子进程硬超时 `min(4s, formal_timeout)`）：

```text
read_verilog -sv GOLD; hierarchy -top TOP; proc; flatten; opt; async2sync; rename TOP gold; design -stash gold_d;
design -reset; read_verilog -sv OPT; hierarchy -top TOP; proc; flatten; opt; async2sync; rename TOP gate;
design -copy-from gold_d -as gold gold;
miter -equiv -flatten -make_outputs -make_outcmp gold gate miter;
hierarchy -top miter; opt_clean;
sat -seq K -set-init-zero -prove trigger 0 \
  -set-at 1 in_<rst> <active> -set-at 1 in_<enable> 1 \
  -set-at 2 in_<rst> <inactive> ... -set-at K in_<rst> <inactive> \
  -show-inputs -show-outputs miter
```

- 只对**单时钟 + 静态识别出唯一复位**的时序电路运行；若 `equiv_induct` 已 PASS，直接走无界归纳证据，不额外花 BMC 时间。若 `equiv_induct` 未决/超时，再跑 L1c。
- **实测发现并规避的两个坑**：
  1. 指导稿示例含 `miter -ignore_gold_x`；在本机 Yosys 0.71+211 的 2 态 `sat -seq` 上，`-ignore_gold_x` 生成的 `eqx(gold, x)`/OR 比较会对低电平输出产生**假阴性**：同一真实反例，带选项得到 `SUCCESS`（漏检），去掉后得到 `model found: FAIL!`。正式 L1c 路径因此**不使用 `-ignore_gold_x`**，并另以 `-set-init-zero` 让两机初态确定为相同 0，避免 X 未定义的歧义。
  2. 初态任意的 `sat -seq` 会把 gold/gate 各自未初始化寄存器当独立变量，导致自等价假 FAIL；且同步门控复位必须在第 1 拍把识别到的使能/握手置有效，否则复位不生效。采用 `-set-init-zero` + 首拍复位及门控使能约束后，全部自等价 PASS。
- 结论判定：无反例 → `INCONCLUSIVE, formal-bmc-K-ok`，记录 `BOUNDED-K` 后**继续跑 L2**；找到反例 → `FAIL, formal-bmc-K` 立即返回并打印首个失配周期 `t`、该周期输入、`gold/opt` 输出；超时/不支持 → 回退 L2，不伪造成 BOUNDED。**全流程没有任何地方把 BOUNDED-K 当无界 PASS 单独放行。**
- 分级证据通过 `equiv.log` 的“验证证据等级”、`agent/eda.py::check_equivalence()["evidence"]`、单用例 `report.md` 新行透传，`results.csv` 列结构不改。内部标签包括 `VERIFIED-SAT`、`VERIFIED-INDUCT`、`BOUNDED-k+SIM-TB/AUTO`、`SIM-TB/AUTO`；失败反例标注 `COUNTEREXAMPLE-BMC/SAT`。为把本地/LLM 最优的证据带到报告，D 分支额外最小改了 `agent/state.py`、`agent/graph.py`、`agent/local_opt.py` 的字段透传（不改优化决策）。

### 5.2 新增隐蔽时序负样本拦截对比

`scripts/test_equiv_v3.py` 原有 A 组 8/8 PASS、B 组 8/8 FAIL、C 组 2/2 PASS/FAIL 全保持通过；新增 D 组两个只在罕见输入序列/复位释放边界触发、纯 L2 自动 TB 会错误放行的负样本：

| 新负样本 | 注入错误 | 纯 L2（`--no-formal`）| D 完整流程（L1c+L2） | 首个反例摘要 |
| :--- | :--- | :---: | :---: | :--- |
| `bmc_rare_sequence` | 三拍罕见序列条件被弱化为只看前两拍（具体常量来自合成测试） | **PASS（漏检）**, `SIM-AUTO`, ~0.33s | **FAIL**, `formal-bmc-6`, `COUNTEREXAMPLE-BMC`, ~0.24s | `t=5`，`hit: gold=0x0 opt=0x1`；反例激励列出失败周期输入 |
| `bmc_reset_boundary` | 复位释放首拍锁存后，把 8 位全互补边界错判为低 7 位互补，并叠加罕见 tag | **PASS（漏检）**, `SIM-AUTO`, ~0.29s | **FAIL**, `formal-bmc-6`, `COUNTEREXAMPLE-BMC`, ~0.26s | `t=4`，`alarm: gold=0x0 opt=0x1` |

同时对原有负样本的拦截升级：

- B 组 `case7`（进位链少一项）与 `case8`（符号恢复缺失）原先只能由 `FAIL(auto)` 仿真抓到，现在完整流程为 `FAIL(formal-bmc-6)`；
- C 组 `hidden_sim_01`、`hidden_sim_02` 的注入 Bug 同样由 `FAIL(auto)` 升级为 `FAIL(formal-bmc-6)`；
- 所有 A 组正确变体仍无误杀；D 分支 `test_agent_mock.py` 10/10、`test_equiv_v3.py` 全部通过（exit 0）。

### 5.3 分级证据分布与真实开销

**回归集的证据分布（启形式化）**：

- A 组正确改写 8 例：`VERIFIED-SAT` 3（组合 `equiv_simple/formal-sat`）、`VERIFIED-INDUCT` 4（时序归纳通过）、`SIM-AUTO` 1（组合 SAT 超时/未决后仿真兜底）；0 误杀。
- B 组 8 缺陷：4 个由组合 `formal-sat` 抓到，2 个由 L2 自动仿真，2 个由 `formal-bmc-6`；C 组 2 缺陷也由 `formal-bmc-6`；D 组 2 缺陷由 `formal-bmc-6`。**BMC 新增直接拦截 6 个原有/新增时序缺陷，新增 2 个纯 L2 原本漏检的负样本全部被拦住。**

**真实优化基准**（命令 `python run_agent.py --cases case5,case6,case8 --max-rounds 0 --local-mode full --equiv-tb auto --no-csv`，D 用标签 `v5d_equiv_bench`，无 D 基线用 `main` 同命令 `v5d_baseline_bench`）：

| 版本 | 接受 | 总 Token | 总耗时 (s) | 新增验证记录 |
| :--- | :---: | ---: | ---: | :--- |
| 无 D 的 v4e 基线 | 2/3 | 0 | 27.17 | — |
| `v5d` | 2/3 | 0 | 27.44 | case5 最终 `VERIFIED-INDUCT`；case8 `src-cond-negate` 中间候选 `BOUNDED-6+SIM-AUTO` 通过，最终 `xsafe-share` `VERIFIED-INDUCT`；case6 无候选进入等价检查 |

3 个真实样例中触发验证的 3 条证据记录：`VERIFIED-INDUCT` 2 条（66.7%）、`BOUNDED-6+SIM-AUTO` 1 条（33.3%）、0 个反例/误杀。净耗时 `+0.27s`（全过程约 `+1.0%`，平均每例 `+0.09s`），各例 PPA 与接受率完全不变；case8 的 BMC 约束/求解开销约 `0.25s`，无反常拖慢。L1c 将“有界无反例+仿真通过”明确标成 `BOUNDED-6+SIM-AUTO`，比只写模糊 PASS 更可审计。

---

## 六、方案 E：脱敏置信技能库与 Dr. RTL vs ARES 实证回答

### 6.1 资产与反泄漏实现

- 新建 `experiments/v5_skills_clean.json`：**6 条技能 + 5 条 Avoid 反模式**，全部匿名抽象；`strategy` 最长 21 字（≤60），`lesson` 最长 23 字（≤50）；含 `confidence=high/medium`、`wins/trials` 或 `hits/trials`；**不含任何公开/盲测模块名、具体信号名、十六进制反例、行号或报错截断片段**。原 `experiments/v4_skills.json` 保留且未被实验运行改写（运行前后 `git diff` 为空）。
- `agent/experience.py`：写入前拒绝含十六进制/Verilog 字面常量、反引号代码标识、`.v:行号`、`FAIL/ERROR/反例/首次差异/gold=...`、驼峰/下划线私有标识、非白名单全大写信号 token；`retrieve_experience()` 先过滤旧脏条，再按 `confidence + pass_rate + tag/同类型相关度` 排序，总注入预算严格 ≤180 字符；新技能/反模式写入带 `confidence/pattern/trials`。干净库顶部 `read_only:true`，运行期不会把本次 API 样本污染回技能库。
- `run_agent.py / agent/state.py / agent/prompts.py` 增加 `--skill-mode off|always|on_stall`；`off` 不注入也不读库；`always` 每轮注入；`on_stall` R1 不注入，仅 R2+ 处于停滞/失败或 `depth_fix` 时注入；记录路径同样受模式门控。
- 零 Token 回归：`test_agent_mock.py` 10/10，其中新增断言验证旧库脏条会被过滤、干净库无信号名泄漏、写入守卫拒绝敏感样例、检索长度 ≤180、只读原文件哈希不变；`test_equiv_v3.py` 全过。

### 6.2 三组等成本对照结论

完整数据见 3.2 与逐用例矩阵，核心摘要：

| 指标（5 例同组） | `off` | `always` | `on_stall` | 同 5 例 v4e 参照 |
| :--- | :---: | :---: | :---: | :---: |
| 接受率 | 3/5 | **5/5** | 4/5 | 4/5 |
| 平均面积 / 深度 Δ | -3.78% / -3.14% | **-16.94% / -5.67%** | -16.28% / **-6.18%** | -13.38% / -2.50% |
| 总 Token | **36,891** | 37,807 | 39,645 | 37,919 |
| 总耗时 (s) | 141.47 | 143.53 | **123.96** | 131.00 |
| `S_opt` 纯代理 | 34.41 | 60.29 | **60.70** | 37.00 |
| 含基础分 `S30` 代理 | 14.16 | **23.14** | 21.04 | 16.41 |

**回答 Dr. RTL vs ARES**：在本次 `deepseek-flash + Yosys`、短回合预算下，**脱敏、置信度分级、严格限长的 Pattern–Strategy–Avoid 技能库（`always`）相对 `off` 取得明确正收益**：多接受 2/5 例、`S_opt +25.88`、`S30 +8.98`、Token 仅增加 `2.48%`。这支持 Dr. RTL 关于“精细匿名技能提示可帮助弱模型”的方向，但不构成与论文绝对数字的跨模型比较。与此同时，**ARES 的等成本警惕得到部分验证**：`on_stall` 的纯优化分与 `always` 几乎相同（仅 `+0.41`）且总耗时少 `19.57s`，说明“不是任何场景都必须每轮灌记忆”；若含接受基础分，`always` 以 `+2.10` 反超并更稳。样本仅 5 例、单次采样、`case5` 的大面积收益连 `off` 也有，因此结论应表述为“**本设置下 always 净分最高**”，而非泛化为永久的记忆定律。**建议默认 `always`，保留 `on_stall` 作为追求极低运行时的次级开关**。

---

## 七、分项验收建议（供拍板合体）

| 方案 / 子功能 | 建议 | 分支与 commit | 回归通过证明 | 依据 / 合体注意 |
| :--- | :---: | :--- | :--- | :--- |
| **D：L1c BMC + 证据链** | **强烈建议合入** | `exp/v5d` / `113726e` | `test_agent_mock.py` 10/10；`test_equiv_v3.py` A8/B8/C2/D2 全过，exit 0 | 0 Token；2 个纯 L2 漏检 Bug 均 `t=4/5` 拦截；原 4 个时序缺陷也由 BMC 拦截；真实 3 例开销仅 `+0.27s`。建议作为第一批合体项；保留 BOUNDED 后继续仿真规则。 |
| **E：脱敏技能库 + 反泄漏守卫 + clean 资产** | **强烈建议合入** | `exp/v5e` / `b751d1c` | 两项回归 exit 0，含脱敏/只读/反泄漏断言 | 修复旧库真实信号名/反例泄漏，纯工程安全正收益；旧库保留不动。 |
| **E：`--skill-mode always` 为默认** | **强烈建议合入** | 同上 `b751d1c` | 三组真实对照见 3.2/6.2 | 5 例完整分最高 `23.14`（`off 14.16`、`stall 21.04`），接受 5/5；建议默认 always。 |
| E：`on_stall` | **条件合入** | 同上 `b751d1c` | 同上 | 纯 `S_opt 60.70` 微高于 always，耗时少19.57s；若合并后真实约束极重耗时可切该模式，但不建议当默认。 |
| **B：Path-to-RTL + 四槽位诊断 + 正交轴包** | **条件合入（优先复验）** | `exp/v5b` / `f1a57e8` | 两项回归 exit0；路径/诊断新增断言通过 | 4例配对 `S_opt +14.37`，`case3 -10.24%/29`、盲测1首次接受；但仅跑子集且 Token `+14%`，合入前应补公开其余4例与盲测2号的整轮复验。三子功能本轮未单独拆账，尤其“轴投影”单独贡献未定量。 |
| **A：`xsafe-depth-bal-rw` 新深度配方** | **强烈建议合入（小件）** | `exp/v5a` / `6744cd5` | 两项回归 exit0 | 0 Token 将 `case3` 从 `-0.94%` 推到 `-4.00%/ltp32`，并在 case4 候选链有贡献；建议拆出单独烹饪/单测后再合，不随整包。 |
| A：Phase4 多起点竞争 | **条件合入** | 同上 `6744cd5` | 同上 | `case8` 面积 `-4.46→-6.80%`，但 `ltp70→76`、公开总耗时 `+106s`；若合入需加“按 S_opt/深度损失不劣于现有”门槛或只作为实验开关，不要默认全开。 |
| A：`xsafe-depth-dch-if` | **条件合入** | 同上 `6744cd5` | 同上 | 仅在 `case4` 中间候选获胜，最终赢家不是它；可能增加耗时，先小范围 A/B 再决定。 |
| A：`xsafe-cone-split` 关键锥分区 | **建议放弃（当前实现）** | 同上 `6744cd5` | 回归通过不等于有效 | 仅对 `case4` 最终多降 `0.56pp`（715.008→711.018），其余靶心未赢，代码复杂/耗时高；当前收益不抵维护与 runtime 风险。 |
| A：升级 `rescue_near_best` 跨层链 | **建议放弃（当前形态）** | 同上 `6744cd5` | 回归通过，离线探针见证据 JSON | 对真实 case5 near_best 的救活赢家仍是旧 `xsafe-dc2-bal-rw`（off 组本身也能救）；hidden_sim_01 未救回；新算术前缀/扩展配方没有单因素正证据。保留旧救活器即可。 |
| **C：R1 智能早停（`stall_score`）** | **强烈建议合入（独立小件）** | `exp/v5c` / `f771558` | 最终提交上两项回归 exit0 | `case1/2/4/7/8` 早停，公开 Token `-27.25%`、耗时 `-19.62%`；盲测2省量显著。需以完整数据判断“合法无改进”边界，避免误停 `near_best`。 |
| **C：组合 C/D 低收益时按需 2 路 Portfolio** | **强烈建议合入（限条件）** | 同上 `f771558` | 同上 | `case3` 两分支合法、`ltp28`，是全集最大单点突破；仅当 `comb + 含C/D + 本地收益<2%` 启用，符合原设计。 |
| C：Portfolio 1s 预筛 + 指纹去重 | **条件合入（随 Portfolio）** | 同上 `f771558` | 同上 | 单测验证重复/无增益分支跳过验证，是成本护栏；需在真实全量上确认不会误丢 near_best（当前代码保留 better/near 才验）。 |
| C：Post-LLM `xsafe-ABC` 精炼 | **条件合入** | 同上 `f771558` | 同上 | `case3` 面积 `-10.67→-12.80%`，但 `ltp28→29`，按本次代理分反而微降；建议加“必须改善总评分且深度不劣化超过可接受阈值”才接受，而不是无条件替换。 |
| C：固定 system 前缀拆分 | **条件合入** | 同上 `f771558` | 两项回归 exit0 | 接口向后兼容、实现低风险；但 CSV 未记录 cache 命中，无法证明独立 Token 收益，不和早停收益混算。 |
| **C 整包** | **条件合入（只拆件，不整包）** | 同上 `f771558` | 同上 | 单次全集 `S_opt 46.30→45.64`、`S30 18.45→17.25`，6/8；把其早停/Portfolio 拆出后复验，等拿到稳定收益再决定是否保留 polish/前缀。 |
| **A 整包** | **条件合入（仅裁剪后的小件）** | `exp/v5a` / `6744cd5` | 两项回归 exit0 | vs v4b 仅 `+0.46/+0.08` 且耗时大增；不建议把多起点+关键锥分区+强救活整包合入。优先仅取 `xsafe-depth-bal-rw`。 |

### 合体前下一步建议（待用户拍板后）

1. **验收顺序**：先审 D 与 E（低风险、正证据最强）；再决定 C 的早停/按条件 Portfolio 小件；B 先补全量验证；A 只考虑单独拆出 `xsafe-depth-bal-rw`。不做 `v5_final` 合体是本次明确边界。
2. **补统计稳定性**：C/B/E 的真实 API 结果是单次采样，`case6` 在 C 与 E-off/B等出现 0 的不同结果说明随机性足以翻转排名；合体前至少对关键用例做重复运行或多温度固定种子对照，报告均值/方差。
3. **统一公平运输口径**：后续合入若保留 `deepseek-flash`，必须沿用心跳/思考关闭与 `max_tokens` 运行护栏，并每次测试核验 `.env` 的 `LLM_MODEL` 与实际 `/models` 一致性；`deepseek-flash` 当前自适应推理默认会烧 65k completion，不能无护栏重跑。
4. **补全 ABLATION 缺口**：A 的 `v5a_sub/v5a_blind_sub` 真实 API 闭环未跑（预算原因）；A 未接入 `v5d` 证据透传（基线独立）；B/E 仅代表子集，不应以本报告子集分替代全集分。合体前若要求全量验收，应追加这些标签而非篡改现有 CSV。
5. **D 的增强边界**：BMC 当前仅覆盖单时钟/单复位、`K=6/8` 有界搜索；`timeout` 时无 BOUNDED 结论，绝不把“未找到”写成无界证明。后续可扩展多时钟/复位阶段/更大 K，但必须保留 L2 兜底与硬超时。

---

## 八、复现命令附录

```powershell
# 统计代理分与配对汇总（报告分支）
python scripts/v5_ablation_analysis.py

# 各真实 API 运行均显式锁定模型；示例（不要在同一分支叠加其他方案）
python run_agent.py --all-cases --portfolio --exp-tag v5c_ares_sched --model deepseek-flash
python run_agent.py --cases case3,case5,case7,case8 --exp-tag v5b_sub --model deepseek-flash
python run_agent.py --cases case3,case5,case6 --skill-mode off --exp-tag v5e_skill_off --model deepseek-flash
python run_agent.py --cases case3,case5,case6 --skill-mode always --experience-db experiments/v5_skills_clean.json --exp-tag v5e_skill_always --model deepseek-flash
python run_agent.py --cases case3,case5,case6 --skill-mode on_stall --experience-db experiments/v5_skills_clean.json --exp-tag v5e_skill_stall --model deepseek-flash

# 0-Token 运行/回归
python run_agent.py --all-cases --max-rounds 0 --local-mode full --exp-tag v5a_local_only
python scripts/test_agent_mock.py
python scripts/test_equiv_v3.py
```

**交付状态**：完成独立实现、隔离测试、真实消融与验收建议；**未合体、未改 main、等待用户审阅后决定是否合并哪些小件**。
