# -*- coding: utf-8 -*-
"""COMEX 黄金 GC 日线（AkShare），仅供研究画图，不写 MySQL。"""
from __future__ import annotations

import pandas as pd

CACHE_SYMBOL = "GC_USD"


def fetch_gc_daily(start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """
    拉取 AkShare futures_foreign_hist(GC)，返回 DatetimeIndex + OHLCV。

    start/end 为 YYYY-MM-DD，含边界；缺省为全历史。
    """
    import akshare as ak

    raw = ak.futures_foreign_hist(symbol="GC")
    if raw is None or raw.empty:
        raise RuntimeError("AkShare GC 日线为空")

    df = raw.rename(columns={
        "date": "trade_date",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "volume": "volume",
    }).copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.normalize()
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["close"])
    # AkShare GC 偶发 low 高于 close 等，不满足 chan K 线校验
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    df["low"] = pd.concat([o, h, l, c], axis=1).min(axis=1)
    df["high"] = pd.concat([o, h, l, c], axis=1).max(axis=1)
    # chan.py 需要 volume 列；部分日期 volume 为 0 时用 1 占位
    vol = df["volume"].fillna(0)
    df["volume"] = vol.where(vol > 0, 1.0)
    df = df.set_index("trade_date").sort_index()
    df = df[["open", "high", "low", "close", "volume"]]

    if start:
        df = df[df.index >= pd.Timestamp(start)]
    if end:
        df = df[df.index <= pd.Timestamp(end)]
    if df.empty:
        raise RuntimeError(f"GC 在区间 {start} ~ {end} 无数据")
    return df
