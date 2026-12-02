# -*- coding: utf-8 -*-
"""A 股市场总览：宽基指数条（DataHub / index_daily）。"""
from __future__ import annotations

from typing import Any

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.warehouse import Warehouse
from src.live.scope import live_codes, quotes_asof

def _index_strip(settings: dict) -> tuple[tuple[str, str], ...]:
    """settings.universe.index_strip；否则回落主指数一条。"""
    uni = settings.get("universe") or {}
    raw = uni.get("index_strip")
    if isinstance(raw, list) and raw:
        out: list[tuple[str, str]] = []
        for item in raw:
            if isinstance(item, dict):
                c = str(item.get("code") or "").strip()
                label = str(item.get("label") or c)
            else:
                c = str(item).strip()
                label = c
            if c:
                out.append((c, label))
        if out:
            return tuple(out)
    primary = str(uni.get("index_code") or "399300.SZ")
    primary_name = str(uni.get("index_name") or "沪深300")
    return ((primary, primary_name),)


def _fmt_asof_label(raw: Any) -> str:
    """统一顶栏展示：YYYYMMDD 或 YYYY-MM-DD → YYYY-MM-DD。"""
    if raw is None:
        return ""
    s = str(raw).strip().replace("/", "-")[:10]
    d = s.replace("-", "")
    if len(d) == 8 and d.isdigit():
        return f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    return s


def market_overview() -> dict[str, Any]:
    settings = load_settings()
    wh = Warehouse(settings)
    index_daily = wh.try_load("index_daily")
    session_hint = "日频收盘数据"
    items: list[dict] = []
    last_dt = None

    for code, label in _index_strip(settings):
        row: dict[str, Any] = {"ts_code": code, "label": label}
        if index_daily is None or index_daily.empty:
            row["status"] = "无指数表"
            items.append(row)
            continue
        sub = index_daily[index_daily["ts_code"] == code].sort_values("trade_date")
        if sub.empty:
            row["status"] = "无数据"
            items.append(row)
            continue
        last = sub.iloc[-1]
        prev = sub.iloc[-2] if len(sub) > 1 else None
        close = float(last["close"])
        pct = None
        if prev is not None and float(prev["close"]):
            pct = round((close / float(prev["close"]) - 1.0) * 100, 2)
        td = str(last["trade_date"])[:10]
        last_dt = td if last_dt is None else max(last_dt, td)
        row.update(
            {
                "close": round(close, 2),
                "pct_chg": pct,
                "trade_date": td,
                "status": "OK",
            }
        )
        items.append(row)

    # 顶栏每页都要这个水位，以前为此重建整份实盘页状态（含全市场 hub 与报告）
    stock_last = _fmt_asof_label(quotes_asof(live_codes()))
    index_label = _fmt_asof_label(last_dt)

    return {
        "ok": True,
        "session_hint": session_hint,
        "index_asof": index_label,
        "stock_daily_asof": stock_last if stock_last and stock_last != index_label else "",
        "items": items,
    }


def market_kline(ts_code: str, count: int = 120) -> dict[str, Any]:
    """日线 OHLC，供网页 Plotly 蜡烛图。"""
    ts_code = ts_code.strip().upper()
    n = max(20, min(int(count), 1500))
    settings = load_settings()
    hub = DataHub(settings, codes=[ts_code])
    if not hub.has_bars(ts_code):
        return {"ok": False, "message": f"本地无日线: {ts_code}"}
    g = hub.bars(ts_code).sort_index().tail(n)
    bars = []
    for dt, row in g.iterrows():
        bars.append(
            {
                "date": dt.strftime("%Y-%m-%d"),
                "open": round(float(row["open_qfq"]), 3),
                "high": round(float(row["high_qfq"]), 3),
                "low": round(float(row["low_qfq"]), 3),
                "close": round(float(row["close_qfq"]), 3),
                "volume": int(row.get("vol", 0) or 0),
            }
        )
    latest = bars[-1] if bars else {}
    return {
        "ok": True,
        "ts_code": ts_code,
        "name": hub.name_of(ts_code),
        "latest_date": latest.get("date"),
        "latest_close": latest.get("close"),
        "bars": bars,
    }
