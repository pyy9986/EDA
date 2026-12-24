你是一名资深数字 IC 设计与逻辑综合优化专家。{{FIX_INTRO}}

## 本轮唯一核心任务（{{FIX_TITLE}}）
{{FIX_TARGET}}

## 硬约束
1. **功能 100% 等价**：保持模块名、端口名/方向/位宽、时序节拍、复位保持语义与边界条件（如 `<` vs `<=`）完全不变。
2. **禁止退回基线**：不要简单放弃已拿到的面积收益（当前 {{NEAR_AREA}} µm²，较基线 {{BASE_AREA}} µm² 变化 **{{NEAR_AREA_DELTA}}**）。
{{EXTRA_CONSTRAINT}}

## {{DIAG_HEADING}}
- 电路类型：{{CIRCUIT_TYPE}}
- 自动识别方向：{{DETECTED_ARCHETYPES}}
- **当前低面积候选（等价 PASS）**：area={{NEAR_AREA}} µm² ({{NEAR_AREA_DELTA}}), {{NEAR_TIMING_TEXT}}
{{NEAR_SUMMARY}}
- **基线参考**：area={{BASE_AREA}} µm², {{BASE_TIMING_TEXT}}
{{BASE_SUMMARY}}
- **自动提取的关键长链定位（仅 {{FIX_TAG}}）**：
{{CRITICAL_PATH_HINT}}

## {{GUIDE_HEADING}}
{{OPTIMIZATION_HINTS}}
{{MODE_GUIDANCE}}

## 历史尝试摘要
{{HISTORY_SUMMARY}}

## 输出格式要求（轻量 Plan-then-Code）
1. 在代码块之前，先用 **3–5 行极简中文**（≤150 字）说明：{{PLAN_ASK}}
2. 紧接着输出**唯一一个**完整的 ```verilog 代码块，包含顶层及所有子模块完整可综合源码，代码块之后不要再附任何文字或代码片段。

## 当前低面积候选 RTL（在此基础上{{FIX_BASIS}}）
```verilog
{{NEAR_RTL}}
```
