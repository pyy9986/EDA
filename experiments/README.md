# 项目管理与实验记录约定

## 目录分层

- `case/`：老师提供的原始 RTL 与预置 testbench（只读基准，勿直接修改）
- `prompts/`：Prompt 模板（可保留多版本用于对比实验）
- `scripts/`：冒烟测试、批量评测、结果汇总等工具脚本
- `experiments/`：轻量级实验台账（`results.csv`）与实验记录，用于写大作业报告
- `out/`、`work/`：单次运行临时产物与 VCD 波形（已被 `.gitignore` 忽略，随时可清空）

## 常用命令

```powershell
# 1. 零成本冒烟测试（不调 LLM，检查工具链与基础链路）
python scripts/smoke_test.py

# 2. 对全部 case1~case8 做免费基线摸底 + 自等价检查
python scripts/smoke_test.py --all-cases

# 3. 跑单次完整优化闭环
python run_demo.py --baseline case/case1/rtl.v
```

## Git 分支建议

- `master`：始终保持当前可演示的稳定版本
- `feat/<name>` / `exp/<name>`：每个新策略或架构改造（如多轮纠错、LangGraph）单开分支开发，验证有效后再合并回 `master`
