# winners/

由 `scripts/mine_history_sta.py` 在 `full_sta` 口径下生成，**只读历史 RTL**，未调用 LLM。

- `<case>/<candidate_id>.v`：严格双赢 WINNER（`equiv == PASS` 且 `opt_area < base_area` 且 `opt_delay_ps <= base_delay_ps`）。
- `near_miss/<case>/<candidate_id>.v`：near-miss Top3 中等价性 PASS 的候选（面积降幅 >= 阈值，但 `base_delay < opt_delay <= 1.05 * base_delay`，不属于严格 WINNER）。
- `index.csv`：上述 RTL 的来源、指标、等价证据与保存路径；完整 150 行见 `../mining_all.csv`。
- 与基线的 unified diff 见 `../work/diffs/<candidate_id>.diff`。

面积/延时均为 ABC Liberty/Yosys 在本机 Nangate45 typical 库下的静态估算，不是商业 STA 签核。
