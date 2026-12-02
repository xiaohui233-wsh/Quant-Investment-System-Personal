# -*- coding: utf-8 -*-
"""ETF 策略适配度判定：区分网格与趋势所需的统计量。"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 244.0


def hurst_rs(x: np.ndarray) -> float:
    """R/S 重标极差法。>0.5 收益有方向持续性（偏趋势），<0.5 偏均值回复（偏网格）。"""
    n_max = max(16, len(x) // 6)
    ns = [n for n in (16, 32, 64, 128, 256, 512) if n <= n_max]
    if len(ns) < 3:
        return float("nan")
    rs_list, n_list = [], []
    for n in ns:
        rs = []
        for i in range(len(x) // n):
            seg = x[i * n:(i + 1) * n]
            z = seg - seg.mean()
            c = np.cumsum(z)
            s = seg.std(ddof=1)
            if s > 0:
                rs.append((c.max() - c.min()) / s)
        if rs:
            rs_list.append(float(np.mean(rs)))
            n_list.append(n)
    if len(n_list) < 3:
        return float("nan")
    return float(np.polyfit(np.log(n_list), np.log(rs_list), 1)[0])


def atr_pct(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14, lookback: int = 244) -> float:
    """日均 ATR 占收盘价比例，取近一年均值而非瞬时值，避免被单次事件放大。"""
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    series = (tr.ewm(alpha=1.0 / n, adjust=False).mean() / close).dropna()
    if series.empty:
        return float("nan")
    return float(series.tail(lookback).mean())


def grid_step(atr: float, mult: float, lo: float, hi: float) -> float:
    """成本可行格宽：ATR 倍数并夹在上下限之间。超过 hi 说明网格吞吐已被成本吃掉。"""
    return float(min(max(atr * float(mult), float(lo)), float(hi)))


def swings_per_year(close: pd.Series, step: float) -> float:
    """
    突破锚点后重置的摆动计数，同向连续突破会被重复计入，
    因此只用于品种间横向排序，不能当成交笔数，真实笔数需回测逐日判定。
    """
    if close.empty or step <= 0:
        return 0.0
    piv = 0
    hi = lo = float(close.iloc[0])
    for px in close.astype(float).values:
        if px > hi * (1.0 + step) or px < lo * (1.0 - step):
            piv += 1
            hi = lo = px
        else:
            hi = max(hi, px)
            lo = min(lo, px)
    years = len(close) / TRADING_DAYS
    return float(piv / years) if years > 0 else 0.0


def efficiency_ratio(close: pd.Series, n: int = 60) -> float:
    """Kaufman 效率比：净位移 / 路径总长。高=单边趋势，低=来回震荡。"""
    close = close.astype(float)
    direction = (close - close.shift(n)).abs()
    path = close.diff().abs().rolling(n).sum()
    er = (direction / path).replace([np.inf, -np.inf], np.nan).dropna()
    return float(er.median()) if not er.empty else float("nan")


def range_grid_levels(close: pd.Series, step: float, window: int = 60) -> int:
    """臂长：最近 60 日高低区间能铺下几格，决定网格扛不扛得住一段单边。"""
    close = close.astype(float)
    if step <= 0 or len(close) < window:
        return 0
    hi = float(close.tail(window).max())
    lo = float(close.tail(window).min())
    if lo <= 0 or hi <= lo:
        return 0
    return int(np.floor(np.log(hi / lo) / np.log(1.0 + step)))


def grid_round_cost(step: float, cost_rate: float, commission_floor: float) -> float:
    """单格往返固定成本占格宽的比例，用来判断最低佣金是否吞掉网格利润。"""
    if step <= 0:
        return float("nan")
    return float(2.0 * cost_rate / step)


def tick_pct(close: float) -> float:
    """最小价位 0.001 占收盘价百分比。ETF 报价为三位小数。"""
    if close <= 0:
        return float("nan")
    return float(0.001 / close * 100.0)
