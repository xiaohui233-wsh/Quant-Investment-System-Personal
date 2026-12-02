# -*- coding: utf-8 -*-
"""Wilder ADX / ATR，用于趋势-震荡切换和止损。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1.0 / n, adjust=False).mean()


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return _wilder(tr, n)


def adx_atr(df: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    """df 需含 high/low/close。返回 adx, plus_di, minus_di, atr。"""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    atr_s = atr(high, low, close, n)
    plus_di = 100.0 * _wilder(plus_dm, n) / atr_s.replace(0, np.nan)
    minus_di = 100.0 * _wilder(minus_dm, n) / atr_s.replace(0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di)
    adx_s = _wilder(dx, n)
    return pd.DataFrame({
        "adx": adx_s,
        "plus_di": plus_di,
        "minus_di": minus_di,
        "atr": atr_s,
    }, index=df.index)
