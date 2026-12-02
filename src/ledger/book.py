# -*- coding: utf-8 -*-
"""手工入账：写入 fills.csv 并由成交重建持仓。"""
from __future__ import annotations

import pandas as pd

from src.config import load_settings
from src.ledger.positions import sync_positions_file
from src.market_rules import (
    commission_fee,
    is_etf,
    lot_size,
    normalize_ts_code,
    price_decimals,
    round_lot,
    stamp_rate,
    transfer_fee,
)
from src.paths import LEDGER_DIR

FILLS_FILE = LEDGER_DIR / "fills.csv"
POSITIONS_FILE = LEDGER_DIR / "positions.csv"


def _trade_fees(
    ts_code: str,
    side: str,
    fill_date: str,
    amount: float,
    costs: dict,
) -> tuple[float, float, float]:
    commission = round(
        commission_fee(amount, costs["commission_rate"], costs["min_commission"]), 2,
    )
    etf = is_etf(ts_code)
    xfer = 0.0 if etf else round(transfer_fee(amount, {"costs": costs}), 2)
    stamp = 0.0
    if side == "sell" and not etf:
        stamp = round(amount * stamp_rate(pd.Timestamp(fill_date), {"costs": costs}), 2)
    return commission, xfer, stamp


def _load_positions() -> pd.DataFrame:
    if not POSITIONS_FILE.exists():
        return pd.DataFrame(columns=[
            "ts_code", "shares", "cost_price", "buy_date", "stop_price", "leg", "grid_level",
        ])
    return pd.read_csv(POSITIONS_FILE, dtype={"ts_code": str})


def _book_one(row: list[str], costs: dict, positions: pd.DataFrame) -> str:
    if len(row) < 5:
        raise ValueError(f"字段不足（需 日期,代码,方向,价格,份数[,备注]）: {','.join(row)}")
    fill_date, raw_code, side, price_s, shares_s = row[:5]
    note = row[5] if len(row) > 5 else ""
    ts_code = normalize_ts_code(raw_code)
    if side not in ("buy", "sell"):
        raise ValueError(f"方向必须是 buy/sell: {side}")
    price = float(price_s)
    shares = int(shares_s)
    if price <= 0 or shares <= 0:
        raise ValueError(f"价格/份数必须为正: {price}, {shares}")
    lot = round_lot(shares, ts_code)
    if lot != shares or lot <= 0:
        raise ValueError(f"份数须为 {lot_size(ts_code)} 的整数倍: {shares}")

    amount = round(price * shares, 2)
    commission, xfer_fee, stamp_tax = _trade_fees(ts_code, side, fill_date, amount, costs)
    dec = price_decimals(ts_code)

    if not FILLS_FILE.exists():
        FILLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        FILLS_FILE.write_text(
            "fill_date,ts_code,side,price,shares,amount,commission,transfer_fee,stamp_tax,note\n",
            encoding="utf-8",
        )
    with FILLS_FILE.open("a", encoding="utf-8") as f:
        f.write(
            f"{fill_date},{ts_code},{side},{price:.{dec}f},{shares},{amount:.2f},"
            f"{commission:.2f},{xfer_fee:.2f},{stamp_tax:.2f},{note}\n"
        )

    buy_cost = amount + commission + (xfer_fee if side == "buy" else 0.0)
    hit = positions.index[positions["ts_code"] == ts_code]
    if side == "buy":
        if hit.empty:
            positions.loc[len(positions)] = {
                "ts_code": ts_code,
                "shares": shares,
                "cost_price": round(buy_cost / shares, 4),
                "buy_date": fill_date,
                "stop_price": "",
                "leg": "ledger",
                "grid_level": "",
            }
        else:
            i = hit[0]
            old_shares = int(positions.at[i, "shares"])
            old_cost = float(positions.at[i, "cost_price"] or 0)
            total = old_shares * old_cost + buy_cost
            positions.at[i, "shares"] = old_shares + shares
            positions.at[i, "cost_price"] = round(total / (old_shares + shares), 4)
        action = f"买入 {shares} 份 @ {price:.{dec}f}"
    else:
        if hit.empty:
            raise ValueError(f"{ts_code} 无持仓，不能卖出")
        i = hit[0]
        held = int(positions.at[i, "shares"])
        if shares > held:
            raise ValueError(f"{ts_code} 持仓仅 {held} 份，不能卖出 {shares} 份")
        positions.at[i, "shares"] = held - shares
        action = f"卖出 {shares} 份 @ {price:.{dec}f}"
    return f"已入账 {ts_code} {action}，金额 {amount:.2f}，佣金 {commission:.2f}，持仓已对齐"


def book_manual_fills(trades: list[dict]) -> tuple[list[str], list[str]]:
    """网页记账。每笔需 fill_date/ts_code/side/price/shares，note 可选。"""
    settings = load_settings()
    costs = settings["costs"]
    rows: list[list[str]] = []
    for t in trades:
        rows.append([
            str(t["fill_date"]).strip()[:10],
            normalize_ts_code(str(t["ts_code"])),
            str(t["side"]).strip().lower(),
            str(t["price"]).strip(),
            str(int(float(t["shares"]))),
            str(t.get("note") or "").strip(),
        ])
    ok_msgs: list[str] = []
    err_msgs: list[str] = []
    if not rows:
        return ok_msgs, err_msgs
    positions = _load_positions()
    for row in rows:
        try:
            ok_msgs.append(_book_one(row, costs, positions))
        except (ValueError, TypeError) as e:
            err_msgs.append(f"{','.join(str(x) for x in row)} -> {e}")
    if ok_msgs:
        sync_positions_file(FILLS_FILE, POSITIONS_FILE)
    return ok_msgs, err_msgs
