# -*- coding: utf-8 -*-
"""海龟简化仓位：单笔风险 = 净值 * risk_pct，每股风险 = ATR倍数 * ATR。"""
from __future__ import annotations

from src.market_rules import lot_size, round_lot


def stop_price(entry: float, atr_value: float, mult: float) -> float:
    return entry - mult * atr_value


def size_shares(
    nav: float,
    price: float,
    atr_value: float,
    ts_code: str,
    settings: dict,
    current_gross: float,
    n_held: int,
) -> int:
    acc = settings["account"]
    if n_held >= int(acc["max_stocks"]):
        return 0
    if price <= 0 or atr_value <= 0:
        raise ValueError("价格或ATR必须为正")
    risk_amount = nav * float(acc["risk_pct"])
    per_share = float(acc["atr_stop_mult"]) * atr_value
    raw = int(risk_amount / per_share)
    shares = round_lot(raw, ts_code)
    max_by_weight = acc["max_stock_weight"] * nav / price
    shares = min(shares, round_lot(int(max_by_weight), ts_code))
    room = acc["max_gross_weight"] * nav - current_gross
    if room <= 0:
        return 0
    shares = min(shares, round_lot(int(room / price), ts_code))
    if shares < lot_size(ts_code):
        return 0
    return shares
