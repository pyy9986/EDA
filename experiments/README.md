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
3. **旧版 `full_sta` 台账（只读归档）**：`experiments/results_sta.csv`
   - 记录旧版 `full_sta`（`strict` 红线）全流程与消融基线（含 `sta_final_core_pub` / `sta_final_core_blind`）。
4. **v7 终版台账（只读归档）**：`experiments/results_sta_v7_final.csv`
   - 记录 v7（并行 STA 提速 + ARES 0-Token 门控 + `strict` 红线）全量 10 例终版基线，对应报告 `docs/reports/大作业最终方案报告_v7.md`。
5. **v8 终版台账（只读归档）**：`experiments/results_sta_v8_final.csv`
   - 记录 v8（`full_sta` + `score-mode=weighted` + 10/10 全量调 LLM + 迟到进位前缀 + `preadd` 前置）全量 10 例里程碑，对应报告 `docs/reports/大作业最终方案报告_v8.md`；针对性 Best-of-3 消融另存于 `experiments/results_sta_v8_targeted_llm.csv`。
6. **v9 终版主台账（当前 `main` 默认验收）**：`experiments/results_sta_v9_final.csv`
   - 由 `python scripts/run_v9_final.py --model deepseek-flash` 一键产出（`full_sta` + `score-mode=weighted` + 4 套 ABC9/4-LUT 协同配方 + 并行三前缀族 + 8 线程预筛 + 10/10 全量调 LLM），对应终版报告 `docs/reports/大作业最终方案报告_v9.md`。

## 常用命令（PowerShell 5.1）

```powershell
# 1. 历史 v6_core 报告只读核验（247 项断言，0 API）
python scripts/verify_v6_core_report.py

# 2. 0-Token 回归自测（不调用真实模型）
python scripts/test_agent_mock.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python scripts/test_equiv_v3.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. v9 终版台账只读复算汇总（0 API）
python scripts/run_v9_final.py --summary-only

# 4. v9 终版全量 10 例一键复现（10/10 全量调用 deepseek-flash，支持 --resume）
python scripts/run_v9_final.py --model deepseek-flash
```

## Git 分支约定

- `main`：始终保持当前已验收且可复现的稳定版本（当前为 **v9 终版**：`full_sta` + `score-mode=weighted` + ABC9/4-LUT 协同 + 10/10 全量 LLM 闭环）
- `exp/<name>`：其他单策略消融实验分支，完成后保留分支用于审计
