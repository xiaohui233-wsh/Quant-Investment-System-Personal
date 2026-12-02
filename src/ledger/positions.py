# -*- coding: utf-8 -*-
"""由 fills.csv 重建 positions.csv，避免手工改仓与成交不一致。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

COLS = ["ts_code", "shares", "cost_price", "buy_date", "stop_price", "leg", "grid_level"]


def rebuild_positions_from_fills(fills_path: Path) -> pd.DataFrame:
    """按成交时间顺序滚动计算持仓；只保留 fills 里出现过的代码。"""
    book: dict[str, dict] = {}

    if fills_path.exists():
        fills = pd.read_csv(fills_path, dtype={"ts_code": str})
        fills = fills.sort_values("fill_date", kind="stable")
        for _, r in fills.iterrows():
            code = str(r["ts_code"]).strip()
            if not code:
                continue
            if code not in book:
                book[code] = {
                    "shares": 0,
                    "cost_price": 0.0,
                    "buy_date": "",
                    "leg": "ledger",
                }
            side = str(r["side"]).strip()
            price = float(r["price"])
            shares = int(r["shares"])
            commission = float(r.get("commission", 0) or 0)
            xfer = float(r.get("transfer_fee", 0) or 0)
            fill_date = str(r["fill_date"])[:10]
            if shares <= 0 or price <= 0:
                raise ValueError(f"非法成交: {r.to_dict()}")
            if side == "buy":
                old_sh = book[code]["shares"]
                old_cost = book[code]["cost_price"]
                amount = price * shares + commission + xfer
                new_sh = old_sh + shares
                if old_sh == 0:
                    book[code]["buy_date"] = fill_date
                book[code]["shares"] = new_sh
                book[code]["cost_price"] = round(
                    (old_sh * old_cost + amount) / new_sh, 4,
                ) if new_sh else 0.0
            elif side == "sell":
                held = book[code]["shares"]
                if shares > held:
                    raise ValueError(
                        f"{code} 卖出 {shares} 份超过持仓 {held}，请核对 {fills_path.name}",
                    )
                book[code]["shares"] = held - shares
            else:
                raise ValueError(f"未知方向 {side}")

    rows = []
    for code in sorted(book):
        st = book[code]
        rows.append({
            "ts_code": code,
            "shares": int(st["shares"]),
            "cost_price": round(float(st["cost_price"]), 4) if st["shares"] > 0 else "",
            "buy_date": st["buy_date"] if st["shares"] > 0 else "",
            "stop_price": "",
            "leg": st["leg"],
            "grid_level": "",
        })
    return pd.DataFrame(rows, columns=COLS)


def sync_positions_file(
    fills_path: Path,
    positions_path: Path,
) -> pd.DataFrame:
    """重建并写回 positions.csv。"""
    df = rebuild_positions_from_fills(fills_path)
    positions_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(positions_path, index=False, encoding="utf-8")
    return df
