# v5_core 最小合体与 v5_core+B A/B 最终验收报告

> **日期**：2026-12-21
> **主干保护**：`main` 仍为 `a1ce67e`；所有改动只在候选分支，未合并、未改主干默认文件。
> **候选分支**：`feat/v5-candidate`（`v5_core`）与 `feat/v5-plus-b`（在 `v5_core` 上单因素叠加 B）。
> **数据来源**：`experiments/results.csv`，共 **165 条数据行**（前份报告 131 条完整保留 + 本轮新增 `v5_core_local` 8 + `v5_core_pub` 8 + `v5_core_blind` 2 + `v5_core_var2/3` 各 2 + `v5_core_b_pub` 8 + `v5_core_b_blind` 2 + `v5_core_b_var2` 2 = 34 条）。
> **评分证据**：`scripts/v5_ablation_analysis.py` 与 `plan/v5_core_evidence/scoring_three_views.json`（三口径逐项结果）。
> **说明**：任务消息末尾“口径 3 …最接近”处截断；本报告按已给出的三口径方向实现，并把每条公式显式写死，避免隐式口径造成误读。此前 `plan/v5_ablation_report.md` 为独立消融阶段报告，本报告是最终合体验收报告。

---

## 一、最终结论（先看这一节）

1. **`feat/v5-candidate` 的 `v5_core` 通过本轮最小合体验收，建议作为最终候选，不直接合 main。**
   公开全集 `7/8` 接受（与 v4e 持平），平均面积 `-10.90%`（v4e `-11.02%`，仅差 `0.12pp`）、平均深度 `-5.35%`（v4e `-5.74%`），**总 Token `46,550`（比 v4e `-29.18%`）**、**总耗时 `238.01s`（比 v4e `-6.35%`）**。`case3` 从 `-0.94%/ltp32` 突破到 **`-12.80%/ltp29`**。三套代理评分口径下均不低于 v4e：原代理 `S30 18.45→19.54`（`+1.09`）、宽上限口径 `15.38→15.39`（`+0.01`，基本持平）、同组 Min-Max `15.26→17.56`（`+2.30`）。
2. **`feat/v5-plus-b` 本轮未证明相对 `v5_core` 的稳定净增益，建议暂不合入，保留为实验分支。**
   公开全集 `6/8`，总 Token `44,841`（相对 core `-3.67%`）、耗时 `202.31s`（`-15.00%`），且 `case5` 经深度保护的 polish 得 **`-18.82%/ltp50`**；但本轮 `case6` 未接受，平均面积退至 `-6.67%`。原代理 `S30 19.54→18.24`（`-1.30`）、宽上限 `15.39→13.20`（`-2.19`）；同组 Min-Max 反而 `17.56→19.73`（`+2.17`，被 `case5` 单点相对优势抬高）。盲测三口径均未改善（原代理 `11.27→11.19`、宽 `8.39→8.38`、Min-Max `13.87→13.43`）。**结论是证据分歧，不是 B 被证伪；不能凭本轮一根 A/B 就合入。**
3. **3 处评审隐患均已修复并通过 0-Token 回归**：D 的显式 `'x` 静态跳过（避免误杀）与首拍门控收紧；DeepSeek 定向 `thinking: disabled` 传输护栏；Post-LLM polish 深度保护。另有新增 `test_equiv_v3.py` E 组显式 `'x` 正样本与低有效/无门控负向断言，`test_agent_mock.py` 10/10 全过。
4. **方差复测证实 `case6` / `hidden_sim_01` 极不稳定**：`v5_core` 的 `case6` 三次样本仅 `1/3` 接受（面积增益 `47.03/0/0%`，样本标准差 `27.15pp`）；`hidden_sim_01` 三次 `0/3` 接受。`v5_core+B` 的 `case6` 两次 `1/2`（`0/41.33%`），`hidden_sim_01` 两次 `0/2`。因此不能把单次 `case6` 的 `-47%` 或 B 旧实验的 `hidden_sim_01 -1.62%` 当成稳定能力。
5. **官方入口兼容**：`python run_demo.py --case case1 --model deepseek-flash --outdir out_agent/v5_core_demo_case1` 已跑通，`llm_agent.py` 日志确认走 `v5_core`、模型 `deepseek-flash`、技能 `on`；最终 `accepted=True`、面积 `44.688→40.964 (-8.33%)`、`ltp3→3`、Token `6,345`。原有 `out_agent/v4e_hybrid_compact/case1/report.md` SHA256 前后一致，未被覆盖；官方综合口径未改。

---

## 二、分支、提交与改动边界

| 分支 | 关键 commit | 内容 | 状态 |
| :--- | :--- | :--- | :--- |
| `main` | `a1ce67e` | v4e 基线 | **未修改** |
| `feat/v5-candidate` | `f0fef36` → `9135a44` → `1b6b7a6` → `b7db668` | 起点同步旧台账/复算脚本；摘入 D；最小合体 v5_core；Stage2 基准、方差、官方入口 | 候选，待审 |
| `feat/v5-plus-b` | 从 `feat/v5-candidate` 的 `b7db668` 切出；`c72e96c` 为 B overlay | 单因素叠加 B，Stage3 全量复验；本报告与三口径脚本随后提交 | 实验候选，不推荐直接合 |
| `report/v5-ablation` | `997f2a9` | 上一轮独立消融报告与 131 行台账 | 历史归档，仍指向旧报告；未合入候选代码 |

### Stage 1 实际摘入 / 未摘入清单

- **D**：从 `exp/v5d/113726e` 完整摘入 BMC 与证据链，并加两项修复：
  - `_has_explicit_unknown_constant()` 在 `_run_seq_bmc()` 入口检测 `'x/'z/'?/default-x`；命中时返回 `INCONCLUSIVE / formal-bmc-skip-explicit-x`，只回落 L2，不产生 2 态 SAT 假 FAIL。测试 E 组 `bmc_x_default` 纯 L2 PASS、完整流程 PASS。
  - `_reset_enable_gate()` 用平衡 `begin/end` 与 if/else 范围做保守静态分析；仅当复位分支位于**唯一确认的高有效使能**正向分支或其“禁用 if”的 else 分支时才 `-set-at 1 in_<enable> 1`，否则只约束复位端。实测 `case6` 识别 `EN`；低有效 `en_n`、无门控 `push/pop`、盲测 `hidden_sim_01` 均返回空。多使能/歧义一律不约束使能。
- **E**：摘入 `experiments/v5_skills_clean.json`、`agent/experience.py`、`run_agent.py` 技能模式与默认 clean DB；`llm_agent.py` 默认也加载 `v5_skills_clean.json`，`--skill-mode` 默认 `always`，原 `v4_skills.json` 不删不改。`agent/llm_client.py` 的传输护栏改为：仅 `deepseek` 在模型名中或 `cfg["disable_thinking"]` 显式为真时添加 `"thinking":{"type":"disabled"}`；`max_tokens` 可配置默认 `4096`。用假网关捕获 payload 实测：`deepseek-flash` 带 thinking、`qwen-local` 不带、显式配置才带、`max_output_tokens=2048` 可覆盖。
- **A**：只在 `XSAFE_ABC_RECIPES` 手工加 1 条 `xsafe-depth-bal-rw` 5 行；**未**摘 `xsafe-cone-split`、Phase4 多起点、`xsafe-depth-dch-if`、新版跨层 `rescue_near_best`。
- **C**：摘入 `stall_score` 加权停滞与 R1 早停；默认开启轻量按需 Portfolio（`run_agent --portfolio` 默认 true 并新增 `--no-portfolio`，`llm_agent` 默认 true），1s PPA 预筛、语法快检、综合指纹去重；摘入 Post-LLM `xsafe-ABC` polish，但新增 `_polish_depth_allowed()`：候选必须面积更低，且满足 `cand_depth <= cur_depth` 或 `面积净降 >=1.5% 且 cand_depth <= min(base_depth, cur_depth+2)` 才可替换；**未摘 `system_prompt` 拆分**，保持单 user message。
- **入口兼容**：`run_demo.py` 增加 `--case`、`--model` 透传；`llm_agent.py` 增加 `--model` 并支持 `LLM_MODEL` 覆盖，日志改为 `v5_core`。仍不改 `run_demo.score_design()` 的官方 Yosys 命令。

---

## 三、Stage 1：0-Token 验收门槛

### 3.1 回归测试

| 检查 | 结果 |
| :--- | :--- |
| `python scripts/test_agent_mock.py` | **10/10 PASS**，exit 0；含原有闭环、Mock Portfolio、脱敏/只读/反泄漏写入、`R1 early stop + stall_score`、Portfolio `PRESCREEN_SKIP`/指纹、polish 深度保护、Path-to-RTL 与 BMC 四槽位诊断断言 |
| `python scripts/test_equiv_v3.py` | **全部通过**，exit 0；A 组 8/8 PASS、B 组 8/8 FAIL、C 组 2/2 PASS/FAIL、D 组新增两个纯 L2 漏检负样本由 `formal-bmc-6` 拦截；E 组 `explicit-'x equivalent default` 通过、门控收紧断言通过 |
| 传输护栏定向单测 | 模型条件 payload 断言全部通过（非真实 API，不耗 Token） |
| 最终 `feat/v5-plus-b` 回归 | 两项再次全过（exit 0），B 的路径/诊断/轴断言加入后仍 10/10 |

### 3.2 `v5_core_local` 0-Token 全集

命令：`python run_agent.py --all-cases --max-rounds 0 --local-mode full --exp-tag v5_core_local`

| 用例 | 面积 Δ | 最终 ltp | 耗时 (s) | 结果 |
| :--- | :---: | :---: | ---: | :--- |
| `case1` | -8.33% | 3 | 9.32 | PASS |
| `case2` | +0.00% | 11 | 8.90 | FALLBACK |
| `case3` | **-4.00%** | 32 | 22.74 | PASS（新深度配方生效） |
| `case4` | -9.95% | 59 | 75.55 | PASS |
| `case5` | -3.48% | 51 | 11.91 | PASS |
| `case6` | +0.00% | 16 | 1.06 | FALLBACK |
| `case7` | -1.15% | 56 | 18.16 | PASS |
| `case8` | -4.46% | 70 | 22.84 | PASS |
| **汇总** | **6/8 接受，平均 -3.92%** | — | **170.48s** | Token=0 |

耗时位于要求 `160–185s`，较 v4b `159.53s` 仅 `+6.86%`、较 v5a 的 `265.92s` 明显回落；`case3` 0-Token 达 `-4.00%`，未引入关键锥/多起点膨胀。

---

## 四、Stage 2：`v5_core` 真实 API 基准与方差

所有真实运行显式 `--model deepseek-flash`，技能默认 `always` + clean DB，Portfolio 默认轻量按需，单请求 `thinking disabled` / `max_tokens=4096`。

### 4.1 三口径聚合结果（本轮核心方案）

口径 1（Original Proxy 16/8）与口径 2（WideCap 60/20）定义见第六节；口径 3 为同组 Min-Max。`S_opt` 为纯质量分（不含基础分），`S30` 为 30 分制。
✓/注意：WideCap 接受=0 时最终分为 0；Original Proxy 沿用上一报告，不把回滚强置零。

| 实验 | 范围 | 接受 | 平均面积 Δ | 平均深度 Δ | 总 Token | 总耗时 (s) | Original `S_opt/S30` | WideCap `S_opt/S30` | Cohort Min-Max `S30` |
| :--- | :--- | :---: | :---: | :---: | ---: | ---: | :---: | :---: | ---: |
| `v4e_public` | 公开 1–8 | 7/8 | -11.02% | -5.74% | 65,727 | 254.14 | 46.30 / 18.45 | 34.00 / 15.38 | 15.26 |
| **`v5_core_pub`** | 公开 1–8 | **7/8** | -10.90% | -5.35% | **46,550** | **238.01** | **51.80 / 19.54** | **34.18 / 15.39** | **17.56** |
| `v4e_blind` | 盲测 1–2 | 1/2 | -1.31% | 0.00% | 16,416 | 59.40 | 20.38 / 11.21 | 17.37 / 8.28 | 13.50 |
| **`v5_core_blind`** | 盲测 1–2 | **1/2** | -1.31% | 0.00% | **12,331** | 69.67 | **20.89 / 11.27** | **17.88 / 8.39** | **13.87** |

- 公开：Token `-19,177`（`-29.18%`）、耗时 `-16.13s`（`-6.35%`）、接受率不变；`case6` 从 v4e `-59.86%/ltp14` 变为 `-47.03%/ltp16`，因此平均面积略低 `0.12pp`。其余 `case1/2/4/5/7/8` 均保持/改善：`case3 -12.80%/29` 是主突破，`case1/2/7/8` 早停省 Token，`case4/5` 维持本地 0-Token 结果。
- 盲测：`hidden_sim_02` 仍 `-2.63%/86`；`hidden_sim_01` 主跑仍回滚 `0`（near_best `-3.05%/74` 未救活），总 Token 比 v4e 少 `24.88%`，但总耗时因 `hidden_sim_01` 38.46s 变长而 `+17.29%`；盲测平均面积与 v4e 同为 `-1.31%`。
- **单因素归因**：相对 v4e，`v5_core` 的 Token/耗时下降来自早停/Portfolio 预筛，`case3` 来自新深度配方 + 按需 Portfolio + 深度保护 polish，盲测2来自早停复现本地解；`hidden_sim_01` 未因新底座稳定获接受。`case6` 的样本差是随机回落，不是固定性能下降。

### 4.2 公开/盲测逐用例（格式：面积Δ / ltp / Token / 耗时）

| 用例 | v4e | v5_core | v5_core+B |
| :--- | :---: | :---: | :---: |
| `case1` | -8.33% / 3 / 7,135 / 16.54s | -8.33% / 3 / 3,257 / 10.19s | -8.33% / 3 / 3,251 / 12.57s |
| `case2` | +0.00% / 11 / 5,279 / 14.49s | +0.00% / 11 / 2,327 / 8.82s | +0.00% / 11 / 2,594 / 9.77s |
| `case3` | -0.94% / 32 / 7,700 / 30.60s | **-12.80% / 29** / 7,371 / 31.38s | -10.67% / **28** / 7,925 / 29.35s |
| `case4` | -9.95% / 59 / 10,082 / 85.69s | -9.95% / 59 / 4,675 / 72.67s | -9.95% / 59 / 5,526 / 65.42s |
| `case5` | -3.48% / 51 / 6,377 / 26.60s | -3.48% / 51 / 6,162 / 25.34s | **-18.82% / 50** / 5,892 / 17.87s |
| `case6` | **-59.86% / 14** / 7,426 / 14.40s | -47.03% / 16 / 8,208 / 15.38s | +0.00% / 16 / 6,897 / 13.04s |
| `case7` | -1.15% / 56 / 14,038 / 31.43s | -1.15% / 56 / 11,022 / 40.88s | -1.15% / 56 / 8,623 / 26.75s |
| `case8` | -4.46% / 70 / 7,690 / 34.39s | -4.46% / 70 / 3,528 / 33.35s | -4.46% / 70 / 4,133 / 27.54s |
| `hidden_sim_01` | +0.00% / 71 / 8,409 / 28.49s | +0.00% / 71 / 8,400 / 38.46s | +0.00% / 71 / 9,506 / 42.44s |
| `hidden_sim_02` | -2.63% / 86 / 8,007 / 30.91s | -2.63% / 86 / 3,931 / 31.21s | -2.63% / 86 / 4,121 / 31.31s |

### 4.3 高方差用例独立样本（本轮新增）

| 用例 / 方案 | 样本 1（主跑） | 样本 2 | 样本 3 | 接受 | 面积增益均值 / 样本标准差 | Token 均值 | 耗时均值 |
| :--- | :---: | :---: | :---: | :---: | :---: | ---: | ---: |
| `case6` / `v5_core` | -47.03% / ltp16 / 8,208 tok | +0.00% / 16 / 8,878 tok | +0.00% / 16 / 7,499 tok | **1/3** | 15.68pp / **27.15pp** | 8,195 | 16.93s |
| `case6` / `v5_core+B` | +0.00% / 16 / 6,897 tok | -41.33% / 16 / 6,531 tok | 未规定第3次 | **1/2** | 20.67pp / 29.22pp | 6,714 | 14.00s |
| `hidden_sim_01` / `v5_core` | +0.00% / 71 / 8,400 tok | +0.00% / 71 / 7,754 tok | +0.00% / 71 / 8,219 tok | **0/3** | 0.00pp / 0.00pp | 8,124.3 | 35.40s |
| `hidden_sim_01` / `v5_core+B` | +0.00% / 71 / 9,506 tok | +0.00% / 71 / 8,479 tok | 未规定第3次 | **0/2** | 0.00pp / 0.00pp | 8,992.5 | 36.73s |

- `case6` 的 v5_core 三样本 Token 分别为 8,208 / 8,878 / 7,499，全为 `max_rounds_reached (2)`，其中一个样本只得到 `near_best 64.904/-42.0%/ltp19` 且未救活；另一个样本 R1 `EQUIV_FAIL`。说明该题对采样与语义修复高度敏感，**单次均值不能作为稳定判断，方差本身是验收结论**。
- `hidden_sim_01` 两个方案全部样本都回滚；v5_core+B 在旧 `exp/v5b` 上的单次 `-1.62%/ltp69` 在新底座上未复现（本轮 2/2 都失败，best-only 接近候选但深度超护栏），需要更多重复或结构性方案，不能据此直接合 B。
- 复测后仍未出现任何违反接受红线的候选输出：所有回滚都严格输出基线，所有 PASS 都有形式化证据（induct / bounded+SIM / SAT）。

### 4.4 官方入口冒烟

- 兼容实现：`run_demo.py --case <name> --model <id>` 解析后转成 `--baseline case/<name>/rtl.v` 并透传 `llm_agent.py --model`；`llm_agent.py` 在 `run_v4e_pipeline` 中初始化 `model_override`，按 `args.model` 或 `LLM_MODEL` 选择，`exp_tag=demo_v5_core`，`skill_mode=always`，默认 clean DB。
- 实际结果：见第一节第5点；`out_agent/v5_core_demo_case1.log`、`out_agent/v5_core_demo_case1/report.md` 与 `work/v5_core_demo_case1` 已生成；旧 v4e case1 报告 SHA256 保持。

---

## 五、Stage 3：`v5_core` 上单因素叠加 B 的 A/B

### 5.1 同口径对比

| 实验 | 接受 | 平均面积 Δ | 平均深度 Δ | 总 Token | 总耗时 (s) | Original `S_opt/S30` | WideCap `S_opt/S30` | Cohort Min-Max `S30` |
| :--- | :---: | :---: | :---: | ---: | ---: | :---: | :---: | ---: |
| `v5_core_pub` | **7/8** | **-10.90%** | -5.35% | 46,550 | 238.01 | **51.80 / 19.54** | **34.18 / 15.39** | 17.56 |
| `v5_core_b_pub` | 6/8 | -6.67% | **-5.99%** | **44,841** | **202.31** | 50.74 / 18.24 | 31.83 / 13.20 | **19.73** |
| Δ (B − core) | -1 | -4.23pp（更差） | +0.64pp（更好） | -1,709（-3.67%） | -35.70s（-15.00%） | -1.06 / -1.30 | -2.35 / -2.19 | +2.17 |
| `v5_core_blind` | 1/2 | -1.31% | 0.00% | 12,331 | 69.67 | 20.89 / 11.27 | 17.88 / 8.39 | 13.87 |
| `v5_core_b_blind` | 1/2 | -1.31% | 0.00% | 13,627 | 73.75 | 20.61 / 11.19 | 17.60 / 8.38 | 13.43 |
| Δ (B − core) | 0 | 0.00pp | 0 | +1,296（+10.51%） | +4.08s（+5.86%） | -0.28 / -0.08 | -0.28 / -0.01 | -0.44 |

### 5.2 B 实际带来了什么

- **正信号**：公开 `case3` 虽然面积 `-10.67%` 略低于 core 的 `-12.80%`，但深度 `ltp28` 优于 core `29`；`case5` 路径/四槽位/轴与 Post-LLM polish 组合得到 `-18.82%/ltp50`，是公开集中最强 case5 合法解（比 core 的 `-3.48%/51` 明显更好；本分支 polish 的 `xsafe-dc2-bal-rw` 把 `64.904/48` 进一步到 `61.978/50`，面积降 `4.51%` 且深度未越过 `cur+2` 与 `base` 保护）。
- **负信号/不确定性**：`case6` 主样本 R1/R2 均 `PRESCREEN_SKIP`、回滚 0；`hidden_sim_01` 两个样本都未接受；盲测 Token/耗时均比 core 高。B 的旧 `exp/v5b` 单次 `hidden_sim_01 -1.62%/69` 没有被新底座复现，说明“B 能稳定改善盲测 1 号”的证据不足。
- **口径 3 的反直觉**：Min-Max 将 B 排到 19.73 最高，主要因为它在 `case5` 的面积/深度相对优势被逐用例归一化放大，且 cohort 样本极小、未直接惩罚失败数量（只把失败的 `S_i` 设 0，但 `case5` 的高归一化项权重很大）。因此在 6 个公开用例中丢了 `case6` 的 B 不可能被解读为“更稳”；**不能只用口径3决定合入**。
- **建议**：`v5_core` 作为当前推荐候选；**B 暂不合入**。若继续研究 B，应先做更大的重复对照（至少 n≥5 的 case6/hidden1 与更均衡的下游用例），并考虑只保留 Path-to-RTL/四槽位诊断、不放宽轴策略，或者只在 `C/D` 组合小范围启用，不能把旧 `v5b_sub` 的正结果直接搬来。

---

## 六、三套并行评分口径（明确定义，防止单一代理分误导）

由于仓库没有课程官方各子项归一化常数，任何分数只能称“代理分”。本轮在 `scripts/v5_ablation_analysis.py` 将三套口径并存，全部从真实 CSV 可复算；`plan/v5_core_evidence/scoring_three_views.json` 保存机器可读结果：

### 口径 1：Original Proxy（`16/8`）

沿用上一份报告，便于衔接：
`S_area = 100·min(1, max(0,-area_delta%)/16)`；`S_delay = 100·min(1, max(0,-depth_delta%)/8)`；
`S_token = 100·clamp(1 - tokens/30000,0,1)`；`S_runtime = 100·clamp(1 - elapsed/300,0,1)`；
`S_opt = 0.5S_area+0.3S_delay+0.1S_token+0.1S_runtime`。
`S_i = (1-a)S_opt+a·100`（接受），否则 `S_i=S_opt`；`S30 = 0.3·mean(S_i)`；`a=0.35` 公开 / `0.45` 盲测。
特性：对高面积/深度改善过度给满分会“保护”单点强项；非接受不计 0 基础分，所以适合看纯优化质量连续变化。
结果：core 优于 v4e（19.54 vs 18.45），B 落回 18.24。

### 口径 2：WideCap `60%/20%` + 接受失败 0

成本项与权重同上一口径；面积上限放宽到 `60%`、深度 `20%`：
`S_area=100·min(1, area_gain/60)`，`S_delay=100·min(1, depth_gain/20)`；
`S_i = (1-a)S_opt+a·100`（接受），**否则 `S_i=0`**；`S30=0.3·mean(S_i)`。
特性：减少原代理对 `case3` 极端改善的饱和偏好，同时把“没有拿到合法收益”的案例明确计 0，更重接受稳定性。
结果：v5_core 15.39 对 v4e 15.38 基本持平；B 因 case6 失败掉到 13.20。说明 core 的收益主要是成本/质量分布而非接受率提高，且 B 的失败代价无法被 case5 掩盖。

### 口径 3：Cohort Min-Max（逐用例同组相对分）+ 失败 0

对每个明确定义的 cohort（`public_core_vs_plus_b` 中为 v4e、v5_core_local、v5_core、v5_core+B；盲测同理 v4e/core/B；方差 cohort 另列），**逐用例**将 `(opt_area, opt_depth, total_tokens, elapsed_sec)` 做反向 Min-Max 归一至 0–100（同值给 100），按 0.5/0.3/0.1/0.1 加权得到 `S_opt`；**未接受 `S_i=0`**，接受 `S_i=S_opt`；`S30=0.3·mean(S_i)`。
特性：最接近“按同组相对排名给分”，但严重依赖 cohort 组成与极少数强项，特别是小样本时一个 `case5` 可把 B 排名抬高；**不能单独用于合体决策**。
结果：公开 cohort：v4e `15.26`、v5_core_local `16.80`、v5_core `17.56`、v5_core+B `19.73`；盲测 cohort：v4e `13.50`、v5_core `13.87`、v5_core+B `13.43`。
解读：公开榜 B 第一只反映相对个别强项；其接受 `6/8` 低于 core/v4e，且 WideCap/Original 两个绝对代理一致支持 core，因此综合建议仍是 **core 优先、B 暂缓**。

> 三口径的绝对值均不是官方分，不能与历史 `20.26/14.83` 直接横比；我们只比较同一口径下、同一 cohort 的版本。历史 131 行原样保留，新 CSV 165 行可完全追溯。

---

## 七、最终建议与风险清单

| 决策项 | 建议 | 依据 |
| :--- | :---: | :--- |
| 以 `feat/v5-candidate`（`v5_core`）作为最终候选 / 待合体基线 | **建议通过** | 公开 7/8 与 v4e 持平；Token -29.18%、耗时 -6.35%；original/wide/minmax 均不劣于 v4e；D/E/A/C 小件均过回归；官方入口冒烟通过 |
| `feat/v5-plus-b` 立即合入 core | **不建议** | 本轮公开 6/8（丢 case6）、盲测两口径原/wide 低于 core；hidden1 2/2 失败；仅 Min-Max 因 case5 单点领先，不能抵消接受稳定性与复现风险 |
| 保留 `feat/v5-plus-b` 继续研究 | 建议保留 | `case5 -18.82%/50` 与 `case3 ltp28` 有潜力；需更多样本并将 B 的子功能拆开，不应整包合入 |
| 将 `v5_core` 默认配置正式合入 `main` | **等待用户拍板** | 本任务按要求停在候选分支，未改 main；最终审阅后再决定是否 fast-forward/merge |
| 候选代码进一步投入真实 API | **建议暂停烧额度，先人工验收** | 本轮真实 API 已消耗 `164,709` Token（另官方入口冒烟 `6,345`，合计 `171,054`）；方差很大，继续单次采样边际价值低 |

**遗留风险**：

1. `case6`/`hidden_sim_01` 为典型高方差；3 次样本不足以证明稳定提升，报告中已原样保留失败与回退，未挑好样本。
2. `WideCap` 的 `accepted=0→0` 与 `a=0.35/0.45` 是透明假设；若课程官方对基础分/归一化另有定义，三口径相对排序可能变化。为此报告逐项给出原始真实 PPA/Token/耗时，决策不依赖单一分数。
3. Stage 3 只做了一轮公共全集 + 2 个盲测 + 各 1 次 `case6`/`hidden_sim_01` 补测；B 的旧 `v5b` 小步正结果未在本轮复现，说明随机性显著。
4. BMC 仍是 K=6/8 有界检查，不是无界证明；显式 `x/z/?/default-x` 会跳过 L1c 回落 L2（这是本轮的避免误杀修复），这类候选仍由 L2/induction 兜底；绝不能把 BOUNDED 单独放行。
5. 仓库工作树存在非本任务创建的未跟踪 `outer_testbench/` 目录，未改动、未提交。

---

## 八、复现命令（从干净候选分支）

```powershell
# 候选分支/提交核对
git switch feat/v5-candidate
git log --oneline -4

# Stage 1 0-Token 回归（选择候选分支任一即可）
python scripts/test_agent_mock.py
python scripts/test_equiv_v3.py
python run_agent.py --all-cases --max-rounds 0 --local-mode full --exp-tag v5_core_local

# Stage 2 / Stage 3 真实运行（本轮已跑，重复运行会追加 CSV；可用 --no-csv 做冒烟）
python run_agent.py --all-cases --exp-tag v5_core_pub --model deepseek-flash
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --exp-tag v5_core_blind --model deepseek-flash
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --exp-tag v5_core_blind --model deepseek-flash
python run_agent.py --cases case6 --exp-tag v5_core_var2 --model deepseek-flash
python run_agent.py --cases case6 --exp-tag v5_core_var3 --model deepseek-flash
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --exp-tag v5_core_var2 --model deepseek-flash
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --exp-tag v5_core_var3 --model deepseek-flash
python run_demo.py --case case1 --model deepseek-flash --outdir out_agent/v5_core_demo_case1

# 三口径复算
python scripts/v5_ablation_analysis.py
python scripts/v5_ablation_analysis.py --json
```

**最终候选：`feat/v5-candidate`（v5_core）**。**实验备选：`feat/v5-plus-b`（暂不合入）**。`main` 保持 `a1ce67e`，等待最终审阅拍板。
