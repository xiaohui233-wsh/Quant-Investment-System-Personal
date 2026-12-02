# -*- coding: utf-8 -*-
"""日更与看板名单：只认账本持仓（份数>0）+ 观察列表。"""
from __future__ import annotations

import pandas as pd

from src.config import load_settings
from src.data.warehouse import Warehouse
from src.ledger.positions import sync_positions_file
from src.market_rules import is_spot
from src.paths import LEDGER_DIR
from src.watchlist.store import list_watchlist

FILLS_FILE = LEDGER_DIR / "fills.csv"
POSITIONS_FILE = LEDGER_DIR / "positions.csv"


def position_frame() -> tuple[pd.DataFrame, str | None]:
    """由成交账本重建持仓，返回 (表, 告警)。账本非法时退回上次写出的 positions.csv。"""
    try:
        return sync_positions_file(FILLS_FILE, POSITIONS_FILE), None
    except ValueError as e:
        if POSITIONS_FILE.exists():
            return pd.read_csv(POSITIONS_FILE, dtype={"ts_code": str}), str(e)
        empty = pd.DataFrame(columns=[
            "ts_code", "shares", "cost_price", "buy_date", "stop_price", "leg", "grid_level",
        ])
        return empty, str(e)


def watch_codes() -> list[str]:
    """观察列表代码，去重保序。"""
    seen: list[str] = []
    for w in list_watchlist():
        c = str(w.get("ts_code") or "").strip().upper()
        if c and c not in seen:
            seen.append(c)
    return seen


def _shares(row) -> int:
    try:
        return int(float(row.get("shares") or 0))
    except (TypeError, ValueError):
        return 0


def update_scope(positions: pd.DataFrame | None = None) -> dict[str, list[str]]:
    """日更与看板统一口径：持仓（份数>0）+ 观察列表。"""
    if positions is None:
        positions, _ = position_frame()
    holdings = [
        str(r["ts_code"]).strip().upper()
        for _, r in positions.iterrows()
        if _shares(r) > 0 and str(r["ts_code"]).strip()
    ]
    watch = watch_codes()
    return {
        "holdings": list(dict.fromkeys(holdings)),
        "watch": watch,
        "codes": list(dict.fromkeys(holdings + watch)),
    }


def live_codes(positions: pd.DataFrame | None = None) -> list[str]:
    return update_scope(positions)["codes"]


def quotes_asof(codes: list[str]) -> str:
    """本地行情最新交易日（YYYY-MM-DD）。走 SQL 聚合，不建 DataHub。"""
    use = list(dict.fromkeys(str(c).strip().upper() for c in codes if str(c).strip()))
    if not use:
        return ""
    equity = [c for c in use if not is_spot(c)]
    spots = [c for c in use if is_spot(c)]
    wh = Warehouse(load_settings())
    try:
        marks = [wh.last_date_map("daily", "trade_date", equity)] if equity else []
        if spots and wh.exists("spot_daily"):
            marks.append(wh.last_date_map("spot_daily", "trade_date", spots))
    finally:
        wh.close()
    values = [v for m in marks for v in m.values()]
    if not values:
        return ""
    latest = max(values)
    return f"{latest[:4]}-{latest[4:6]}-{latest[6:8]}"
