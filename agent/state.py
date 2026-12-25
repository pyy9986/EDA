"""Shared LangGraph state schema for the RTL optimization workflow."""

from __future__ import annotations

from typing import Any, TypedDict


class OptState(TypedDict, total=False):
    # ---- Static run configuration ----
    case_name: str
    baseline_path: str
    top: str
    outdir: str
    work_dir: str
    tb_file: str
    equiv_tb_mode: str          # "file" | "auto" | "llm" | "skip"
    env_file: str
    backend: str                # "" | "custom" | "claude-cli"
    model_name: str
    model_override: str
    exp_tag: str
    strategy: str
    max_rounds: int
    max_repairs: int
    patience: int
    max_total_tokens: int
    temperature: float
    llm_timeout: int
    eda_timeout: int
    mock_mode: str              # "" | "normal" | "syntax_repair" | "equiv_repair" | "degrade_rollback" | "depth_fix" | "portfolio"
    enable_portfolio: bool
    enable_seq_portfolio: bool  # opt-in hard_seq two-way portfolio; v6_core default False
    portfolio_used: bool
    portfolio_focus: str
    allow_bonus_round: bool     # opt-in +1 bonus round; v6_core default False
    preverified: bool
    enable_formal: bool
    formal_timeout: int
    local_mode: str             # "none" | "src" | "rtlil" | "abc" | "full"
    deep_local: bool            # opt-in slow ABC recipe (xsafe-deepsyn); default off
    ares_skip_llm: bool         # ARES zero-token saturation gate: skip R1 LLM when local already strong/saturated
    llm_samples: int            # Best-of-N LLM sampling count on init/refine (>=1, default 1)
    experience_db: str
    skill_mode: str             # "off" | "always" | "on_stall"
    seen_digests: list[str]
    post_abc_rescued: bool
    record_csv: bool
    eval_mode: str              # "full_sta" | "demo"
    score_mode: str             # "strict" | "weighted"
    constr_path: str
    csv_path: str

    # ---- Baseline profile ----
    baseline_rtl: str
    circuit_type: str           # "comb" | "seq"
    base_area: float
    base_seq_area: float
    base_depth: int
    base_delay_ps: float | None
    base_crit_path: str
    base_summary: str
    archetype_tags: list[str]
    archetype_reasons: dict[str, list[str]]
    archetype_summary: str
    structural_hints: list[str]

    # ---- Current iteration / repair working state ----
    round_idx: int              # 1-based optimization round
    repair_idx: int             # 0-based repair count within current round
    action_mode: str            # "init" | "repair" | "refine" | "depth_fix"
    last_prompt: str
    last_raw_response: str
    candidate_rtl: str
    candidate_path: str
    candidate_ok: bool
    should_repair: bool
    candidate_area: float
    candidate_seq_area: float
    candidate_depth: int
    candidate_delay_ps: float | None
    candidate_crit_path: str
    candidate_summary: str
    candidate_ltp_steps: list[str]
    candidate_equiv_evidence: str
    fail_stage: str             # "" | "extract" | "synthesis" | "equiv"
    last_error: str
    equiv_status: str           # "PASS" | "FAIL" | "ERROR" | "SKIP"
    equiv_log_path: str
    equiv_tb_source: str

    # ---- Best-so-far tracking ----
    best_rtl: str
    best_area: float
    best_seq_area: float
    best_depth: int
    best_delay_ps: float | None
    best_crit_path: str
    best_summary: str
    best_round: int             # 0 means baseline (no better candidate accepted)
    best_equiv: str             # "BASELINE" | "PASS" | "SKIP"
    best_equiv_evidence: str    # e.g. VERIFIED-SAT / VERIFIED-INDUCT / BOUNDED-k+SIM-AUTO
    accepted: bool
    no_improve_streak: int
    stall_score: float
    compact_best_rtl: str

    # ---- Pareto near-best cache (lower area, slightly above base timing/depth) ----
    near_best_rtl: str
    near_best_area: float
    near_best_depth: int
    near_best_delay_ps: float | None
    near_best_crit_path: str
    near_best_summary: str
    near_best_round: int
    near_best_ltp_steps: list[str]
    depth_fix_attempts: int

    # ---- Trajectory & cost metrics ----
    history: list[dict[str, Any]]
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    llm_calls: int
    start_time: float
    elapsed_sec: float
    stop_reason: str

    # ---- Final outputs ----
    final_rtl_path: str
    report_path: str
    report_text: str
