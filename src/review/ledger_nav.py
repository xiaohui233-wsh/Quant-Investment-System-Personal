# -*- coding: utf-8 -*-
"""
从 ledger/fills.csv 重建组合净值。

成交改现金与持仓，每个交易日用 DataHub 未复权收盘价估值：
NAV = 现金 + 持仓市值。费用列已在 fills 内，不再按费率重算。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.data.hub import DataHub
from src.paths import LEDGER_DIR


FILL_COLS = [
    "fill_date", "ts_code", "side", "price", "shares", "amount",
    "commission", "transfer_fee", "stamp_tax",
]


def load_fills(path: Path | None = None) -> pd.DataFrame:
    """读取账本成交。"""
    path = Path(path) if path is not None else LEDGER_DIR / "fills.csv"
    if not path.exists():
        raise FileNotFoundError(f"没有成交文件: {path}")
    df = pd.read_csv(path, dtype={"ts_code": str})
    missing = [c for c in FILL_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{path} 缺少列 {missing}")
    df["fill_date"] = pd.to_datetime(df["fill_date"])
    df["ts_code"] = df["ts_code"].astype(str).str.strip()
    df["side"] = df["side"].astype(str).str.strip()
    for col in ("price", "shares", "amount", "commission", "transfer_fee", "stamp_tax"):
        df[col] = pd.to_numeric(df[col], errors="raise").fillna(0)
    df = df.sort_values("fill_date", kind="stable").reset_index(drop=True)
    if df.empty:
        raise ValueError(f"{path} 没有成交记录")
    return df


def _fee(row: pd.Series) -> float:
    return float(row["commission"] + row["transfer_fee"] + row["stamp_tax"])


def analyze_by_stock(fills: pd.DataFrame, hub: DataHub) -> pd.DataFrame:
    """按标的汇总买卖金额、费用与已实现盈亏（全部平仓才记已实现）。"""
    rows = []
    for code, g in fills.groupby("ts_code", sort=False):
        buys = g[g["side"] == "buy"]
        sells = g[g["side"] == "sell"]
        buy_amt = float(buys["amount"].sum())
        sell_amt = float(sells["amount"].sum())
        buy_vol = int(buys["shares"].sum())
        sell_vol = int(sells["shares"].sum())
        fee = float(g.apply(_fee, axis=1).sum())
        remaining = buy_vol - sell_vol
        realized = (sell_amt - buy_amt - fee) if remaining <= 0 else None
        rows.append({
            "ts_code": code,
            "name": hub.name_of(code),
            "buy_count": int(len(buys)),
            "sell_count": int(len(sells)),
            "buy_amount": buy_amt,
            "sell_amount": sell_amt,
            "buy_shares": buy_vol,
            "sell_shares": sell_vol,
            "remaining": remaining,
            "fee": fee,
            "realized_pnl": realized,
            "first_date": g["fill_date"].min(),
            "last_date": g["fill_date"].max(),
        })
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values("buy_amount", ascending=False).reset_index(drop=True)
    return out


def analyze_costs(fills: pd.DataFrame) -> dict:
    """费用合计。"""
    commission = float(fills["commission"].sum())
    stamp_tax = float(fills["stamp_tax"].sum())
    transfer_fee = float(fills["transfer_fee"].sum())
    total_cost = commission + stamp_tax + transfer_fee
    turnover = float(fills["amount"].sum())
    return {
        "commission": commission,
        "stamp_tax": stamp_tax,
        "transfer_fee": transfer_fee,
        "total_cost": total_cost,
        "total_turnover": turnover,
        "cost_ratio": total_cost / turnover if turnover > 0 else 0.0,
    }


def build_portfolio_nav(
    hub: DataHub,
    fills: pd.DataFrame,
    initial_cash: float,
) -> tuple[pd.Series, pd.DataFrame]:
    """
    按成交日滚动现金与持仓，交易日收盘估值。

    返回归一化净值（初始=1）与每日现金/市值明细。
    """
    if initial_cash <= 0:
        raise ValueError(f"初始现金必须为正数，当前 {initial_cash}")
    codes = fills["ts_code"].unique().tolist()
    missing = [c for c in codes if not hub.has_bars(c)]
    if missing:
        raise KeyError(f"本地无日线，无法按收盘估值: {missing}")

    start = fills["fill_date"].min()
    last_bar = max(hub.bars(c).index.max() for c in codes)
    days = hub.trading_days(str(start.date()), str(pd.Timestamp(last_bar).date()))
    if len(days) == 0:
        raise RuntimeError("成交区间内没有交易日")

    close_map = {c: hub.bars(c)["close"] for c in codes}
    cash = float(initial_cash)
    holdings: dict[str, int] = {c: 0 for c in codes}
    last_price: dict[str, float] = {}
    fills_by_day = fills.groupby(fills["fill_date"].dt.normalize())

    records = []
    for day in days:
        day_ts = pd.Timestamp(day).normalize()
        if day_ts in fills_by_day.groups:
            for _, trade in fills_by_day.get_group(day_ts).iterrows():
                code = str(trade["ts_code"])
                amount = float(trade["amount"])
                fee = _fee(trade)
                side = str(trade["side"])
                shares = int(trade["shares"])
                last_price[code] = float(trade["price"])
                if side == "buy":
                    cash -= amount + fee
                    holdings[code] += shares
                elif side == "sell":
                    if shares > holdings[code]:
                        raise ValueError(
                            f"{code} 在 {day_ts.date()} 卖出 {shares} 超过持仓 {holdings[code]}"
                        )
                    cash += amount - fee
                    holdings[code] -= shares
                else:
                    raise ValueError(f"未知方向 {side}")

        market_value = 0.0
        for code, vol in holdings.items():
            if vol <= 0:
                continue
            px = close_map[code]
            hist = px[px.index <= day_ts]
            if hist.empty:
                raise KeyError(f"{code} 在 {day_ts.date()} 及之前无收盘价")
            last_price[code] = float(hist.iloc[-1])
            market_value += vol * last_price[code]

        nav = cash + market_value
        records.append({
            "date": day_ts,
            "cash": cash,
            "market_value": market_value,
            "nav": nav,
            "holding_count": sum(1 for v in holdings.values() if v > 0),
        })

    daily = pd.DataFrame(records).set_index("date")
    nav_series = daily["nav"] / initial_cash
    nav_series.name = "nav"
    return nav_series, daily


def replay_holdings(
    fills: pd.DataFrame,
    asof: pd.Timestamp,
    initial_cash: float,
) -> tuple[float, dict[str, int]]:
    """把成交回放到 asof（含当日），返回现金与持仓份数。"""
    cash = float(initial_cash)
    holdings: dict[str, int] = {}
    cutoff = pd.Timestamp(asof).normalize()
    for _, trade in fills.iterrows():
        if pd.Timestamp(trade["fill_date"]).normalize() > cutoff:
            break
        code = str(trade["ts_code"])
        shares = int(trade["shares"])
        amount = float(trade["amount"])
        fee = _fee(trade)
        side = str(trade["side"])
        holdings.setdefault(code, 0)
        if side == "buy":
            cash -= amount + fee
            holdings[code] += shares
        elif side == "sell":
            cash += amount - fee
            holdings[code] -= shares
        else:
            raise ValueError(f"未知方向 {side}")
    return cash, {c: s for c, s in holdings.items() if s != 0}
