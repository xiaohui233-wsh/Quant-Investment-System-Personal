# -*- coding: utf-8 -*-
"""风控页：对照 yaml 上限做持仓体检，规则可在页内改。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.hub_cache import cached_hub
from src.live.scope import position_frame, quotes_asof
from src.market_rules import instr_kind
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.plans.store import list_plan_prices
from src.risk.kris import MacroGate
from src.timing.adx import atr as atr_series
from src.watchlist.store import list_watchlist

GOLD_CODE = "XAUUSD.SPOT"
NEAR_RATIO = 0.80


def _pct_points(unit: float) -> float:
    return round(float(unit) * 100.0, 4)


def _status(weight: float, cap: float) -> str:
    if cap <= 0:
        return "正常"
    if weight > cap:
        return "超上限"
    if weight >= cap * NEAR_RATIO:
        return "接近上限"
    return "正常"


def _cash_from_fills(init_cash: float) -> float:
    path = LEDGER_DIR / "fills.csv"
    if not path.exists():
        return float(init_cash)
    df = pd.read_csv(path)
    if df.empty:
        return float(init_cash)
    cash = float(init_cash)
    for _, row in df.iterrows():
        amount = float(row["amount"] or 0)
        fee = float(row.get("commission") or 0) + float(row.get("transfer_fee") or 0) + float(
            row.get("stamp_tax") or 0
        )
        side = str(row.get("side") or "").strip().lower()
        if side == "buy":
            cash -= amount + fee
        elif side == "sell":
            cash += amount - fee
        else:
            raise ValueError(f"fills 方向无法识别: {side}")
    return cash


def _atr_value(bars: pd.DataFrame, period: int) -> float | None:
    if bars is None or len(bars) < period + 1:
        return None
    s = atr_series(
        bars["high"].astype(float),
        bars["low"].astype(float),
        bars["close"].astype(float),
        n=period,
    ).dropna()
    if s.empty:
        return None
    v = float(s.iloc[-1])
    if v <= 0:
        return None
    return v


def _prev_close(bars: pd.DataFrame) -> float | None:
    if bars is None or len(bars) < 2:
        return None
    v = float(bars["close"].iloc[-2])
    return v if v > 0 else None


def _shares(row: dict) -> int:
    try:
        return int(float(row.get("shares") or 0))
    except (TypeError, ValueError):
        return 0


def _qfq_last(bars: pd.DataFrame | None, n: int = 0) -> float | None:
    """前复权现价（观察列表跟实盘页同一口径）；n 往前推几根。"""
    if bars is None or len(bars) < n + 1:
        return None
    return float(bars["close_qfq"].iloc[-1 - n])


def _qfq_pct(bars: pd.DataFrame | None, n: int = 1) -> float | None:
    c0 = _qfq_last(bars, 0)
    c1 = _qfq_last(bars, n)
    if c0 is None or not c1:
        return None
    return round((c0 / c1 - 1.0) * 100, 2)


def _plan_prices() -> dict[str, dict]:
    return list_plan_prices()


def _plan_hits(last: float | None, plan: dict) -> list[str]:
    if last is None:
        return []
    hits: list[str] = []
    stop = plan.get("stop")
    target = plan.get("target")
    trigger = plan.get("trigger")
    if stop is not None and last <= stop:
        hits.append("收盘触及止损")
    if target is not None and last >= target:
        hits.append("收盘触及止盈")
    if trigger is not None and last >= trigger:
        hits.append("收盘触及进场")
    return hits


def _read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"无法解析 {path.name}: {e}") from e


def _env_bar(settings: dict, hub: DataHub) -> list[dict]:
    items: list[dict] = []
    try:
        from src.db.connector import DbClient
        from src.morning.macro_view import load_rate_snapshot

        with DbClient(settings) as db:
            rates = load_rate_snapshot(db)
    except Exception:
        rates = {}

    for key, label in (("cn_10y", "中国10Y"), ("us_10y", "美国10Y")):
        pack = rates.get(key) or {}
        items.append({
            "key": key,
            "label": label,
            "value": pack.get("value"),
            "suffix": "%" if pack.get("value") is not None else "",
            "asof": pack.get("asof") or "",
            "chg": pack.get("chg_bp"),
            "chg_suffix": "bp",
        })

    gold = {"key": "gold", "label": "黄金", "value": None, "suffix": "", "asof": "", "chg": None, "chg_suffix": "%"}
    if hub.has_bars(GOLD_CODE):
        bars = hub.bars(GOLD_CODE)
        last = float(bars["close"].iloc[-1])
        gold["value"] = round(last, 2)
        gold["asof"] = bars.index[-1].strftime("%Y-%m-%d")
        prev = _prev_close(bars)
        if prev:
            gold["chg"] = round((last / prev - 1.0) * 100.0, 2)
    items.append(gold)

    fear = _read_json(OUTPUT_DIR / "alerts" / "fear_latest.json") or {}
    vix = fear.get("vix") or {}
    vix_val = vix.get("value")
    vix_level = vix.get("risk_level") or ""
    if vix_val is not None:
        gate = MacroGate()
        gate.update_vix(float(vix_val))
        vix_level = vix_level or gate.risk_level
    items.append({
        "key": "vix",
        "label": "VIX",
        "value": vix_val,
        "suffix": f" {vix_level}".rstrip() if vix_val is not None else "",
        "asof": str(vix.get("asof") or ""),
        "chg": vix.get("chg_pct"),
        "chg_suffix": "%",
    })

    from src.intel.qvix import load_qvix_latest

    qv = load_qvix_latest() or {}
    qrow = qv.get("qvix") or {}
    q_val = qrow.get("value")
    q_level = qrow.get("risk_level") or ""
    if q_val is not None:
        gate = MacroGate()
        gate.update_qvix(float(q_val))
        q_level = q_level or gate.risk_level
    items.append({
        "key": "qvix",
        "label": "QVIX",
        "value": q_val,
        "suffix": f" {q_level}".rstrip() if q_val is not None else "",
        "asof": str(qrow.get("asof") or ""),
        "chg": qrow.get("chg_pct"),
        "chg_suffix": "%",
    })
    return items


def _rules_view(acc: dict, kris: dict) -> dict:
    pre = kris.get("pre_trade") or {}
    brk = kris.get("circuit_breaker") or {}
    return {
        "init_cash": float(acc["init_cash"]),
        "max_stocks": int(acc["max_stocks"]),
        "max_stock_weight_pct": _pct_points(acc["max_stock_weight"]),
        "max_gross_weight_pct": _pct_points(acc["max_gross_weight"]),
        "risk_pct": _pct_points(acc["risk_pct"]),
        "atr_period": int(acc["atr_period"]),
        "atr_stop_mult": float(acc["atr_stop_mult"]),
        "max_daily_loss_pct": _pct_points(brk["max_daily_loss_pct"]),
        "atr_stop_multiplier": float(brk["atr_stop_multiplier"]),
        "max_order_amount": float(pre["max_order_amount"]),
        "price_collar_pct": _pct_points(pre["price_collar_pct"]),
        "atr_risk_pct": _pct_points(pre["atr_risk_pct"]),
        "atr_overshoot_ratio": float(pre["atr_overshoot_ratio"]),
    }


def _findings(book: dict, positions: list[dict], watch: list[dict]) -> list[dict]:
    """只列本页体检结果，不掺研究日志。"""
    rows: list[dict] = []

    def add(level: str, text: str) -> None:
        rows.append({"level": level, "text": text})

    if book["gross_status"] != "正常":
        add(
            "over" if book["gross_status"] == "超上限" else "near",
            f"合计仓位 {book['gross_pct']}% ，上限 {book['gross_cap_pct']}%（{book['gross_status']}）",
        )
    if book["names_status"] != "正常":
        add(
            "over" if book["names_status"] == "超上限" else "near",
            f"持股 {book['names']}/{book['names_cap']}（{book['names_status']}）",
        )
    if book["daily_status"] != "正常":
        add(
            "over" if book["daily_status"] == "超上限" else "near",
            f"当日浮动 {book['day_pnl_pct']}% ，熔断线 {book['halt_pct']}%（{book['daily_status']}）",
        )
    for p in positions:
        if p["status"] != "正常":
            add(
                "over" if p["status"] == "超上限" else "near",
                f"{p['ts_code']} {p['name']} 占净值 {p['weight_pct']}%（{p['status']}）",
            )
        if p.get("stop_hit"):
            add("over", f"{p['ts_code']} {p['name']} 收盘已跌破止损价 {p.get('stop_price')}")
        elif p.get("stop_dist_pct") is not None and p["stop_dist_pct"] < 1:
            add(
                "near",
                f"{p['ts_code']} {p['name']} 离止损只剩 {p['stop_dist_pct']}%",
            )
    for w in watch:
        for h in w.get("hits") or []:
            add("over", f"{w['ts_code']} {w['name']} {h}")
        if w.get("has_plan") and w.get("stop") is None and w.get("target") is None:
            add("near", f"{w['ts_code']} {w['name']} 计划未写止损/止盈价")
    return rows


def risk_snapshot() -> dict:
    settings = load_settings()
    acc = settings["account"]
    kris = (settings.get("risk") or {}).get("kris") or {}
    rules = _rules_view(acc, kris)
    positions_df, _ = position_frame()
    pos_raw = [r for r in positions_df.to_dict(orient="records") if _shares(r) > 0]
    watch_raw = [
        {
            "ts_code": str(w.get("ts_code") or "").strip().upper(),
            "name": str(w.get("name") or "").strip(),
        }
        for w in list_watchlist()
        if str(w.get("ts_code") or "").strip()
    ]

    codes: list[str] = []
    for p in pos_raw:
        c = str(p.get("ts_code") or "").strip().upper()
        if c and c not in codes:
            codes.append(c)
    for w in watch_raw:
        c = str(w.get("ts_code") or "").strip().upper()
        if c and c not in codes:
            codes.append(c)
    if GOLD_CODE not in codes:
        codes.append(GOLD_CODE)

    hub = cached_hub(settings, codes)
    plans = _plan_prices()
    period = int(rules["atr_period"])
    stop_mult = float(rules["atr_stop_mult"])
    cap_single = float(acc["max_stock_weight"])
    cap_gross = float(acc["max_gross_weight"])
    halt_pct = float((kris.get("circuit_breaker") or {})["max_daily_loss_pct"])

    cash = _cash_from_fills(float(acc["init_cash"]))
    market_value = 0.0
    day_pnl = 0.0
    positions: list[dict] = []
    for p in pos_raw:
        code = str(p["ts_code"]).strip().upper()
        shares = int(p["shares"])
        bars = hub.bars(code) if hub.has_bars(code) else None
        last_f = float(bars["close"].iloc[-1]) if bars is not None and len(bars) else None
        mv = shares * last_f if last_f is not None else None
        if mv is not None:
            market_value += mv
        if last_f is not None:
            prev = _prev_close(bars) if bars is not None else None
            if prev is not None:
                day_pnl += shares * (last_f - prev)
        atr_v = _atr_value(bars, period) if bars is not None else None
        cost = float(p.get("cost_price") or 0)
        float_pnl = (last_f - cost) * shares if last_f is not None and cost > 0 else None
        float_pnl_pct = (last_f / cost - 1.0) * 100.0 if float_pnl is not None else None
        stop_px = None
        if atr_v is not None and cost > 0:
            raw = cost - stop_mult * atr_v
            stop_px = round(raw, 4) if raw > 0 else None
        dist_pct = None
        stop_gap = None
        stop_hit = False
        atr_pct = None
        if last_f is not None and atr_v is not None and last_f > 0:
            atr_pct = round(atr_v / last_f * 100.0, 2)
        if last_f is not None and stop_px is not None:
            stop_gap = round(last_f - stop_px, 4)
            dist_pct = round((last_f - stop_px) / last_f * 100.0, 2)
            stop_hit = last_f <= stop_px
        positions.append({
            "ts_code": code,
            "name": hub.name_of(code),
            "shares": shares,
            "cost_price": cost,
            "last_price": last_f,
            "market_value": round(mv, 2) if mv is not None else None,
            "float_pnl": float_pnl,
            "float_pnl_pct": float_pnl_pct,
            "atr": round(atr_v, 4) if atr_v is not None else None,
            "atr_pct": atr_pct,
            "stop_price": stop_px,
            "stop_gap": stop_gap,
            "stop_dist_pct": dist_pct,
            "stop_hit": stop_hit,
            "weight_pct": None,
            "status": "正常",
        })

    equity = cash + market_value
    if equity <= 0:
        raise ValueError("账户净值非正，请检查初始资金与成交记录")
    gross_pct = market_value / equity * 100.0
    for row in positions:
        mv = row["market_value"]
        w = (mv / equity) if mv is not None else 0.0
        row["weight_pct"] = round(w * 100.0, 2)
        row["status"] = _status(w, cap_single)

    n_held = len(positions)
    n_cap = int(acc["max_stocks"])
    if n_held > n_cap:
        names_status = "超上限"
    elif n_held >= n_cap * NEAR_RATIO:
        names_status = "接近上限"
    else:
        names_status = "正常"

    day_pnl_pct = day_pnl / equity * 100.0
    if day_pnl_pct <= -_pct_points(halt_pct):
        daily_status = "超上限"
    elif day_pnl_pct <= -_pct_points(halt_pct) * NEAR_RATIO:
        daily_status = "接近上限"
    else:
        daily_status = "正常"

    watch_codes = {str(w.get("ts_code") or "").strip().upper() for w in watch_raw}
    hold_codes = {r["ts_code"] for r in positions}
    watch: list[dict] = []
    for w in watch_raw:
        code = str(w.get("ts_code") or "").strip().upper()
        plan = plans.get(code) or {}
        bars = hub.bars(code) if hub.has_bars(code) else None
        last_f = _qfq_last(bars)
        hits = _plan_hits(last_f, plan)
        atr_v = _atr_value(bars, period) if bars is not None else None
        ref_stop = None
        if last_f is not None and atr_v is not None:
            raw = last_f - stop_mult * atr_v
            ref_stop = round(raw, 4) if raw > 0 else None
        watch.append({
            "ts_code": code,
            "name": w.get("name") or hub.name_of(code),
            "kind": instr_kind(code),
            "last_price": last_f,
            "pct_1d": _qfq_pct(bars),
            "stop": plan.get("stop"),
            "target": plan.get("target"),
            "trigger": plan.get("trigger"),
            "has_plan": bool(plan.get("has_plan")),
            "hits": hits,
            "atr": round(atr_v, 4) if atr_v is not None else None,
            "ref_stop": ref_stop,
            "in_book": code in hold_codes,
        })
    for code, plan in plans.items():
        if code in watch_codes:
            continue
        last_f = None
        name = code
        if hub.has_bars(code):
            bars = hub.bars(code)
            last_f = float(bars["close"].iloc[-1])
            name = hub.name_of(code)
        watch.append({
            "ts_code": code,
            "name": name,
            "kind": "",
            "last_price": last_f,
            "pct_1d": None,
            "stop": plan.get("stop"),
            "target": plan.get("target"),
            "trigger": plan.get("trigger"),
            "has_plan": True,
            "hits": _plan_hits(last_f, plan),
            "atr": None,
            "ref_stop": None,
            "in_book": code in hold_codes,
        })

    book = {
        "cash": round(cash, 2),
        "market_value": round(market_value, 2),
        "equity": round(equity, 2),
        "gross_pct": round(gross_pct, 2),
        "gross_cap_pct": rules["max_gross_weight_pct"],
        "gross_status": _status(gross_pct / 100.0, cap_gross),
        "names": n_held,
        "names_cap": n_cap,
        "names_status": names_status,
        "day_pnl": round(day_pnl, 2),
        "day_pnl_pct": round(day_pnl_pct, 2),
        "halt_pct": rules["max_daily_loss_pct"],
        "daily_status": daily_status,
        "quotes_asof": quotes_asof(codes) or "",
    }
    return {
        "ok": True,
        "rules": rules,
        "book": book,
        "env": _env_bar(settings, hub),
        "positions": positions,
        "watch": watch,
        "findings": _findings(book, positions, watch),
        "note": "规则写回配置后立刻用于本页体检；只提醒，不锁账户、不改成交。",
    }
