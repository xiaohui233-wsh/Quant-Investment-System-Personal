# -*- coding: utf-8 -*-
"""交易日历辅助。"""
from __future__ import annotations

import pandas as pd


def next_day(date_yyyymmdd: str) -> str:
    dt = pd.Timestamp(date_yyyymmdd) + pd.Timedelta(days=1)
    return dt.strftime("%Y%m%d")


def prev_day(date_yyyymmdd: str) -> str:
    dt = pd.Timestamp(date_yyyymmdd) - pd.Timedelta(days=1)
    return dt.strftime("%Y%m%d")


def to_ts(date_str: str) -> pd.Timestamp:
    return pd.Timestamp(str(date_str))


def ymd(date_val) -> str:
    return pd.Timestamp(date_val).strftime("%Y%m%d")


def open_days(cal: pd.DataFrame, start: str, end: str | None = None) -> pd.DatetimeIndex:
    """上交所开市日。"""
    sse = cal[cal["exchange"] == "SSE"].copy()
    sse = sse[sse["is_open"] == 1]
    sse["cal_date"] = pd.to_datetime(sse["cal_date"])
    start_ts = pd.Timestamp(start)
    sse = sse[sse["cal_date"] >= start_ts]
    if end:
        sse = sse[sse["cal_date"] <= pd.Timestamp(end)]
    return pd.DatetimeIndex(sse["cal_date"].sort_values().unique())


def month_ends(dates: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(dates, index=dates)
    return pd.DatetimeIndex(s.groupby([dates.year, dates.month]).max().values)
