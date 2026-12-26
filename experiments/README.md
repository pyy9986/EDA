# 实验台账与归档约定

## 目录分层

- `results_sta_v12_final.csv`：**当前 v12 终版正式台账**（`git_commit=b104107`，10/10 全量真实 `deepseek-flash` 调用，连续时间戳 `2026-12-26 14:17:06 → 14:25:25`）
- `constraints.constr`：运行时默认 ABC Liberty 时序约束（`INV_X1 / 10 fF`）
- `archive/`：**只读冻结的历史台账与证据归档**（字节级零改动，严禁混拼不同综合口径）：
  - `archive/results.csv`：历史 demo 口径（`v1`–`v6_core` 共 230 条），供 `python scripts/verify_v6_core_report.py` 核验
  - `archive/results_sta.csv`：旧版 `full_sta`（`strict` 红线）基线
  - `archive/results_sta_v7_final.csv` ~ `archive/results_sta_v11_final.csv`：v7–v11 里程碑正式台账（含 `results_sta_v8_targeted_llm.csv`）
  - `archive/ablation_*.csv|md`、`archive/sta_merge_final_report.md`、`archive/v4_skills.json`、`archive/v5_skills_clean.json`
  - `archive/abc_delay/`、`archive/sta_mining/`、`archive/v6_core/`、`archive/v6a/` ~ `archive/v6d/`

## 常用命令（PowerShell 5.1）

```powershell
# 1. v12 终版台账只读复算汇总（0 API）
python scripts/run_v12_final.py --summary-only

# 2. v12 终版全量 10 例一键复现（10/10 真实调用 deepseek-flash）
python scripts/run_v12_final.py --model deepseek-flash

# 3. 历史 v6_core 报告只读核验（247 项断言，0 API）
python scripts/verify_v6_core_report.py

# 4. 历史归档脚本只读复算示例（0 API）
python scripts/archive/run_v11_final.py --summary-only
```
