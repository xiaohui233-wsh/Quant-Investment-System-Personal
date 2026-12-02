# -*- coding: utf-8 -*-
"""
MACD 计算与金叉死叉。
get_MACD 拷贝自第一周 2-macd_strategy_2025.py。
"""
from __future__ import annotations

import pandas as pd


def get_MACD(close, short=12, long=26, m=9):
    """
    计算MACD指标
    参数:
        close: 收盘价序列
        short: 快线周期，默认12
        long: 慢线周期，默认26
        m: 信号线周期，默认9
    返回:
        dif: DIF线（快线）
        dea: DEA线（信号线）
        macd_bar: MACD柱状图（DIF-DEA）*2
    """
    ema_short = pd.Series(close).ewm(span=short, adjust=False).mean()
    ema_long = pd.Series(close).ewm(span=long, adjust=False).mean()
    dif = ema_short - ema_long
    dea = dif.ewm(span=m, adjust=False).mean()
    macd_bar = (dif - dea) * 2
    return dif.values, dea.values, macd_bar.values


def macd_cross(close: pd.Series, short: int, long: int, signal: int) -> tuple[bool, bool]:
    """最新一根是否金叉/死叉。数据不足则抛错。"""
    if len(close) < long + signal + 2:
        raise ValueError("MACD 历史不足")
    dif, dea, _bar = get_MACD(close.values, short, long, signal)
    golden = (dif[-2] <= dea[-2]) and (dif[-1] > dea[-1])
    death = (dif[-2] >= dea[-2]) and (dif[-1] < dea[-1])
    return bool(golden), bool(death)
