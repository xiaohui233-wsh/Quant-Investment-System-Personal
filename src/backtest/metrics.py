# -*- coding: utf-8 -*-
"""
绩效指标。最大回撤/总收益率拷贝自第一周 2-macd_strategy_2025.py，再补年化与换手。
"""
from __future__ import annotations

import pandas as pd


def calculate_max_drawdown(nav_series):
    running_max = nav_series.cummax()
    drawdown = (nav_series / running_max) - 1.0
    return drawdown.min()


def calculate_total_return(nav_series):
    if len(nav_series) < 2:
        return 0.0
    return (nav_series.iloc[-1] / nav_series.iloc[0]) - 1.0


def summarize(nav: pd.Series, trades: pd.DataFrame, init_cash: float) -> dict:
    nav = nav.sort_index()
    total_return = (nav.iloc[-1] / init_cash) - 1.0
    years = len(nav) / 252.0
    annual = (1.0 + total_return) ** (1.0 / years) - 1.0 if years > 0 and total_return > -1 else total_return
    max_dd = calculate_max_drawdown(nav)
    turnover = 0.0
    if trades is not None and not trades.empty and "amount" in trades.columns:
        traded = trades["amount"].abs().sum()
        avg_nav = float(nav.mean())
        turnover = (traded / avg_nav) / years if years > 0 else 0.0
    return {
        "init_cash": init_cash,
        "final_nav": float(nav.iloc[-1]),
        "total_return": float(total_return),
        "annual_return": float(annual),
        "max_drawdown": float(max_dd),
        "n_trades": 0 if trades is None else int(len(trades)),
        "annual_turnover": float(turnover),
        "n_days": int(len(nav)),
    }
