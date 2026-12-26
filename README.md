# opti_demo

基于大语言模型（LangGraph 多节点 Agent）与开源 EDA 工具链（Yosys + ABC + Icarus Verilog + Nangate45）的全自动 RTL 优化与等价性验证系统。

> **最新终版成果：v12（`git_commit=b104107`，`full_sta` + `weighted` + 10/10 全量真实 `deepseek-flash` 调用，四维全面占优 v11）**
> - **公开 8 例**：**8/8 PASS**，平均面积 **`-9.07%`**、平均延时 **`-24.21%`**、均加权 PPA **`W = +11.80`**（较 v11 `+11.25` 提升 **`+0.55 W`**），**8 次调用 / `27,300` tok（-50.2%） / `357.8s`（-18.8%）**
> - **自建盲测 2 例（非官方 hidden case）**：**2/2 PASS（均 `VERIFIED-INDUCT`）**，平均面积 **`-10.37%`**、平均延时 **`-11.68%`**、均加权 PPA **`W = +8.69`**（较 v11 `+7.81` 提升 **`+0.88 W`**；`hidden_sim_01` 实现 `LLM×CrossLayer` 两轮突破 `+2.78 → +5.00`，`hidden_sim_02` 刷新 `+11.44 → +12.37`），**3 次调用 / `12,917` tok（-24.7%）**
> - **全量 10 例总计**：**10/10 PASS、零回退（5 升 5 平 0 退）**，平均面积 **`-9.33%`**（净降 `608.608 µm²` / 寄存器净降 `501.410 µm²`）、平均延时 **`-21.70%`**、均加权 PPA **`W = +11.17`**（较 v11 `+10.56` 提升 **`+0.62 W`**，较旧版 `+4.75` 提升 **+135.4%**），总计 **11 次调用（-45.0%） / `40,217` tok（-44.1%） / `510.4s`（-11.6%）**。
> - **终版交付物**：正式台账 [`experiments/results_sta_v12_final.csv`](experiments/results_sta_v12_final.csv) · 完整技术报告 [`docs/reports/大作业最终方案报告_v12.md`](docs/reports/大作业最终方案报告_v12.md) · 一键验收脚本 [`scripts/run_v12_final.py`](scripts/run_v12_final.py)
> - *诚实边界*：全部 `delay_ps` 为 ABC Liberty 静态时序估算值（Nangate45 `typical`、`WireLoad="none"`、`INV_X1 / 10 fF`），不含布局布线寄生与签核 STA；`hidden_sim_01/02` 为自建盲测电路，非官方 hidden case；`case8` 等价证据为 `BOUNDED-6+SIM-TB`（其余 9/10 为无界形式证明）。

---

## 仓库目录结构

```text
opti_demo-main/
├── agent/                  # LangGraph 优化引擎、本地跨层优化、分类器、STA 与报告模块
├── prompts/                # 优化 / 精修 / 修复 / 测试激励 Prompt 模板
├── case/                   # 课程公开基准 case1~case8 及预置 testbench（只读）
├── test/                   # 自建无预置 TB 时序盲测（hidden_sim_01 / hidden_sim_02）
├── outer_testbench/        # 外部验证基准参考集
├── experiments/
│   ├── results_sta_v12_final.csv   # 当前 v12 终版正式台账
│   ├── constraints.constr          # 默认 ABC Liberty 约束（INV_X1 / 10 fF）
│   ├── README.md                   # 实验台账与归档说明
│   └── archive/                    # 只读冻结历史台账（results*.csv / v6_core / v6a~d / abc_delay 等）
├── docs/
│   ├── reports/
│   │   ├── 大作业最终方案报告_v12.md  # 当前 v12 终版报告
│   │   └── archive/                # 历史报告归档（v4 / v6_core / full_sta / v7~v11）
│   ├── archive/plan/               # 早期架构设计与交接计划归档
│   ├── requirements/               # 课程要求与报告模板
│   ├── research/                   # 前沿论文检索与调研
│   └── paper/                      # 参考论文 PDF
├── scripts/
│   ├── run_v12_final.py            # v12 全量 10 例验收与汇总脚本
│   ├── test_agent_mock.py          # 0-Token 闭环回归与反硬编码审计
│   ├── test_equiv_v3.py            # L0→L1→L2 等价性验证专项测试
│   ├── verify_v6_core_report.py    # 历史冻结台账 247 项一致性核验
│   └── archive/                    # 历史运行与消融脚本（run_v7~v11 / measure / mine 等）
├── run_agent.py            # 主 CLI 入口（默认 full_sta + weighted）
├── equiv_agent.py          # 独立等价性验证引擎（冻结零修改）
├── llm_agent.py            # 兼容入口（封装 LLM 与流水线调用）
├── run_demo.py / run_demo.sh
└── tools.py / ui_text.py / .env.example / tools.env.example
```

---

## 快速复现与常用命令（PowerShell 5.1）

```powershell
# 1. 只读汇总 v12 终版成绩与版本演进（0 API）
python scripts/run_v12_final.py --summary-only

# 2. 全量 10 例一键验收（默认 full_sta + weighted + 10/10 真实调用 deepseek-flash）
python scripts/run_v12_final.py --model deepseek-flash

# 3. 单用例运行示例（可传 --score-mode strict 切回严格零回退红线）
python run_agent.py --baseline case/case4/rtl.v --model deepseek-flash --score-mode weighted --no-csv --exp-tag demo_case4

# 4. 0-Token 回归、等价性测试与历史冻结校验
python scripts/test_agent_mock.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python scripts/test_equiv_v3.py; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
python scripts/verify_v6_core_report.py
```

---

## 环境配置与接入自定义模型

1. 复制 `tools.env.example` 为 `tools.env`，填入本机 `YOSYS_BIN`、`LIB_FILE`（Nangate45 `NangateOpenCellLibrary_typical.lib`）与 `IVERILOG_BIN` / `VVP_BIN` 路径。
2. 复制 `.env.example` 为 `.env`，配置任意 OpenAI 兼容模型接口：

```bash
LLM_BACKEND=custom
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=sk-xxxx
LLM_MODEL=deepseek-flash
```

3. Linux / Ubuntu 也可使用交互式入口 `./run_demo.sh`（默认走 `run_demo.py`）。

---

## 历史版本归档摘要（均只读冻结，严禁混拼口径）

<details>
<summary>展开查看 v6_core → v11 关键里程碑（台账均位于 <code>experiments/archive/</code>，报告位于 <code>docs/reports/archive/</code>）</summary>

| 版本 | 报告 | 台账 | 全量 10 例均 `W` | 面积 / 延时均值 | 调用 / Token / 耗时 |
| :--- | :--- | :--- | :---: | :---: | :---: |
| **v12（当前）** | [`大作业最终方案报告_v12.md`](docs/reports/大作业最终方案报告_v12.md) | [`results_sta_v12_final.csv`](experiments/results_sta_v12_final.csv) | **`+11.17`** | `-9.33% / -21.70%` | `11` / `40,217` / `510.4s` |
| v11 | [`大作业最终方案报告_v11.md`](docs/reports/archive/大作业最终方案报告_v11.md) | [`results_sta_v11_final.csv`](experiments/archive/results_sta_v11_final.csv) | `+10.56` | `-8.95% / -20.28%` | `20` / `71,965` / `577.3s` |
| v10 | [`大作业最终方案报告_v10.md`](docs/reports/archive/大作业最终方案报告_v10.md) | [`results_sta_v10_final.csv`](experiments/archive/results_sta_v10_final.csv) | `+9.22` | `-7.04% / -19.01%` | `10` / `33,576` / `359.7s` |
| v9 | [`大作业最终方案报告_v9.md`](docs/reports/archive/大作业最终方案报告_v9.md) | [`results_sta_v9_final.csv`](experiments/archive/results_sta_v9_final.csv) | `+8.54` | `-5.73% / -18.90%` | `12` / `40,905` / `392.6s` |
| v8 | [`大作业最终方案报告_v8.md`](docs/reports/archive/大作业最终方案报告_v8.md) | [`results_sta_v8_final.csv`](experiments/archive/results_sta_v8_final.csv) | `+7.00` | `-6.48% / -12.52%` | `11` / `43,318` / `308.3s` |
| v7 | [`大作业最终方案报告_v7.md`](docs/reports/archive/大作业最终方案报告_v7.md) | [`results_sta_v7_final.csv`](experiments/archive/results_sta_v7_final.csv) | `+5.07` | `-5.16% / -8.31%` | `4` / `16,681` / `243.0s` |
| 旧版 `sta_final_core` | [`大作业最终方案报告_full_sta.md`](docs/reports/archive/大作业最终方案报告_full_sta.md) | [`results_sta.csv`](experiments/archive/results_sta.csv) | `+4.75` | `-5.36% / -6.89%` | `11` / `46,173` / `532.5s` |
| `v6_core` (demo 口径) | [`大作业最终方案报告.md`](docs/reports/archive/大作业最终方案报告.md) | [`results.csv`](experiments/archive/results.csv) | — | 公开 7/8 接受（`-12.96%` 面积） | 见 [`acceptance_report.md`](experiments/archive/v6_core/acceptance_report.md) |

</details>
