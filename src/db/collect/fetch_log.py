# -*- coding: utf-8 -*-
"""情报源拉取游标：判断 cadence 是否到期。"""
from __future__ import annotations

from datetime import datetime, timedelta

from src.db.connector import DbClient

CADENCE_DAYS = {
    "daily": 1,
    "weekly": 7,
    "monthly": 30,
    "quarterly": 90,
    "annual": 365,
}


def source_due(db: DbClient, source_id: str, cadence: str, *, force: bool = False) -> bool:
    if force:
        return True
    days = CADENCE_DAYS.get(str(cadence or "").lower())
    if days is None:
        raise RuntimeError(f"未知 cadence: {cadence}")
    row = db.query_one(
        "SELECT last_ok_at FROM trade_intel_fetch WHERE source_id = %s",
        (source_id,),
    )
    if not row or not row.get("last_ok_at"):
        return True
    last = row["last_ok_at"]
    if hasattr(last, "timestamp"):
        elapsed = datetime.now() - last.replace(tzinfo=None) if getattr(last, "tzinfo", None) else datetime.now() - last
    else:
        elapsed = datetime.now() - datetime.fromisoformat(str(last)[:19])
    return elapsed >= timedelta(days=days)


def mark_source_ok(db: DbClient, source_id: str) -> None:
    db.upsert_many(
        "trade_intel_fetch",
        ["source_id", "last_ok_at"],
        [(source_id, datetime.now())],
    )
