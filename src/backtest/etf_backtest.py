# -*- coding: utf-8 -*-
"""指数仓：510300 买入持有，或收盘相对均线的状态加减。T+1 次日开盘。"""
from __future__ import annotations

import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, fill_pending
from src.backtest.metrics import summarize
from src.data.hub import DataHub
from src.market_rules import lot_size, round_lot


def _etf_shares(cash: float, price: float, ts_code: str, settings: dict) -> int:
    comm_rate = float(settings["costs"]["commission_rate"])
    min_c = float(settings["costs"]["min_commission"])
    amt = cash / (1.0 + comm_rate)
    if amt * comm_rate < min_c:
        amt = cash - min_c
    if amt <= 0 or price <= 0:
        return 0
    return round_lot(int(amt / price), ts_code)


def etf_trend_long(bars: pd.DataFrame, asof: pd.Timestamp, period: int) -> bool:
    """收盘（前复权）在均线上方则为多头状态。"""
    hist = bars.loc[:asof]
    n = int(period)
    if len(hist) < n:
        return False
    close = hist["close_qfq"]
    ma = close.rolling(n).mean().iloc[-1]
    if pd.isna(ma):
        return False
    return float(close.iloc[-1]) > float(ma)


def run_etf_backtest(
    settings: dict,
    hub: DataHub | None = None,
    init_cash: float | None = None,
) -> dict:
    """底仓：期初买入后一直持有。"""
    return _run_etf(settings, hub, init_cash, timed=False)


def run_etf_ma_backtest(
    settings: dict,
    hub: DataHub | None = None,
    init_cash: float | None = None,
) -> dict:
    """风控仓：收盘在均线上持有，跌破空仓。"""
    return _run_etf(settings, hub, init_cash, timed=True)


def _run_etf(
    settings: dict,
    hub: DataHub | None,
    init_cash: float | None,
    timed: bool,
) -> dict:
    if hub is None:
        hub = DataHub(settings)
    code = settings["sleeves"]["etf_code"]
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无 {code} 日线，请先运行 python scripts/update_data.py --etf")
    bt = settings["backtest"]
    start = bt["start_date"]
    end = bt["end_date"] or None
    days = hub.trading_days(start, end)
    if len(days) < 60:
        raise RuntimeError("回测区间交易日不足")
    cash0 = float(settings["account"]["init_cash"] if init_cash is None else init_cash)
    pf = Portfolio(cash=cash0, settings=settings)
    nav_rows = []
    pick_rows = []
    bars = hub.bars(code)
    ma_n = int(settings["sleeves"]["etf_ma_period"])
    etf_name = settings["sleeves"].get("etf_name", code)
    queued_core = False
    leg = "etf_trend" if timed else "etf_core"

    for date in days:
        fill_pending(pf, hub, date)
        nav = pf.nav(hub, date)
        nav_rows.append({"date": date, "nav": nav, "cash": pf.cash})
        if date not in bars.index:
            continue
        pending = any(o.ts_code == code for o in pf.pending)
        if pending:
            continue
        held = code in pf.positions
        px = float(bars.loc[date, "close"])
        if not timed:
            if queued_core or held:
                continue
            shares = _etf_shares(pf.cash, px, code, settings)
            if shares < lot_size(code):
                continue
            pf.queue(PendingOrder(
                ts_code=code, side="buy", shares=shares,
                reason="指数底仓买入", signal_date=date, atr=px * 0.02, leg=leg,
            ))
            pick_rows.append({
                "date": date, "ts_code": code, "name": etf_name,
                "industry": "ETF", "score": 1.0, "allow_entry": True,
            })
            queued_core = True
            continue
        want = etf_trend_long(bars, date, ma_n)
        if want and not held:
            shares = _etf_shares(pf.cash, px, code, settings)
            if shares < lot_size(code):
                continue
            pf.queue(PendingOrder(
                ts_code=code, side="buy", shares=shares,
                reason=f"收盘站上MA{ma_n}", signal_date=date, atr=px * 0.02, leg=leg,
            ))
            pick_rows.append({
                "date": date, "ts_code": code, "name": etf_name,
                "industry": "ETF", "score": 1.0, "allow_entry": True,
            })
        elif (not want) and held:
            pf.queue(PendingOrder(
                ts_code=code, side="sell", shares=0,
                reason=f"收盘跌破MA{ma_n}", signal_date=date, atr=0.0, leg=leg,
            ))

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades = pd.DataFrame(pf.trades)
    stats = summarize(nav_s, trades, cash0)
    stats["_nav"] = nav_s
    stats["_trades"] = trades
    stats["_picks"] = pd.DataFrame(pick_rows)
    stats["_nav_rows"] = pd.DataFrame(nav_rows)
    return stats
