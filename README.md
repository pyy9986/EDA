# opti_demo

> **最新终版成果（v12，`git_commit=b104107`，`full_sta` + `weighted` + 10/10 全量真实 `deepseek-flash` 调用，四维全面碾压 v11）**
> - **公开 8 例**：**8/8 PASS**，平均面积 **`-9.07%`**、平均延时 **`-24.21%`**、均加权 PPA **`W = +11.80`**（较 v11 `+11.25` 提升 **`+0.55 W`**），**8 次调用 / `27,300` tok（-50.2%） / `357.8s`（-18.8%）**
> - **自建盲测 2 例（非官方 hidden case）**：**2/2 PASS（均 `VERIFIED-INDUCT`）**，平均面积 **`-10.37%`**、平均延时 **`-11.68%`**、均加权 PPA **`W = +8.69`**（较 v11 `+7.81` 提升 **`+0.88 W`**；`hidden_sim_01` 实现 `LLM×CrossLayer` 两轮突破 `+2.78 → +5.00`，`hidden_sim_02` 刷新 `+11.44 → +12.37`），**3 次调用 / `12,917` tok（-24.7%）**
> - **全量 10 例总计**：**10/10 PASS、零回退（5 升 5 平 0 退）**，平均面积 **`-9.33%`**（净降 `608.608 µm²` / 寄存器净降 `501.410 µm²`）、平均延时 **`-21.70%`**、均加权 PPA **`W = +11.17`**（较 v11 `+10.56` 提升 **`+0.62 W`**，较旧版 `+4.75` 提升 **+135.4%**），总计 **11 次调用（-45.0%） / `40,217` tok（-44.1%） / `510.4s`（-11.6%）**。正式台账见 [`experiments/results_sta_v12_final.csv`](experiments/results_sta_v12_final.csv)，完整技术报告见 [`docs/reports/大作业最终方案报告_v12.md`](docs/reports/大作业最终方案报告_v12.md)
> - **一键复现**：`python scripts/run_v12_final.py --model deepseek-flash`（仅汇总已有台账：`python scripts/run_v12_final.py --summary-only`）
> - *诚实边界*：全部 `delay_ps` 为 ABC Liberty 静态时序估算值（Nangate45 `typical`、`WireLoad="none"`、`INV_X1 / 10 fF`），不含布局布线寄生与签核 STA；`hidden_sim_01/02` 为自建盲测电路，非官方 hidden case；`case8` 等价证据为 `BOUNDED-6+SIM-TB`（其余 9/10 为无界形式证明）。

<details>
<summary>历史版本摘要：v11（`git_commit=c7806a3`）</summary>

> - **公开 8 例**：**8/8 PASS**，平均面积 **`-9.36%`**、平均延时 **`-21.90%`**、均加权 PPA **`W = +11.25`**（较 v10 `+10.03` 提升 **`+1.22 W`**）
> - **自建盲测 2 例（非官方 hidden case）**：**2/2 PASS（均 `VERIFIED-INDUCT`）**，平均面积 **`-7.33%`**、平均延时 **`-13.81%`**、均加权 PPA **`W = +7.81`**（较 v10 `+5.99` 提升 **`+1.82 W`**；`hidden_sim_01` 实现真实 LLM×CrossLayer 1+1>2 突破 `+2.78 → +4.18`）
> - **全量 10 例总计**：**10/10 PASS、10/10 延时全部净降、零回退**，平均面积 **`-8.95%`**（净降 `573.496 µm²` / 寄存器净降 `501.410 µm²`）、平均延时 **`-20.28%`**、均加权 PPA **`W = +10.56`**（较 v10 `+9.22` 提升 **`+1.34 W`**），正式台账见 [`experiments/results_sta_v11_final.csv`](experiments/results_sta_v11_final.csv)，完整技术报告见 [`docs/reports/大作业最终方案报告_v11.md`](docs/reports/大作业最终方案报告_v11.md)

</details>

把一段 Verilog 交给 LLM 优化，并用开源 EDA 工具链自动判定该优化是否可被接受。

```
[1] 基线评分    yosys 综合 -> abc 映射到工艺库 -> 提取面积(µm²) + 逻辑深度(ltp)
[2] LLM 生成    调 llm_agent.py，生成优化后的 RTL
[3] 等价性验证  激励 testbench -> iverilog 仿真 -> VCD 波形逐时刻比对 (PASS 才能进入后续)
[4] 优化评分    对优化后 RTL 重跑 [1]
[5] 汇总报告    输出接受/拒绝结论至 <outdir>/report.md
```

---

## 依赖要求

| 依赖项 | 说明 | 是否必需 |
|---|---|---|
| **Linux (x86_64)** | 运行环境（Ubuntu / Debian 等） | 必需 |
| **yosys** | 综合与面积/深度评分工具 | 必需 |
| **iverilog + vvp** | 等价性验证的仿真器 | 必需 |
| **标准单元库 (.lib)** | abc 映射的目标工艺库（如 Nangate45） | 必需 |
| **Python 3.8+** | 调度脚本（**仅使用标准库，无需 pip 安装任何包**） | 必需 |
| **LLM 服务** | 用于生成优化代码（默认支持 Claude CLI，亦可自定义） | 必需 |

---

## 快速上手（推荐）

通过支持 Shell 执行与文件读写的 Agent 工具，可以全自动完成依赖探测、路径配置与首跑测试。

### 步骤 1：安装你喜欢的 Agent 工具

以 **Claude Code** 为例（任意具备命令执行能力的 Agent 均可，如 Cursor、Cline 等）：

```bash
# 官方安装脚本（推荐）
curl -fsSL https://claude.ai/install.sh | bash

# 或通过 npm 安装（需 Node.js 22+，切勿加 sudo）
npm install -g @anthropic-ai/claude-code
```

配置模型访问密钥（以兼容端点为例，可在 `~/.bashrc` 中导出）：
```bash
export ANTHROPIC_BASE_URL="https://你的端点地址"
export ANTHROPIC_AUTH_TOKEN="sk-你的token"
export ANTHROPIC_MODEL="你的模型名"
```

### 步骤 2：让 Agent 自动部署

在本项目根目录下启动 Agent，并输入：

> **“帮我根据 https://github.com/alex00153/opti_demo 中的readme.md 部署 opti_demo 项目”**

Agent 会自动执行：
1. 检查本机 `yosys`、`iverilog`、`python3` 等工具链；
2. 定位或引导下载 Nangate45 标准单元库；
3. 生成本机路径配置文件 `tools.env`；
4. 跑一遍测试用例验证闭环。

**验收标准**：看到类似下表的最终输出即代表环境部署成功：
```
| 指标           | 基线     | 优化后   | 变化     |
| 面积 (µm²)    | 764.218  | 403.256  | -47.2%   |
| 逻辑深度 (ltp) | 19       | 18       | -5.3%    |
| 等价性         | —        | —        | PASS     |
结论：[PASS] 接受：功能等价，面积下降，逻辑深度未恶化
```

---

## 运行方式

### 交互模式（推荐）
```bash
./run_demo.sh
```
按提示选择预置用例（一路直接按回车即以默认案例 `case/case1/rtl.v` 运行全流程）。

### 命令行模式
```bash
# 运行指定 RTL 用例
./run_demo.sh --baseline case/case1/rtl.v

# 仅调试用：跳过等价性验证
./run_demo.sh --no-equiv
```

**产物查看**：
- `out/<case>/report.md`：综合与等价性验收报告。
- `out/<case>/optimized.v`：LLM 生成的优化 RTL。
- `work/<case>/equiv/equiv.log`：波形比对细节日志。

---

## 最新 v10 终版：多级流水使能下沉 + 共享使能提因子 + 全局合批/Pass-2 精修（当前 `main` 默认）

项目全部主入口（`run_agent.py`、`llm_agent.py`、`run_demo.py`、`scripts/run_v10_final.py`）现已统一默认使用**完整 Yosys 面积**（含 `synth -flatten` / `memory` / `dfflibmap` 寄存器）与 **ABC Liberty 静态时序延时**（`ps`，`set_driving_cell INV_X1`、`set_load 10` fF、`WireLoad = "none"`），采用对齐课程公式（$S_{opt} = 0.5\cdot S_{area} + 0.3\cdot S_{delay} + 0.1\cdot S_{token} + 0.1\cdot S_{runtime}$）的加权得分判定模式与 **10/10 全用例必调 LLM 闭环**：

- **v10 新增通用机制**（全部设计无关、零硬编码、串并行确定性一致）：`src-factor-enable` 共享使能提因子 + `xsafe-gates-bal-mfs` 配方；`pipeline-enable-sink` 多级流水使能下沉 + `kogge-stone-2op` 双操作数 Kogge-Stone 前缀；Phase-4 `(seed, recipe)` 全局合批、单次 `_commit_prescreened_batch`、高寄存器降幅剪枝 `baseline` 种子、3 槽位种子池与 Pass-2 五配方互补精修（`xsafe-level-aig` / `xsafe-dc2-bal-rw` / `xsafe-resyn2rs` / `xsafe-simple-bal` / `xsafe-cmos-dch`）；`prompts/rtl_refine.md` 精简为 2–3 行 ≤80 字计划 + 紧凑代码块；显式 `'x/'z` 基线自动注入四态字面量保留铁律。
- **v10 终版实测结果**（独立台账 [`experiments/results_sta_v10_final.csv`](experiments/results_sta_v10_final.csv)，终版报告 [`docs/reports/大作业最终方案报告_v10.md`](docs/reports/大作业最终方案报告_v10.md)）：
  - **公开 8 例**：**8/8（100%）接受且 8/8 延时全部净降**，平均完整面积 **-7.60%**（v9 -5.96%），平均 ABC 静态延时 **-20.77%**，平均加权分 **$W = +10.03$**（组合 `+10.67` / 时序 `+9.39`，较 v9 **+8.1%**），**8 次 LLM 调用 / 26,113 Token**（较 v9 降 **10.2%**）/ **269.92 s**（较 v9 降 7.4%）；
  - **自建盲测 2 例**（无预置 TB，`--equiv-tb auto`，**非官方 hidden**）：**2/2 接受**，平均面积 **-4.80%**、平均延时 **-11.98%**（$W = +5.99$，较 v9 **+7.7%**），2 次 LLM 调用 / **7,463 Token** / **89.79 s**；
  - **全量 10 例**：**10/10 接受、10/10 全量真实调用 `deepseek-flash`（10 次调用，每例 1 次）、10/10 延时全部净降**，平均面积 **-7.04%**、平均延时 **-19.01%**、平均加权分 **$W = +9.22$**（较 v9 +8.0%），总 Token **33,576**（较 v9 降 **17.9%**）、总耗时 **359.71 s**（较 v9 降 8.4%）；
  - **逐题刷新**：`case4` `-16.76% / -5.83% (W=+10.13)`（Pass-2 `xsafe-dc2-bal-rw`）；`case5` `-11.30% / -2.15% (W=+6.29, 双降)`（`src-factor-enable` + `xsafe-gates-bal-mfs`）；`case6` `-8.98% / -18.74% (W=+10.11)`（Pass-2 `xsafe-level-aig`）；`case7` `-10.83% / -31.58% (W=+14.89, VERIFIED-INDUCT)`（`pipeline-enable-sink` + `kogge-stone-2op` + `xsafe-fraig-syn3-lut4`）；盲测 `hidden_sim_02` `-8.29% / -16.85% (W=+9.20)`；
  - **诚实披露**：本机最终台账全量端到端耗时 392.59 → 359.71 s（-8.4%），**未达到交接计划预期的 35–45% 提速目标**；`delay_ps` 为 ABC `stime -p` 静态时序估算（`INV_X1 / 10 fF / WireLoad="none"`），非布线签核 STA；盲测 2 例为自建非官方 hidden；`case3` 的 `+4.31%` 面积为加权 Pareto 取舍（可用 `--score-mode strict` 切换）。
- **冻结隔离原则**：历史台账 `experiments/results.csv`（demo 口径）、`experiments/results_sta.csv`（旧版 `full_sta`）、`results_sta_v7_final.csv`、`results_sta_v8_final.csv`、`results_sta_v9_final.csv` 及对应历史报告（`_v7/_v8/_v9/_full_sta`）全部只读冻结，严禁混拼。

```powershell
# 1. v10 终版全量 10 例一键验收（默认 full_sta + score-mode=weighted + 10/10 全量调 LLM，支持 --resume）
python scripts/run_v10_final.py --model deepseek-flash

# 2. v10 台账只读复算汇总（0 API）
python scripts/run_v10_final.py --summary-only

# 3. 单用例运行示例（支持 --score-mode weighted / strict 与可选 --ares-skip-llm）
python run_agent.py --baseline case/case4/rtl.v --model deepseek-flash --score-mode weighted --no-csv --exp-tag demo_case4

# 4. 0-Token 回归与冻结校验（不消耗 API）
python scripts/test_agent_mock.py; python scripts/test_equiv_v3.py; python scripts/verify_v6_core_report.py
```

## v9 历史终版：full_sta + 加权得分 + ABC9/4-LUT 协同与全量 LLM（只读归档）

项目全部主入口（`run_agent.py`、`llm_agent.py`、`run_demo.py`、`scripts/run_v9_final.py`）现已统一默认使用**完整 Yosys 面积**（含 `synth -flatten` / `memory` / `dfflibmap` 寄存器）与 **ABC Liberty 静态时序延时**（`ps`，`set_driving_cell INV_X1`、`set_load 10` fF、`WireLoad = "none"`），采用对齐课程公式（$S_{opt} = 0.5\cdot S_{area} + 0.3\cdot S_{delay} + 0.1\cdot S_{token} + 0.1\cdot S_{runtime}$）的加权得分判定模式与 **10/10 全用例必调 LLM 闭环**：

- **核心特性**：`--eval-mode full_sta`、`--score-mode weighted`（按 $W = 0.5\times(-\Delta A\%) + 0.3\times(-\Delta D\%)$ 综合判优，单项 `±15%` 护栏；可传 `--score-mode strict` 切回严格红线）、并行三前缀族（Sklansky / Kogge-Stone / Brent-Kung）、4 套 ABC9 + 4-LUT `mfs2` 协同配方、8 线程确定性并行预筛、`--ares-skip-llm` 默认关闭（确保全用例真实调用 LLM，配合加权 R1 早停与双向 Mini Cross-Layer Rescue 控制成本）；
- **v9 终版实测结果**（独立台账 [`experiments/results_sta_v9_final.csv`](experiments/results_sta_v9_final.csv)，终版报告 [`docs/reports/大作业最终方案报告_v9.md`](docs/reports/大作业最终方案报告_v9.md)）：
  - **公开 8 例**：**8/8（100%）接受且 8/8 延时全部净降**，平均完整面积 **-5.96%**（寄存器净降 **483.322 µm²**），平均 ABC 静态延时 **-21.01%**，平均加权分 **$W = +9.28$**（组合 `+10.14` / 时序 `+8.43`），9 次 LLM 调用 / **29,071 Token**（较 v8 降 15.5%）/ **291.54 s**；
  - **自建盲测 2 例**（无预置 TB，`--equiv-tb auto`，非官方 hidden）：**2/2 接受**，平均面积 **-4.83%**、平均延时 **-10.47%**（$W = +5.56$，较 v8 再涨 +8.8%），3 次 LLM 调用 / **11,834 Token** / **101.05 s**；
  - **全量 10 例**：**10/10 接受且 10/10 全量调用 LLM、10/10 延时全部净降**，平均面积 **-5.73%**、平均延时 **-18.90%**、平均加权分 **$W = +8.54$**（较旧版提升 +79.9%、较 v8 提升 +22.0%），总 Token **40,905**（较旧版降 11.4%、较 v8 降 5.6%）、总耗时 **392.59 s**（较旧版提速 1.36×）。
- **冻结隔离原则**：历史台账 `experiments/results.csv`（demo 口径）、`experiments/results_sta.csv`（旧版 `full_sta`）、`experiments/results_sta_v7_final.csv`、`experiments/results_sta_v8_final.csv` 及对应历史报告全部只读冻结，严禁混拼。

```powershell
# 1. v9 终版全量 10 例一键验收（默认 full_sta + score-mode=weighted + 10/10 全量调 LLM，支持 --resume）
python scripts/run_v9_final.py --model deepseek-flash

# 2. v9 台账只读复算汇总（0 API）
python scripts/run_v9_final.py --summary-only

# 3. 单用例运行示例（支持 --score-mode weighted / strict 与可选 --ares-skip-llm）
python run_agent.py --baseline case/case4/rtl.v --model deepseek-flash --score-mode weighted --no-csv --exp-tag demo_case4

# 4. 0-Token 回归与冻结校验（不消耗 API）
python scripts/test_agent_mock.py; python scripts/test_equiv_v3.py; python scripts/verify_v6_core_report.py
```

## v6_core 历史基线流水线（`--eval-mode demo` 只读归档）

当前 `main` 集成经证据拆件的 **`v6_core`** 终版：0-Token 本地跨层引擎打底（二态无污点直通、假污点消除、RTLIL 词级算术 v2、默认关闭 `xsafe-deepsyn`），叠加 `0.5:0.3` PPA 权重护栏、`yosys-abc` L1b FRAIG-SAT 组合无界证明（gold/opt 显式 `'x` 双守卫）、L2 分档 VCD 诊断与 `depth_fix` 关键路径提示。公开 8 例实测接受 7/8（平均面积 -12.96%、平均深度 -6.77%、总 Token 50,617、耗时 248.45s），自建无 TB 盲测 2/2；完整验收证据见 `experiments/v6_core/acceptance_report.md` 与 `experiments/v6_core/scoring_three_views.json`。

```bash
# 0-Token 本地复核（不调用真实模型；按需加 --no-csv）
python run_agent.py --all-cases --max-rounds 0 --local-mode full --exp-tag repro_v6_core_local

# 真实 API 复现（必须显式锁定模型，并使用新标签，避免污染正式台账）
python run_agent.py --all-cases --model deepseek-flash --exp-tag repro_v6_core_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --model deepseek-flash --exp-tag repro_v6_core_blind
```

可选消融开关（**均默认关闭**；复现 `v6_core` 主结果时不要添加）：

| 开关 | 所属入口 | 作用 |
| :--- | :--- | :--- |
| `--deep-local` | `run_agent.py` | 启用慢速 `xsafe-deepsyn` ABC 配方（默认关闭） |
| `--seq-portfolio` | `run_agent.py` | 启用 v6d-B2 时序 `hard_seq` 两路 Portfolio（默认关闭；组合 C/D 轻量 Portfolio 仍默认开启） |
| `--bonus-round` | `run_agent.py` | 启用 v6d-B2 动态 +1 奖励轮（默认关闭） |
| `--smt-bmc` | `equiv_agent.py` CLI | 启用可选 L1c-SMTBMC（bitwuzla，默认关闭） |

`llm_agent.py`（`run_demo.py` 默认入口）已同步 `enable_seq_portfolio=False`、`allow_bonus_round=False`。正式带 API 的运行前请确认 `.env` 凭据与 `--model deepseek-flash`；0-Token 回归可用 `python scripts/test_agent_mock.py`、`python scripts/test_equiv_v3.py`。

---

## 接入自定义模型

demo 默认通过 `claude` CLI 驱动。若想换用任意 OpenAI 兼容模型（DeepSeek、Qwen、本地 Ollama 等），仅需两步：

1. 编辑或创建 `.env`：
   ```bash
   LLM_BACKEND=custom
   LLM_BASE_URL=https://api.deepseek.com
   LLM_API_KEY=sk-xxxx
   LLM_MODEL=deepseek-flash
   ```
2. 在 `llm_agent.py` 的 `call_llm_custom()` 中填入网络请求（内置了免 `pip` 安装的标准库实现）：
   ```python
   def call_llm_custom(prompt: str, cfg: dict) -> str:
       import urllib.request, json
       req = urllib.request.Request(
           cfg["base"].rstrip("/") + "/chat/completions",
           data=json.dumps({
               "model": cfg["model"],
               "messages": [{"role": "user", "content": prompt}],
           }).encode("utf-8"),
           headers={"Authorization": f"Bearer {cfg['key']}", "Content-Type": "application/json"},
       )
       with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
           return json.load(resp)["choices"][0]["message"]["content"]
   ```

---

## 附录 A：手动部署指南（不使用 Agent）

如果不使用 Agent，请按以下步骤手动配置环境：

### 1. 安装基础工具链
在 Debian / Ubuntu 下运行：
```bash
sudo apt update
sudo apt install -y yosys iverilog python3 wget

# 验证安装
yosys -V && iverilog -V && python3 --version
```

### 2. 获取 Nangate45 开源标准单元库
```bash
mkdir -p ~/edatools && cd ~/edatools
wget https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/raw/master/flow/platforms/nangate45/lib/NangateOpenCellLibrary_typical.lib
```

### 3. 配置 `tools.env`
回到项目根目录，从模板复制并修改配置文件：
```bash
cp tools.env.example tools.env
```
编辑 `tools.env`，填入绝对路径：
```bash
YOSYS_BIN=/usr/bin/yosys
LIB_FILE=/home/<你的用户名>/edatools/NangateOpenCellLibrary_typical.lib
```

### 4. 验证工具链连通性
测试 Yosys 与工艺库能否正常工作：
```bash
YOSYS_BIN=$(sed -n 's/^YOSYS_BIN=//p' tools.env)
LIB_FILE=$(sed -n 's/^LIB_FILE=//p' tools.env)

"$YOSYS_BIN" -p "read_verilog -sv case/case1/rtl.v; \
                read_liberty -lib $LIB_FILE; \
                hierarchy -top barrel_shifter; proc; opt; techmap; opt; \
                abc -liberty $LIB_FILE; stat -liberty $LIB_FILE; ltp" 2>&1 \
  | grep -E "Chip area|Longest topological path"
```
若正常打印出 `Chip area` 与 `Longest topological path`，即可运行 `./run_demo.sh`。

---

## 附录 B：常见参数与环境变量

| 参数 / 变量 | 说明 | 默认值 |
|---|---|---|
| `--baseline <file>` | 基线 RTL 路径 | `case/case1/rtl.v` |
| `--top <name>` | 顶层模块名 | 自动探测 |
| `--outdir <dir>` | 产物输出路径 | `out/<case_name>` |
| `--equiv-tb <mode>` | 激励源：`file` (预置) / `llm` (LLM生成) / `auto` (自动伪随机) | `file` |
| `--no-equiv` | 跳过等价性检查（仅调试综合时使用） | 关闭 |
| `LLM_BACKEND` | 模型后端：`claude-cli` 或 `custom` | `claude-cli` |
