# -*- coding: utf-8 -*-
"""选股短名单：用户勾选的「带去诊断/观察」子集，持久化在 ledger。"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from src.paths import LEDGER_DIR

_SHORTLIST = LEDGER_DIR / "screen_shortlist.csv"
_FIELDS = ("ts_code", "name", "note", "added_at")


def _ensure() -> None:
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    if not _SHORTLIST.is_file():
        with _SHORTLIST.open("w", encoding="utf-8-sig", newline="") as f:
            csv.DictWriter(f, fieldnames=_FIELDS).writeheader()


def list_screen_shortlist() -> list[dict]:
    _ensure()
    with _SHORTLIST.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def shortlist_codes() -> list[str]:
    return [r.get("ts_code", "").upper() for r in list_screen_shortlist() if r.get("ts_code")]


def add_screen_shortlist(ts_code: str, name: str = "", note: str = "") -> dict:
    code = ts_code.strip().upper()
    if not code:
        raise ValueError("代码不能为空")
    rows = list_screen_shortlist()
    for r in rows:
        if r.get("ts_code", "").upper() == code:
            return {"ok": True, "message": "已在短名单", "ts_code": code}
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


def remove_screen_shortlist(ts_code: str) -> dict:
    code = ts_code.strip().upper()
    rows = [r for r in list_screen_shortlist() if r.get("ts_code", "").upper() != code]
    _write(rows)
    return {"ok": True, "ts_code": code}


def set_screen_shortlist(codes: list[str], note: str = "") -> dict:
    """用给定代码列表覆盖短名单（去重、保序）。"""
    seen: set[str] = set()
    rows: list[dict] = []
    old = {r.get("ts_code", "").upper(): r for r in list_screen_shortlist()}
    for raw in codes:
        code = (raw or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        prev = old.get(code, {})
        rows.append(
            {
                "ts_code": code,
                "name": prev.get("name", ""),
                "note": note.strip() or prev.get("note", ""),
                "added_at": prev.get("added_at") or datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
        )
    _write(rows)
    return {"ok": True, "count": len(rows)}


def _write(rows: list[dict]) -> None:
    _ensure()
    with _SHORTLIST.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in _FIELDS})
