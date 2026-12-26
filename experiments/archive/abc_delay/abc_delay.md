# ABC Liberty 静态时序延时估算实验报告（`v6_core_pub`）

> **性质说明**：本实验使用 Yosys 内置同套 `yosys-abc` 的 Liberty 静态时序命令（`stime -p`），为最新正式优化结果 `v6_core_pub`（公开 `case1`–`case8`）补充以 `ps` 为单位的组合路径延时估算。全程 **0 Token、不调用任何 LLM API、只读输入**，不修改 `experiments/results.csv`、`case/` 或 `out_agent/`。

## 1. 环境、工艺库与统一约束

| 项目 | 配置 |
| :--- | :--- |
| Yosys 版本 | `Yosys 0.71+211 (git sha1 bc7e35f27, Release, GNU /usr/bin/x86_64-w64-mingw32-g++ 15.2.1)` |
| ABC 工具 | 同套 `oss-cad-suite/bin/yosys-abc.exe`（UC Berkeley ABC 1.01） |
| Liberty 标准单元库 | `NangateOpenCellLibrary_typical.lib`（Nangate45 typical corner） |
| WireLoad 模型 | `none`（无互连线负载/布局布线寄生） |
| 统一约束文件 | `experiments/abc_delay/constraints.constr` |
| 驱动单元 / 输出负载 | `set_driving_cell INV_X1`；`set_load 10`（单位：fF） |
| 延时单位 | `ps`（皮秒） |
| 对比对象 | 基线 `case/caseN/rtl.v` vs 优化 `out_agent/v6_core_pub/caseN/optimized.v` |

约束文件内容：
```text
set_driving_cell INV_X1
set_load 10
```

## 2. 测量方法与公平可比性

### 2.1 主方法：既有正式映射网表的全电路后提取 ABC STA

为保证延时数据与正式台账 `experiments/results.csv`（`v6_core_pub`）中的面积/`ltp` **来自完全同一次逻辑综合映射**，采用两阶段冻结后提取流程：

1. **正式综合与冻结校验（与 `agent/eda.py::synthesize_and_profile` 完全一致）**：
   ```text
   read_verilog -sv <rtl>; read_liberty -lib <lib>;
   hierarchy -top <top>; proc; opt; techmap; opt;
   abc -liberty <lib>; stat -liberty <lib>; ltp;
   flatten; opt_clean; write_json <netlist.json>
   ```
   `stat -liberty` 与 `ltp` 在 `flatten` 之前记录，直接与 `experiments/results.csv` 逐例比对（**16/16 面积误差 < 1e-6，ltp 100% 一致**）。`flatten; opt_clean` 在 `abc -liberty` 映射冻结后执行，不改变已映射的任何 Liberty 标准单元。
2. **纯 `.gate` 全电路组合网表导出与统一约束 `stime -p`**：
   从展平 JSON 原样保留全部已映射 Liberty 标准单元（忽略 `$scopeinfo`），仅在真实寄存器/存储边界切开：
   - 寄存器/存储单元输出（`Q`、`$memrd.DATA` 等）作为组合网络时序起点（`.inputs`）；
   - 寄存器/存储单元**全部非时钟输入**（`D`/`E`/`EN`/`R`/`SRST` 及 `$memwr` 的 `ADDR`/`DATA`/`EN`、`$memrd.ADDR`，排除 `C`/`CLK`）作为组合网络时序终点（`.outputs`，仅保留由组合门驱动的 bit）。例如 `case8` 的同步复位端 `R` 由 1 个 `OR2_X1` 驱动，纳入终点后无任何漏门；`case5`/`case7` 的异步复位 `R` 直连 `rst_n` 主输入，自动不引入伪终点；
   - 对极少数接常量的输入引脚（仅 `case1` 基线的 7 处 `1'b0`），为每个常量引脚分配扇出为 1 的独立伪输入 `const_<val>_<idx>`，避免人工共享扇出；实测关键路径起点为 `ctrl[2]`，不受常量伪输入影响；
   - 调用 `yosys-abc.exe` 执行：`read_lib <lib>; read_constr constraints.constr; read_blif <comb.blif>; topo; stime -p`。
   - **一致性门禁**：全部 16/16 次运行均满足 `ABC Gates == JSON Liberty 门数` 且 `|ABC Area - 正式 Chip area| <= 0.015 µm²`（差异仅来自 ABC 显示两位小数四舍五入）。

### 2.2 为何不直接采用 Yosys `abc` pass 内联 `stime`

- **层级子模块问题（`case1`）**：不展平时，Yosys `abc` pass 只对 `mux2X1`（优化版另有 `_opt_mask0_cell`）单独运行，报告 `75.08 ps`（单级 mux 延时），并非整电路 3 级串联延时；若映射前 `flatten`，面积会变为 `45.752 µm²`（偏离正式值 `44.688 µm²`）。
- **时序分区切分问题（`case5`–`case8`）**：Yosys `abc` pass 会按 `(clk, en, arst, srst)` 使能/复位域把时序电路拆成 2–9 个独立子网表，导致跨使能域的真实单周期组合路径被切开（例如 `case8` 基线被拆成 `404.45 ps` 与 `223.13 ps`，实际完整组合路径为 `609.75 ps`；`case7` 基线 `650.37 ps` vs 实际 `711.69 ps`），且切口被错误施加 `10 fF` 外部负载（如 `case6` 基线 `502.57 ps` vs 实际 `469.00 ps`）。
- **纯组合单分区核对**：对于未拆分的 `case2`/`case3`/`case4`，本方法测得的 `ps` 延时与内联无 resize `stime -p` 逐小数完全一致（误差 `0.00 ps`）。

## 3. 主实验结果（既有正式映射网表，`v6_core_pub`）

| 用例 | 模块 | 类型 | 基线延时 (ps) | 优化延时 (ps) | 延时变化 | 基线面积/ltp 核对 | 优化面积/ltp 核对 | ABC 门数 (base/opt) | 关键路径变化趋势 | 备注 |
| :--- | :--- | :---: | ---: | ---: | ---: | :---: | :---: | :---: | :---: | :--- |
| case1 | `barrel_shifter` | comb | 212.56 | 210.20 | -1.11% | 44.688 / 3 | 40.964 / 3 | 24 / 31 | 降低 | 正式映射保留子模块后展平导出，3级路径完整统计；基线含7处常量输入(独立伪PI)；降低(改善) |
| case2 | `fp_rounding` | comb | 980.72 | 980.72 | +0.00% | 88.046 / 11 | 88.046 / 11 | 76 / 76 | 不变 | 回滚基线(去换行字节一致)，实测延时相同；不变 |
| case3 | `fixed_point_subtractor` | comb | 1213.73 | 2170.42 | +78.82% | 426.132 / 32 | 371.602 / 28 | 382 / 329 | 升高 | ltp 32→28但ps上升：面积映射引入OAI33_X1等复杂门与高扇出；升高(恶化) |
| case4 | `div_16bit` | comb | 3137.96 | 3622.93 | +15.45% | 794.010 / 61 | 715.008 / 59 | 707 / 622 | 升高 | ltp 61→59但ps上升：组合乘法/除法门级重构导致关键路径变慢；升高(恶化) |
| case5 | `verified_accu` | seq | 490.48 | 462.49 | -5.71% | 76.342 / 51 | 61.978 / 50 | 76 / 57 | 降低 | 时序组合数据通路，延时降低且面积/ltp同降；降低(改善) |
| case6 | `LIFObuffer` | seq | 469.00 | 374.92 | -20.06% | 111.986 / 16 | 58.254 / 15 | 113 / 62 | 降低 | 时序组合路径显著缩短；优化版stack_mem未展开($memrd/$memwr_v2)，仅覆盖已映射组合逻辑；降低(改善) |
| case7 | `verified_adder_64bit` | seq | 711.69 | 741.42 | +4.18% | 485.716 / 68 | 479.066 / 56 | 404 / 444 | 升高 | ltp 68→56但ps略升：高扇出/门延时权衡；升高(恶化) |
| case8 | `verified_radix2_div` | seq | 609.75 | 591.50 | -2.99% | 238.602 / 80 | 227.962 / 70 | 213 / 193 | 降低 | 含同步复位R端OR2_X1完整计入，延时小幅下降；降低(改善) |

### 3.1 汇总统计

| 统计范围 | 用例数 | 基线延时和 (ps) | 优化延时和 (ps) | 和值变化率 | 简单平均变化率 | 中位数变化率 | 几何平均变化率 | 降低 / 不变 / 升高 |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| 公开组合 (`case1`–`case4`) | 4 | 5544.97 | 6984.27 | +25.96% | +23.29% | +7.72% | +19.54% | 1 / 1 / 2 |
| 公开时序 (`case5`–`case8`) | 4 | 2280.92 | 2170.33 | -4.85% | -6.14% | -4.35% | -6.58% | 3 / 0 / 1 |
| **公开全部 (`case1`–`case8`)** | **8** | **7825.89** | **9154.60** | **+16.98%** | **+8.57%** | **-0.56%** | **+5.68%** | **4 / 1 / 3** |

> 统计说明：`简单平均变化率` 按逐例 `delay_delta_pct = (opt_delay_ps - base_delay_ps) / base_delay_ps * 100%` 等权平均，受极端项 `case3`（`+78.82%`）影响明显，故同时列出中位数与几何平均供稳健解读。全部 16/16 次运行面积与 `ltp` 均与 `experiments/results.csv` 的 `v6_core_pub` 记录严格一致。

## 4. 逐例关键路径与物理原因分析

| 用例 | 基线关键路径端点 | 优化关键路径端点 | 非 Liberty 单元（base） | 非 Liberty 单元（opt） |
| :--- | :--- | :--- | :--- | :--- |
| case1 | `ctrl[2] -> ins_01_out` | `ctrl[2] -> ins_00_out` | 无（纯组合） | 无（纯组合） |
| case2 | `rnd_mode_i[0] -> abs_rounded_o[20]` | `rnd_mode_i[0] -> abs_rounded_o[20]` | 无（纯组合） | 无（纯组合） |
| case3 | `b[1] -> c[31]` | `a[31] -> c[31]` | 无（纯组合） | 无（纯组合） |
| case4 | `B[2] -> odd[7]` | `B[1] -> odd[1]` | 无（纯组合） | 无（纯组合） |
| case5 | `data_in[1] -> 0_data_out_9_0[9]` | `count[0] -> 071[8]` | $_DFFE_PN0P_×12, $_DFF_PN0_×1 | $_DFFE_PN0P_×12, $_DFF_PN0_×1 |
| case6 | `SP[1] -> 3_stack_mem_2_3_0[3]` | `SP[0] -> memwr_ADDR` | $_DFFE_PP_×1, $_SDFFCE_PP0P_×22, $_SDFFCE_PP1P_×1 | $_DFFE_PP_×1, $_SDFFCE_PP0P_×6, $_SDFFCE_PP1P_×1, $memrd×1, $memwr_v2×5 |
| case7 | `a2_ff1[1] -> add_13.Y[16]` | `b4_ff3[1] -> 0442[16]` | $_DFFE_PN0P_×68, $_DFF_PN0_×292 | $_DFFE_PN0P_×68, $_DFF_PN0_×292 |
| case8 | `REMAINER[1] -> abc_1639_procmux_37_Y_0` | `REMAINER[1] -> 064[0]` | $_DFFE_PP_×8, $_SDFFCE_PP1P_×1, $_SDFFE_PP0P_×23, $_SDFF_PP0_×1 | $_DFFE_PP_×8, $_SDFFCE_PP1P_×1, $_SDFFE_PP0P_×22, $_SDFF_PP0_×2 |

- **`case1`（`barrel_shifter`，-1.11%）**：优化版用 `_opt_mask0_cell`（`a & ~s`）替代 7 个常零 `MUX2_X1`，面积由 `44.688` 降至 `40.964 µm²`，关键路径仍为 3 级 `MUX2_X1`，但由于 `ctrl[2]` 驱动扇出负载略有下降，延时从 `212.56` 微降至 `210.20 ps`。
- **`case2`（`fp_rounding`，+0.00%）**：`v6_core_pub` 对该例回滚基线，与原始 RTL 逐行去换行符后完全相同，实测延时均为 `980.72 ps`（`+0.00%`）。
- **`case3`（`fixed_point_subtractor`，+78.82%）**：尽管 `ltp` 从 32 降至 28、面积从 `426.132` 降至 `371.602 µm²`（`-12.80%`），但在面积导向无 resize 映射下，优化版引入多个 6 输入串联堆叠复杂门 `OAI33_X1`（单级延时 ~95–114 ps），且末端 `AOI221_X1` 驱动 `10 fF` 负载导致单级转换/延时激增，总延时升至 `2170.42 ps`。这是**典型的“`ltp` 级数下降不等于物理延时下降”**的实证。
- **`case4`（`div_16bit`，+15.45%）**：面积 `-9.95%`、`ltp` `61→59`，但组合除法逻辑经面积优化重构后，关键路径门级延时由 `3137.96` 升至 `3622.93 ps`。
- **`case5`（`verified_accu`，-5.71%）**：面积 `-18.82%`、`ltp` `51→50`，组合累加路径延时同步从 `490.48` 降至 `462.49 ps`。
- **`case6`（`LIFObuffer`，-20.06%）**：面积 `-47.98%`、`ltp` `16→15`，组合控制/地址路径从 `469.00` 降至 `374.92 ps`（降幅最大）。**边界说明**：优化版沿用正式综合流程时 `stack_mem` 仍保持为 `$memrd`/`$memwr_v2` 未映射为触发器与多路选择器，因此该数值仅反映已映射标准单元组合逻辑（如控制译码、写地址与 `sp_n`）。
- **`case7`（`verified_adder_64bit`，+4.18%）**：虽然 `ltp` 从 68 大幅降至 56（`-17.65%`），但关键路径单元类型与扇出负载权衡使组合延时由 `711.69` 略升至 `741.42 ps`。
- **`case8`（`verified_radix2_div`，-2.99%）**：完整纳入同步复位端 `R` 的 1 个 `OR2_X1` 后，ABC 门数与 Yosys Liberty 门数完全一致（`213` / `193`），组合路径延时从 `609.75` 降至 `591.50 ps`。

## 5. 独立敏感性对照：默认 `-constr` 时序驱动重映射（非同一网表）

> **重要声明**：下表使用映射前 `flatten` + 默认 `abc -liberty -constr`（内含 `buffer; upsize; dnsize; stime -p`），属于**时序驱动重映射**。重映射后各例的面积与 `ltp` **均已偏离正式台账**，因此本表**绝不可与正式面积/`ltp` 混拼**，仅用于交叉验证：即使允许 ABC 插入缓冲与调节单元驱动尺寸，各例延时相对变化方向是否一致。

命令模板：
```text
read_verilog -sv <rtl>; read_liberty -lib <lib>; hierarchy -top <top>; flatten; proc; opt; techmap; opt; abc -liberty <lib> -constr constraints.constr; stat -liberty <lib>; ltp
```

| 用例 | 分区数 (base/opt) | 基线 max 延时 (ps) | 优化 max 延时 (ps) | 延时变化 | 重映射面积 (base / opt µm²) | 重映射 ltp (base / opt) |
| :--- | :---: | ---: | ---: | ---: | :---: | :---: |
| case1 | 1 / 1 | 203.41 | 203.41 | +0.00% | 45.752 / 45.486 | 4 / 4 |
| case2 | 1 / 1 | 718.49 | 718.49 | +0.00% | 115.976 / 115.976 | 11 / 11 |
| case3 | 1 / 1 | 1030.93 | 1688.37 | +63.77% | 500.878 / 381.444 | 32 / 28 |
| case4 | 1 / 1 | 2641.86 | 2978.90 | +12.76% | 856.254 / 790.552 | 62 / 61 |
| case5 | 3 / 3 | 406.12 | 358.56 | -11.71% | 93.100 / 86.982 | 57 / 50 |
| case6 | 2 / 2 | 273.79 | 221.87 | -18.96% | 136.192 / 81.130 | 17 / 17 |
| case7 | 5 / 5 | 509.72 | 611.43 | +19.95% | 690.802 / 632.548 | 68 / 56 |
| case8 | 9 / 8 | 343.27 | 343.38 | +0.03% | 285.684 / 263.606 | 82 / 76 |

重映射对照 8 例简单平均变化率：`+8.23%`，中位数：`+0.02%`。与主方法对照可见，主要方向高度一致：`case3`/`case4`/`case7` 仍为延时升高，`case5`/`case6` 仍为延时降低，`case2` 为 `0.00%`；而 `case1` 在重映射下两版均变为 `203.41 ps`（`45.752` / `45.486 µm²`，与正式面积不符），`case8` 在多分区切分下近乎持平（`+0.03%`）。

## 6. 证据边界与局限

1. **非芯片实测 / 非完整 STA 签核**：结果基于 Nangate45 typical corner、`WireLoad = "none"`、理想输入驱动（`INV_X1`）与统一输出负载（`10 fF`），不包含布局布线互连 RC 寄生、串扰、片上变异（OCV）或 PVT 角分析。
2. **时序电路覆盖边界**：对 `case5`–`case8` 主要估算寄存器间/端口间的纯组合数据路径单元延时，不包含 DFF `clk-to-Q`、setup/hold、时钟树偏斜（skew）与不确定性（uncertainty）。
3. **`case6` 存储阵列边界**：优化版 `LIFObuffer` 沿用正式流程未对 `stack_mem` 做寄存器展开（保留 `$memrd`/`$memwr_v2`），其延时不含未映射存储阵列内部访问时间。
4. **禁止 `ltp` 换算**：本报告所有 `ps` 数值均直接解析自 `yosys-abc` 的 `stime -p` 原始日志，未使用 `ltp` 乘经验系数估算。
5. **可追溯文件**：
   - 测量脚本：`scripts/measure_abc_delay.py`
   - 约束文件：`experiments/abc_delay/constraints.constr`
   - 结构化汇总：`experiments/abc_delay/abc_delay.csv`
   - 原始 Yosys/ABC 日志与 BLIF：`experiments/abc_delay/logs/`（重映射参考日志在 `experiments/abc_delay/logs/remap/`）
