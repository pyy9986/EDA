# 项目管理与实验记录约定

## 目录分层

- `case/`：课程提供的公开原始 RTL（`case1`–`case8`）与预置 testbench（只读基准，勿直接修改）
- `test/`：自建无预置 TB 时序盲测（`hidden_sim_01` / `hidden_sim_02`，非官方 hidden）
- `agent/`：LangGraph 五节点 Agent、本地跨层引擎、静态分类、综合评估与报告模块
- `prompts/`：Prompt 模板（可保留多版本用于对比实验）
- `scripts/`：回归自测、批量评测、统计复算、独立延时体检等工具脚本
- `plan/`：架构演进、规范与交接文档（全项目完整面积 + STA 规范见 `plan/full_sta_spec.md`）
- `experiments/`：实验台账与归档证据
- `out_agent/`、`work_agent/`、`out/`、`work/`：运行产物与中间日志

## 台账隔离原则（严禁混拼口径）

仓库内严格区分三类数据，**禁止将不同综合流程的面积/延时混写入同一 CSV 或同一张表格**：

1. **历史 Demo 口径台账（只读冻结）**：`experiments/results.csv`
   - 记录 `v1`–`v6_core` 共 230 条结果（无 `dfflibmap` / 仅 `ltp`），供 `scripts/verify_v6_core_report.py` 的 247 项一致性校验使用，**严禁改写或追加新口径行**。
2. **独立 `v6_core_pub` ABC 延时体检产物（只读补充）**：`experiments/abc_delay/`
   - 由 `scripts/measure_abc_delay.py` 产出（`constraints.constr`、`abc_delay.csv`、`abc_delay.md`、`logs/`），在冻结后的 `v6_core_pub` 既有映射网表上提取 `ps` 延时，不改写主流程或主报告。
3. **全项目标准完整面积 + STA 台账**：`experiments/results_sta.csv`
   - 采用标准 Yosys 完整综合与 Liberty STA 流程：`synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr experiments/abc_delay/constraints.constr; opt_clean; stat -liberty <lib>`。
   - 完整记录 `base_area` / `opt_area`（含组合 + 寄存器）、`base_seq_area` / `opt_seq_area`、`base_delay_ps` / `opt_delay_ps`、`base_ltp` / `opt_ltp`（参考）、等价证据等级、Token 与耗时。

## 常用命令（PowerShell 5.1）

```powershell
# 1. 历史 v6_core 报告只读核验（247 项断言，0 API）
python scripts/verify_v6_core_report.py

# 2. 0-Token 回归自测（不调用真实模型）
python scripts/test_agent_mock.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python scripts/test_equiv_v3.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. 历史台账三口径统计复算（只读，0 API）
python scripts/v5_ablation_analysis.py

# 4. 独立 ABC Liberty 静态延时体检（0 API，只读输入）
python scripts/measure_abc_delay.py
```

## Git 分支约定

- `main`：始终保持当前已验收且可复现的稳定版本（当前为 `v6_core`）
- `feat/full-sta`：完整 Yosys 面积（`synth -flatten + dfflibmap`）与 Liberty STA（`abc -constr`）改造分支，经 0-Token 回归与独立台账验证后再决定合并
- `exp/<name>`：其他单策略消融实验分支，完成后保留分支用于审计
