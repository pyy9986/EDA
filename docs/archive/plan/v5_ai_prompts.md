# `v5` 多方案可直接复制执行提示词集（面向外部 AI 代理）

> 使用方法：
> 1. **省额度最佳实践**：先跑 **Prompt 1（方案 A）** 和 **Prompt 2（方案 D）**——这两套都支持 **0-Token 纯本地验证**，不花一分钱 DeepSeek 额度即可拿到实质增益与验证加固。
> 2. 建议每套方案开一个独立 git 分支（如 `git checkout -b exp/v5a`），各自写入独立 `--exp-tag` 到 `experiments/results.csv`，避免互相污染，最后用 **Prompt 6** 择优合体。
> 3. 总规划与论文依据见：[v5_paper_guided_plan.md](file:///d:/EDA/project/opti_demo-main/plan/v5_paper_guided_plan.md)。

---

## Prompt 1：方案 A —— 0-Token 跨层深度救活 + 多起点竞争 + 关键锥分区（`v5a_local_coopt`）

> **优先级**：P0（最高 ROI）｜**API 消耗**：离线验证 **0 Token**；完整混合对照 ~65k Token

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`（基于 LangGraph + Yosys + ABC + Nangate45 + Icarus Verilog 的全自动 RTL 优化 Agent）。
请在当前主流程 `v4e_hybrid_compact` 基础上实现 **方案 A（`v5a_local_coopt`）：0-Token 本地跨层深度救活 + 多起点竞争 + 关键锥/非关键锥分区混合优化**，并完成消融验证。

### 动手前必读文件
1. `plan/handoff_continue_opt.md` & `plan/v5_paper_guided_plan.md`（方案 A 设计说明）
2. `agent/local_opt.py`（核心修改目标）
3. `agent/graph.py`（检查 `rescue_near_best_with_abc` 调用点）
4. `agent/eda.py`、`experiments/results.csv`

### 5 条不可违背的硬红线
1. 模型锁定 `deepseek-flash`，禁止更换大模型；本方案核心创新全部在 0-Token 本地层完成。
2. 严禁修改官方 Yosys 评分命令：`read_verilog -sv; read_liberty -lib; hierarchy -top; proc; opt; techmap; opt; abc -liberty; stat -liberty; ltp`。
3. 严守接受红线：仅接受 `equiv == PASS && opt_area < base_area && opt_depth <= base_depth` 的候选。
4. 100% 通用泛化、零硬编码：`agent/` 下严禁出现 `case1`–`case8` 或任何公开模块名（必须通过 `scripts/test_agent_mock.py` 审计）。
5. Windows PowerShell 5.1 环境（用 `;` 不用 `&&`/`||`）；中文交互。

### 具体工程实现任务（聚焦 `agent/local_opt.py`）
1. **Phase 4 多起点竞争（消除局部最优劫持）**：
   - 修改 `run_local_cross_layer()`：不再只拿 Phase 1/2/3 串行后的单一 `best["rtl"]` 进 Phase 4。
   - 收集最多 3 个去重后的种子：`{baseline_rtl, phase1_best_rtl, phase2_3_best_rtl}`，对每个不同种子运行 Phase 4 `XSAFE_ABC_RECIPES`，全部按官方整设计口径竞争择优（预期 0-Token 立即修复 `case8` 从 `-4.46%` 恢复至 `-6.80%`）。
   - 注意控制总耗时：若某种子与 `baseline_rtl` 文本规范化后一致则跳过重复执行。

2. **升级 `rescue_near_best_with_abc()` 为两段式跨层深度救活**：
   - 学术动机（*Bottleneck Co-Opt* Fig. 1）：纯 AIG `rewrite/balance` 无法缩短纹波进位链，必须结合词级算术重构 + 深度优先 ABC。
   - 在 `rescue_near_best_with_abc()` 中（保持原函数名兼容 `graph.py` 调用）：
     a) 先对 `near_rtl` 尝试扩展的深度优先 ABC 配方（在原有 3 条外新增如：`balance; rewrite -l; refactor -l; balance; rewrite -z -l; balance`、`&get -n; &st; &dch -f; &if -K 4; &put` 等纯 2-state 压级配方）；
     b) **新增词级前缀救活路径**：对 `near_rtl` 尝试跑已有的 Phase 2/3 RTLIL 算术变换（`sklansky-arith`、`cmp-sub-all-sklansky`、`addsub-mux-share`），若产出合法改动，再直接评估或串联 1–2 条深度优先 `xsafe-ABC` 配方。
   - 同样必须满足 `is_better_candidate(...)` + `check_equivalence(...)` 才算救活成功。

3. **新增 0-Token 关键锥 / 非关键锥分区混合优化（`xsafe-cone-split`）**：
   - 学术动机（*Bottleneck Co-Opt* 区域协同的 0-Token 轻量实现）：在 `partition_2state_subcircuit` 基础上，新增一个通用的 DAG 拓扑深度分区函数：
     - 在 2-state 组合子图（cell 数量 >= 20 时启用）上计算每个 cell 的前向深度 `arrival`、反向深度 `required` 与 `slack = max_depth - (arrival + required)`；
     - 将近关键单元（如 `slack <= max(2, int(max_depth * 0.15))`）划入 `crit_submod`，其余富余单元划入 `off_submod`（两个子模块均至少含 5 个 cell 才触发）；
     - 对 `crit_submod` 跑深度优先配方（`balance; rewrite -l; balance`），对 `off_submod` 跑面积激进配方（`opt -full; share -aggressive` 或 `&deepsyn -I 4 -J 30 -T 2`），再合并拍平输出合法单模块 Verilog。
   - 作为 Phase 4 的 1–2 条额外配方参与竞争，必须严守 4-state 污点隔离（`_tainted_bits` + 时序单元留在外层）。

### 必跑验证与消融实验（先 0-Token 离线测，再视额度决定是否跑全量 LLM）
1. 回归测试（必须全通过）：
   - `python scripts/test_agent_mock.py`（10/10 PASS）
   - `python scripts/test_equiv_v3.py`（A 8/8 PASS, B 8/8 FAIL, C 2/2 PASS/FAIL）
2. 0-Token 离线消融（零 API 费，直接对比 `v4b_cross_layer` 与 `v4b_blind`）：
   - `python run_agent.py --all-cases --max-rounds 0 --local-mode full --exp-tag v5a_local_only`
   - `python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 0 --local-mode full --exp-tag v5a_local_blind`
   - `python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 0 --local-mode full --exp-tag v5a_local_blind`
3. 若 `out_agent/v4e_hybrid_compact/case5` 或 `work_agent` 中保留有 `near_best` 候选，写一个临时单测脚本直接调用新 `rescue_near_best_with_abc()` 验证能否把 `ltp=53→<=51` 或 `76→<=71` 救活（0 Token！）。
4. （可选，若用户授权消耗 DeepSeek 额度）跑完整对比：`--exp-tag v5a_hybrid` 与 `--exp-tag v5a_blind`。

### 交付要求
输出：1) 改动文件与核心机制摘要；2) 回归测试结果；3) `v5a_local_only` vs `v4b_cross_layer`（及盲测）逐用例面积/深度/耗时量化对比表；4) 指出哪些新增配方真正赢了、哪些无效可裁剪以控耗时。
```

---

## Prompt 2：方案 D —— 面向 30 分隐藏集的 L1c 时序有界 SAT（BMC）+ 分级证据链（`v5d_seq_bmc_equiv`）

> **优先级**：P1（隐藏集防 0 分护城河）｜**API 消耗**：**0 Token**

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`。隐藏评测集（占 30 分）全部是**无预置 TB 的复杂时序电路**。
请参考 `docs/paper/2611.33748v1.pdf`（REFORGE, DATE 2027）的有界形式化检查（BMC）与分级证据链思想，实现 **方案 D（`v5d_seq_bmc_equiv`）**，在不拖慢正常流程的前提下大幅加固时序等价验证可靠性。

### 动手前必读文件
1. `equiv_agent.py`（核心修改目标）
2. `agent/eda.py`、`agent/report.py`、`scripts/test_equiv_v3.py`
3. `test/hidden_sim_01_fifo_mac.v`、`test/hidden_sim_02_iter_alu.v`

### 硬红线
1. 严禁修改官方 Yosys 综合评分口径，严禁破坏 `equiv_agent.py` 退出码约定（`0=PASS, 2=FAIL, 3=ERROR`）和命令行参数兼容。
2. 100% 通用泛化、零硬编码；不得把有界证明 `BOUNDED-k` 单独当作无界完整证明放行（无反例时必须继续跑 L2 增强仿真）。
3. 单次 BMC 必须有严格硬超时保护（如 3–5 秒），绝不拖垮总 runtime。
4. Windows PowerShell 5.1 规范；中文交互。

### 具体工程实现任务
1. **在 `equiv_agent.py` 增补 L1c 快速有界时序 SAT（BMC）**：
   - 在 `run_formal_equiv()` 的时序分支中：当前 `equiv_induct -seq 10` 未决/超时后会直接回退 L2。
   - 新增 L1c 环节：复用 `equiv_agent.py` 已有的时钟/复位极性自动识别逻辑，仅对**单时钟且识别出复位端口**的时序电路构造 Yosys miter：
     `miter -equiv -flatten -ignore_gold_x -make_outputs -make_outcmp gold gate miter`
     再运行 `sat -seq K -prove trigger 0 -set-at 1 <rst> <active_val> -set-at 2..K <rst> <inactive_val> -show-inputs -show-outputs miter`（注意先在 Yosys 0.71+211 上实测验证 `sat -seq` 与 `-set-at` 的精确参数语法，步长 K 取 `8` 或按电路规模取 `6..10`，超时设为 `min(4, env_timeout)`）。
   - 判定规则：
     - 若 SAT 发现反例（`SAT proof finished - model found: FAIL!`）：**立刻返回 `("FAIL", f"formal-bmc-{K}", details)`**，并解析出具体出错周期 `t`、该周期的输入赋值与 `gold` vs `opt` 输出差异；
     - 若无反例（`SUCCESS!`）：返回 `("INCONCLUSIVE", f"formal-bmc-{K}-ok", [...])`，将其记作 `BOUNDED-{K}` 证据并继续进入 L2 增强仿真；
     - 若超时/不支持（如含特殊异步逻辑）：无感回退 L2，不报错中断。

2. **分级验证证据字段（REFORGE Evidence Ladder）**：
   - 在 `equiv.log`、`agent/eda.py` 的 `check_equivalence()` 返回值、以及 `agent/report.py` 单用例报告中清晰标出证据等级：
     - `VERIFIED-SAT` / `VERIFIED-INDUCT`（无界形式化证明）
     - `BOUNDED-k+SIM-TB` / `BOUNDED-k+SIM-AUTO`（有界 BMC 无反例 + 仿真通过）
     - `SIM-TB` / `SIM-AUTO`（仅仿真通过）
   - 保持 `results.csv` 现有列结构完全向后兼容。

3. **增强回归测试 `scripts/test_equiv_v3.py`**：
   - 保持原有 A 组 8/8 PASS、B 组 8/8 FAIL、C 组 2/2 PASS/FAIL 全通过；
   - 新增 2 个“**仅在极端边界/特定首拍复位条件触发、随机仿真容易漏检**”的合成时序 Bug 负样本（例如仅当复位后第 2 拍特定输入全 1 或特定计数器边界溢出时出错），验证 L1c BMC 能在 <4s 内稳定捕获并输出反例周期。

### 必跑验证（0 Token）
- `python scripts/test_equiv_v3.py`
- `python scripts/test_agent_mock.py`
- `python run_agent.py --cases case5,case6,case8 --max-rounds 0 --local-mode full --equiv-tb auto --no-csv`（验证真实时序电路下 BMC 超时保护与耗时增量）

### 交付要求
输出：1) Yosys `sat -seq` 实际命令行与实测日志样本；2) 新增负样本的拦截对比（纯仿真 vs L1c BMC+仿真）；3) 对现有公开/盲测时序电路的平均验证耗时开销统计。
```

---

## Prompt 3：方案 B —— 0-Token 关键路径→RTL 源码定位 + 结构化反例诊断 + 正交探索轴（`v5b_path_diag`）

> **优先级**：P0/P1｜**API 消耗**：单测 0 Token；全集消融 ~55k–68k Token

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`。
请基于 `docs/paper/2604.14989v3.pdf`（Dr. RTL, ICCAD 2026：去掉关键路径反馈使收益暴跌过半）和 `docs/paper/2611.33748v1.pdf`（REFORGE, DATE 2027：结构化阻塞门诊断 + 正交变换轴）实现 **方案 B（`v5b_path_diag`）**，专门弥补轻量模型 `deepseek-flash` 的定位盲区与重复踩坑问题。

### 动手前必读文件
1. `agent/eda.py`（当前 `ltp_steps` 仅截断前3后2步原始门名）
2. `agent/classifier.py`（当前第 243 行 `del ltp_steps` 未使用）
3. `agent/prompts.py`、`prompts/rtl_depth_fix.md`、`prompts/rtl_repair.md`、`prompts/rtl_refine.md`
4. `agent/graph.py`、`plan/v5_paper_guided_plan.md`

### 5 条不可违背的硬红线
1. 模型锁定 `deepseek-flash`，严禁更换模型。
2. 严禁修改官方 Yosys 评分口径。
3. 严守 `equiv == PASS && opt_area < base_area && opt_depth <= base_depth` 红线。
4. 100% 通用泛化、零硬编码（通过 `scripts/test_agent_mock.py` 审计）。
5. Windows PowerShell 5.1 规范；中文交互；控制新增 Prompt 长度（每轮净增不超过 ~120 tokens，避免拉低 `S_token`）。

### 具体工程实现任务
1. **0-Token 关键路径→RTL 源码定位器（`agent/eda.py`）**：
   - 解析 Yosys `ltp` 完整输出，提取：
     a) **起点信号与终点信号**（清洗反斜杠/位索引，还原真实 RTL 端口或寄存器名）；
     b) **关键路径门组成摘要**（统计路径上 `XOR/XNOR`、`MUX`、`FA/HA`、`AND/OR/AOI/OAI/NAND/NOR` 数量占比，一眼看出是算术进位链还是控制译码链）；
     c) **RTL 源码行映射**：提取路径中出现的非 `$auto$`/`$abc$` 原始信号名，在待优化 RTL 源码中反查包含这些关键信号（特别是终点变量左侧赋值与核心表达式）的 **Top 3–6 行关键代码（带行号）**；
   - 将上述极简诊断块（严格控在 4–6 行内）写入 `prof["summary"]`，自动惠及 `init`、`refine` 和 `depth_fix` 模板。

2. **结构化修复诊断（`agent/eda.py` + `prompts/rtl_repair.md`）**：
   - 升级 `summarize_error_note` 与传递给 `build_repair_prompt` 的诊断信息，替代原始 900 字截断日志，提炼 4 个结构化字段：
     - `阻塞门`: `L0-端口不匹配` / `L1-SAT组合反例` / `L1-BMC时序反例` / `L2-仿真失配(复位期|低使能保持期|正常运算期)` / `语法/综合错误`
     - `反例激励与失配点`: 首次失配时间/周期、关键输入值
     - `差异位诊断`: 解析 `gold` 与 `opt` 的十六进制值，自动计算 `diff = gold ^ opt` 及出错位段（如“仅最高位 MSB 不同，疑似符号/借位位错”或“全部位不同”或“仅最低位差 1”）
     - `历史防重复提示`: 若与上一条失败签名同类，明确要求更换修复假设而非微调同一行。

3. **基于画像的正交变换轴（`agent/classifier.py` + `agent/prompts.py` + `agent/graph.py`）**：
   - 在 `classify_circuit()` 中新增 `applicable_axes`（通用静态特征投影，如 `["const_mux_elim", "arith_share_fuse", "carry_prefix_balance", "decode_flatten", "reg_width_fsm"]`，不适用的轴不激活）；
   - 在 `OptState` 中跟踪已尝试轴 `tried_axes`；R1 选主轴，R2 `refine` 或 Portfolio 分支 B 强制分配与 R1 **正交的未探索轴**（仅以 2 行精简指令写入 Prompt）。

### 必跑验证与小步消融
1. 0-Token 回归与定位抽检：
   - `python scripts/test_agent_mock.py`（10/10 PASS，并为 Path-to-RTL 定位器和 `diff = gold^opt` 诊断补充单元测试）
   - 写一段单行命令打印 `case3`/`case5`/`case8`/`hidden_sim_01` 的新 `prof["summary"]`，人工肉眼确认关键路径行号准确、字数紧凑。
2. 真实小步消融（先测最容易受益的 4 个靶心，省 Token！）：
   - `python run_agent.py --cases case3,case5,case7,case8 --exp-tag v5b_sub`
   - `python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --exp-tag v5b_blind`
   - 对比 `v4e_hybrid_compact` 在同用例上的有效改写率、修复成功率、`near_best` 压深成功率与 Token 消耗。

### 交付要求
输出：1) Path-to-RTL 定位示例输出（选 2 个用例展示）；2) 回归测试结果；3) `v5b` vs `v4e` 的逐用例量化对比表及对弱模型命中率的改善分析。
```

---

## Prompt 4：方案 C —— ARES 风格双向自适应调度 + 按需 Portfolio + Post-LLM 0-Token 精炼（`v5c_ares_schedule`）

> **优先级**：P1（提总分利器：压 Token/耗时 + 攻 `case3` + 免费叠加跨层收益）｜**API 消耗**：预计比 `v4e` **更省 30%–45% Token**（全集约 ~38k–45k Token）

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`。
请参考 `docs/paper/2607.27879v2.pdf`（ARES, ASP-DAC 2027：成本感知与加权 patience 自适应调度）、`docs/paper/2611.33748v1.pdf`（REFORGE：同 PPA 综合后去重与前缀缓存）与 `docs/paper/2611.13713v1.pdf`（Dr. RTL Invited：RTL 后叠加综合层精炼），实现 **方案 C（`v5c_ares_schedule`）**。

### 动手前必读文件
1. `agent/graph.py`（重点看 `_should_trigger_portfolio`、`_run_portfolio_optimize`、`evaluate_node`）
2. `agent/local_opt.py`、`agent/llm_client.py`、`agent/prompts.py`
3. `experiments/results.csv`（第 81–90 行 `v4e_hybrid_compact` 与 `v4e_blind_compact` 数据）

### 5 条不可违背的硬红线
1. 模型锁定 `deepseek-flash`。
2. 严禁修改官方 Yosys 评分口径。
3. 严守 `equiv == PASS && opt_area < base_area && opt_depth <= base_depth` 红线。
4. 100% 通用泛化、零硬编码（`scripts/test_agent_mock.py` 10/10 PASS）。
5. Windows PowerShell 5.1 规范；中文交互。

### 具体工程实现任务
1. **ARES 风格双向成本调度（该省则早停，该花则升级）**：
   - 在 `agent/graph.py` 引入通用加权停滞计数 `stall_score`（浮点）：
     - `PRESCREEN_SKIP` / `DUP_SKIP` / 合法无改进：`+1.0`；
     - `SYNTH_FAIL` / `EQUIV_FAIL` / `EXTRACT_FAIL`：`+2.0`（借鉴 ARES 拟合出的 $w > 1$，失败说明当前路线受阻）；
     - 显著新最优（面积降幅 $\ge 2\%$）：清零；微弱新最优：按比例衰减 `stall_score *= max(0, 1 - gain / 0.03)`。
   - **智能 R1 早停（砍掉 30%–45% 冗余 Token/耗时）**：
     - 在 `evaluate_node` 中，当 `r_idx == 1` 且无 `near_best_updated`、且满足以下任一通用条件时直接早停（写入明确 `stop_reason`）：
       a) 本地 0-Token 引擎已接受（`best_round == 0` 且相对基线面积已降 $\ge 1.5\%$ 或深度降 $\ge 10\%$），且 R1 LLM 为 `PRESCREEN_SKIP` / `DUP_SKIP` / 合法无改进；
       b) 纯组合小型基线（`circuit_type == "comb"` 且 `base_area < 120.0` 且无 `A`/`C`/`D` 标签），本地 0 收益且 R1 无改善也无 `near_best`（快速止损近最优小电路，避免无效 R2）。
   - **精准按需 2 路 Portfolio（瞄准 `case3` 及同类宽位组合算术）**：
     - 在 `_should_trigger_portfolio()` 中允许默认按需触发（可通过参数开关控制，默认开启轻量条件）：当 `circuit_type == "comb"` 且含 `C` 或 `D` 标签、本地面积降幅 `< 2.0%`、且当前为 `init` 轮（或 R1 失败且预算充足）时触发 1 次 2 路正交探索；
     - **补齐 Portfolio 内预筛与硬件去重**（*REFORGE* Sec. V-C）：在 `_run_portfolio_optimize()` 中，每条分支先跑 50ms 语法快检 + 1s Yosys PPA 预筛，仅对**优于当前最优或落入 `near_best` 窗口**、且综合指纹 `(round(area, 3), depth, top_cells_tuple)` 未重复的分支才调用等价验证！

2. **Post-LLM 0-Token 跨层精炼（Polish）**：
   - 在 `evaluate_node()` 中，当 LLM 产出合法 `NEW BEST` 时（且候选不是已拍平网表），自动调用 `local_opt` 跑 2–3 条快速 0-Token `xsafe-ABC` 配方（如 `xsafe-level-aig`、`xsafe-dc2-bal-rw`、`xsafe-share`，单次超时 15s）；
   - 若进一步降低面积且保持 `ltp <= base_depth` 且通过等价验证，则直接更新 `best_rtl`/`best_area`/`best_depth`（并保留原紧凑 LLM RTL 供下轮 `refine` 使用，避免上下文膨胀）。

3. **Prompt 固定前缀分离（利于服务端 Prompt Cache）**：
   - 在 `agent/llm_client.py` 中支持可选的 `(system_prompt, user_prompt)` 传入，将稳定角色规则与通用硬约束放到 `system` message，动态电路画像与历史轨迹放 `user` message（保持原单 `prompt` 接口 100% 向后兼容）。

### 必跑验证与全集消融
1. 0-Token 回归：
   - `python scripts/test_agent_mock.py`（10/10 PASS，注意验证原有 mock 用例不被 R1 早停误伤）
   - `python scripts/test_equiv_v3.py`
2. 真实全集 + 盲测消融（注意记录 `results.csv` 对比 `v4e_hybrid_compact` & `v4e_blind_compact`）：
   - `python run_agent.py --all-cases --portfolio --exp-tag v5c_ares_sched`
   - `python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --portfolio --exp-tag v5c_ares_blind`
   - `python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --portfolio --exp-tag v5c_ares_blind`

### 交付要求
输出：1) 改动说明；2) `v5c_ares_sched` vs `v4e_hybrid_compact` 的逐用例与总分（按课程公式 $S_{opt} = 0.5 S_{area} + 0.3 S_{delay} + 0.1 S_{token} + 0.1 S_{runtime}$ 归一化）对比表；3) 明确列出哪些用例触发了 R1 早停、省了多少 Token/耗时、Portfolio 与 Post-LLM Polish 各自贡献了多少收益。
```

---

## Prompt 5：方案 E —— 脱敏置信度技能库 + ARES 式等成本三组消融（`v5e_skill_ablation`）

> **优先级**：P1/P2（解决泛化泄漏隐患 + 产出高学术价值消融证据）｜**API 消耗**：建议先在子集+盲测集跑 3 组对照（总计 ~45k–60k Token）

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`。
当前 `experiments/v4_skills.json` 混入了公开用例的具体信号名（`SP`、`FULL`、`dividend_save`、`dataOut`）和无意义十六进制反例；且 `docs/paper/` 中两篇顶会论文对“长期记忆/技能库”存在截然不同的实证结论：
- **Dr. RTL (ICCAD 2026)** 报告技能库带来显著 WNS/SEC 提升；
- **ARES (ASP-DAC 2027)** 报告在等成本条件下，精心构造的跨设计记忆相对无记忆几乎无可靠收益。

请实现 **方案 E（`v5e_skill_ablation`）**：彻底清洗并升级经验库机制，并在 `deepseek-flash + Yosys` 下用真实实验给出严谨的三组对照消融结论。

### 动手前必读文件
1. `experiments/v4_skills.json`
2. `agent/experience.py`、`agent/prompts.py`、`agent/graph.py`、`run_agent.py`
3. `plan/v5_paper_guided_plan.md`（方案 E）

### 5 条不可违背的硬红线
1. 模型锁定 `deepseek-flash`；严禁修改 Yosys 评分口径；严守等价与 PPA 接受红线。
2. 脱敏后的技能库和写入逻辑**严禁出现任何公开/盲测模块名或具体信号标识符**（如 `SP`、`FULL`、`dividend_save`、`dataOut`、`stack_mem`、`fifo` 等）。
3. Windows PowerShell 5.1 规范；中文交互。

### 具体工程实现任务
1. **构建匿名、置信度分级的 `experiments/v5_skills_clean.json`（保留原 `v4_skills.json` 备份）**：
   - 借鉴 Dr. RTL Sec. 6.1，每条技能包含：`circuit_type`、`tags`、`confidence` (`high`/`medium`)、`pattern`、`strategy`（严格 ≤60 字，纯抽象 RTL 原则）、`wins`、`trials`；
   - `anti_patterns` 仅存抽象 `Avoid` 铁律（例如“禁止改变未复位寄存器的复位保持语义”“禁止将 W 位无符号减法最高位误作 W+1 位借位”“禁止在无进位链简化下直接展平平衡多路选择树”），每条 ≤50 字。
2. **加固 `agent/experience.py` 的反泄漏写入守卫**：
   - `record_skill` / `record_anti_pattern` 写入前过滤含十六进制反例（`0x[0-9a-f]+`）、行号、截断报错与未脱敏驼峰/下划线专有信号名的条目，防止运行时再次污染经验库；
   - `retrieve_experience` 优先按 `confidence` + `pass_rate` + `tag_overlap` 排序，严格控总注入长度（≤180 字）。
3. **新增 `--skill-mode off|always|on_stall` 消融开关**（`run_agent.py`、`agent/state.py`、`agent/prompts.py`）：
   - `off`：完全不注入经验库；
   - `always`：每轮注入脱敏精简库；
   - `on_stall`：R1 不注入（零首轮 Token 负担），仅当 R1 未改善/失败/进入 `depth_fix` 时在后续轮次按需注入。

### 必跑验证与三组对照消融
1. 回归测试：`python scripts/test_agent_mock.py`（补充一条针对 `experiments/v5_skills_clean.json` 的反信号名泄漏审计测试）。
2. 在最能体现经验迁移与盲测泛化的 5 个代表用例（`case3,case5,case6` + `hidden_sim_01` + `hidden_sim_02`）上，保持其余参数完全一致，运行三组对照：
   - `v5e_skill_off`（`--skill-mode off`）
   - `v5e_skill_always`（`--skill-mode always --experience-db experiments/v5_skills_clean.json`）
   - `v5e_skill_stall`（`--skill-mode on_stall --experience-db experiments/v5_skills_clean.json`）

### 交付要求
输出：1) 三组对照在公开子集与无 TB 盲测集上的完整 PPA / Token / Runtime / 课程得分对比表；2) 明确结论：在 `deepseek-flash + Yosys` 下哪种 `--skill-mode` 净得分最高，并给出应设为主流程默认值的实证依据（可直接用于大作业消融报告）。
```

---

## Prompt 6：终极合体与消融总表生成（`v5_final_merge`）

> **使用时机**：当你用其他 AI 跑完上面任意 2–5 个方案、并在 `experiments/results.csv` 拿到真实数据后，用此 Prompt 择优合体进主流程并收尾！

```markdown
你现在接手 `d:\EDA\project\opti_demo-main`。此前已在不同实验分支/标签下完成了 `v5a`–`v5e` 的多方案消融实验，全部真实实验记录已落盘在 `experiments/results.csv`。

### 你的目标
1. **严格基于 `experiments/results.csv` 的真实数据**，按课程评分公式 $S_i = (1-a) S_{opt} + a \cdot 100$（其中 $S_{opt} = 0.5 S_{area} + 0.3 S_{delay} + 0.1 S_{token} + 0.1 S_{runtime}$）逐项审计 `v5a`–`v5e` 相对 `v4e_hybrid_compact` 与 `v4e_blind_compact` 的净增益。
2. **只合入实测正收益模块，果断剔除负收益或零收益高耗时模块**，整合成最终 `v5_final` 主流程，同步更新 `llm_agent.py`（供 `run_demo.py`/`run_demo.sh` 调用）与 `run_agent.py` 的默认配置。
3. **跑全套最终回归与评测**：
   - `python scripts/test_agent_mock.py`（100% PASS，含反硬编码与技能库脱敏审计）
   - `python scripts/test_equiv_v3.py`（100% PASS，含 L1c BMC 负样本）
   - 公开全集 `case1`–`case8`（`--exp-tag v5_final`）
   - 盲测集 `hidden_sim_01`–`02`（`--equiv-tb auto --exp-tag v5_final_blind`）
   - 用 `python run_demo.py --case case6` 验证官方端到端入口 100% 兼容且不覆盖 `report.md`。
4. **产出最终消融实验总结与论文对照表**：
   - 更新 `消融实验报告.md`（若不存在则在根目录或 `plan/` 新建 `v5_ablation_summary.md`），汇总 `v1 → v2 → v3 → v4a/b/c/e → v5a..e → v5_final` 完整演进曲线；
   - 严格遵循 `plan/v5_paper_guided_plan.md` 第四节的论文引用边界，撰写“学术方法借鉴与局限展望”章节（不跨工具直比绝对百分比，准确标注正式录用会议与预印本状态）。

### 硬红线
- 模型锁定 `deepseek-flash`；官方 Yosys 评分命令一字不改；严守接受红线；零硬编码；Windows PowerShell 5.1；中文交互。
```
