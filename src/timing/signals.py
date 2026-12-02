# -*- coding: utf-8 -*-
"""
单票当日收盘信号。ADX>=阈值走趋势腿（MACD+MA20 或唐奇安突破），
否则震荡期空仓，持仓则次日清掉。
同一天只输出一条腿。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from src.timing.adx import adx_atr
from src.timing.macd import macd_cross


@dataclass
class Signal:
    side: str
    leg: str
    reason: str
    atr: float
    adx: float
    grid_level: int | None = None
    buy_prices: list | None = None
    sell_prices: list | None = None
    stop_price: float | None = None


def _qfq_frame(bars: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "open": bars["open_qfq"],
        "high": bars["high_qfq"],
        "low": bars["low_qfq"],
        "close": bars["close_qfq"],
    }, index=bars.index)


def eval_signal(
    bars: pd.DataFrame,
    asof: pd.Timestamp,
    settings: dict,
    held_shares: int,
    grid_level: int = 0,
) -> Signal:
    cfg = settings["timing"]
    hist = bars.loc[:asof]
    n_adx = int(cfg["adx_period"])
    need = max(
        int(cfg["macd_long"]) + int(cfg["macd_signal"]) + 5,
        n_adx * 3,
        int(cfg["donchian_entry"]) + 2,
        int(cfg["donchian_exit"]) + 2,
    )
    if len(hist) < need:
        raise ValueError("K线不足以计算择时指标")
    qfq = _qfq_frame(hist)
    raw_last = hist.iloc[-1]
    ind = adx_atr(qfq, n_adx)
    adx_val = float(ind["adx"].iloc[-1])
    atr_raw = float(adx_atr(hist[["high", "low", "close"]], n_adx)["atr"].iloc[-1])
    if pd.isna(adx_val) or pd.isna(atr_raw):
        raise ValueError("ADX/ATR 计算结果为空")

    th = float(cfg["adx_trend_th"])
    close_qfq = qfq["close"]
    ma = close_qfq.rolling(int(cfg["ma_period"])).mean().iloc[-1]
    above_ma = float(close_qfq.iloc[-1]) > float(ma)

    if adx_val < th:
        if held_shares > 0:
            return Signal(
                "sell", "range",
                f"震荡期空仓 ADX={adx_val:.1f}",
                atr_raw, adx_val,
            )
        return Signal("hold", "range", f"震荡期空仓观望 ADX={adx_val:.1f}", atr_raw, adx_val)

    golden, death = macd_cross(
        close_qfq,
        int(cfg["macd_short"]),
        int(cfg["macd_long"]),
        int(cfg["macd_signal"]),
    )
    exit_n = int(cfg["donchian_exit"])
    entry_n = int(cfg["donchian_entry"])
    exit_low = float(hist["low"].iloc[-exit_n - 1:-1].min())
    entry_high = float(hist["high"].iloc[-entry_n - 1:-1].max())
    raw_close = float(raw_last["close"])
    if held_shares > 0 and (death or raw_close < exit_low):
        why = "MACD死叉" if death else f"跌破{exit_n}日低{exit_low:.2f}"
        return Signal("sell", "trend", why, atr_raw, adx_val)
    macd_ok = golden and above_ma
    breakout = raw_close > entry_high
    if held_shares == 0 and (macd_ok or breakout):
        parts = []
        if macd_ok:
            parts.append(f"MACD金叉且收盘在MA{cfg['ma_period']}上方")
        if breakout:
            parts.append(f"收盘突破{entry_n}日高{entry_high:.2f}")
        return Signal(
            "buy", "trend",
            f"{' 且 '.join(parts)} ADX={adx_val:.1f}",
            atr_raw, adx_val,
        )
    return Signal("hold", "trend", f"趋势腿观望 ADX={adx_val:.1f}", atr_raw, adx_val)
