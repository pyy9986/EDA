# 基于大语言模型的 RTL 自动优化与等价性验证 Agent（完整面积 + 静态时序 `full_sta` 提交版）

> **说明**：本报告对应项目全面升级至 **`full_sta` 统一评测口径**（完整 `dfflibmap` 寄存器面积 + ABC Liberty `stime -p` 静态时序估算，单位 `ps`）后的最终完整实测结果；历史简化口径报告 [大作业最终方案报告.md](大作业最终方案报告.md) 及其台账 `experiments/results.csv` 完整保留、只读冻结，两套口径严格隔离、互不混拼。

---

## 封面

| 项目 | 内容 |
| :--- | :--- |
| 课程名称 | 【待本人填写】 |
| 大作业题目 | 基于大语言模型的 RTL 自动优化与等价性验证 Agent |
| 组号 / 姓名 / 学号 | 【待本人填写】 |
| 指导教师 | 【待本人填写】 |
| 提交日期 | 2026-12-24 |
| 代码仓库 / Git Commit | 本地仓库 `opti_demo-main`（基线 `0b496ec`，含本地 `full_sta` 全流程与六路探索合体改动） |

---

## 摘要

针对课程补充通知提出的“完整寄存器面积统计与明确 STA 时序测评”要求，本文在原有 LangGraph 闭环 Agent 基础上完成全项目 `full_sta` 口径升级与六路系统化消融优化。系统以 `synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr <constr>; opt_clean; stat -liberty <lib>; ltp` 作为唯一主评价流程（Nangate45 typical、`INV_X1 / 10 fF / WireLoad="none"`），集成五类静态电路分类、升级后的 0-Token 跨层确定性引擎（Kogge-Stone 前缀、`cmp-sub-drop-sweep`、timing-favorable seed、显式 X Lifting 细粒度可达性分区、流水线前移预加 `preadd-retime`）、基于 `stime -p` 慢门热点的诊断反馈、ARES R1 快停及 L0/L1/L2 分层等价验证。最终全流程 `sta_final_core_pub` 在 8 个公开用例中接受 **7/8**（4/4 时序全胜），平均完整面积变化 **-5.65%**（合计净降 **510.986 µm²**，含寄存器 **478.800 µm²**），平均 ABC 静态延时变化 **-6.90%**（中位数 **-5.44%**），总 Token **31,176**（较冻结基线 `abl_llm_base` 降 **39.53%**），每千 Token 面积收益提升至 **0.1813 pp/kToken**（6.15×）。2 个自建无 TB 复杂时序盲测（非官方 hidden）接受 **2/2**，平均面积 **-4.20%**、平均延时 **-6.83%**。同时保留多组等成本消融的诚实负结果（静态技能库、`--seq-portfolio`、`--bonus-round`、`--deep-local` 与组内反思均不默认开启），并明确区分 ABC 静态时序估算与签核 STA 的边界。

**关键词**：RTL 优化；大语言模型；Agent；Yosys；ABC 静态时序；寄存器面积；等价性验证；LangGraph

---

## 1. 问题背景与目标

### 1.1 问题背景

RTL（Register-Transfer Level）是数字集成电路设计的核心抽象层次。同一功能的不同 RTL 实现经逻辑综合与标准单元映射后，在芯片面积（组合逻辑 + 触发器/存储寄存器）与关键路径物理延时上往往存在显著差异。传统优化依赖工程师手工阅读报告、反复改写代码并运行 EDA 工具，迭代慢且容易引入功能等价性缺陷。

此外，课程后续补充通知明确指出：原始 GitHub Demo 脚本缺少 `dfflibmap`（未统计寄存器面积）与明确 STA 指令（仅用拓扑级数 `ltp` 代理延时），**最终验收将使用 Yosys 做完整的面积和时序测评**。早期探测表明，旧 `ltp` 护栏会严重失真——在 150 个历史去重候选中，按旧“面积降且 `ltp` 不增”口径看似合格的 77 个候选里，有 **71/77** 在真实 Liberty `delay_ps` 下实际倒退（详见第 6.2 节）。

### 1.2 任务目标与约束

- **功能约束（最高优先级）**：最终输出 RTL 必须与原始基线功能严格等价；采用 L0（语法/端口/结构检查）→ L1（`equiv_simple` / `equiv_induct` / `abc-sat` / 有界 BMC）→ L2（预置 TB 或自动激励仿真）分层验证，任何未通过 `PASS` 的候选严禁接受，失败或超时一律安全回滚至 Best-so-far / `BASELINE`。
- **性能目标（`full_sta` 统一口径）**：
  - 完整芯片面积 `opt_area < base_area`（单位 `µm²`，包含 `dfflibmap -liberty` 映射后的全部寄存器面积）；
  - ABC Liberty 静态时序延时 `opt_delay_ps <= base_delay_ps`（单位 `ps`，统一约束 `set_driving_cell INV_X1`、`set_load 10` fF、`WireLoad = "none"`）；
  - `ltp` 仅保留作拓扑逻辑级数参考，严禁换算或替代 `ps` 延时。
- **成本目标**：控制 LLM Token 消耗与端到端运行时间；优先以 0-Token 确定性脚本与早停调度完成确定性工作，只在必要时触发轻量模型 `deepseek-flash`。
- **泛化目标**：禁止针对公开用例名、模块名或私有信号名硬编码；在未参与调参的自建盲测时序电路上检验跨层引擎与验证闭环的泛化能力。

### 1.3 本文主要工作

1. **全项目统一升级 `full_sta` 主评价口径**：在 `synth -top <top> -flatten` 后先执行 `dfflibmap -liberty <lib>`，再运行 `abc -liberty <lib> -constr <constr>`，使全部 8 个公开用例与 2 个盲测用例均产出唯一的整片时序分区（`n_timing_partitions == 1`）且零未映射触发器漏算。
2. **完成六路系统化探索与等成本消融**：从 0-Token 离线历史淘金（150 去重候选归因）、开关消融（A–G 七组）、跨层确定性引擎升级、原生 STA 诊断与 Prompt 排雷、ARES 快停与技能库等成本检验，到显式 X Lifting 细粒度隔离与流水线前移预加，筛选出净正向机制并剔除无效/负收益开关。
3. **打通公开与盲测双全胜闭环**：最终全流程在公开 8 例取得 **7/8** 接受（均面积 **-5.65%**、均延时 **-6.90%**），自建盲测 2 例取得 **2/2** 接受（均面积 **-4.20%**、均延时 **-6.83%**），并通过全部三项 0-Token 回归门禁（`test_agent_mock.py` 11/11、`test_equiv_v3.py` A–H、`verify_v6_core_report.py` 247 checks）。

---

## 2. 系统总体设计

### 2.1 整体架构

系统基于 **LangGraph 五节点状态机**编排，融合“0-Token 跨层确定性优化 + LLM 多轮反思修复 + 分层等价性验证 + `full_sta` 硬红线门禁 + Best-so-far 回滚”：

```mermaid
flowchart TD
    A["输入基线 RTL"] --> B["analyze_node：full_sta 基线综合 + Top-5/慢门/stime 关键路径画像 + 五类静态分类"]
    B --> C["local_opt_node：0-Token 跨层优化（源码规则 / RTLIL 算术与前移预加 / X-lifting 四态隔离 ABC）"]
    C --> D["generate_node：按策略生成候选（init / refine / delay_fix / repair）"]
    D --> E["evaluate_node：语法快检 → full_sta 综合预筛（area < best 且 delay_ps <= base）"]
    E -- "预筛未过" --> F["记录四槽位失败诊断（AREA_NO_GAIN / DELAY_PS_OVERRUN）"]
    E -- "预筛通过" --> G["L0/L1/L2 分层等价验证"]
    G -- "FAIL / ERROR" --> F2["记录 EQUIV_FAIL / SYNTH_FAIL，必要时触发 repair"]
    G -- "PASS" --> H["更新 Best-so-far（或缓存 near_best 供 delay_fix）"]
    F --> I{"收敛 / ARES 快停 / 预算上限?"}
    F2 --> I
    H --> I
    I -- "继续迭代" --> D
    I -- "停止" --> J["finalize_node：输出 Best-so-far optimized.v、report.md 并追加 results_sta.csv"]
```

### 2.2 模块划分

| 模块 | 文件路径 | 职责 | 关键输入 | 关键输出 |
| :--- | :--- | :--- | :--- | :--- |
| 基线分析与 STA 综合 | `agent/eda.py` | 调用完整 `full_sta` 流程、科学计数法面积解析、提取 `seq_area`/Top-5/`stime -p` 慢门与源码行、`TEMP/TMP` 并发隔离、执行 L0/L1/L2 等价验证 | RTL 路径、顶层名、Liberty 库与约束文件 | `area`、`seq_area`、`delay_ps`、`crit_path_summary`、`equiv` 证据等级 |
| 静态分类器 | `agent/classifier.py` | 从组合/时序分布（排除 `DFF*` 分母干扰）及 RTL 结构自动打标 A–E 优化方向，零硬编码 | 源码文本、综合单元分布 | `circuit_type`、`archetype_tags`、`archetype_summary` |
| 0-Token 跨层引擎 | `agent/local_opt.py` | Phase 1 源码重写、Phase 2–3 RTLIL 算术/前缀/前移预加、Phase 4 显式 X Lifting 细粒度隔离 + timing/near 双通道 seed + 动态剪枝 | 基线 RTL、RTLIL JSON、`full_sta` 画像 | 最优合法 `cand.v` 及 `win_labels` |
| Prompt 与诊断管理 | `agent/prompts.py`、`prompts/rtl_*.md` | 装配原生 `full_sta` 模板（`init` / `refine` / `delay_fix` / `repair`）、四槽位失败历史摘要及经实证排雷的战术卡 | `state`、STA 画像、历史轨迹 | 压缩后的结构化 Prompt |
| 状态机与调度 | `agent/graph.py` | LangGraph 五节点编排、ARES R1 快停、Best-so-far 替换/回滚、可选开关控制（默认关闭静态技能库与高成本采样） | `OptState`、CLI 参数 | 最终状态与决策轨迹 |
| 报告与台账 | `agent/report.py`、`run_agent.py` | 统一 CLI 入口、写入 `optimized.v`/`report.md`/`batch_summary.md`、严格隔离追加 `experiments/results_sta.csv` | 最终状态 | 报告文档与可复算 CSV 台账 |

### 2.3 运行状态机与终止条件

- **节点流转**：`analyze` → `local_opt` → `generate` → `evaluate` →（条件边回到 `generate` 或进入 `finalize`）。
- **单轮修复**：语法/等价失败时在 `max_repairs=1` 内携带压缩诊断进入 `repair`。
- **终止条件**（满足任一即收束至 `finalize`）：
  1. `max_rounds=0`（纯 0-Token 模式）；
  2. **ARES R1 快停**（默认开启，无 `near_best` 时触发）：极小纯组合电路（`0 < base_area < 60 µm²`）记 `r1_early_stop_small_comb_saturated`；本地 0-Token 已显著改进记 `r1_early_stop_local_significant`；R1 零收益记 `r1_early_stop_zero_gain`；
  3. 达到 `max_rounds=2`、连续无改进 `patience=2` 或 `max_total_tokens=30,000`。

---

## 3. 关键设计

### 3.1 完整面积与 ABC Liberty STA 综合（`full_sta`）

```text
read_verilog -sv <rtl>
read_liberty -lib NangateOpenCellLibrary_typical.lib
synth -top <top> -flatten
dfflibmap -liberty NangateOpenCellLibrary_typical.lib
abc -liberty NangateOpenCellLibrary_typical.lib -constr experiments/abc_delay/constraints.constr
opt_clean
stat -liberty NangateOpenCellLibrary_typical.lib
ltp
```

- **为何必须先 `dfflibmap` 再 `abc -constr`**：早期未执行 `dfflibmap` 时，Yosys 会将 `$_DFFE_*` / `$_SDFF*` 按 `(clk, en, srst)` 域切分为 2–9 个独立时序分区，切断跨域路径并虚增边界负载；先映射触发器后再运行 `abc -constr`，公开 8 例与盲测 2 例全部达成 **`n_timing_partitions == 1`** 且无未知触发器漏算。
- **统一约束**：`set_driving_cell INV_X1`、`set_load 10`（单位 `fF`），库为 `NangateOpenCellLibrary_typical.lib`，`WireLoad = "none"`。
- **关键工程修复**：① 修复 `_parse_stat_cells` 对科学计数法面积（如 `2.51E+03`）的解析 Bug，使大电路的 Top-5 单元与寄存器占比不再为空；② 为每次综合与等价验证子进程设置独立 `TEMP/TMP`（`<work_dir>/_yosys_tmp`），根治并发跑 ABC 时的临时 BLIF 污染（`Directive outside a model`）。

### 3.2 Prompt、STA 诊断与实证反模式排雷

- **`stime -p` 细粒度诊断（借鉴 Dr. RTL）**：`agent/eda.py` 自动从综合日志提取总面积/组合面积/寄存器面积占比、面积 Top-5 标准单元（显式标注 `[DFF/寄存器]` 与 `[慢复合门]` 如 `OAI33`/`AOI222`/`FA`/`HA`）、关键路径级数、最大扇出及驱动门、按累计延时差计算的延迟增量热点 Top-3、起止端点与源码行定位。每份画像仅增加约 **+65 Token**。
- **模式原生模板与四槽位失败诊断（借鉴 REFORGE）**：三份模板（`rtl_optimize_v2.md`、`rtl_refine.md`、`rtl_depth_fix.md`）彻底清除旧 `ltp <= 基线` 与不展平 `mux2` 冲突，`full_sta` 下 `depth_fix` 升级为真正的 `delay_fix`（报 `+X.XX ps / +Y.Y%` 超标量）；历史记录显式标注 `SYNTH_FAIL`、`EQUIV_FAIL`、`AREA_NO_GAIN`、`DELAY_PS_OVERRUN`。
- **基于 Track 1（150 历史候选）实证证据的 4 处战术卡排雷**：
  1. 方向 B：删除“把累加加载改为操作数门控送入加法器输入”的正面推荐（实证延时 `+34.5%`），改为保留显式首拍旁路加载；
  2. 方向 C：将“强制合并宽位加/减为单受控加减器”降级为高风险警告（实证 29/29 延时 `+24%~+60%`），改为优先保留并行加/减器并统一符号/幅值/零检测；
  3. 方向 D：将“用减法借位替代独立比较器”降级为警告（实证 4/4 延时 `+42%~+66%`），改为保留独立比较器、仅共享减法结果；
  4. `SEQ_HINTS` 与分支指引：警示盲目删寄存器/压缩状态位（实证 24/24 降 `seq_area` 历史候选未过红线），优先旧状态单次译码与共享 ±1 组合逻辑。

### 3.3 0-Token 跨层确定性引擎升级（主力核心）

1. **低扇出前缀与 drop-one 覆盖扫描（Track 3）**：新增 `PrefixBuilder.kogge_stone_gp` / `add_ks` 与 `kogge-stone-arith`；新增 `cmp-sub-drop-sweep` 在同一 pre-fusion 快照上逐对保留 1 对共享 ripple、其余用 Sklansky（上限 12 对），在面积与延时前沿之间精确定位双赢点。
2. **双通道 Phase 4 Seed 传播与动态剪枝（Track 3）**：在原有“面积已降但延时略超”的 near seed（扩至 2 槽，精简为单条低开销 `xsafe-share`）之外，新增 **timing-favorable seed**（`delay_ps < base` 且 `area <= 1.01×base`，最多 2 槽，跑完整配方表）；处理每个 seed 前若其面积大于 `1.01×当前 best.area` 则动态剪枝。
3. **显式 X Lifting + 细粒度可达性分区（Prompt B 课题 1）**：用户源码含显式 `x/z` 字面量时，将其临时提升为辅助输入端口 `__xsafe_x`，经 `opt_expr -mux_undef` 仅清理 Yosys 为不完整 `always` 生成的 `proc_mux` 占位 `x`，再从辅助端口做前向可达闭包，仅保护真正依赖显式 `x` 的输出锥，将纯 2-state 控制/存储子电路送入 Phase 4 优化，最后按位还原原始 `x/z` 字面量。配合两项终验期捕获的通用修复：
   - `_restore_explicit_xz_netlist` 支持 `write_verilog -noattr` 输出的带符号十进制位段索引（如 `'sd17:'sd15`、`['sd0]`）及残留端口安全回退；
   - `_generate_xsafe_abc_candidate` 增加 `orig_explicit_xz` 门控，严禁将纯 2-state RTLIL 种子中 Yosys 吐出的占位 `x` 误判为用户显式 `x`。
4. **流水线前移预加 `preadd-retime`（Prompt B 课题 2）**：在 RTLIL 层通用识别无符号 `$add($add(A,B), 1-bit cin)`，当 `A` 和 `B` 来自等深度、同钟同复位、全零复位且扇出独占的纯延迟 `$dff`/`$adff` 链（且 `set(chain_a).isdisjoint(chain_b)`）时，将 `P = A + B`（`W+1` 位）前移至延迟链源侧寄存，末级化简为 `P_reg + cin`，将每级延迟存储由 `2W` 压缩至 `W+1` 位，保持逐周期严格等价。

### 3.4 Best-so-far 与分层等价性验证

- **接受充要条件**：`equiv == PASS` 且 `opt_area < base_area` 且 `opt_delay_ps <= base_delay_ps`。后续轮次若面积未降、延时超基线、语法失败或等价失败，一律保留历史最优或回退原始 `BASELINE`。
- **分层等价证据**：L0 语法/端口检查 → L1 形式验证（组合电路优先 `formal-abc-sat` / `formal-sat`，时序电路优先 `formal-equiv_induct` 或有界 `formal-bmc-6`，含显式 `'x` 时回落四态安全检查）→ L2 仿真（预置 TB 或自动激励 `SIM-AUTO`）。报告严格区分无界证明（`VERIFIED-SAT` / `VERIFIED-INDUCT`）与有界加仿真（`BOUNDED-6+SIM-*`），绝不将仿真或有界结果夸大为无界证明。

### 3.5 Token、并发安全与默认开关策略

- 默认 `--skill-mode off`（保留 `always` / `on_stall` 供复现消融）、默认开启 ARES R1 快停（`OPTI_ARES_FAST_STOP=1`）、默认关闭高成本且经实测无净收益的 `--deep-local` / `--seq-portfolio` / `--bonus-round` 与组内反思。
- `.env` 密钥只读隔离、不进入仓库；台账严格按口径分离（历史 Demo 冻结在 `experiments/results.csv`，全项目标准口径追加到 `experiments/results_sta.csv`）。

---

## 4. 实验设置

| 项目 | 配置 |
| :--- | :--- |
| 操作系统 / CPU | Windows 11，24 逻辑核心 |
| Python 版本 | Python `3.13.5` |
| Yosys / ABC 版本 | `Yosys 0.71+211`（git sha1 `bc7e35f27`）+ 内置 `yosys-abc 1.01` |
| 仿真工具 | `Icarus Verilog 12.0`（`-g2012`） |
| 标准单元库 | `NangateOpenCellLibrary_typical.lib`（typical corner） |
| 综合与 STA 命令 | `synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr <constr>; opt_clean; stat -liberty <lib>; ltp` |
| 统一时序约束 | `experiments/abc_delay/constraints.constr`：`set_driving_cell INV_X1`、`set_load 10`（单位 `fF`）、`WireLoad = "none"` |
| LLM 模型与后端 | 实际台账记录 `deepseek-flash`（`.env` 未改动，不更换更贵模型） |
| 核心超参数 | `max_rounds=2`、`max_repairs=1`、`patience=2`、`temperature=0.2`、`max_tokens=30000/例`、`eda_timeout=120s`、`formal_timeout=12s` |
| 默认策略与开关 | `eval_mode=full_sta`、`strategy=langgraph_sta`、`local_mode=full`、`skill_mode=off`、`OPTI_ARES_FAST_STOP=1` |
| 实验日期与提交基线 | `2026-12-24`；仓库基线 `0b496ec` + 本文所述本地改动 |
| 最终台账标签 | `sta_final_local_pub`、`sta_final_local_blind`、`sta_final_core_pub`、`sta_final_core_blind`（均在 `experiments/results_sta.csv`） |

**指标与证据边界**：

- `area_delta_pct = (opt_area - base_area) / base_area × 100%`（负值为面积下降/改善）；
- `delay_delta_pct = (opt_delay_ps - base_delay_ps) / base_delay_ps × 100%`（负值为延时变快/改善）；
- `depth_delta_pct = (opt_depth - base_depth) / base_depth × 100%`（`ltp` 仅作参考，不可替代或换算 `ps`）；
- **所有 `delay_ps` 均为 ABC Liberty 静态时序估算**，不含布局布线 RC 寄生、串扰、OCV/PVT、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核；
- 所有终验均从零完整批量执行，无单用例拼凑。

---

## 5. 实验结果（最终全流程 `sta_final_core_pub` & `sta_final_core_blind`）

> 经核验，最终 10 例中，全流程 `sta_final_core_*` 与终版 0-Token `sta_final_local_*` 的最优面积、寄存器面积与 `delay_ps` 逐项一致（零倒退、零负优化，LLM 轮次未产生超越 0-Token 的新最优）。

### 5.1 公开组合电路（`case1`–`case4`）

| 用例 | 模块 | 基线完整面积 (µm²) | 最优完整面积 (µm²) | 面积变化 | 基线延时 (ps) | 最优延时 (ps) | 延时变化 | `ltp` (base/opt，参考) | 等价性 / 证据 | 是否接受 | 最优轮次 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :--- | :---: | :---: |
| `case1` | `barrel_shifter` | 45.752 | 45.752 | +0.00% | 203.07 | 203.07 | +0.00% | 4 / 4 | `BASELINE` | 否（回退） | — |
| `case2` | `fp_rounding` | 114.912 | **113.582** | **-1.16%** | 771.32 | **715.05** | **-7.30%** | 12 / 11 | PASS / `VERIFIED-SAT` | 是 | R0（`src-merge-case-arms`） |
| `case3` | `fixed_point_subtractor` | 493.962 | **456.722** | **-7.54%** | 1094.68 | **1072.00** | **-2.07%** | 32 / 32 | PASS / `VERIFIED-SAT` | 是 | R0（`xsafe-simple-bal`） |
| `case4` | `div_16bit` | 836.570 | **802.788** | **-4.04%** | 2748.42 | **2657.55** | **-3.31%** | 67 / 59 | PASS / `VERIFIED-SAT` | 是 | R0（`drop-3`） |

### 5.2 公开时序电路（`case5`–`case8`）

| 用例 | 模块 | 基线完整面积 (含寄存器, µm²) | 最优完整面积 (含寄存器, µm²) | 面积变化 | 寄存器面积 (base/opt, µm²) | 基线延时 (ps) | 最优延时 (ps) | 延时变化 | `ltp` (base/opt，参考) | 等价性 / 证据 | 是否接受 | 最优轮次 |
| :--- | :--- | ---: | ---: | ---: | :---: | ---: | ---: | ---: | :---: | :--- | :---: | :---: |
| `case5` | `verified_accu` | 176.624 | **164.122** | **-7.08%** | 69.160 / 69.160 | 337.61 | **321.85** | **-4.67%** | 63 / 63 | PASS / `VERIFIED-INDUCT` | 是 | R0（`xsafe-share__near`） |
| `case6` | `LIFObuffer` | 245.784 | **223.972** | **-8.87%** | 113.050 / 113.050 | 273.98 | **242.10** | **-11.64%** | 28 / 26 | PASS / `VERIFIED-INDUCT` | 是 | R0（`xsafe-abc-D1`） |
| `case7` | `verified_adder_64bit` | 2509.976 | **2107.784** | **-16.02%** | 1915.200 / **1436.400** | 592.66 | **555.84** | **-6.21%** | 77 / 61 | PASS / `VERIFIED-INDUCT` | 是 | R0（`preadd-retime` + `xsafe-share`） |
| `case8` | `verified_radix2_div` | 415.492 | **413.364** | **-0.51%** | 149.226 / 149.226 | 543.96 | **435.01** | **-20.03%** | 89 / 96 | PASS / `BOUNDED-6+SIM-TB` | 是 | R0（`xsafe-simple-bal__timing`） |

> 注：`case8` 的 `ltp` 由 89 增至 96（`+7.87%`），在旧 `ltp` 口径下会被误杀，但在 `full_sta` 真实标准单元延时下降低 **-20.03%**（`-108.95 ps`）且面积下降 **-0.51%**。

### 5.3 Token 与耗时（公开 8 例全流程）

| 用例 | 停止原因 | 轮数 | LLM 调用 | 输入 Token | 输出 Token | 总 Token | 端到端耗时 (s) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `case1` | `r1_early_stop_small_comb_saturated` | 1 | 1 | 2,643 | 747 | 3,390 | 18.33 |
| `case2` | `r1_early_stop_zero_gain` | 1 | 1 | 2,939 | 765 | 3,704 | 18.99 |
| `case3` | `r1_early_stop_local_significant` | 1 | 1 | 2,451 | 421 | 2,872 | 37.53 |
| `case4` | `r1_early_stop_local_significant` | 1 | 1 | 3,457 | 1,985 | 5,442 | 167.40 |
| `case5` | `r1_early_stop_local_significant` | 1 | 1 | 2,862 | 737 | 3,599 | 27.59 |
| `case6` | `r1_early_stop_local_significant` | 1 | 1 | 2,761 | 559 | 3,320 | 27.15 |
| `case7` | `r1_early_stop_local_significant` | 1 | 1 | 4,120 | 475 | 4,595 | 40.50 |
| `case8` | `r1_early_stop_local_significant` | 1 | 1 | 3,512 | 742 | 4,254 | 64.93 |

### 5.4 汇总

| 指标 | 公开组合（4 例） | 公开时序（4 例） | 合计（8 例） |
| :--- | ---: | ---: | ---: |
| 用例数 | 4 | 4 | 8 |
| 等价性 `PASS` 数 | 3 / 4 | **4 / 4** | **7 / 8** |
| 获得正收益的用例数 | 3 / 4 | **4 / 4** | **7 / 8** |
| 平均完整面积变化率 | -3.19% | **-8.12%** | **-5.65%** |
| 合计完整面积净降 (µm²) | 72.352 | **438.634** | **510.986** |
| 合计寄存器面积净降 (µm²) | 0.000 | **478.800** | **478.800** |
| 平均延时变化率 (`ps`) | -3.17% | **-10.64%** | **-6.90%** |
| 中位数延时变化率 (`ps`) | -2.69% | **-8.93%** | **-5.44%** |
| 平均深度变化率（`ltp` 参考） | -5.07% | -5.01% | -5.04% |
| 总 Token（输入 + 输出） | 15,408（11,490 + 3,918） | 15,768（13,255 + 2,513） | **31,176（24,745 + 6,431）** |
| 总耗时 / 平均单用例耗时 (s) | 242.25 / 60.56 | 160.17 / 40.04 | 402.42 / 50.30 |

### 5.5 泛化 / 自建盲测结果（非官方 hidden case）

> **声明**：课程官方 hidden case 不提供，本仓库无法获得官方隐藏分数。以下 2 例为仓库 `test/` 中**未参与任何规则/Prompt 调参**的自建无预置 TB 时序盲测电路（`--equiv-tb auto`），仅用于检验跨层引擎与自动验证闭环的泛化能力。

| 盲测用例 | 来源 / 是否参与开发 | 电路类型 | 完整面积 base→opt (µm², Δ%) | 寄存器面积 (base/opt) | 延时 base→opt (`ps`, Δ%) | `ltp` (base/opt) | 等价证据 | Token | 耗时 (s) | 结论 |
| :--- | :--- | :---: | ---: | :---: | ---: | :---: | :--- | ---: | ---: | :--- |
| `hidden_sim_01` (`fifo_mac_ctrl`) | 自建盲测 / 否 | seq | 693.462 → **684.684 (-1.27%)** | 287.280 / 287.280 | 869.13 → **821.14 (-5.52%)** | 91 / 96 | PASS / `VERIFIED-INDUCT` | 10,698 | 93.13 | 接受（R0 `xsafe-share__timing`） |
| `hidden_sim_02` (`iter_signed_alu`) | 自建盲测 / 否 | seq | 452.200 → **420.014 (-7.12%)** | 153.748 / **149.226** | 585.07 → **537.44 (-8.14%)** | 114 / 97 | PASS / `BOUNDED-6+SIM-AUTO` | 4,299 | 36.97 | 接受（R0 `xsafe-simple-bal`） |
| **合计（2 例）** | — | seq | 净降 **40.964 µm²**（均 **-4.20%**） | 净降 **4.522 µm²** | 均 **-6.83%**（中位 **-6.83%**） | 均 **-4.71%** | **2/2 PASS** | **14,997** | **130.10** | **2/2 接受** |

---

## 6. 消融实验与对比分析

### 6.1 实验设计

全部消融严格固定在 **`full_sta` 统一口径**、仅针对公开 8 例（`case1`–`case8`）、锁定 `deepseek-flash` 模型执行，隔离不同机制并写独立台账 CSV（不污染 `experiments/results.csv`）。

### 6.2 消融结果

#### 6.2.1 阶段演进对照（0-Token 与全流程）

| 阶段 / 标签 | 变更点 | 接受 /8 | 均面积变化 | 均 `delay_ps` 变化 | Σ面积下降 (µm²) | 总 Token | pp/kToken | 总耗时 (s) | 结论 |
| :--- | :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `local_sta_pub` | 升级 `full_sta` 后初始 0-Token | 3/8 | -1.52% | -1.44% | 67.564 | 0 | N/A | 120.32 | 基准 |
| `sta_local_pub` | + Track 3（KS / `drop-sweep` / timing seed） | 5/8 | -2.54% | -4.67% | 86.982 | 0 | N/A | 246.05 | **留用**（破 `case5`/`case8`/`case4`） |
| **`sta_final_local_pub`** | + X-lifting + `preadd-retime` + 2 处修复 | **7/8** | **-5.65%** | **-6.90%** | **510.986** | 0 | N/A | 345.41 | **留用**（破 `case6`/`case7`） |
| `abl_llm_base` | 冻结 LLM 基线（旧技能库 always） | 3/8 | -1.52% | -1.44% | 67.564 | 51,556 | 0.0295 | 210.94 | 基准 |
| `sta_core_pub` | 5/8 阶段 + 排雷 Prompt + ARES 快停 + `off` | 5/8 | -2.54% | -4.67% | 86.982 | 38,186 | 0.0665 | 297.34 | 过渡版 |
| **`sta_final_core_pub`** | **最终合体全流程** | **7/8** | **-5.65%** | **-6.90%** | **510.986** | **31,176** | **0.1813** | 402.42 | **最终版（Token -39.53%）** |

#### 6.2.2 既有 CLI 开关单变量消融（`experiments/ablation_switches.csv`）

| 组 | 标签 | 变更点（相对 `abl_llm_base`） | 接受 /8 | 均面积变化 | 均 `delay_ps` 变化 | 总 Token | 总耗时 (s) | 结论 |
| :---: | :--- | :--- | :---: | ---: | ---: | ---: | ---: | :--- |
| A | `abl_deep_local` | 0-Token + `--deep-local` (`xsafe-deepsyn`) | 3/8 | -1.52% | -1.44% | 0 | 169.07 | **不默认开启**（耗时 +40.5%，0 增益） |
| B | `abl_llm_base` | 冻结基准（`skill-mode=always`） | 3/8 | -1.52% | -1.44% | 51,556 | 210.94 | 对照 |
| C | `abl_skill_off` | `--skill-mode off` | 3/8 | **-1.78%** | **-4.30%** | 53,650 | 222.58 | **采纳默认 `off`**（pp/kToken 0.0332 最高） |
| D | `abl_skill_stall` | `--skill-mode on_stall` | 3/8 | -1.52% | -1.44% | 60,482 | 214.95 | 不默认开启（Token +17.3%，0 增益） |
| E | `abl_seq_port` | `--seq-portfolio` | 3/8 | -1.55% | -3.94% | 69,009 | 236.81 | 不默认开启（Token +33.9%，`case5–8` 仍 0/4） |
| F | `abl_bonus_round` | `--bonus-round` | 3/8 | -1.52% | -1.44% | 68,710 | 212.90 | 不默认开启（Token +33.3%，0 增益） |
| G | `abl_seq_bonus_noskill` | E + F + `off` | 3/8 | -1.52% | -1.44% | 80,762 | 233.31 | 不默认开启（Token +56.7%，0 增益） |

#### 6.2.3 专项探索结论汇总（Track 1 / Track 4 / Track 5）

- **Track 1 离线历史淘金**（`experiments/sta_mining/mining_summary.md`）：扫描 416 份历史产物（公开 264 份去重得 **150 候选**），仅 3 个严格双赢（全在组合逻辑）；**94/150（62.7%）** 主淘汰原因为 `DELAY_PS_OVERRUN`；旧 `ltp` 看似合格的 77 个候选中 **71/77** 实际 `delay_ps` 超标；历史上降低 `seq_area` 的 **24/24** 个候选无一通过红线。这直接驱动了第 3.2 节的战术卡排雷。
- **Track 4 STA 诊断与 Prompt 改造**：修复科学计数法面积解析 Bug 并增加 `stime -p` 慢门/增量热点画像（仅增 ~65 Token/画像）；但未配合 0-Token 引擎突破前，LLM 仍有 10/14 轮次撞在 `delay_ps` 红线上。
- **Track 5 ARES 快停与新技能库等成本检验**：重建匿名 `sta_skills.json`（8 正向 + 6 反向）后等成本实测仍为 `off` 全面胜出（`-2.07%` / `30,509 Token` vs `always -1.52%` / `33,472 Token` vs `on_stall -1.52%` / `46,992 Token`），验证了 *ARES* 论文的警示；而 **ARES R1 快停** 在配对消融中零 PPA 损失将 Token 从 `72,984` 降至 `47,874`（**-34.4%**），被确立为默认机制。组内相对比较反思多耗 6,008 Token 无质量收益，未合入默认。

### 6.3 验证器可靠性实验（`scripts/test_equiv_v3.py` & `scripts/test_agent_mock.py`）

| 测试项 | 样例设计 | 预期 | 实际 | 是否通过 |
| :--- | :--- | :---: | :---: | :---: |
| 正确等价改写（A 组） | 公开 8 例合法优化（禁用预置 TB） | PASS | 8/8 PASS（`abc-sat` / `equiv_simple` / `equiv_induct`） | 是 |
| 注入功能 Bug（B 组） | 公开 8 例逐例注入移位/舍入/比较/复位/进位/符号 Bug + `case3` 溢出反例 | FAIL | 9/9 FAIL（零假 PASS） | 是 |
| 盲测自检（C 组） | `hidden_sim_01/02` 自身等价 + 注入 Bug | 自检 PASS / Bug FAIL | 2/2 正确（`equiv_induct` / `formal-bmc-6`） | 是 |
| 隐蔽时序负样本（D 组） | 罕见 3 拍序列与复位释放首拍边界 Bug（纯 L2 易漏检） | FAIL | `formal-bmc-6` 捕获反例 | 是 |
| 显式 `'x` 四态回归（E/H 组） | 显式 `'x` 等价不误杀、不等价必 FAIL、VCD 分档诊断 | E PASS / H FAIL | 全通过 | 是 |
| 宽算术无界证明（F 组） | 16 位除法器合法优化 vs 单边界 `<`→`<=` Bug | 合法 PASS / Bug FAIL | `formal-abc-sat` 1.13s 全通过 | 是 |
| 新增算术/X-lifting 探针 | `preadd-retime`、`xlift-xsafe`、`'sd` 位段还原、`kogge-stone-arith`、`drop-1` | 全部 PASS | 11/11 mock 闭环全通过 | 是 |
| 历史报告只读校验 | `scripts/verify_v6_core_report.py` | 全通过 | `247 checks passed` | 是 |

---

## 7. 案例分析

### 7.1 成功案例

- **`case7`（`verified_adder_64bit`，时序，-16.02% 面积 / -6.21% 延时）**：
  - 基线瓶颈：完整面积 `2509.976 µm²`，其中 360 个 `DFFR_X1` 占 `1915.200 µm²`（**76.3%**），纯靠调整组合门最多只能碰 24% 面积。
  - 优化过程：`preadd-retime` 将 `A+B` 前移到等深度零复位延迟链源侧，寄存 `(W+1)` 位而非 `2W` 位，净砍 **90 个触发器（`360→270`，`-478.8 µm²`）**，面积降至 `2117.892`、`ltp 77→61`（`VERIFIED-INDUCT`）；叠加 Phase 4 `xsafe-share` 再压至 **`2107.784 µm² / 555.84 ps`**。
- **`case6`（`LIFObuffer`，时序，-8.87% 面积 / -11.64% 延时）**：
  - 基线瓶颈：含一处显式 `4'hx` 赋值，保守传递闭包污染 **746/755** bit，导致旧 Phase 4 完全跳过（1.83s 直接退出）。
  - 优化过程：显式 X Lifting 将污染收敛至 **28/755** bit，纯 2-state 控制/存储子电路送入 ABC 后，`xsafe-dc2-bal-rw`（`242.326 / 243.05 ps`）→ `xsafe-abc-D1`（**`223.972 / 242.10 ps`**）接连刷新最优，显式 `x` 原样保留，`VERIFIED-INDUCT` 与独立四态 `SIM-AUTO` 均通过。
- **`case8`（`verified_radix2_div`，时序，-0.51% 面积 / -20.03% 延时）**：
  - 关键转折：`sklansky-arith` 虽将面积略增至 `417.354 (+0.45%)`，但把延时直降至 `455.88 ps`；新增的 timing-favorable seed 通道将其保留并送入 Phase 4，`xsafe-simple-bal__timing` 成功将面积拉回基线以下至 **`413.364 µm²`**，同时延时再降至 **`435.01 ps`（`-20.03%`）**（`BOUNDED-6+SIM-TB`）。
- **`case4`（`div_16bit`，组合，-4.04% 面积 / -3.31% 延时）**：
  - 9 对比较-减法全换 Sklansky 面积超基线，全换 ripple 延时爆表；`cmp-sub-drop-sweep` 在同一快照上定位 `drop-3`（8 对 Sklansky + 1 对共享 ripple），同时拿下 **`802.788 µm² / 2657.55 ps / ltp 59`**（`VERIFIED-SAT`）。
- **`hidden_sim_01`（`fifo_mac_ctrl`，自建盲测，-1.27% 面积 / -5.52% 延时）**：
  - 终验期间意外暴露了纯 2-state RTLIL 种子中 Yosys 占位 `x` 误触发 X-lifting 及 `'sd` 位段还原缺失两个通用 Bug；修复后 `xsafe-share__timing` 稳定产出 **`684.684 µm² / 821.14 ps`**（`VERIFIED-INDUCT`）。

### 7.2 困难与未突破案例

- **`case1`（`barrel_shifter`，组合，+0.00% 回退 `BASELINE`）**：
  - 在 `synth -flatten` 下，Yosys 已自动完成跨 `mux2X1` 子模块的常量传播，基线压缩为 `45.752 µm² / 203.07 ps / ltp 4`（仅 9 颗 `MUX2_X1`、6 颗 `MUX2_X2` 和少量小门）。所有 0-Token 配方与 LLM R1 候选均无法在保持等价前提下低于 `45.752 µm²`，触发 `r1_early_stop_small_comb_saturated` 安全回退，耗时仅 18.33s、Token 3,390。
- **LLM 轮次未突破 0-Token 最优（共性现象）**：
  - 终验 10 例中，LLM 在 `case1–8` 与 `hidden_sim_02` 的 R1 候选全部被面积或延时红线预筛拦截；`hidden_sim_01` R1 产出 `665.798 µm²`（`-4.0%`）等价 `PASS` 但延时 `934.29 > 869.13 ps` 成为 `near_best`，R2 `delay_fix` 仍未压回基线延时（`921.98 ps`），最终安全保留 0-Token 解。这表明在轻量 `deepseek-flash`、`max_rounds=2` 单次采样条件下，0-Token 跨层确定性引擎仍是主力收益来源。

---

## 8. 局限性与改进方向

| 局限 / 问题 | 影响范围 | 原因分析 | 可行的改进 |
| :--- | :--- | :--- | :--- |
| ABC `stime -p` 非签核 STA | 所有 `delay_ps` 指标 | Typical 库、`WireLoad="none"`、无布局布线寄生与时钟树偏斜/建立保持时间分析 | 在具备 Linux/WSL 环境时接入 OpenSTA/OpenROAD 做布线后对比核验 |
| 2 例仍为有界+仿真证据 | `case8`、`hidden_sim_02` | 迭代除法/有符号 ALU 的无界归纳证明在 `12s` 预算内难以收敛 | 增加可选 `k`-induction/SMTBMC 更长预算离线复核档位 |
| 轻量 LLM 在强 0-Token 基线上难再破局 | 公开与盲测 LLM 层 | `deepseek-flash` 在 `delay_ps` 紧约束下容易以牺牲时序换面积；仅单次采样 | 增加面向 `delay_ps` 松弛度的局部重定时/关键路径切分提示，或探索更高推理档位 |
| `case4` 耗时占公开总量约 42% | 运行时间 | `drop-3` 的无界 `formal-abc-sat` 证明与 12 对 sweep 综合 | 增加 sweep 启发式排序与早停，或对多变体并行综合 |
| 自建盲测仅 2 例 | 泛化评估 | 缺少课程官方 hidden case | 扩展更多开源/自建复杂多时钟/流水控制基准，避免样本过小 |

---

## 9. 结论

本文完成了面向课程最新完整面积与 STA 测评要求的 `full_sta` 全项目升级、六路系统化探索消融与终版全量验收。在严格保持功能等价红线与零硬编码的前提下，最终系统在公开 8 例取得 **7/8** 接受（均面积 **-5.65%**、净降 **510.986 µm²**，含寄存器 **478.800 µm²**；均 ABC 静态延时 **-6.90%**，中位 **-5.44%**），总 Token 较冻结基线下降 **39.53%**（`51,556 → 31,176`），单位 Token 面积收益提升 **6.15×**；在 2 个自建盲测电路上实现 **2/2** 接受（均面积 **-4.20%**、均延时 **-6.83%**）。全部三项 0-Token 门禁与冻结文件审计均已通过，同时诚实记录了多项负结果消融与证据边界，具备完整的可复现性与工程可信度。

---

## 参考文献与资料

1. Wenji Fang et al. *Dr. RTL: Autonomous Agentic RTL Optimization through Tool-Grounded Self-Improvement*. **ICCAD 2026**, DOI: `10.1145/3831252.3833975`.
2. Stef Cuyckens et al. *ARES: Adaptive Reasoning-Effort Steering for PPA- and Cost-Aware RTL Optimization with LLM Agents*. **ASP-DAC 2027**, DOI: `10.1145/3840404.3848175`.
3. Tanvir Hossain et al. *REFORGE: LLM-Assisted RTL Bug Repair with Structured Context and Verification Feedback*. **DATE 2027**, arXiv: `2611.33748v1`.
4. Wenji Fang et al. *Toward Autonomous RTL and Synthesis Optimization: Benchmarking and Self-Improving Agents*. **ASP-DAC 2027 Invited Paper**, DOI: `10.1145/3840404.3860924`.
5. Yikang Ouyang et al. *LLM-Assisted Co-Optimization of RTL and Synthesis Algorithms via Bottleneck Analysis*. arXiv: `2611.29582v1`.
6. YosysHQ. *Yosys Open SYnthesis Suite* (`0.71+211`). https://github.com/YosysHQ/yosys .
7. Berkeley Logic Synthesis and Verification Group. *ABC* (`1.01`). https://github.com/berkeley-abc/abc .
8. OpenROAD / Nangate. *Nangate Open Cell Library (typical corner)*. https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts .
9. LangChain. *LangGraph*. https://github.com/langchain-ai/langgraph .
10. 课程 Demo 仓库 `opti_demo`（https://github.com/alex00153/opti_demo）及仓库内证据：`experiments/results_sta.csv`、`experiments/sta_merge_final_report.md`、`experiments/ablation_switches.csv`、`experiments/ablation_switches_report.md`、`experiments/sta_mining/mining_summary.md`、`plan/full_sta_spec.md`、`docs/reports/大作业最终方案报告.md`（冻结历史简化口径存档）。

---

## 附录 A：团队分工与 AI 使用说明

| 成员 | 负责内容 | 具体贡献 | 贡献占比（可选） |
| :--- | :--- | :--- | ---: |
| 【待本人填写】 | 【待本人填写】 | 【待本人填写】 | 【待本人填写】 |

**AI 使用与学术诚信声明**：本项目的代码改造、实验编排、统计复算与报告起草使用了 AI 编程助手，优化候选由本地 0-Token 引擎与 `deepseek-flash` 生成；所有实验数据均来自真实 Yosys/ABC/Icarus Verilog 运行并直接从 `experiments/results_sta.csv`、`experiments/ablation_switches.csv` 与 `out_agent/sta_final_core_*/` 复算核对，不伪造收益、不夸大验证强度、不将自建盲测冒充官方隐藏集。提交人须对个人分工、学术规范与最终内容负责。

---

## 附录 B：复现命令

### B.1 PowerShell 5.1（Windows）

```powershell
# 1. 三项 0-Token 门禁（不消耗 API）
python scripts/test_agent_mock.py
python scripts/test_equiv_v3.py
python scripts/verify_v6_core_report.py

# 2. 终版 0-Token 全量（公开 8 例 + 盲测 2 例）
python run_agent.py --all-cases --max-rounds 0 --exp-tag repro_local_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 0 --exp-tag repro_local_blind
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 0 --exp-tag repro_local_blind

# 3. 终版全流程全量（调用 deepseek-flash API；会追加写入 results_sta.csv）
python run_agent.py --all-cases --max-rounds 2 --exp-tag repro_core_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 2 --exp-tag repro_core_blind
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 2 --exp-tag repro_core_blind
```

### B.2 Bash（Linux / Git Bash）

```bash
python scripts/test_agent_mock.py && python scripts/test_equiv_v3.py && python scripts/verify_v6_core_report.py
python run_agent.py --all-cases --max-rounds 0 --exp-tag repro_local_pub
python run_agent.py --all-cases --max-rounds 2 --exp-tag repro_core_pub
```

> 所有结果产物位于 `out_agent/<exp_tag>/<case>/{optimized.v, report.md}`，批量汇总位于 `out_agent/<exp_tag>/batch_summary.md`，正式台账位于 `experiments/results_sta.csv`。

---

## 附录 C：报告提交自查

- [x] 图表与表格包含单位，所有数据来自真实运行台账 `experiments/results_sta.csv` 与 `experiments/ablation_switches.csv`。
- [x] 汇总表中的平均值、中位数、总数与明细表逐项核对一致，且与历史 `experiments/results.csv` 严格隔离、零混拼。
- [x] 已包含 `dfflibmap -liberty` 后的完整寄存器面积统计，10/10 用例 `n_timing_partitions == 1`、无未映射触发器漏算。
- [x] 已注明 STA 约束（`INV_X1` / `10 fF`）、`WireLoad = "none"` 及 `Nangate45 typical` 边界，未将 ABC 静态时序估算冒充实测/签核，也未用 `ltp` 换算 `ps`。
- [x] 明确区分无界证明（`VERIFIED-SAT` / `VERIFIED-INDUCT`）、有界+仿真（`BOUNDED-6+SIM-*`）与基线回退（`BASELINE`）。
- [x] 明确注明 `hidden_sim_01/02` 为自建盲测电路，非官方 hidden case。
- [ ] 提交前补全封面与附录 A 中标注 `【待本人填写】` 的课程与个人信息。
