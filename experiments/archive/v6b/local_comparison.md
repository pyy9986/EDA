# v6b 形式化引擎升级对比报告（v6b_local_pub vs v6a_local_pub）

分支：`exp/v6b-abc-formal`（基于已验证的 `exp/v6a-local-rescue-fast` @ `9e6977d`）

| 用例 | v6a 面积 | v6a ltp | v6a 证据 | v6a 耗时(s) | v6b 面积 | v6b ltp | v6b 证据 | v6b 耗时(s) | 耗时变化(s) |
| :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- | ---: | ---: |
| case1 | 40.964 | 3 | VERIFIED-SAT | 9.59 | 40.964 | 3 | VERIFIED-SAT | 9.90 | +0.31 |
| case2 | 88.046 | 11 | BASELINE | 5.30 | 88.046 | 11 | BASELINE | 5.42 | +0.12 |
| case3 | 409.108 | 32 | VERIFIED-SAT | 10.50 | 409.108 | 32 | VERIFIED-SAT | 12.81 | +2.31 |
| case4 | 715.008 | 59 | SIM-TB | 58.43 | 715.008 | 59 | VERIFIED-SAT | 33.72 | -24.71 |
| case5 | 63.042 | 51 | VERIFIED-INDUCT | 12.05 | 63.042 | 51 | VERIFIED-INDUCT | 11.82 | -0.23 |
| case6 | 111.986 | 16 | BASELINE | 1.19 | 111.986 | 16 | BASELINE | 1.16 | -0.03 |
| case7 | 480.130 | 56 | VERIFIED-INDUCT | 12.66 | 480.130 | 56 | VERIFIED-INDUCT | 12.44 | -0.22 |
| case8 | 222.376 | 76 | VERIFIED-INDUCT | 26.35 | 222.376 | 76 | VERIFIED-INDUCT | 29.07 | +2.72 |

## 汇总

- 接受数：6/8 → 6/8
- 总 Token：0 → 0
- 总耗时（逐例 elapsed 累加）：136.07s → 116.34s（-19.73s，14.50%）

## case4（16 位除法器）重点
- 面积/深度不变：`715.008µm² @ ltp 59`（相对基线 `-9.95% / -3.28%`）。
- 等价证据：`SIM-TB` → `VERIFIED-SAT`；历史记录从 `(file)` 变为 `formal-abc-sat`（两次阶段新最优均走 L1b-ABC FRAIG-SAT）。
- 耗时：`58.43s` → `33.72s`（`-24.71s`，约 `-42.3%`）。
- F 组回归中，case4 合法优化版本的 `eda.check_equivalence` 总耗时 **0.75s**（PASS + VERIFIED-SAT + formal-abc-sat，`< 3s` 断言通过）。
- 对照旧路径：v6a 中同一 case4 的两次等价进程均落到 `SIM-TB`（形式化超时），v6b 首次即由 ABC UNSAT 数学无界证明接管。

## 形式化引擎改动摘要

- `equiv_agent.py::run_formal_equiv`（comb）：L1a `equiv_simple -short 10` 超时降为 `min(3, env_timeout)`；新增 L1b-ABC（`yosys-abc` Miter AIGER + `&get; &fraig; &put; sat -v`，硬超时 `min(6, env_timeout)`）；仅 ABC 不可用/未决时回落原 L1b-Yosys `miter+sat -verify`。
- L1b-ABC 以 gold 输出是否被 X/Z 污点到达为门槛：X 污染电路继续使用四态 Yosys SAT（保留 `-ignore_gold_x` 语义）；AIGER 路径使用纯二态 miter。原因：本机 Yosys 0.71 的 `-ignore_gold_x` 会产生 `$eqx` 四态单元，经 techmap/opt 后会被折叠成假常量 UNSAT（已实测会漏放 bug），因此不能直接用于 AIGER 证明。
- ABC 明确输出 `SATISFIABLE` 时立即用原 Yosys `sat -verify -show-inputs -show-outputs`（≤5s）提取反例表；提取失败也保留 `FAIL / formal-abc-sat` 结论，绝不放行。
- `formal-abc-sat` 在 `agent/eda.py::check_equivalence` 与 `equiv_agent.py` 报告映射中均归入 `VERIFIED-SAT`；非确定结论与超时绝不标 VERIFIED-SAT。
- L1c 可选 SMTBMC：新增 `--smt-bmc`（默认关闭，最小可控）。仅在原生 `sat -seq` 4s 超时且 `yosys-smtbmc`+`bitwuzla` 存在时触发；`dffunmap` 位于最后一次 `opt` 之后；`t=1` 复位与 gate 约束、`t>=2` 释放约束与原生完全一致（dump SMT2 验证 initial state 仅寄存器零初始化）。G 组自检：自等价 `BOUNDED-6 PASS`、bug `FAIL`（t=4）；与原生 D 组 `bmc_rare_sequence` 对照同为 t=5。

## 回归结果

- `python scripts/test_agent_mock.py`：**10/10 PASS**（日志 `experiments/v6b/logs/test_agent_mock.log`）。
- `python scripts/test_equiv_v3.py`：**A/B/C/D/E/F/G 全组 PASS**（日志 `experiments/v6b/logs/test_equiv_v3.log`）。
  - F 组正样本：case4 合法优化 PASS + VERIFIED-SAT + formal-abc-sat，0.75s（<3s）。
  - F 组负样本：`gt4` 的 `<` 改为 `<=` 单处边界错误 -> `formal-abc-sat` 直接 FAIL，零漏放。
  - A 组：8/8 正确等价 PASS（case1/4 走 formal-abc-sat，其余 formal-equiv_simple/formal-equiv_induct）。
  - B 组：8/8 注入 bug 全部 FAIL（case1/3/4 由 formal-abc-sat，case2 为 tainted 仍为 formal-sat，case5-8 为 L2/BMC）。
  - D 组：两个隐蔽时序 bug 仍由原生 `formal-bmc-6` 拦截，BOUNDED-6+SIM-AUTO 语义不变。
  - E 组：显式 `'x` 时序电路仍跳过 2 态 BMC 并正确 PASS；reset-gate 约束语义不变。

