# -*- coding: utf-8 -*-
"""个股舆情：复用 collect_news，重大新闻写入提醒流。"""
from __future__ import annotations

from decimal import Decimal

from src.alerts.store import append_alert
from src.config import load_settings
from src.db.collect.news import collect_news
from src.db.connector import DbClient

_SENT_ZH = {
    "positive": "正面",
    "pos": "正面",
    "bullish": "偏多",
    "negative": "负面",
    "neg": "负面",
    "bearish": "偏空",
    "neutral": "中性",
}


def sentiment_zh(raw: object) -> str:
    """把库内英文情绪标签转成页面用中文；已是中文则原样返回。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    return _SENT_ZH.get(s.lower(), s)


def _json_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat(sep=" ")
        elif isinstance(v, Decimal):
            out[k] = float(v)
        elif v is None:
            out[k] = None
        else:
            out[k] = v
    return out


def latest_news(ts_code: str | None = None, limit: int = 20) -> list[dict]:
    settings = load_settings()
    sql = (
        "SELECT ts_code, title, sentiment, sentiment_score, is_important, "
        "event_category, published_at, source "
        "FROM trade_stock_news "
    )
    params: tuple = ()
    if ts_code:
        sql += "WHERE ts_code = %s "
        params = (ts_code.strip(),)
    sql += "ORDER BY published_at DESC, id DESC LIMIT %s"
    params = params + (int(limit),)
    with DbClient(settings) as db:
        return [_json_row(r) for r in (db.query(sql, params) or [])]


def collect_news_and_alert(ts_code: str, name: str | None = None) -> dict:
    settings = load_settings()
    code = ts_code.strip()
    with DbClient(settings) as db:
        if not name:
            row = db.query_one(
                "SELECT name FROM trade_stock_basic WHERE ts_code = %s", (code,)
            )
            if not row:
                row = db.query_one(
                    "SELECT name FROM trade_fund_basic WHERE ts_code = %s", (code,)
                )
            name = (row or {}).get("name") or code
        from src.llm.client import get_client

        llm = get_client(settings)
        n = collect_news(db, llm, settings, code, name)
    items = latest_news(code, limit=15)
    important = [r for r in items if int(r.get("is_important") or 0) == 1]
    for row in important[:5]:
        append_alert(
            "WARN",
            f"舆情 {code}",
            f"{row.get('title','')[:80]}（{sentiment_zh(row.get('sentiment'))}）。仅提醒，不改仓。",
            source="news",
        )
    return {
        "ok": True,
        "ts_code": code,
        "name": name,
        "upserted": n,
        "important": len(important),
        "items": items,
    }
