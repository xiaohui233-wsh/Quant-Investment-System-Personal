# -*- coding: utf-8 -*-
"""观察列表：持久化在 ledger/watchlist.csv，供实盘/技术看板/计划页共用。"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from src.paths import LEDGER_DIR

_WATCHLIST = LEDGER_DIR / "watchlist.csv"
_FIELDS = ("ts_code", "name", "note", "added_at")


def _ensure() -> None:
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    if not _WATCHLIST.is_file():
        with _WATCHLIST.open("w", encoding="utf-8-sig", newline="") as f:
            csv.DictWriter(f, fieldnames=_FIELDS).writeheader()


def list_watchlist() -> list[dict]:
    _ensure()
    with _WATCHLIST.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def add_watchlist(ts_code: str, name: str = "", note: str = "") -> dict:
    code = ts_code.strip().upper()
    if not code:
        raise ValueError("代码不能为空")
    rows = list_watchlist()
    for r in rows:
        if r.get("ts_code", "").upper() == code:
            return {"ok": True, "message": "已在观察列表", "ts_code": code}
    rows.append(
        {
            "ts_code": code,
            "name": name.strip(),
            "note": note.strip(),
            "added_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    )
    _write(rows)
    return {"ok": True, "ts_code": code}


def remove_watchlist(ts_code: str) -> dict:
    code = ts_code.strip().upper()
    rows = [r for r in list_watchlist() if r.get("ts_code", "").upper() != code]
    _write(rows)
    return {"ok": True, "ts_code": code}


def remove_watchlist_by_note(note: str) -> dict:
    """删掉备注完全匹配的批量导入项（如「选股短名单」），手动加的保留。"""
    target = (note or "").strip()
    if not target:
        raise ValueError("备注不能为空")
    keep: list[dict] = []
    removed: list[str] = []
    for r in list_watchlist():
        if (r.get("note") or "").strip() == target:
            removed.append(str(r.get("ts_code") or ""))
        else:
            keep.append(r)
    _write(keep)
    return {"ok": True, "removed": len(removed), "count": len(keep)}


def _write(rows: list[dict]) -> None:
    _ensure()
    with _WATCHLIST.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in _FIELDS})
