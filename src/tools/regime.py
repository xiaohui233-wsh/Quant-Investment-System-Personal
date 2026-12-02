# -*- coding: utf-8 -*-
"""单票 ADX 快照：趋势 / 震荡判定（DataHub + Wilder ADX）。"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

from src.data.hub import DataHub
from src.timing.adx import adx_atr


SLOPE_LOOK = 5  # 斜率回看步数（约一周）


def _slope_state(series: pd.Series, look: int = SLOPE_LOOK, eps: float = 0.0) -> str:
    """近 look 步一阶差方向：up / down / flat（|delta|<=eps 视为走平）。"""
    if series is None or len(series) < look + 1:
        return "flat"
    last = series.iloc[-1]
    prev = series.iloc[-1 - look]
    if pd.isna(last) or pd.isna(prev):
        return "flat"
    delta = float(last) - float(prev)
    if delta > eps:
        return "up"
    if delta < -eps:
        return "down"
    return "flat"


def classify_direction(di_gap: float, above_ma: bool, ma_slope: str) -> tuple[str, int]:
    """三票定方向：DI 净方向、收盘 vs MA、MA 斜率。votes>0 偏多，<0 偏空，=0 中性。"""
    votes = 0
    if di_gap > 0:
        votes += 1
    elif di_gap < 0:
        votes -= 1
    votes += 1 if above_ma else -1
    votes += {"up": 1, "down": -1}.get(ma_slope, 0)
    if votes > 0:
        return "up", votes
    if votes < 0:
        return "down", votes
    return "flat", votes


def classify_regime(
    adx: float,
    trend_th: float = 25.0,
    range_th: float = 15.0,
    adx_slope: str | None = None,
) -> tuple[str, str]:
    """返回 regime 键与中文 hint（趋势 / 过渡 / 震荡三档，趋势档再分加速/衰竭）。"""
    if adx > trend_th:
        if adx_slope == "down":
            return "trend", "ADX 高位回落，趋势可能衰竭（追高或新开仓需谨慎）"
        if adx_slope == "up":
            return "trend", "ADX 持续上行，趋势正在加强（顺势类策略较优）"
        return "trend", "ADX 偏高，更适合趋势类策略（MA60+ADX、海龟、均线突破等）"
    if adx > range_th:
        return "gray", "ADX 处于过渡区，宜观望或降低新开仓力度"
    return "range", "ADX 偏低，更适合震荡/网格类策略"


def regime_from_bars(
    settings: dict,
    bars: pd.DataFrame,
    ts_code: str,
    *,
    adx_period: int | None = None,
    trend_th: float | None = None,
    range_th: float = 15.0,
    min_bars: int | None = None,
) -> dict[str, Any]:
    """在已有 K 线上计算 ADX，避免重复构造 DataHub。"""
    timing = settings.get("timing") or {}
    period = int(adx_period if adx_period is not None else timing.get("adx_period", 14))
    trend = float(trend_th if trend_th is not None else timing.get("adx_trend_th", 25.0))
    need = min_bars if min_bars is not None else max(period * 3, 60)

    if bars is None or bars.empty:
        return {"ts_code": ts_code, "error": f"本地无日线: {ts_code}"}
    if len(bars) < need:
        return {
            "ts_code": ts_code,
            "error": f"K 线不足（{len(bars)}<{need}），无法稳定计算 ADX",
            "bar_count": len(bars),
        }

    tail = bars.tail(need)
    ohlc = pd.DataFrame(
        {
            "high": tail["high_qfq"].astype(float),
            "low": tail["low_qfq"].astype(float),
            "close": tail["close_qfq"].astype(float),
        },
        index=tail.index,
    )
    ind = adx_atr(ohlc, n=period)
    adx_val = float(ind["adx"].iloc[-1])
    if math.isnan(adx_val):
        return {"ts_code": ts_code, "error": "ADX 无效", "bar_count": len(bars)}

    ma_period = int(timing.get("ma_period", 20))
    close_q = tail["close_qfq"].astype(float)
    ma_s = close_q.rolling(ma_period).mean()
    ma_last = float(ma_s.iloc[-1]) if not pd.isna(ma_s.iloc[-1]) else float("nan")
    above_ma = bool(ma_last == ma_last and float(close_q.iloc[-1]) > ma_last)
    di_plus = float(ind["plus_di"].iloc[-1]) if not pd.isna(ind["plus_di"].iloc[-1]) else 0.0
    di_minus = float(ind["minus_di"].iloc[-1]) if not pd.isna(ind["minus_di"].iloc[-1]) else 0.0
    di_gap = di_plus - di_minus
    ma_slope = _slope_state(ma_s, eps=0.0)
    adx_slope = _slope_state(ind["adx"], eps=0.5)
    direction, votes = classify_direction(di_gap, above_ma, ma_slope)

    regime, hint = classify_regime(adx_val, trend_th=trend, range_th=range_th, adx_slope=adx_slope)
    dir_bits = [
        "DI+>DI−" if di_gap > 0 else ("DI−>DI+" if di_gap < 0 else "DI 持平"),
        "收盘>MA" if above_ma else "收盘<MA",
        "MA上行" if ma_slope == "up" else ("MA下行" if ma_slope == "down" else "MA走平"),
    ]
    asof = tail.index[-1]
    return {
        "ts_code": ts_code,
        "asof": asof.strftime("%Y-%m-%d"),
        "adx_period": period,
        "adx": round(adx_val, 4),
        "adx_slope": adx_slope,
        "trend_th": trend,
        "range_th": range_th,
        "regime": regime,
        "hint": hint,
        "plus_di": round(di_plus, 4),
        "minus_di": round(di_minus, 4),
        "di_gap": round(di_gap, 4),
        "ma_period": ma_period,
        "ma": round(ma_last, 4) if ma_last == ma_last else None,
        "above_ma": above_ma,
        "ma_slope": ma_slope,
        "direction": direction,
        "direction_votes": votes,
        "direction_hint": "、".join(dir_bits),
        "bar_count": len(bars),
    }


def regime_snapshot(
    settings: dict,
    ts_code: str,
    *,
    adx_period: int | None = None,
    trend_th: float | None = None,
    range_th: float = 15.0,
    min_bars: int | None = None,
) -> dict[str, Any]:
    """拉本地日线，计算最新 ADX 并输出结构化结果。"""
    hub = DataHub(settings, codes=[ts_code])
    if not hub.has_bars(ts_code):
        return {"ts_code": ts_code, "error": f"本地无日线: {ts_code}"}
    out = regime_from_bars(
        settings,
        hub.bars(ts_code),
        ts_code,
        adx_period=adx_period,
        trend_th=trend_th,
        range_th=range_th,
        min_bars=min_bars,
    )
    if "error" not in out:
        out["name"] = hub.name_of(ts_code)
    return out
