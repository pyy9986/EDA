# opti_demo `full_sta` 开关消融实验报告

> **结论先行**：7 组（A–F 主实验 + 可选 G）的最终接受集合都只有 `{case2, case3, case4}`，均为 **3/8**；`case5/6/7/8` 的 0 收益僵局没有被任何开关打破。旧技能库 `v5_skills_clean.json` 在本轮观测中呈**无正收益、关闭后反而更好**的方向；`--deep-local`、`--seq-portfolio`、`--bonus-round`（以及 G 组合）均不值得作为默认保留。

## 1. 口径、数据源与完整性

- **仓库**：`D:\EDA\project\opti_demo-main`；**实验日期**：2026-12-24。
- **口径**：全部为 `full_sta`（完整面积含寄存器 + ABC Liberty 静态时序估算，INV_X1 / 10 fF / WireLoad=none）。以下所有 `delay_delta%` 都是 ABC 静态时序估算，不是布局布线后签核或实测。
- **范围**：仅公开 `case1`–`case8`，每组均为 `--all-cases`；没有运行 `hidden_sim_01/02`。A 仅与既有 `experiments/results_sta.csv` 中 `local_sta_pub` 的公开 8 行比较。
- **台账**：[ablation_switches.csv](<D:/EDA/project/opti_demo-main/experiments/ablation_switches.csv>)，共 **56 行 = 7 组 × 8 例**；每组 `case1`–`case8` 各一行，`eval_mode` 全为 `full_sta`。未写默认的 `experiments/results_sta.csv` 或 `experiments/results.csv`。
- **汇总来源**：各组的 [out_agent 汇总](<D:/EDA/project/opti_demo-main/out_agent>) `batch_summary.md` 与本报告全部来自上述独立台账；全局总耗时取 `batch_summary.md` 中未先行舍入的总计（逐例 CSV 两位小数相加在 C/D/F 有 ±0.02 s 的显示舍入差）。
- **模型**：严格按给定命令，不传 `--model`、不改 `.env`。`.env` 的 `LLM_MODEL=deepseek-chat`，但 API 响应的 `model` 字段及最终 CSV/报告中全部 48 个 LLM 行均为 **`deepseek-flash`**；A 的 8 行为 `local-full`。
- **源码/配置完整性**：运行前对仓库内除 `.git`、`__pycache__` 外 **8,236 个既有文件**取 SHA-256，结束后逐文件核对 **changed=0、missing=0**；`.env`、`v5_skills_clean.json`、默认及历史台账均未改。

### 实验组定义

| 组 | `--exp-tag` | 路径 |
| :---: | :--- | :--- |
| A | `abl_deep_local` | `--all-cases --max-rounds 0 --deep-local` |
| B（冻结基准） | `abl_llm_base` | `--all-cases --max-rounds 2`，默认 `skill-mode=always`、`portfolio=True`、`seq-portfolio=False`、`bonus-round=False` |
| C | `abl_skill_off` | B + `--skill-mode off` |
| D | `abl_skill_stall` | B + `--skill-mode on_stall` |
| E | `abl_seq_port` | B + `--seq-portfolio` |
| F | `abl_bonus_round` | B + `--bonus-round` |
| G（可选） | `abl_seq_bonus_noskill` | B + `--seq-portfolio --bonus-round --skill-mode off` |

## 2. 全局对比总表（A–G 并排）

**符号约定**：面积/延时变化是有符号的 8 例简单平均，**负值=变好**；`accept` 是最终 `accepted` 为 1 的例数。`单位 Token 面积收益 = −平均面积变化% ÷ (总 Token/1000)`，单位为“百分点降幅 / kToken”，越大越好；A 为 0 Token，故该比值无定义（不是 0）。

| 组 | 机制（相对 B） | 接受数 (/8) | 平均面积变化 | 平均 `delay_ps` 变化 | 总 Token | 单位 Token 面积收益 (%/kToken) | 总耗时 (s) |
| :---: | :--- | :---: | ---: | ---: | ---: | ---: | ---: |
| A | 0-Token 本地 + `--deep-local` | 3/8 | -1.52% | -1.44% | 0 | N/A（0 Token） | 169.07 |
| **B** | **冻结 LLM 基准（默认）** | **3/8** | **-1.52%** | **-1.44%** | **51,556** | **0.0295** | **210.94** |
| C | 关闭旧技能库 `--skill-mode off` | 3/8 | **-1.78%** | **-4.30%** | 53,650 | **0.0332** | 222.56 |
| D | 仅停滞注入 `--skill-mode on_stall` | 3/8 | -1.52% | -1.44% | 60,482 | 0.0252 | 214.96 |
| E | `--seq-portfolio` | 3/8 | -1.55% | -3.94% | 69,009 | 0.0225 | 236.81 |
| F | `--bonus-round` | 3/8 | -1.52% | -1.44% | 68,710 | 0.0221 | 212.91 |
| G | `--seq-portfolio --bonus-round --skill-mode off` | 3/8 | -1.52% | -1.44% | 80,762 | 0.0188 | 233.31 |

**七个组的 `accepted` 集合完全相同**：`case2`、`case3`、`case4`。其余 `case1`、`case5`、`case6`、`case7`、`case8` 均为最终 `equiv=BASELINE` 的安全回退。

**相对 B 的成本/收益读法**：

- **C vs B**：平均面积多降 `0.26` 个百分点，平均延时多降 `2.86` 个百分点，接受数不变；Token `+2,094`（`+4.06%`）、耗时 `+11.62 s`（`+5.51%`）。单位 Token 面积收益最高（`0.0332`）。
- **D vs B**：面积/延时完全相同，Token `+8,926`（`+17.31%`）、耗时 `+4.02 s`（`+1.91%`）。
- **E vs B**：平均面积多降 `0.03` 个百分点、平均延时多降 `2.50` 个百分点，但 Token `+17,453`（`+33.85%`）、耗时 `+25.87 s`（`+12.26%`）。
- **F vs B**：面积/延时完全相同，Token `+17,154`（`+33.27%`）、耗时 `+1.97 s`（`+0.93%`）。
- **G vs B**：面积/延时完全相同，Token `+29,206`（`+56.65%`）、耗时 `+22.37 s`（`+10.60%`），是本轮最贵的组。
- **A vs 既有 `local_sta_pub`**：3/8、-1.52%、-1.44%、0 Token 全部相同；总耗时由 `120.33 s` 增至 `169.07 s`，即 `+48.74 s`（`+40.51%`）。

## 3. 逐例矩阵（`area_delta% / delay_delta% / equiv`）

单元格格式为 **面积变化 / 延时变化 / 最终等价状态**；`P = PASS 且 accepted=1`，`B = BASELINE 安全回退且 accepted=0`。内部候选的 `EQUIV_FAIL` 不是最终 CSV 的 `equiv`，见第 5 节。

| 用例 | A `deep_local` | B `llm_base` | C `skill_off` | D `skill_stall` | E `seq_port` | F `bonus_round` | G `seq+bonus+off` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| case1 | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B |
| case2 | -1.16% / -7.30% / P | -1.16% / -7.30% / P | **-3.24% / -30.14% / P** | -1.16% / -7.30% / P | -1.39% / -27.27% / P | -1.16% / -7.30% / P | -1.16% / -7.30% / P |
| case3 | -7.54% / -2.07% / P | -7.54% / -2.07% / P | -7.54% / -2.07% / P | -7.54% / -2.07% / P | -7.54% / -2.07% / P | -7.54% / -2.07% / P | -7.54% / -2.07% / P |
| case4 | -3.47% / -2.17% / P | -3.47% / -2.17% / P | -3.47% / -2.17% / P | -3.47% / -2.17% / P | -3.47% / -2.17% / P | -3.47% / -2.17% / P | -3.47% / -2.17% / P |
| case5 | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B |
| case6 | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B |
| case7 | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B |
| case8 | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B | +0.00% / +0.00% / B |

### `case5/6/7/8`：没有任何开关打破 0 收益僵局

| 用例 | 开关是否带来新接受 | 最接近/最有说明力的候选证据（来自对应 `report.md`） | 真正卡点 |
| :---: | :---: | :--- | :--- |
| case5 | **否，A–G 全为 0** | G 的 r3：面积 `164.388`（较基线 `-6.93%`），但延时 `420.44 ps > 337.61 ps`（`+24.53%`）；B–G 的所有 LLM 终态候选都被 `delay_exceeds_baseline` 拒绝。 | **`delay_ps` 超限** |
| case6 | **否，A–G 全为 0** | B 的 r2 候选：面积 `221.578`（`-9.85%`）、等价 `PASS`（file），但延时 `293.99 ps > 273.98 ps`（`+7.30%`），只能缓存为 near-best 后回退；`--seq-portfolio` 两路分支也分别超过基线延时。 | **`delay_ps` 超限为主**；部分轮另有 `EQUIV_FAIL` |
| case7 | **否，A–G 全为 0** | B 的 r1/r2：面积 `2511.838 > 2509.976`（约 `+0.07%`），被 `area_not_below_baseline` 拒绝；E/F/G 后续更激进候选（如 E 面积 `2327.766`，约 `-7.26%`）则 `EQUIV_FAIL`。 | **先在面积不降处卡住，后续激进版卡等价；不是延时超限** |
| case8 | **否，A–G 全为 0** | B 的 r1/r2：面积 `421.078`（`+1.34%`）且延时 `549.36 ps > 543.96 ps`（`+0.99%`），预筛报 `delay_exceeds_baseline`；C 的 r1 激进候选一度 `EQUIV_FAIL`，其修复版又因面积不降失败。 | **`delay_ps` 超限为主，且常伴随面积未降；偶发等价失败** |

## 4. 诊断结论

### 4.1 旧技能库 `v5_skills_clean.json`：本轮没有正收益，呈负拖累方向

- **直接对照 B（always）→ C（off）**：接受数同为 3/8，但 C 的平均面积由 `-1.52%` 改善到 `-1.78%`，平均延时由 `-1.44%` 改善到 `-4.30%`；单位 Token 面积收益由 `0.0295` 升到 `0.0332`。代价只是 Token `+4.06%`、耗时 `+5.51%`。
- **增益集中在一个例**：所有差异都在 `case2`：B 为 `-1.16% / -7.30%`，C 为 `-3.24% / -30.14%`；其余 7 例的最终 PPA 在 B/C 间逐项完全相同。也就是说，B 的 always 注入没有在 `case5–8` 产生任何正向决策，而 C 放出了 `case2` 的更好 LLM 候选。
- **D（on_stall）更不划算**：相对 B 的 PPA 为零改善，却多花 `8,926 Token`（`+17.31%`）。
- **判读**：按本轮 `full_sta` 数据，应把旧技能库视为**负拖累/至少无收益**，默认 `--skill-mode off` 更合理。需要保留的严谨边界：这是每组一次随机 LLM 重测，`case2` 的改善可能含采样方差；本数据不能给出统计显著性，但已经不支持“always 注入有正收益”的判断。

### 4.2 `--deep-local`：没有新增 PPA，不值得默认保留

- A 与既有 `local_sta_pub` 的 8 例最终指标逐项一致（3/8、`-1.52%`、`-1.44%`、0 Token）。
- `xsafe-deepsyn` 在本轮没有产生任何额外接受或面积/延时改进；总耗时却从 `120.33 s` 增到 `169.07 s`，`+48.74 s`（`+40.51%`）。若时间有成本，**不应默认开启**，最多保留为离线/不计时的探索选项。

### 4.3 `--seq-portfolio`：覆盖没有增加，成本显著上升

- E vs B：接受数仍 3/8，`case5–8` 仍全部零收益。平均值表面好看（面积 `-1.55%` vs `-1.52%`；延时 `-3.94%` vs `-1.44%`），但**全部来自 `case2` 的随机 LLM 差异**（`case2` 是组合逻辑，日志未触发 seq portfolio 分支）。
- 机制真正生效的 `case6`/`case8` 日志出现两路分支，但最终仍因延时等回退；两例 Token 分别由 B 的 `7,785/7,210` 增到 E 的 `12,764/13,978`。全组 Token `+17,453`（`+33.85%`）、耗时 `+25.87 s`（`+12.26%`）。**不值得默认保留**。

### 4.4 `--bonus-round`：没有新接受，纯增 Token

- F 的逐例最终 PPA 与 B 完全一致；奖励轮主要在 `case1/5/6/8` 触发或尝试后续轮，但仍分别卡在面积不降、延时超限或等价失败，未新增接受。
- Token `68,710` vs B `51,556`，`+17,154`（`+33.27%`）；耗时 `+1.97 s`（`+0.93%`）。**不值得保留**。

### 4.5 其他开关与组合

- **`--skill-mode on_stall`**：无 PPA 收益、Token `+17.31%`，不如直接 off。
- **G 三项组合**：没有协同增效，最终 PPA 与 B/A 相同，Token `+56.65%`（`80,762`）；**不支持保留**。
- **`--seq-portfolio` + `--bonus-round` + `off` 不能解决 0 收益**；当前瓶颈不是增加路径数量或轮数，而是候选不能满足 `full_sta` 的硬约束。

## 5. 失败归因：主要卡 `delay_ps` 还是 `equiv`？

> 说明：最终 CSV 的 `equiv=BASELINE` 是回滚后的最终状态，不代表内部候选发生过等价失败；以下归因来自各 `out_agent/<tag>/case*/report.md` 的候选轨迹。

| 用例 | LLM 额外尝试的主要失败点 | 证据摘要 |
| :---: | :--- | :--- |
| case1 | **既非延时也非等价：面积不降** | 各轮候选多与基线同为 `45.752`，被 `area_not_below_baseline` 预筛；无最终 `EQUIV_FAIL`。 |
| case2 | **不适用“失败”：LLM 可成功；其余尝试多为面积不降** | C 的 r1 在本地基线 `-1.16%/-7.30%` 上进一步做到 `-3.24%/-30.14%` 并 `PASS`；E 也有新 `PASS`。其他轮的候选多数面积高于基线。 |
| case3 | LLM 额外候选**主要卡延时** | B 的 r1：面积 `388.360`（`-21.38%`）但延时 `1659.53 > 1094.68 ps`（`+51.60%`）；C/F 的候选则面积不降。最终 PASS 来自本地 `xsafe` 链，不是 LLM 新增。 |
| case4 | LLM 额外候选**主要卡延时**（D 另有一次等价失败后修复仍超延时） | B 候选面积 `576.954`（`-31.03%`）但延时 `3374.12 > 2748.42 ps`（`+22.77%`）；多处候选延时 `3374–3572 ps`。 |
| **case5** | **`delay_ps` 超限（最纯粹）** | B–G 每一条有 PPA 的 LLM 候选都报 `delay_exceeds_baseline`；没有候选因等价性被挡。G 已把面积做到 `-6.93%`，延时仍 `+24.53%`。 |
| **case6** | **以 `delay_ps` 为主，等价失败是次因** | 最佳候选面积 `-9.85%`、等价 `PASS`，仍因延时 `293.99 > 273.98 ps` 被拒；C 的 r2 两次 `EQUIV_FAIL`、E 的 r2 初稿、F 的奖励轮初稿也发生过等价失败，但即便等价通过/修复后仍过不了延时红线。 |
| **case7** | **主要不是延时，也不是首因等价；首卡面积不降，次卡等价** | 初始候选 `2511.838` vs `2509.976` 被 `area_not_below_baseline` 挡；后续 E/F/G 激进候选 `-7.26%~-3%` 左右才转为 `EQUIV_FAIL`。没有可接受的“通过等价但仅延时超限”候选成为主因。 |
| **case8** | **`delay_ps` 超限为主，且常叠加面积未降；偶发等价失败** | B 两轮延时 `549.36 > 543.96 ps`（`+0.99%`）且面积 `+1.34%`；F 的奖励轮同样 `549.36`；G 的 `416.822` 面积仍高于基线且延时 `613.83`。C 的 r1 初稿是 `EQUIV_FAIL`，修复后转为面积/延时失败。 |

**一句话归因**：

- **主因是 `delay_ps`**：`case5`、`case8`，以及 `case6` 的最终约束边界；对已由本地拿下的 `case3/4`，LLM 额外“大降面积”候选也主要死于延时反升。
- **`equiv` 不是任何 0 收益 case 的唯一主瓶颈**：`case6/7/8` 都出现过内部 `EQUIV_FAIL`，但 `case6` 有等价 `PASS` 的 near-best 仍因延时被拒；`case7` 首因是面积不降；`case8` 主线仍是延时（且常同时没降面积）。
- **面积门槛另占两类**：`case1` 全部卡在面积未降；`case7` 常规路径也首先卡在面积未降。

## 6. 建议（供主控 AI 决策）

1. **默认配置采用 `--skill-mode off`**；旧 `v5_skills_clean.json` 至少在本轮 `full_sta` 没有正收益。若预算允许，下一步先对 B/C 各做多随机种子复测，确认 `case2` 的优势是否稳定，再决定是否从仓库默认中彻底停用技能库。
2. **不要把 `--deep-local`、`--seq-portfolio`、`--bonus-round` 或 `--skill-mode on_stall` 设为默认**：分别存在无新增 PPA 的耗时代价、或高 Token 无新增接受的实证。G 组合更无必要。
3. **后续优化重点不是继续叠加这些开关**：`case5/6/8` 应优先做满足 `full_sta` 延时的时序收敛/门级约束优化；`case7` 先解决完整面积不降与等价性，再谈奖励轮。 

## 7. 运行审计注记

- **B 首次尝试的异常**：B 第一次进程在 `case8` 的**基线综合分析**阶段因 ABC 读取到污染/错位的临时 BLIF 而报 `Directive outside a model` 中止；该例尚未调用 LLM、未写入台账，进程无 `batch_summary.md`。已归档这次失败的 7 行（`43,799 Token`）到仓库外临时备份，并移除这些失败产物；用给定 B 原命令从干净的 `abl_llm_base`/CSV 状态完整重跑 8 例成功。**最终表只统计成功重跑的 56 行，不含这 43,799 Token**；若核算 API 实际账单，应把该失败尝试另计入（成功台账合计 384,169 Token，失败重试另耗 43,799 Token）。随后的运行使用进程级隔离 `TEMP/TMP` 避免共享临时目录碰撞，未改任何源码/配置/命令参数。
- **耗时解释**：A–F 为顺序执行的 wall-clock；B 重跑期间及之后同机还有其他 EDA/mock 进程运行，CPU 竞争会影响耗时。因此耗时用于本机观测和粗略成本比较，不是独立微基准。
- **未写默认台账**：`experiments/results_sta.csv`、`experiments/results.csv`、既有 `out_agent` 报告和技能库的 SHA-256 均与运行前一致；新产物只在 `experiments/ablation_switches.csv`、`experiments/ablation_switches_report.md`、`out_agent/abl_*/`、`work_agent/abl_*/`。

### 对应汇总文件

- [A `abl_deep_local` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_deep_local/batch_summary.md>)
- [B `abl_llm_base` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_llm_base/batch_summary.md>)
- [C `abl_skill_off` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_skill_off/batch_summary.md>)
- [D `abl_skill_stall` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_skill_stall/batch_summary.md>)
- [E `abl_seq_port` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_seq_port/batch_summary.md>)
- [F `abl_bonus_round` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_bonus_round/batch_summary.md>)
- [G `abl_seq_bonus_noskill` 汇总](<D:/EDA/project/opti_demo-main/out_agent/abl_seq_bonus_noskill/batch_summary.md>)
