# -*- coding: utf-8 -*-
"""
团队工作流（日频）。

多角色工作流：投研读舆情 → 研究意向 → 风控审批 → 人 → 写建议单。
本仓库顺序实现同一路径，不引入 langgraph、不接柜台：
交易节点只写 outputs/suggestions，人在 /live 确认后记账。
熔断只打提醒，不锁账户。
"""
from __future__ import annotations

from datetime import datetime

from src.alerts.store import append_alert
from src.config import load_settings
from src.data.hub import DataHub
from src.intel.news_brief import latest_news, sentiment_zh
from src.intel.qvix import load_qvix_latest
from src.paths import OUTPUT_DIR
from src.risk.kris import Decision, Order, RiskManager
from src.suggestions.store import write_suggestion
from src.timing.adx import atr

_DECISION_ZH = {
    "approve": "通过",
    "warn": "警告",
    "reject": "拒绝",
    "halt": "熔断提醒",
}


def _decision_zh(value: str) -> str:
    return _DECISION_ZH.get(str(value or "").lower(), str(value or ""))


def _charles_view(ts_code: str) -> str:
    items = latest_news(ts_code, limit=8)
    if not items:
        return "无本地舆情；投研节点读库，不另起第二套助手。"
    parts = [f"{sentiment_zh(r.get('sentiment'))}: {r.get('title','')[:40]}" for r in items[:5]]
    return "；".join(parts)


def _news_text(ts_code: str) -> str:
    items = latest_news(ts_code, limit=20)
    return "\n".join(str(r.get("title") or "") for r in items)


def _portfolio_for(settings: dict, ts_code: str, hub: DataHub) -> dict:
    acc = settings.get("account") or {}
    capital = float(acc.get("init_cash", 1_000_000))
    prices, atrs, names = {}, {}, {}
    names[ts_code] = hub.name_of(ts_code)
    if hub.has_bars(ts_code):
        bars = hub.bars(ts_code)
        prices[ts_code] = float(bars["close"].iloc[-1])
        ohlc = bars.tail(60)
        if {"high_qfq", "low_qfq", "close_qfq"}.issubset(ohlc.columns):
            series = atr(ohlc["high_qfq"], ohlc["low_qfq"], ohlc["close_qfq"], n=14)
            if len(series.dropna()):
                atrs[ts_code] = float(series.dropna().iloc[-1])
    return {
        "total_asset": capital,
        "prices": prices,
        "atr": atrs,
        "names": names,
    }


def _feed_macro(kris: RiskManager) -> None:
    q = load_qvix_latest() or {}
    qv = (q.get("qvix") or {}).get("value")
    if qv is not None:
        kris.macro.update_qvix(float(qv))
        return
    fear_path = OUTPUT_DIR / "alerts" / "fear_latest.json"
    if fear_path.exists():
        import json
        fear = json.loads(fear_path.read_text(encoding="utf-8"))
        v = (fear.get("vix") or {}).get("value")
        if v is not None:
            kris.macro.update_vix(float(v))


def run_team_workflow(
    ts_code: str,
    side: str = "buy",
    amount: float | None = None,
    price: float | None = None,
    shares: int | None = None,
) -> dict:
    """研究意向 → 风控审批 → 写建议单。"""
    settings = load_settings()
    code = ts_code.strip()
    hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无日线: {code}")
    last_px = float(hub.bars(code)["close"].iloc[-1])
    px = float(price) if price else last_px
    init_cash = float((settings.get("account") or {}).get("init_cash") or 50000)
    amt = float(amount) if amount else init_cash
    qty = int(shares) if shares else int(amt / px / 100) * 100
    direction = "sell" if str(side).lower() in ("sell", "s") else "buy"

    charles = _charles_view(code)
    zoe_signal = {
        "stock_code": code,
        "direction": direction,
        "price": px,
        "amount": amt,
        "quantity": qty,
        "note": "研究意向，待风控审批",
    }

    cfg = (settings.get("risk") or {}).get("kris") or {}
    kris = RiskManager(config=cfg)
    _feed_macro(kris)
    kris.start_day(init_cash)
    order = Order(
        stock_code=code,
        direction=direction,
        amount=amt,
        price=px,
        quantity=qty,
    )
    portfolio = _portfolio_for(settings, code, hub)
    verdict = kris.approve(order, portfolio, context={"news_text": _news_text(code)})

    level = "INFO"
    if verdict.decision in (Decision.REJECT, Decision.HALT):
        level = "WARN"
    elif verdict.decision == Decision.WARN:
        level = "WARN"
    append_alert(
        level,
        f"风控 {_decision_zh(verdict.decision.value)}",
        f"{code} {verdict.reason}。不锁账户、不下单。",
        source="workflow",
    )

    action = direction
    status = "pending_human"
    if verdict.decision in (Decision.REJECT, Decision.HALT):
        action = "hold"
        status = "rejected_reminder"
        qty = 0

    path = write_suggestion({
        "source": "team_workflow",
        "ts_code": code,
        "action": action,
        "shares": qty,
        "price": px,
        "reason": f"[风控 {_decision_zh(verdict.decision.value)}] {verdict.reason}",
        "charles_view": charles,
        "zoe_signal": zoe_signal,
        "kris": {
            "decision": verdict.decision.value,
            "rule": verdict.rule_name,
            "reason": verdict.reason,
            "max_position_pct": verdict.max_position_pct,
        },
        "status": status,
        "message": "交易节点只写建议单，不接柜台。",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    return {
        "ok": True,
        "ts_code": code,
        "kris_decision": verdict.decision.value,
        "kris_reason": verdict.reason,
        "suggestion_file": path.name,
        "charles_view": charles,
        "status": status,
        "note": "人确认后在实盘页入账；熔断仅为提醒。",
    }
