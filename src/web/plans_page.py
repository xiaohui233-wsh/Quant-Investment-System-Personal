# -*- coding: utf-8 -*-
"""交易计划看板：观察 + 持仓 + 已有计划，对照现价。"""
from __future__ import annotations

from src.config import load_settings
from src.data.hub_cache import cached_hub
from src.live.scope import position_frame
from src.plans.store import list_plan_prices
from src.watchlist.store import list_watchlist


def _pct_chg(bars) -> float | None:
    if bars is None or len(bars) < 2:
        return None
    c0 = float(bars["close"].iloc[-1])
    c1 = float(bars["close"].iloc[-2])
    if not c1:
        return None
    return round((c0 / c1 - 1.0) * 100, 2)


def _shares(row: dict) -> int:
    try:
        return int(float(row.get("shares") or 0))
    except (TypeError, ValueError):
        return 0


def _status(last: float | None, plan: dict) -> str:
    if not plan.get("has_plan"):
        return "无计划"
    stop = plan.get("stop")
    target = plan.get("target")
    trigger = plan.get("trigger")
    if stop is None and target is None and trigger is None:
        return "未写价"
    if last is None:
        return "已写价"
    if stop is not None and last <= stop:
        return "触及止损"
    if target is not None and last >= target:
        return "触及止盈"
    if trigger is not None and last >= trigger:
        return "触及进场"
    if stop is not None and last > 0:
        dist = round((last - stop) / last * 100.0, 1)
        return f"离止损 {dist}%"
    return "已写价"


def plan_board() -> dict:
    settings = load_settings()
    positions, _ = position_frame()
    watch_raw = list_watchlist()
    pos_raw = [r for r in positions.to_dict(orient="records") if _shares(r) > 0]
    plans = list_plan_prices()

    codes: list[str] = []
    names: dict[str, str] = {}
    sources: dict[str, list[str]] = {}

    def add(code: str, name: str, src: str) -> None:
        c = (code or "").strip().upper()
        if not c:
            return
        if c not in codes:
            codes.append(c)
        if name and not names.get(c):
            names[c] = name
        bucket = sources.setdefault(c, [])
        if src not in bucket:
            bucket.append(src)

    for p in pos_raw:
        add(str(p.get("ts_code") or ""), "", "持仓")
    for w in watch_raw:
        add(str(w.get("ts_code") or ""), str(w.get("name") or ""), "观察")
    for code in plans:
        add(code, "", "计划")

    hub = cached_hub(settings, codes) if codes else None
    rows: list[dict] = []
    missing = 0
    for code in codes:
        last_f = None
        pct = None
        asof = ""
        name = names.get(code) or code
        if hub is not None:
            if name == code:
                name = hub.name_of(code)
            if hub.has_bars(code):
                bars = hub.bars(code)
                last_f = round(float(bars["close"].iloc[-1]), 4)
                pct = _pct_chg(bars)
                asof = str(bars.index[-1].date()) if hasattr(bars.index[-1], "date") else ""
        plan = plans.get(code) or {}
        has_plan = bool(plan.get("has_plan"))
        status = _status(last_f, plan if has_plan else {})
        if not has_plan or status == "未写价":
            missing += 1
        rows.append({
            "ts_code": code,
            "name": name,
            "source": " / ".join(sources.get(code) or []),
            "last_price": last_f,
            "pct_1d": pct,
            "asof": asof,
            "stop": plan.get("stop"),
            "target": plan.get("target"),
            "trigger": plan.get("trigger"),
            "has_plan": has_plan,
            "status": status,
        })
    return {
        "ok": True,
        "count": len(rows),
        "missing": missing,
        "rows": rows,
    }
