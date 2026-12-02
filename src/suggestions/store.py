# -*- coding: utf-8 -*-
"""建议单落盘：只写 outputs，不触碰 ledger。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.paths import OUTPUT_DIR

SUG_DIR = OUTPUT_DIR / "suggestions"


def write_suggestion(payload: dict) -> Path:
    SUG_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = SUG_DIR / f"suggest_{ts}.json"
    payload = dict(payload)
    payload.setdefault("created_at", datetime.now().isoformat(timespec="seconds"))
    payload.setdefault("status", "pending_human")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    latest = SUG_DIR / "latest.json"
    latest.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def list_suggestions(limit: int = 20) -> list[dict]:
    if not SUG_DIR.exists():
        return []
    files = sorted(SUG_DIR.glob("suggest_*.json"), reverse=True)
    out: list[dict] = []
    for p in files[:limit]:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            continue
    return out
