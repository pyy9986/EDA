# 全项目完整 Yosys 面积与时序（STA）规范

> **状态**：全项目统一执行标准（所有主入口 `run_agent.py`、`llm_agent.py`、`run_demo.py` 默认遵守）。  
> **用途**：对齐课程最终验收要求，替代旧 Demo 的简化口径（缺 `dfflibmap` / 仅 `ltp`）。历史 `experiments/results.csv`（230 行）只读冻结，新口径统一写入 `experiments/results_sta.csv`。

---

## 1. 背景与课程补充要求

课程最新通知明确指出：

1. GitHub 上游 `alex00153/opti_demo` 主要用于演示 API 修改设计与开源综合工具调用；
2. 原 Demo 脚本中**没有明确的 STA 指令，也没有统计寄存器面积**（未运行 `memory` / `dfflibmap -liberty`）；
3. 学生需自行查阅 Yosys 教程补齐完整综合与静态时序流程；**最终验收将使用 Yosys 做完整的面积（含寄存器）和时序（STA）测评**。

实测对比证明：在历史简化口径下表现良好的 `v6_core_pub`（7/8 接受、平均面积 `-12.96%`、平均 `ltp` `-6.77%`），直接放到完整 Yosys 面积 + STA 口径下会出现严重失配（详见第 3 节）。因此整个项目统一升级为完整 Yosys 面积 + Liberty STA 标准主流程。

---

## 2. 全项目标准 Yosys 完整评测口径

### 2.1 统一命令

已在本机 Windows 11 环境（`Yosys 0.71+211`、`yosys-abc 1.01`、`NangateOpenCellLibrary_typical.lib`，无需 WSL / OpenSTA）验证 **10/10 用例（8 公开 + 2 自建盲测）全部 `rc=0`、`n_part=1`、无未映射触发器/存储**：

```tcl
read_verilog -sv <rtl>;
read_liberty -lib <lib>;
synth -top <top> -flatten;
dfflibmap -liberty <lib>;
abc -liberty <lib> -constr <constr>;
opt_clean;
stat -liberty <lib>
```

- **统一约束文件**：`experiments/abc_delay/constraints.constr`（所有用例、基线、优化版固定同一份）：
  ```text
  set_driving_cell INV_X1
  set_load 10
  ```
  其中 `set_load` 单位为 `fF`，库为 Nangate45 typical corner，`WireLoad = "none"`。
- **为什么将 `dfflibmap` 放在 `abc` 之前**：
  - `synth -top <top> -flatten` 自动完成 `proc; flatten; opt; fsm; wreduce; peepopt; alumacc; share; memory; techmap`；
  - `dfflibmap -liberty` 先将所有带使能/同步复位的触发器映射为标准单元 `DFF_X1/DFFR_X1/DFFS_X1/...` + 组合控制逻辑，彻底消灭 `Area for cell type $_DFF_* is unknown!` 与 `$memrd/$memwr` 漏算；
  - 随后进入 `abc -liberty -constr` 时，Yosys 不再按使能/复位域把时序电路切成 2–9 个子网表，而是天然合并为 **`n_part = 1`（唯一整片组合路径 `Delay = xxx ps`）**，且同步执行 `buffer; upsize; dnsize; stime -p`。
- **可选参考指标**：仍可运行 `ltp` 仅作逻辑级数参考，**禁止用 `ltp` 乘系数换算 `ps`，也禁止将 `ltp` 当作时序接受红线替代 `ps`**。

### 2.2 证据边界声明

- 上述 `ps` 数值为 **Yosys/ABC 内置 Liberty 静态时序估算**（Nangate45 typical corner、`WireLoad = "none"`、`INV_X1` 驱动、`10 fF` 负载）；
- 不包含布局布线互连 RC 寄生、串扰、OCV/PVT 多角、时钟树偏斜及 DFF `clk-to-Q`/setup/hold 签核；
- 报告中必须如实标注为 **“ABC 静态时序估算”**，不得冒充芯片实测或商业 STA 签核。

---

## 3. 本机实测诊断基线（历史产物在完整口径下的表现）

> 以下数据由本机 `synth -top <top> -flatten; dfflibmap -liberty <lib>; abc -liberty <lib> -constr c.constr; opt_clean; stat -liberty <lib>` 只读实测获得（2026-12-24，16 秒完成全部 8 公开 + 2 盲测）。

### 3.1 公开 8 例（`case1`–`case8` vs `v6_core_pub`）

| 用例 | 模块 | 类型 | 分区数 | 完整面积 base → opt (µm²) | 面积变化 | 寄存器面积 (base, 占比) | 延时 base → opt (ps) | 延时变化 | 双达标 |
| :--- | :--- | :---: | :---: | :---: | ---: | :---: | :---: | ---: | :---: |
| case1 | `barrel_shifter` | comb | 1/1 | 45.752 → 45.752 | +0.00% | 0.00 (0.0%) | 203.07 → 203.07 | +0.00% | 否 |
| case2 | `fp_rounding` | comb | 1/1 | 114.912 → 114.912 | +0.00% | 0.00 (0.0%) | 771.32 → 771.32 | +0.00% | 否 |
| case3 | `fixed_point_subtractor` | comb | 1/1 | 493.962 → 394.478 | -20.14% | 0.00 (0.0%) | 1094.68 → 1638.66 | +49.69% | 否 |
| case4 | `div_16bit` | comb | 1/1 | 836.570 → 812.630 | -2.86% | 0.00 (0.0%) | 2748.42 → 2880.37 | +4.80% | 否 |
| case5 | `verified_accu` | seq | 1/1 | 176.624 → 167.846 | -4.97% | 69.16 (39.2%) | 337.61 → 454.21 | +34.54% | 否 |
| case6 | `LIFObuffer` | seq | 1/1 | 245.784 → 243.390 | -0.97% | 113.05 (46.0%) | 273.98 → 330.96 | +20.80% | 否 |
| case7 | `verified_adder_64bit` | seq | 1/1 | 2509.976 → 2679.152 | +6.74% | 1915.20 (76.3%) | 592.66 → 578.62 | -2.37% | 否 |
| case8 | `verified_radix2_div` | seq | 1/1 | 415.492 → 419.482 | +0.96% | 149.23 (35.9%) | 543.96 → 448.35 | -17.58% | 否 |

- **公开 8 例简单平均**：完整面积 **`-2.66%`**、真实延时 **`+11.24%`**，同时满足“面积降 + 延时不恶化”为 **`0/8`**。

### 3.2 自建无 TB 盲测 2 例（`hidden_sim_01/02` vs `v6_core_blind`，非官方 hidden）

| 盲测用例 | 模块 | 分区数 | 完整面积 base → opt (µm²) | 面积变化 | 寄存器面积 (base → opt) | 延时 base → opt (ps) | 延时变化 | 双达标 |
| :--- | :--- | :---: | :---: | ---: | :---: | :---: | ---: | :---: |
| `hidden_sim_01` | `fifo_mac_ctrl` | 1/1 | 693.462 → 752.780 | +8.55% | 287.28 → 287.28 | 869.13 → 1001.18 | +15.19% | 否 |
| `hidden_sim_02` | `iter_signed_alu` | 1/1 | 452.200 → 420.014 | -7.12% | 153.75 → 149.23 | 585.07 → 537.44 | -8.14% | **是** |

---

## 4. 全项目不可违背的工程红线

1. **台账严格隔离**：`experiments/results.csv`（230 行历史简化口径）永久只读冻结，不得改写或追加；全部完整口径实验统一写入独立文件 `experiments/results_sta.csv`。
2. **接受红线（默认严格不恶化物理延时）**：
   - `equiv == PASS`
   - `opt_area < base_area`（完整面积含组合 + 寄存器）
   - `opt_delay_ps <= base_delay_ps`（ABC Liberty 静态时序延时，不恶化）
   - 合法解之间的权衡遵循 0.5 面积 / 0.3 延时权重比（`area_drop_pct > 0.6 * delay_inc_pct`），且绝不放行 `opt_delay_ps > base_delay_ps`。
3. **100% 通用泛化、零硬编码**：`agent/` 下任何模块严禁出现 `case1`–`case8`、`hidden_sim_*` 或公开模块/信号名硬编码。
4. **等价证据诚实分级**：继续保持 `L0 → L1 → L2` 分层校验与 `VERIFIED-SAT / VERIFIED-INDUCT / BOUNDED-k+SIM / SIM-*` 标签，不得将仿真或有界 BMC 写成无界证明。
5. **环境与成本规范**：
   - Windows PowerShell 5.1（命令用 `;` 分隔，不用 `&&`/`||`）；
   - 所有 Yosys 调用通过 `tools.yosys_env()` 前置 `bin`/`lib`，并指定 `encoding="utf-8", errors="replace"`；
   - 真实 API 模型锁定 `deepseek-flash`，先跑通 0-Token 本地体检与回归，再跑真实 API。

---

## 5. 标准命名与回归门槛

- 标准评测模式：`eval_mode = "full_sta"`（全部主入口默认开启；`--eval-mode demo` 仅作历史兼容与旧 Mock 回归）
- 标准策略名：`langgraph_sta`
- 标准默认实验标签：`sta_main`
- 标准完整口径台账：`experiments/results_sta.csv`

回归与验收命令（PowerShell 5.1）：

```powershell
python scripts/verify_v6_core_report.py
python scripts/test_agent_mock.py
python scripts/test_equiv_v3.py
python run_agent.py --all-cases --max-rounds 0 --local-mode full --eval-mode full_sta --exp-tag local_sta_pub
python run_agent.py --baseline test/hidden_sim_01_fifo_mac.v --case-name hidden_sim_01 --equiv-tb auto --max-rounds 0 --local-mode full --eval-mode full_sta --exp-tag local_sta_blind
python run_agent.py --baseline test/hidden_sim_02_iter_alu.v --case-name hidden_sim_02 --equiv-tb auto --max-rounds 0 --local-mode full --eval-mode full_sta --exp-tag local_sta_blind
```
