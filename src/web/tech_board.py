# -*- coding: utf-8 -*-
"""技术看板：按来源列表展示 ADX 阶段与涨跌（日频）。"""
from __future__ import annotations

from typing import Any

from src.config import load_settings
from src.data.hub_cache import cached_hub
from src.live.scope import position_frame, quotes_asof, update_scope
from src.market_rules import instr_kind
from src.tools.regime import regime_from_bars
from src.watchlist.store import list_watchlist
from src.web.response_cache import get_cached

# 每只标的的 ADX 只随行情水位变化，同一天反复开看板不必重算
REGIME_TTL_SEC = 600.0


def _pct_chg(bars, n: int = 1) -> float | None:
    if bars is None or len(bars) < n + 1:
        return None
    c0 = float(bars["close_qfq"].iloc[-1])
    c1 = float(bars["close_qfq"].iloc[-1 - n])
    if not c1:
        return None
    return round((c0 / c1 - 1.0) * 100, 2)


def watchlist_quotes() -> list[dict[str, Any]]:
    """观察列表附带名称、现价、日涨跌，供实盘页展示。"""
    items = list_watchlist()
    codes = [str(w.get("ts_code") or "").strip().upper() for w in items]
    codes = [c for c in codes if c]
    hub = cached_hub(load_settings(), codes) if codes else None
    rows: list[dict[str, Any]] = []
    for w in items:
        code = str(w.get("ts_code") or "").strip().upper()
        if not code:
            continue
        name = str(w.get("name") or "").strip()
        last_price = None
        pct_1d = None
        asof = ""
        if hub is not None:
            if not name:
                name = hub.name_of(code)
            if hub.has_bars(code):
                bars = hub.bars(code)
                last_price = round(float(bars["close_qfq"].iloc[-1]), 3)
                pct_1d = _pct_chg(bars, 1)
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


def _shortlist_codes() -> list[str]:
    from src.screen.shortlist_store import shortlist_codes

    return shortlist_codes()


def _regime_for_code(settings: dict, hub, code: str) -> dict[str, Any]:
    """带缓存的单票 ADX；缓存键含行情水位，数据一更新就换键。"""
    if not hub.has_bars(code):
        return {"error": f"本地无日线: {code}"}
    bars = hub.bars(code)
    asof = bars.index[-1].strftime("%Y%m%d")
    return get_cached(
        f"regime:{code}:{asof}",
        REGIME_TTL_SEC,
        lambda: regime_from_bars(settings, bars, code),
    )


def tech_board_rows(source: str = "auto") -> dict[str, Any]:
    """source: shortlist | holdings | auto（待诊断短名单 > 持仓观察）。过关表不进诊断页。"""
    settings = load_settings()
    positions, _ = position_frame()
    hold_codes = update_scope(positions)["codes"]
    src = (source or "auto").strip().lower()
    if src == "desk":
        src = "holdings"
    shortlist = _shortlist_codes()

    if src == "holdings":
        codes = hold_codes
        pool_label = "持仓与观察"
    elif src == "shortlist":
        codes = shortlist
        pool_label = "待诊断"
    else:
        if shortlist:
            codes = shortlist
            pool_label = "待诊断"
            src = "shortlist"
        else:
            codes = hold_codes
            pool_label = "持仓与观察"
            src = "holdings"

    if not codes:
        hint = (
            "还没有待诊断名单。到选股页在过关表勾选，点「保存勾选」。"
            if src == "shortlist"
            else "暂无标的。请先在实盘登记持仓或加入观察，也可在下方输入代码看日 K。"
        )
        return {
            "ok": True,
            "count": 0,
            "source": src,
            "pool_label": pool_label,
            "rows": [],
            "message": hint,
            "quotes_asof": "",
        }

    hub = cached_hub(settings, codes)
    rows: list[dict[str, Any]] = []
    share_map = {
        str(r["ts_code"]).strip().upper(): int(r["shares"])
        for _, r in positions.iterrows()
    }
    for code in codes:
        reg = _regime_for_code(settings, hub, code)
        shares = share_map.get(code.upper(), 0)
        pct_1d = None
        pct_5d = None
        last_price = None
        if hub.has_bars(code):
            bars = hub.bars(code)
            pct_1d = _pct_chg(bars, 1)
            pct_5d = _pct_chg(bars, 5)
            last_price = round(float(bars["close_qfq"].iloc[-1]), 3)
        item = {
            "ts_code": code,
            "name": hub.name_of(code),
            "shares": shares if shares > 0 else "",
            "in_book": shares > 0,
            "last_price": last_price,
            "pct_1d": pct_1d,
            "pct_5d": pct_5d,
        }
        if reg.get("error"):
            item["regime"] = "unknown"
            item["adx"] = None
            item["direction"] = None
            item["hint"] = reg.get("error", "—")
        else:
            item["regime"] = reg.get("regime")
            item["adx"] = reg.get("adx")
            item["adx_slope"] = reg.get("adx_slope")
            item["direction"] = reg.get("direction")
            item["hint"] = reg.get("hint")
            item["asof"] = reg.get("asof")
        rows.append(item)

    rows.sort(key=lambda r: (0 if r["in_book"] else 1, r["ts_code"]))

    return {
        "ok": True,
        "count": len(rows),
        "source": src,
        "pool_label": pool_label,
        "quotes_asof": quotes_asof(codes),
        "rows": rows,
    }
