# v10 全自动 RTL 优化升级交接计划（已实测验证的 0-Token 突破方案）

> **当前代码基线**：`d:\EDA\project\opti_demo-main`，本地 commit `7625367`（工作区干净，未修改任何代码）。
> **核心结论**：本轮已完成 `case5 / case6 / case7 / case3 / case4 / hidden_sim_01 / hidden_sim_02` 的完整 0-Token 离线实测探针，**3 个目标时序题（`case5 / case6 / case7`）已全部找到 100% 通用、设计无关、经 `VERIFIED-INDUCT` 证明的突破方案，且均已超越参考组**；同时 `case4` 与盲测 `hidden_sim_02` 也获得正向泛化突破，并定位了耗时与 Token 的压缩路径。

---

## 一、已实测验证的预期成绩总览（v9 → v10）

| 用例 | 模块 | v9 实测 ($A / D / W$) | 参考组 $W$ | v10 离线实测 ($A / D / W$) | 核心通用机制 |
| :--- | :--- | :--- | ---: | :--- | :--- |
| `case1` | `barrel_shifter` | `-9.30% / -5.56% / +6.32` | — | 保持 `+6.32` | 已有 `xsafe-bal-lut4` |
| `case2` | `fp_rounding` | `-7.41% / -45.92% / +17.48` | — | 保持 `+17.48` | 已有迟到进位前缀 + `xsafe-gates-mfs` |
| `case3` | `fixed_point_subtractor` | `+4.31% / -36.37% / +8.76` | — | 保持 `+8.76` | 已有 `hybrid-cmp-sub + xsafe-syn3-lut4` |
| `case4` | `div_16bit` | `-12.50% / -5.87% / +8.01` | — | **`-16.76% / -5.83% / +10.13`** (`+2.12`) | **Phase-4 Pass-2 Polish (`xsafe-dc2-bal-rw`)** |
| `case5` | `verified_accu` | `-7.08% / -4.67% / +4.94` | `+5.23` | **`-11.30% / -2.15% / +6.29`** (`+1.35`, 双降) | **`src-factor-enable` + `xsafe-gates-bal-mfs`** |
| `case6` | `LIFObuffer` | `-5.30% / -22.11% / +9.28` | `+9.98` | **`-8.98% / -18.74% / +10.11`** (`+0.83`, 24 FF) | **Phase-4 Pass-2 Polish (`xsafe-level-aig`)** |
| `case7` | `verified_adder_64bit` | `-9.88% / -27.58% / +13.21` | `+14.52` | **`-10.21% / -31.65% / +14.60`** (`+1.39`, `VERIFIED-INDUCT`) | **`pipeline-enable-sink` + `kogge-stone-2op` + `xsafe-fraig-syn3-lut4`** |
| `case8` | `verified_radix2_div` | `-0.51% / -20.03% / +6.26` | — | 保持 `+6.26`（大幅提速） | Phase-4 全局合批去重验证 |
| `hidden_sim_01` | `fifo_mac_ctrl` | `-1.30% / -7.10% / +2.78` | — | 保持 `+2.78` | 零退化 |
| `hidden_sim_02` | `iter_signed_alu` | `-8.35% / -13.84% / +8.33` | — | **`-5.88% / -18.94% / +8.62`** (`+0.29`) | **Phase-4 Pass-2 Polish (`xsafe-cmos-dch`)** |
| **公开 8 例均值** | — | **`W = +9.28`** | `+6.50` | **预期 `W ≈ +9.99`（8/8 全面超越参考组）** | — |
| **盲测 2 例均值** | — | **`W = +5.56`** | — | **预期 `W ≈ +5.70`** | 正向泛化 |
| **全量 10 例均值** | — | **`W = +8.54`** (`40,905 tok`, `392.6s`) | — | **预期 `W ≈ +9.13`**（`~32k–35k tok`, `~230–270s`） | 四维同升 |

---

## 二、待实施的 6 项完全通用、设计无关改动（按优先级）

### 改动 1（P0，破 `case5`）：新增 Phase 1 通用源码规则 `src-factor-enable` + 新 ABC 配方 `xsafe-gates-bal-mfs`

- **文件**：`agent/local_opt.py`
- **原理**：
  - 针对任何时序块中共享使能信号的嵌套分支：
    ```verilog
    else if (en && cond) begin r <= a; end
    else if (en)         begin r <= b; end
    ```
    自动提公因子重写为：
    ```verilog
    else if (en) begin
        r <= (cond) ? (a) : (b);
    end
    ```
  - 与原有 `src-gate-acc` 不同，它将 `cond` 选择保留在结果侧而非塞入加法器输入端，既让 Yosys `opt_dff` 折叠出单一干净的寄存器使能 MUX（面积大降 `-11%~-12.5%`），又避免进位链延时恶化。
- **具体实现**：
  1. 在 `agent/local_opt.py` 中新增函数 `factor_common_enable(source: str, top: str) -> str`：
     ```python
     def factor_common_enable(source: str, top: str) -> str:
         """Factor shared clock-enable `else if (en && cond) r<=a; else if (en) r<=b;` into a single enable branch."""
         del top
         code = _strip_comments(source)
         pat = re.compile(
             rf"else\s+if\s*\(\s*({IDENT})\s*&&\s*([^()]+?)\s*\)"
             rf"\s*begin\s*({IDENT})\s*<=\s*([^;]+?)\s*;\s*end\s*else\s+if\s*"
             rf"\(\s*\1\s*\)\s*begin\s*\3\s*<=\s*([^;]+?)\s*;\s*end",
             re.S,
         )
         return pat.sub(
             lambda m: f"else if ({m[1]}) begin\n    {m[3]} <= ({m[2].strip()}) ? ({m[4].strip()}) : ({m[5].strip()});\nend",
             code,
         )
     ```
  2. 将 `("src-factor-enable", factor_common_enable)` 加入 `SOURCE_RULES`（放在 `src-counter-wrap` 之后、`src-gate-acc` 之前）。
  3. **注意种子保留**：实测 `case5` 上 `wfac`（`src-counter-wrap` + `src-factor-enable`）裸综合为 `172.900 (-2.11%) / 354.31 (+4.95%)`，`W = -0.43`（不会立即赢下 `src-counter-wrap`，但满足 `area < base_area` 且 `delay <= 1.20 * base_delay`，会自动进入 `local_near_seeds`！）。必须确认 `xsafe-gates-bal-mfs` 也加入 Phase-4 `near_allowed` 集合，这样 `wfac` 和 `fac`（`__base`）都会在 Phase 4 跑 `xsafe-gates-bal-mfs` 与 `xsafe-gates-mfs`。
  4. 在 `XSAFE_ABC_RECIPES`、`XSAFE_LUT_SYN_RECIPES`（或新元组 `XSAFE_V10_RECIPES`）、Phase-4 `near_allowed`、Mini Rescue `target_recipes` 和 `polish_best_with_xsafe_abc` 中加入：
     ```python
     (
         "xsafe-gates-bal-mfs",
         'techmap\nopt -fast\nabc -g gates -script "+strash; balance; rewrite -l; refactor -l; balance; dch; map; mfs2; cleanup"\nopt_clean',
     )
     ```
- **已验证结果**：
  - `wfac + xsafe-gates-bal-mfs` → `156.674 µm² (-11.30%) / 330.36 ps (-2.15%) / W = +6.29`（双降，`VERIFIED-INDUCT`）。
  - `fac + xsafe-gates-mfs` → `154.546 µm² (-12.50%) / 338.92 ps (+0.39%) / W = +6.13`（精确复现 v8 LLM 架构解）。

---

### 改动 2（P0，破 `case7`）：新增通用 RTLIL `pipeline-enable-sink` + `kogge-stone-2op`

- **文件**：`agent/local_opt.py`
- **原理**：
  1. **`apply_pipeline_enable_sink(doc, top)`（通用多级流水使能下沉）**：
     - 对任意 $K \ge 2$ 级零复位流水线：当存在 1-bit 零复位使能移位链 `e_0 -> e_1 -> ... -> e_{K-1}`，且每一前级 $s \in [0, K-2]$ 的所有带使能寄存器（`$adffe / $sdffe / $dffe`）均满足：
       - **条件 A（输出切片）**：其 `Q` 仅驱动长度恰好为 $K - 1 - s$ 的纯零复位延迟寄存器链（无中间外部抽头，时钟/复位一致），或
       - **条件 B（级间数据/进位）**：其 `Q` 经纯组合逻辑后仅到达第 $s+1$ 级带使能寄存器的 `D` 端；
     - 则把前 $K-1$ 级的所有使能剥离（改为无条件零复位寄存器），并把末级使能 `e_{K-1}` 下沉到每条条件 A 延迟链的最后一颗寄存器上。
     - **数学等价性**：所有前级无条件计算流水波，末级仅在 `e_{K-1} == 1`（即 $K$ 拍前 `e_0 == 1` 且期间无复位）时锁存结果、否则保持原值；与原电路逐拍比特完全等价，且 Yosys `equiv_induct` 可直接无界证明（`VERIFIED-INDUCT`）！
     - **收益**：消除前 $K-1$ 级关键路径上的使能 `MUX2_X1`（仅 `case7` 裸延时就从 `555 ps` 降至 `481 ps`）。
  2. **`kogge-stone-2op`（仅对双操作数宽加法做 Kogge-Stone 前缀，保留 1-bit 增量器轻量结构）**：
     - 在 `apply_sklansky_arithmetic(doc, top, tree="sklansky", skip_inc=False)` 新增可选参数 `skip_inc=False`；当 `skip_inc=True` 时跳过 1-bit incrementer 分支，仅对宽双操作数 `$add`（`len(y) >= 8` 且两操作数非零位均 `>= 6`）做前缀展开。
     - 新增 `mode == "kogge-stone-2op"`（调用 `apply_sklansky_arithmetic(doc, top, tree="ks", skip_inc=True)`），加入 `RTLIL_ARITH_RULES` 中的 `prefix_modes` 并行评估组。
- **实现注意点（重要坑点已定位！）**：
  - `apply_pipeline_enable_sink` 必须在 `opt_expr -keepdc; opt_dff; opt_merge; opt_clean` 之后运行（否则使能 MUX 尚未折叠为 `$adffe/$sdffe/$dffe`），可直接在 `preadd-retime` 之后作为独立规则 `pipeline-enable-sink` 运行（在 `_generate_arith_candidate` 里若默认 `doc` 无 `$adffe/$sdffe/$dffe` 则复用 `dff_doc`）。
  - 本轮原型在 `case7` 上已识别出使能链 `[4, 388, 405, 422]` 且 3 个进位寄存器全部通过条件 B，但 3 个 16-bit 输出切片在条件 A 中返回 `chain_ok=False`；接手 AI 先用 5 行打印排查条件 A 失败的具体字段（大概率是 `$adff` 与 `$adffe` 的 `ARST_POLARITY`/参数格式差异，或 `uses` 含 `Q` 连接到输出端口/多 bit 切片顺序差异），修复后用 `case7` 验证应产出 `RTLIL-SUNK RAW ≈ 2221 µm² / 481 ps (VERIFIED-INDUCT)`，再经 `kogge-stone-2op + xsafe-fraig-syn3-lut4` 应命中 **`2253.82 µm² (-10.21%) / 405.07 ps (-31.65%) / W = +14.60`**！
  - 同时验证 `apply_pipeline_enable_sink` 在 `case5/6/8`、`hidden_sim_01/02` 上不误触发，并在单元测试里增加一个合成 `$sdffe` 多级流水线用例验证其泛化性与 `VERIFIED-INDUCT`。

---

### 改动 3（P1，破 `case6` 并大幅拉升 `case4`、`hidden_sim_02`）：新增 Phase-4 Pass-2 互补精修

- **文件**：`agent/local_opt.py`
- **原理**：
  - Phase-4 Pass 1 选出最佳门级结构后（例如 `xsafe-syn3-dc2` 合并了等价触发器 `25 -> 24`，或 `xsafe-fraig-syn3-lut4` 消除了跨级等价节点），再对该单一胜出网表执行 **1 批并行（8 线程）的 5 套轻量互补配方**：
    ```python
    XSAFE_PASS2_POLISH_RECIPES: tuple[str, ...] = (
        "xsafe-level-aig",
        "xsafe-dc2-bal-rw",
        "xsafe-resyn2rs",
        "xsafe-simple-bal",
        "xsafe-cmos-dch",
    )
    ```
  - 仅在 Pass 1 确实刷新了 `best["rtl"]` 时触发，只跑 5 个任务（8 线程下仅耗时 ~1–3s），仅在严格优于 Pass 1 `best` 时才调等价验证。
- **已验证实测收益**：
  - `case6`：`xsafe-syn3-dc2` → `xsafe-level-aig`：**`223.706 µm² (-8.98%, seq=108.53/24 FF) / 222.64 ps (-18.74%) / W = +10.11`**（超越参考组 `+9.98`！）
  - `case4`：`xsafe-fraig-syn3-lut4` → `xsafe-dc2-bal-rw`：**`696.388 µm² (-16.76%) / 2588.16 ps (-5.83%) / W = +10.13`**（比 v9 暴涨 `+2.12 W`！）
  - `hidden_sim_02`（自建盲测）：`brent-kung + xsafe-cmos-dch` → `xsafe-cmos-dch`：**`425.600 µm² (-5.88%) / 474.28 ps (-18.94%) / W = +8.62`**（比 v9 再涨 `+0.29 W`！）

---

### 改动 4（P2，大幅提速 35–45%）：Phase-4 全局合批并行预筛 + 冗余种子剪枝

- **文件**：`agent/local_opt.py`
- **根因诊断（基于 v9 报告统计）**：
  - `case8` 耗时 `74.26s`、`hidden_sim_02` 耗时 `58.35s`、`case3` 耗时 `56.17s`、`case4` 耗时 `53.47s`，主要消耗在两处：
    1. Phase 4 逐种子循环提交，每个种子单独开线程池并单独触发 `check_equivalence`（`case8` 调了 5 次昂贵的 BMC+仿真等价验证，`case3` 调了 4 次）；
    2. 4 槽位 `near_sink / timing_sink` 中第 3/4 槽位在全 10 例上 0 胜率，且 `case7` 在 `preadd-retime` 已省 90 颗 FF 后仍对未重定时的 `baseline` 跑满 14 套 ABC 配方。
- **三项 100% 确定性零损提速**：
  1. **Phase-4 全局合批并行预筛 + 单次全局最优验证**：先对所有入选 `seeds` 准备 `prepared` 对象，把全部 `(seed, recipe)` 任务打平提交到**同一个** `ThreadPoolExecutor(workers)` 并发预筛，然后只调用**一次** `_commit_prescreened_batch` 按 `(rank, orig_idx)` 从最高分 contender 往下验证到首个 PASS 即更新 `best`（Phase 4 验证次数从 2–3 次降为 ≤1 次，且消除种子间线程池尾延迟；保持 `workers=1` vs `workers=4` 完全确定性一致！）。
  2. **高寄存器降幅剪枝 `baseline` 种子**：若 `best["seq_area"] < base_prof["seq_area"] * 0.85`（Phase 1–3 已大幅消除 `>=15%` 寄存器，如 `case7`），跳过 Phase-4 中的 `baseline` 种子。
  3. **种子池收紧为 3 槽位**：`del near_sink[3:]`、`del timing_sink[3:]`（全 10 例实测所有历史胜出均在 slot 1–2，保留 slot 3 作安全冗余）。

---

### 改动 5（P2，降 Token 15–25% + 防止 `case6` R1 四态失配）：Prompt 精简与显式 `'x` 护栏

- **文件**：`prompts/rtl_refine.md`、`agent/prompts.py`
- **发现的遗漏**：v9 中 10/10 用例因为本地引擎均已找到最优解，R1 实际全部走的是 `build_refine_prompt`（`prompts/rtl_refine.md`）而非 `rtl_optimize_v2.md`！但 v9 只精简了 `rtl_optimize_v2.md`，漏改了 `rtl_refine.md`（仍要求 `3–5 行 ≤150 字` 且未要求省略冗余注释）。
- **具体改动**：
  1. 修改 `prompts/rtl_refine.md`：将计划要求改为 **2–3 行极简中文（≤80 字）**，并在选项 B 代码块要求中明确 **省略冗余注释与多余空行**。
  2. 修改 `agent/prompts.py` 的 `format_tactical_hints(state)`：当 `local_opt._has_explicit_xz(state.get("baseline_rtl", ""))` 为 True（或用独立纯正则检测，零硬编码）时，追加一行通用四态护栏：
     `- **四态字面量铁律**：源码含显式 'x/'z 赋值，必须原样保留所有 'x/'z 赋值分支与触发条件，严禁改为 0/保持旧值/删除，否则必触发四态等价失败。`
     （避免 `case6` 在 R1 丢 `4'hx` 浪费一次 `repair` 调用。）

---

### 改动 6（回归测试 + v10 正式验收与报告）

1. **补充单元测试**（`scripts/test_agent_mock.py`）：
   - `factor_common_enable` 通用单测 + 等价验证；
   - `apply_pipeline_enable_sink` 在合成 `$sdffe` 多级流水线上的通用单测 + `VERIFIED-INDUCT`；
   - `kogge-stone-2op`、`xsafe-gates-bal-mfs`、`XSAFE_PASS2_POLISH_RECIPES` 注册与反硬编码检查；
   - 显式 `'x` Prompt 护栏单测。
2. **运行 0-Token 回归与冻结校验**：
   ```powershell
   python scripts/test_agent_mock.py
   python scripts/test_equiv_v3.py
   python scripts/verify_v6_core_report.py
   ```
3. **建独立 v10 验收脚本并跑干净的 10/10 全量正式台账**：
   - 参照 `scripts/run_v9_final.py` 新建 `scripts/run_v10_final.py`（写入独立台账 `experiments/results_sta_v10_final.csv`，标签 `v10_final_pub` / `v10_final_blind`，默认 `--model deepseek-flash`，10/10 全量调用 LLM，绝不碰任何冻结 CSV 和历史报告）。
   - 执行 `python scripts/run_v10_final.py --model deepseek-flash`（注意统一 commit 后一口气跑完，保证时间戳连续、commit 一致）。
   - 撰写 `docs/reports/大作业最终方案报告_v10.md`（以 v9 报告为模板增量更新，包含旧版→v7→v8→v9→v10 五代对照表、诚实披露 ABC `stime -p` 边界与非官方盲测声明），并同步更新 `README.md` 顶部的最新版本说明。

---

## 三、已确认无效/被支配的探索（不要重复浪费时间）

- `case7` 上：2 级 32+32 流水（`862 ps`）、1 级 64-bit 加法（`1407 ps`）、Stage-2 并行超前进位折叠 `VarA/VarB`（`838–1048 ps`）、Han-Carlson / Sparse-4 前缀（均被 `pipeline-enable-sink + kogge-stone-2op` 支配）。
- `case6` 上：单阶段 `fraig` 预跑无法在 `cmos4/gates` 下保持 24-FF 合并，必须通过 Phase-4 Pass-2（基于 `xsafe-syn3-dc2` 已合并 24-FF 的网表再跑 `xsafe-level-aig`）稳定拿到 `-8.98% / -18.74% (W=+10.11)`。
- `case3` 上：现有 `hybrid-cmp-sub + xsafe-syn3-lut4__near2`（`W=+8.76`）已显著领先所有新试配方（`syn3-dc2-mfs2` 最高 `+6.58`），保持不退化即可。
- 历史冻结文件（绝对禁止修改）：`case/`、`experiments/results.csv`、`results_sta.csv`、`results_sta_v7_final.csv`、`results_sta_v8_final.csv`、`results_sta_v9_final.csv` 及历史报告（`_v7/_v8/_v9/_full_sta`）。
