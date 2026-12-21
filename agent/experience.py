"""Sanitized, confidence-aware cross-design experience store (JSON backed)."""

from __future__ import annotations

import json
import os
import re
from typing import Any


_ALLOWED_UPPER = {
    "RTL", "RTLIL", "ABC", "YOSYS", "MUX", "XOR", "XNOR", "FSM", "PPA", "LTP",
    "MSB", "LSB", "SIM", "SAT", "BMC", "CLA", "AIG", "DUT", "DC", "PP",
}


def _contains_sensitive(text: str) -> bool:
    """Reject concrete identifiers, constants, line refs and raw failure fragments."""
    value = str(text or "")
    if not value.strip():
        return True
    if re.search(r"0x[0-9a-f]+|\b\d+'[bdh][0-9a-fx_]+\b", value, re.I):
        return True
    if "`" in value or "```" in value:
        return True
    if re.search(r"\.v:\d+|\bL?\d+:\d+\b|\bline\s+\d+\b", value, re.I):
        return True
    if re.search(r"结论|FAIL|ERROR|反例|首次差异|truncated|Traceback|gold=|opt=", value, re.I):
        return True
    # CamelCase and snake_case are treated as proprietary signal identifiers.
    if re.search(r"\b[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*\b", value):
        return True
    if re.search(r"\b[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*\b", value):
        return True
    if re.search(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b", value):
        return True
    upper_tokens = re.findall(r"\b[A-Z][A-Z0-9]{1,}\b", value)
    if any(tok not in _ALLOWED_UPPER for tok in upper_tokens):
        return True
    return False


def _clean_entry(entry: dict[str, Any], kind: str) -> bool:
    field = "strategy" if kind == "skill" else "lesson"
    text = str(entry.get(field, ""))
    limit = 60 if kind == "skill" else 50
    if len(text) > limit:
        return False
    if _contains_sensitive(text):
        return False
    if "pattern" in entry and _contains_sensitive(str(entry.get("pattern", ""))):
        return False
    conf = entry.get("confidence", "medium")
    if conf not in ("high", "medium", "low"):
        return False
    if int(entry.get("trials", entry.get("wins", entry.get("hits", 1))) or 1) < 1:
        return False
    return True


def _load_db(db_path: str) -> dict[str, Any]:
    if not db_path or not os.path.isfile(db_path):
        return {"skills": [], "anti_patterns": []}
    try:
        data = json.load(open(db_path, encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("skills", [])
            data.setdefault("anti_patterns", [])
            return data
    except Exception:
        pass
    return {"skills": [], "anti_patterns": []}


def _save_db(db_path: str, data: dict[str, Any]) -> None:
    if not db_path or data.get("read_only"):
        return
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    with open(db_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _confidence_rank(entry: dict[str, Any]) -> int:
    return {"high": 3, "medium": 2, "low": 1}.get(str(entry.get("confidence", "medium")), 0)


def _pass_rate(entry: dict[str, Any], weight_key: str) -> float:
    wins = max(0.0, float(entry.get(weight_key, 1) or 0))
    trials = max(wins, float(entry.get("trials", wins) or wins))
    return wins / trials if trials > 0 else 0.0


def retrieve_experience(
    db_path: str,
    circuit_type: str,
    tags: list[str],
    limit: int = 2,
) -> tuple[list[str], list[str]]:
    """Return sanitized (skill_hints, warnings), ranked and capped to <=180 chars."""
    if not db_path or not os.path.isfile(db_path):
        return [], []
    data = _load_db(db_path)
    tag_set = set(tags or [])

    def _score(entry: dict[str, Any], weight_key: str) -> tuple[float, int, float, int, float]:
        same_type = 1 if entry.get("circuit_type") == circuit_type else 0
        overlap = len(tag_set & set(entry.get("tags", [])))
        conf = _confidence_rank(entry)
        pass_rate = _pass_rate(entry, weight_key)
        return (
            conf * 10.0 + overlap * 15.0 + pass_rate * 5.0 + same_type * 8.0,
            conf,
            pass_rate,
            overlap,
            float(entry.get(weight_key, 0) or 0),
        )

    skills = [
        e for e in data.get("skills", [])
        if isinstance(e, dict) and _clean_entry(e, "skill")
    ]
    antis = [
        e for e in data.get("anti_patterns", [])
        if isinstance(e, dict) and _clean_entry(e, "anti")
    ]
    skills.sort(key=lambda e: _score(e, "wins"), reverse=True)
    antis.sort(key=lambda e: _score(e, "hits"), reverse=True)

    s_candidates = [
        f"[{','.join(e.get('tags', [])) or e.get('circuit_type', '')}|{e.get('confidence', 'medium')}] "
        f"{e.get('strategy', '')}"
        for e in skills[:limit]
    ]
    a_candidates = [
        f"[{','.join(e.get('tags', [])) or e.get('circuit_type', '')}|{e.get('confidence', 'medium')}] "
        f"{e.get('lesson', '')}"
        for e in antis[:limit]
    ]
    s_out: list[str] = []
    a_out: list[str] = []
    budget = 180
    for line in s_candidates:
        if len(line) <= budget:
            s_out.append(line)
            budget -= len(line) + 1
    for line in a_candidates:
        if len(line) <= budget:
            a_out.append(line)
            budget -= len(line) + 1
    return s_out, a_out


def record_skill(
    db_path: str,
    circuit_type: str,
    tags: list[str],
    strategy: str,
    area_delta_pct: float,
    depth_delta_pct: float,
) -> None:
    if not db_path or not strategy:
        return
    strategy = " ".join(strategy.strip().split())
    if _contains_sensitive(strategy):
        return
    strategy = strategy[:60]
    if _contains_sensitive(strategy):
        return
    data = _load_db(db_path)
    if data.get("read_only"):
        return
    for item in data["skills"]:
        if item.get("strategy") == strategy and item.get("circuit_type") == circuit_type:
            item["wins"] = int(item.get("wins", 1)) + 1
            item["trials"] = int(item.get("trials", item["wins"])) + 1
            item["area_delta_pct"] = min(float(item.get("area_delta_pct", 0.0)), area_delta_pct)
            item["depth_delta_pct"] = min(float(item.get("depth_delta_pct", 0.0)), depth_delta_pct)
            _save_db(db_path, data)
            return
    data["skills"].append({
        "circuit_type": circuit_type,
        "tags": list(tags or []),
        "confidence": "medium",
        "pattern": "已验证的通用结构改写",
        "strategy": strategy,
        "wins": 1,
        "trials": 1,
        "area_delta_pct": round(float(area_delta_pct), 2),
        "depth_delta_pct": round(float(depth_delta_pct), 2),
    })
    data["skills"] = data["skills"][-30:]
    _save_db(db_path, data)


def record_anti_pattern(
    db_path: str,
    circuit_type: str,
    tags: list[str],
    lesson: str,
) -> None:
    if not db_path or not lesson:
        return
    lesson = " ".join(lesson.strip().split())
    if _contains_sensitive(lesson):
        return
    lesson = lesson[:50]
    if _contains_sensitive(lesson):
        return
    data = _load_db(db_path)
    if data.get("read_only"):
        return
    for item in data["anti_patterns"]:
        if item.get("lesson") == lesson and item.get("circuit_type") == circuit_type:
            item["hits"] = int(item.get("hits", 1)) + 1
            item["trials"] = int(item.get("trials", item["hits"])) + 1
            _save_db(db_path, data)
            return
    data["anti_patterns"].append({
        "circuit_type": circuit_type,
        "tags": list(tags or []),
        "confidence": "medium",
        "lesson": lesson,
        "hits": 1,
        "trials": 1,
    })
    data["anti_patterns"] = data["anti_patterns"][-20:]
    _save_db(db_path, data)
