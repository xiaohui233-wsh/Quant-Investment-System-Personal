# -*- coding: utf-8 -*-
"""提醒流：宏观/风控/事件等，不写 ledger。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.paths import OUTPUT_DIR

ALERT_DIR = OUTPUT_DIR / "alerts"
STREAM = ALERT_DIR / "stream.jsonl"


def append_alert(level: str, title: str, body: str, *, source: str = "") -> None:
    ALERT_DIR.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "level": level,
        "title": title,
        "body": body,
        "source": source,
    }
    with STREAM.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def list_alerts(limit: int = 30) -> list[dict]:
    if not STREAM.exists():
        return []
    lines = STREAM.read_text(encoding="utf-8").strip().splitlines()
    rows: list[dict] = []
    for line in reversed(lines[-limit:]):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows
