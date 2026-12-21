"""Lightweight Dr. RTL-inspired cross-design experience store (JSON backed)."""

from __future__ import annotations

import json
import os
from typing import Any


def _load_db(db_path: str) -> dict[str, list[dict[str, Any]]]:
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


def _save_db(db_path: str, data: dict[str, list[dict[str, Any]]]) -> None:
    if not db_path:
        return
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    with open(db_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def retrieve_experience(
    db_path: str,
    circuit_type: str,
    tags: list[str],
    limit: int = 2,
) -> tuple[list[str], list[str]]:
    """Return (skill_hints, anti_pattern_warnings) ranked by type & tag overlap."""
    if not db_path or not os.path.isfile(db_path):
        return [], []
    data = _load_db(db_path)
    tag_set = set(tags or [])

    def _score(entry: dict[str, Any], weight_key: str) -> tuple[int, int, int]:
        same_type = 1 if entry.get("circuit_type") == circuit_type else 0
        overlap = len(tag_set & set(entry.get("tags", [])))
        return (same_type, overlap, int(entry.get(weight_key, 1)))

    skills = sorted(data.get("skills", []), key=lambda e: _score(e, "wins"), reverse=True)
    antis = sorted(data.get("anti_patterns", []), key=lambda e: _score(e, "hits"), reverse=True)

    s_out = [
        f"[{','.join(e.get('tags', [])) or e.get('circuit_type', '')}] "
        f"{e.get('strategy', '')} (area {e.get('area_delta_pct', 0):+.1f}%, ltp {e.get('depth_delta_pct', 0):+.1f}%)"
        for e in skills[:limit]
        if e.get("strategy")
    ]
    a_out = [
        f"[{','.join(e.get('tags', [])) or e.get('circuit_type', '')}] {e.get('lesson', '')}"
        for e in antis[:limit]
        if e.get("lesson")
    ]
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
    strategy = " ".join(strategy.strip().split())[:160]
    data = _load_db(db_path)
    for item in data["skills"]:
        if item.get("strategy") == strategy and item.get("circuit_type") == circuit_type:
            item["wins"] = int(item.get("wins", 1)) + 1
            item["area_delta_pct"] = min(float(item.get("area_delta_pct", 0.0)), area_delta_pct)
            item["depth_delta_pct"] = min(float(item.get("depth_delta_pct", 0.0)), depth_delta_pct)
            _save_db(db_path, data)
            return
    data["skills"].append({
        "circuit_type": circuit_type,
        "tags": list(tags or []),
        "strategy": strategy,
        "area_delta_pct": round(float(area_delta_pct), 2),
        "depth_delta_pct": round(float(depth_delta_pct), 2),
        "wins": 1,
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
    lesson = " ".join(lesson.strip().split())[:140]
    data = _load_db(db_path)
    for item in data["anti_patterns"]:
        if item.get("lesson") == lesson and item.get("circuit_type") == circuit_type:
            item["hits"] = int(item.get("hits", 1)) + 1
            _save_db(db_path, data)
            return
    data["anti_patterns"].append({
        "circuit_type": circuit_type,
        "tags": list(tags or []),
        "lesson": lesson,
        "hits": 1,
    })
    data["anti_patterns"] = data["anti_patterns"][-20:]
    _save_db(db_path, data)
