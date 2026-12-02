# -*- coding: utf-8 -*-
"""Charles stock-price 技能用：从 xiaohui_trade 读日线，不接 QMT/xtquant。"""
from __future__ import annotations

from typing import Any

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub


def fetch_daily_kline(ts_code: str, count: int = 100) -> dict[str, Any]:
    """返回标准 K 线 JSON 结构（date/open/high/low/close/vol）。"""
    ts_code = ts_code.strip().upper()
    if not ts_code:
        return {"error": "股票代码为空"}

    settings = load_settings()
    hub = DataHub(settings, codes=[ts_code])
    if not hub.has_bars(ts_code):
        return {
            "error": f"本地无日线: {ts_code}，请先运行 python scripts/update_data.py",
            "ts_code": ts_code,
        }

    g = hub.bars(ts_code).sort_index()
    if g.empty:
        return {"error": f"{ts_code} 无行情记录", "ts_code": ts_code}

    tail = g.tail(max(1, min(count, 500)))
    records = []
    prev_close = None
    for dt, row in tail.iterrows():
        close = float(row["close"])
        chg_pct = None
        if prev_close not in (None, 0):
            chg_pct = round((close / prev_close - 1.0) * 100, 2)
        records.append(
            {
                "date": dt.strftime("%Y-%m-%d"),
                "open": round(float(row["open"]), 3),
                "high": round(float(row["high"]), 3),
                "low": round(float(row["low"]), 3),
                "close": close,
                "volume": int(row.get("vol", row.get("volume", 0)) or 0),
                "amount": float(row.get("amount", 0) or 0),
                "pct_chg": chg_pct,
            }
        )
        prev_close = close

    latest = records[-1]
    return {
        "stock_code": ts_code,
        "name": hub.name_of(ts_code),
        "period": "1d",
        "data_source": "xiaohui_trade MySQL",
        "latest_close": latest["close"],
        "latest_date": latest["date"],
        "data_count": len(records),
        "data": records[-50:] if len(records) > 50 else records,
    }
