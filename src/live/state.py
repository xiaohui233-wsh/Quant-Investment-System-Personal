# -*- coding: utf-8 -*-
"""实盘页状态与账户日更（只刷持仓+观察，不出过渡组合信号）。"""
from __future__ import annotations

from typing import Any

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.hub_cache import cached_hub
from src.live.scope import position_frame, update_scope
from src.market_rules import instr_kind, is_etf
from src.watchlist.store import list_watchlist

_SESSION_CLOSE_HOUR = 15


def _as_shares(v) -> int:
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "":
        return 0
    return int(float(v))


def _open_days(hub: DataHub) -> pd.DatetimeIndex:
    cal = hub.trade_cal
    if cal is None or cal.empty:
        raise RuntimeError("交易日历为空，请先在系统页更新行情")
    open_mask = cal["is_open"].astype(int) == 1
    return pd.DatetimeIndex(pd.to_datetime(cal.loc[open_mask, "cal_date"])).normalize().sort_values()


def _required_asof(hub: DataHub) -> pd.Timestamp:
    today = pd.Timestamp.today().normalize()
    now = pd.Timestamp.now()
    days = _open_days(hub)
    past = days[days <= today]
    if past.empty:
        raise RuntimeError("交易日历无可用开市日，请先更新 trade_cal")
    cal_latest = past[-1]
    if cal_latest < today:
        return cal_latest
    close_at = cal_latest + pd.Timedelta(hours=_SESSION_CLOSE_HOUR)
    if now < close_at:
        if len(past) < 2:
            raise RuntimeError("交易日历不足以解析上一开市日")
        return past[-2]
    return cal_latest


def _bar_dates(hub: DataHub, codes: list[str]) -> dict[str, pd.Timestamp]:
    out: dict[str, pd.Timestamp] = {}
    for code in codes:
        if not hub.has_bars(code):
            continue
        out[code] = pd.Timestamp(hub.bars(code).index[-1]).normalize()
    return out


def check_data_ready(
    hub: DataHub,
    codes: list[str],
) -> tuple[bool, pd.Timestamp, pd.Timestamp | None, list[str]]:
    required = _required_asof(hub)
    dates = _bar_dates(hub, codes)
    missing = [c for c in codes if c not in dates]
    stale = [c for c, d in dates.items() if d < required]
    bad = missing + stale
    local_min = min(dates.values()) if dates else None
    return (len(bad) == 0), required, local_min, bad


def _bar_pct(bars: pd.DataFrame, n: int) -> float | None:
    if bars is None or len(bars) < n + 1 or "close_qfq" not in bars.columns:
        return None
    c0 = float(bars["close_qfq"].iloc[-1])
    c1 = float(bars["close_qfq"].iloc[-1 - n])
    if not c1:
        return None
    return round((c0 / c1 - 1.0) * 100, 2)


def _enrich_positions(positions: pd.DataFrame, hub: DataHub) -> tuple[list[dict], str]:
    rows: list[dict] = []
    asof_dates: list[str] = []
    for _, row in positions.iterrows():
        code = str(row["ts_code"]).strip().upper()
        sh = _as_shares(row.get("shares"))
        if sh <= 0 or not code:
            continue
        cost = float(row["cost_price"]) if pd.notna(row.get("cost_price")) and str(row.get("cost_price")).strip() else 0.0
        name = hub.name_of(code)
        last_px = None
        asof = ""
        float_pnl = None
        float_pnl_pct = None
        if hub.has_bars(code):
            bars = hub.bars(code)
            last_px = float(bars["close"].iloc[-1])
            asof = bars.index[-1].strftime("%Y-%m-%d")
            asof_dates.append(asof)
            if cost > 0:
                float_pnl = (last_px - cost) * sh
                float_pnl_pct = (last_px / cost - 1.0) * 100.0
        rows.append({
            "ts_code": code,
            "name": name,
            "is_stock": not is_etf(code),
            "shares": sh,
            "cost_price": cost,
            "last_price": last_px,
            "asof": asof,
            "float_pnl": float_pnl,
            "float_pnl_pct": float_pnl_pct,
        })
    quotes_asof = max(asof_dates) if asof_dates else ""
    return rows, quotes_asof


def _enrich_watchlist(hub: DataHub) -> list[dict]:
    rows: list[dict] = []
    for w in list_watchlist():
        code = str(w.get("ts_code") or "").strip().upper()
        if not code:
            continue
        name = str(w.get("name") or "").strip() or hub.name_of(code)
        last_price = None
        pct_1d = None
        asof = ""
        if hub.has_bars(code):
            bars = hub.bars(code)
            last_price = round(float(bars["close_qfq"].iloc[-1]), 3)
            pct_1d = _bar_pct(bars, 1)
            asof = bars.index[-1].strftime("%Y-%m-%d")
        rows.append({
            "ts_code": code,
            "name": name or code,
            "note": str(w.get("note") or "").strip(),
            "added_at": str(w.get("added_at") or ""),
            "kind": instr_kind(code),
            "last_price": last_price,
            "pct_1d": pct_1d,
            "asof": asof,
        })
    return rows


def get_live_page_state() -> dict[str, Any]:
    """实盘页：持仓、观察、行情是否齐。不再读过渡组合配置。"""
    settings = load_settings()
    messages: list[str] = []
    positions, sync_err = position_frame()
    if sync_err:
        messages.append(f"持仓重建: {sync_err}")

    scope = update_scope(positions)
    codes = scope["codes"]
    hub = cached_hub(settings, codes) if codes else DataHub(settings, codes=[])
    pos_rows, quotes_asof = _enrich_positions(positions, hub)
    watch_rows = _enrich_watchlist(hub)

    ready, required, local_min, bad = True, pd.Timestamp.today().normalize(), None, []
    if codes:
        try:
            ready, required, local_min, bad = check_data_ready(hub, codes)
        except RuntimeError as e:
            messages.append(str(e))
            ready = False

    code_picks = [
        {"ts_code": c, "name": hub.name_of(c)}
        for c in scope["holdings"] + [w for w in scope["watch"] if w not in scope["holdings"]]
    ]

    return {
        "action_items": [],
        "bookable_items": [],
        "portfolios": code_picks,
        "default_fill_date": pd.Timestamp.today().strftime("%Y-%m-%d"),
        "signal_date": "",
        "positions": pos_rows,
        "quotes_asof": quotes_asof,
        "data_ready": ready,
        "required_asof": f"{required:%Y-%m-%d}",
        "local_min": f"{local_min:%Y-%m-%d}" if local_min is not None else "",
        "stale_codes": bad,
        "messages": messages,
        "signal_brief": {"actions": [], "reminder_groups": [], "holds": 0},
        "watch_rows": watch_rows,
        "holdings_count": len(scope["holdings"]),
        "watch_count": len(scope["watch"]),
    }


def run_live_update(*, log_sink: list[str] | None = None) -> dict[str, Any]:
    """更新本账户（持仓+观察）行情，供实盘后台任务调用。"""
    from src.web.screen_api import run_data_update_api

    log = log_sink if log_sink is not None else []
    log.append("开始更新本账户行情（持仓 + 观察）…")
    try:
        out = run_data_update_api("account")
        log.append(out.get("message") or "行情已更新")
        ok = bool(out.get("ok", True))
    except Exception as e:
        log.append(f"[错误] {type(e).__name__}: {e}")
        return {"exit_code": 1, "data_ready": False, "stale_codes": [], "next_signal_day": ""}
    state = get_live_page_state()
    if not state["data_ready"]:
        log.append(
            f"[警告] 行情未齐（需要截至 {state['required_asof']}，"
            f"未齐: {', '.join(state['stale_codes']) or '无'}）"
        )
    else:
        log.append("行情已齐，可继续记账或看观察列表。")
    return {
        "exit_code": 0 if ok else 1,
        "data_ready": state["data_ready"],
        "stale_codes": state["stale_codes"],
        "next_signal_day": "",
    }
