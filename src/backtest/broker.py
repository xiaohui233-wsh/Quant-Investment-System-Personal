# -*- coding: utf-8 -*-
"""
A股撮合：次日开盘成交、T+1、整手、佣金、印花税、涨跌停。
思路对齐第十一周 backtest_engine.py 的 pending_order + 次日开盘，规则按方案补全。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.data.hub import DataHub
from src.market_rules import commission_fee, is_etf, is_spot, lot_size, round_lot, stamp_rate, transfer_fee


@dataclass
class Position:
    ts_code: str
    shares: int
    cost_price: float
    buy_date: pd.Timestamp
    stop_price: float
    leg: str
    grid_level: int = 0


@dataclass
class PendingOrder:
    ts_code: str
    side: str
    shares: int
    reason: str
    signal_date: pd.Timestamp
    atr: float
    leg: str
    grid_level: int = 0
    equal_weight: bool = False


@dataclass
class Portfolio:
    cash: float
    settings: dict
    positions: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)
    trades: list = field(default_factory=list)

    def nav(self, hub: DataHub, asof: pd.Timestamp) -> float:
        total = self.cash
        for pos in self.positions.values():
            bars = hub.bars(pos.ts_code)
            px = float(bars.loc[asof, "close"]) if asof in bars.index else pos.cost_price
            total += pos.shares * px
        return total

    def gross(self, hub: DataHub, asof: pd.Timestamp) -> float:
        g = 0.0
        for pos in self.positions.values():
            bars = hub.bars(pos.ts_code)
            px = float(bars.loc[asof, "close"]) if asof in bars.index else pos.cost_price
            g += pos.shares * px
        return g

    def queue(self, order: PendingOrder) -> None:
        self.pending.append(order)


def _bar_on(hub: DataHub, code: str, date: pd.Timestamp) -> pd.Series | None:
    if not hub.has_bars(code):
        return None
    bars = hub.bars(code)
    if date not in bars.index:
        return None
    return bars.loc[date]


def _no_limit(ts_code: str) -> bool:
    return is_spot(ts_code)


def _fee_exempt(ts_code: str) -> bool:
    """ETF 与国际现货：无过户费、无印花税；佣金仍走 costs。"""
    return is_etf(ts_code) or is_spot(ts_code)


def _can_buy(bar: pd.Series, ts_code: str) -> bool:
    if _no_limit(ts_code):
        return True
    if "up_limit" not in bar.index or pd.isna(bar["up_limit"]):
        return False
    return float(bar["open"]) < float(bar["up_limit"]) - 1e-6


def _can_sell(bar: pd.Series, ts_code: str) -> bool:
    if _no_limit(ts_code):
        return True
    if "down_limit" not in bar.index or pd.isna(bar["down_limit"]):
        return False
    return float(bar["open"]) > float(bar["down_limit"]) + 1e-6


def _buy_cost(amount: float, settings: dict, ts_code: str) -> tuple[float, float]:
    comm = commission_fee(amount, settings["costs"]["commission_rate"], settings["costs"]["min_commission"])
    xfer = 0.0 if _fee_exempt(ts_code) else transfer_fee(amount, settings)
    return comm, xfer


def _sell_cost(amount: float, date: pd.Timestamp, settings: dict, ts_code: str) -> tuple[float, float, float]:
    comm = commission_fee(amount, settings["costs"]["commission_rate"], settings["costs"]["min_commission"])
    xfer = 0.0 if _fee_exempt(ts_code) else transfer_fee(amount, settings)
    stamp = 0.0 if _fee_exempt(ts_code) else amount * stamp_rate(date, settings)
    return comm, xfer, stamp


def _max_buy_amount(cash: float, settings: dict, ts_code: str) -> float:
    """现金能覆盖的最大成交额：佣金（含最低5元）+ 股票过户费。ETF/现货免过户费。"""
    comm_rate = float(settings["costs"]["commission_rate"])
    xfer_rate = 0.0 if _fee_exempt(ts_code) else float(settings["costs"]["transfer_fee"])
    min_c = float(settings["costs"]["min_commission"])
    amt = cash / (1.0 + comm_rate + xfer_rate)
    if amt * comm_rate >= min_c:
        return amt
    return (cash - min_c) / (1.0 + xfer_rate)


def fill_pending(pf: Portfolio, hub: DataHub, date: pd.Timestamp) -> None:
    still = []
    # 先卖后买，释放现金
    sells = [o for o in pf.pending if o.side == "sell"]
    buys = [o for o in pf.pending if o.side == "buy"]
    for order in sells + buys:
        filled = _try_fill(pf, hub, date, order)
        if not filled:
            still.append(order)
    pf.pending = still


def _try_fill(pf: Portfolio, hub: DataHub, date: pd.Timestamp, order: PendingOrder) -> bool:
    bar = _bar_on(hub, order.ts_code, date)
    if bar is None:
        return False
    price = float(bar["open"])
    if order.side == "sell":
        pos = pf.positions.get(order.ts_code)
        if pos is None:
            return True
        if pos.buy_date == date:
            return False
        if not _can_sell(bar, order.ts_code):
            return False
        shares = pos.shares if order.shares <= 0 else min(order.shares, pos.shares)
        shares = round_lot(shares, order.ts_code)
        if shares < lot_size(order.ts_code):
            return False
        amount = shares * price
        comm, xfer, stamp = _sell_cost(amount, date, pf.settings, order.ts_code)
        pf.cash += amount - comm - xfer - stamp
        pos.shares -= shares
        pf.trades.append({
            "date": date,
            "ts_code": order.ts_code,
            "side": "sell",
            "price": price,
            "shares": shares,
            "amount": amount,
            "commission": comm,
            "transfer_fee": xfer,
            "stamp_tax": stamp,
            "reason": order.reason,
            "leg": order.leg,
        })
        if pos.shares <= 0:
            del pf.positions[order.ts_code]
        else:
            pos.grid_level = order.grid_level
        return True

    if order.ts_code in pf.positions:
        return True
    if not _can_buy(bar, order.ts_code):
        return False
    shares = order.shares
    if order.equal_weight or shares <= 0:
        return False
    shares = round_lot(shares, order.ts_code)
    if shares < lot_size(order.ts_code):
        return True
    amount = shares * price
    comm, xfer = _buy_cost(amount, pf.settings, order.ts_code)
    total = amount + comm + xfer
    if total > pf.cash:
        afford = round_lot(int(_max_buy_amount(pf.cash, pf.settings, order.ts_code) / price), order.ts_code)
        if afford < lot_size(order.ts_code):
            return True
        shares = afford
        amount = shares * price
        comm, xfer = _buy_cost(amount, pf.settings, order.ts_code)
        total = amount + comm + xfer
        if total > pf.cash:
            return True
    pf.cash -= total
    stop = price - pf.settings["account"]["atr_stop_mult"] * order.atr
    pf.positions[order.ts_code] = Position(
        ts_code=order.ts_code,
        shares=shares,
        cost_price=price,
        buy_date=date,
        stop_price=stop,
        leg=order.leg,
        grid_level=order.grid_level,
    )
    pf.trades.append({
        "date": date,
        "ts_code": order.ts_code,
        "side": "buy",
        "price": price,
        "shares": shares,
        "amount": amount,
        "commission": comm,
        "transfer_fee": xfer,
        "stamp_tax": 0.0,
        "reason": order.reason,
        "leg": order.leg,
    })
    return True


def check_stops(pf: Portfolio, hub: DataHub, date: pd.Timestamp) -> None:
    """开盘后用当日高低判断是否触及 ATR 止损。"""
    for code in list(pf.positions.keys()):
        pos = pf.positions[code]
        if pos.buy_date == date:
            continue
        bar = _bar_on(hub, code, date)
        if bar is None:
            continue
        stop = pos.stop_price
        open_px = float(bar["open"])
        low_px = float(bar["low"])
        if open_px <= stop:
            fill_px = open_px
        elif low_px <= stop:
            fill_px = stop
        else:
            continue
        if "down_limit" in bar.index and pd.notna(bar["down_limit"]):
            if fill_px <= float(bar["down_limit"]) + 1e-6 and open_px <= float(bar["down_limit"]) + 1e-6:
                continue
        shares = pos.shares
        amount = shares * fill_px
        comm, xfer, stamp = _sell_cost(amount, date, pf.settings, code)
        pf.cash += amount - comm - xfer - stamp
        pf.trades.append({
            "date": date,
            "ts_code": code,
            "side": "sell",
            "price": fill_px,
            "shares": shares,
            "amount": amount,
            "commission": comm,
            "transfer_fee": xfer,
            "stamp_tax": stamp,
            "reason": f"ATR止损 {stop:.2f}",
            "leg": pos.leg,
        })
        del pf.positions[code]
