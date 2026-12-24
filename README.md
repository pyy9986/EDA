# opti_demo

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

## 主流程评测口径：完整 Yosys 面积 + ABC Liberty STA（全项目统一默认）

项目全部主入口（`run_agent.py`、`llm_agent.py`、`run_demo.py`）现已统一默认使用完整 Yosys 面积（含 `synth -flatten` / `memory` / `dfflibmap` 寄存器）与 ABC Liberty 静态时序延时（`ps`，`set_driving_cell INV_X1`、`set_load 10` fF、`WireLoad = "none"`）进行评估与护栏判定；详见 `plan/full_sta_spec.md`。

- 新口径台账统一写入独立文件 **`experiments/results_sta.csv`**（历史简化口径台账 `experiments/results.csv` 230 行只读冻结，严禁混拼）；
- 默认 `--eval-mode full_sta`、`--strategy langgraph_sta`、`--exp-tag sta_main`；如需复现历史简化口径，可显式传 `--eval-mode demo`；
- 接受红线：`equiv == PASS && opt_area < base_area && opt_delay_ps <= base_delay_ps`。

```powershell
# 0-Token 标准完整 STA 本地验证（不调用真实模型，写入 experiments/results_sta.csv）
python run_agent.py --all-cases --max-rounds 0 --local-mode full --eval-mode full_sta --exp-tag local_sta_pub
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
