# -*- coding: utf-8 -*-
"""
Polymarket 预测市场快照。

Polymarket 情绪快照（改写自 sentiment-analysis 参考实现）：
去掉运行时 pip 安装；结果写入 outputs/alerts；资产映射改为提醒文案，不改仓。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import httpx

from src.alerts.store import append_alert
from src.paths import OUTPUT_DIR

# 本机直连 gamma-api.polymarket.com 超时；经 polymarketanalytics 的 pm-proxy 转 public-search
PMA_PROXY = "https://data-api.polymarketanalytics.com/v1/pm-proxy"
GAMMA_PUBLIC_SEARCH = "https://gamma-api.polymarket.com/public-search"

DEFAULT_KEYWORDS = [
    "China",
    "tariff",
    "Fed",
    "recession",
    "oil",
    "gold",
    "inflation",
]

# EVENT_ASSET_MAP 保留为提醒模板，禁止映射成自动仓位
EVENT_REMINDER_MAP = {
    "war": {
        "high_prob": "观察避险资产与科技股波动，建议暂停加杠杆开新仓",
        "low_prob": "风险情绪或修复，仍须人工确认后再调仓",
    },
    "ceasefire": {
        "high_prob": "冲突缓和预期升温，原油相关仓位仅作观察",
        "low_prob": "冲突或持续，维持观察、不自动加减仓",
    },
    "tariff": {
        "high_prob": "关税冲击预期偏高，出口链宜人工复核",
        "low_prob": "贸易环境或改善，不构成自动买入",
    },
    "recession": {
        "high_prob": "衰退概率偏高：建议审慎开新仓",
        "low_prob": "衰退定价偏低：仍按原策略，不自动加仓",
    },
    "interest rate": {
        "high_prob": "加息/高利率定价偏强，成长风格宜观察",
        "low_prob": "降息预期升温，不自动切换风格",
    },
    "fed": {
        "high_prob": "美联储相关合约定价偏强，利率敏感资产仅观察",
        "low_prob": "联储定价偏弱，不自动改仓",
    },
    "gold": {
        "high_prob": "金价相关合约定价偏强，仅观察不自动加减仓",
        "low_prob": "金价相关合约偏弱，不构成自动卖出",
    },
    "inflation": {
        "high_prob": "通胀预期偏高，利率相关资产宜人工复核",
        "low_prob": "通胀预期偏低，不自动切换仓位",
    },
    "oil": {
        "high_prob": "油价相关合约定价偏强，仅作宏观观察",
        "low_prob": "油价相关合约偏弱，不自动改仓",
    },
}


def fetch_events(keyword: str, limit: int = 20, proxy_url: str = PMA_PROXY) -> list[dict]:
    """经 polymarketanalytics pm-proxy 调 Gamma public-search，失败直接抛出。"""
    target = f"{GAMMA_PUBLIC_SEARCH}?{urlencode({'q': keyword, 'limit': int(limit)})}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
    }
    resp = httpx.get(
        proxy_url,
        params={"url": target},
        headers=headers,
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict):
        events = data.get("events")
        if events is None:
            raise ValueError(f"代理返回无 events: keys={list(data.keys())[:8]}")
        return events
    if isinstance(data, list):
        return data
    raise ValueError(f"代理返回无法解析: {type(data).__name__}")


def parse_markets(events: list[dict], min_volume: float = 0) -> list[dict]:
    markets = []
    for event in events:
        event_title = event.get("title", "")
        event_id = event.get("id", "")
        for market in event.get("markets", []):
            outcome_prices = market.get("outcomePrices", "[]")
            if isinstance(outcome_prices, str):
                try:
                    prices = json.loads(outcome_prices)
                except (json.JSONDecodeError, TypeError):
                    prices = [0, 0]
            else:
                prices = outcome_prices
            yes_price = float(prices[0]) if len(prices) > 0 else 0
            no_price = float(prices[1]) if len(prices) > 1 else 0
            volume = _market_volume(market)
            if volume < min_volume:
                continue
            liquidity = float(market.get("liquidity", 0) or 0)
            yes_pct = round(yes_price * 100, 1)
            no_pct = round(no_price * 100, 1)
            if yes_pct >= 80:
                signal_strength = "极强确定性"
            elif yes_pct >= 60:
                signal_strength = "较强倾向"
            elif yes_pct >= 40:
                signal_strength = "不确定"
            elif yes_pct >= 20:
                signal_strength = "较强否定"
            else:
                signal_strength = "极强否定"
            markets.append({
                "event_id": event_id,
                "event_title": event_title,
                "market_id": market.get("id", ""),
                "question": market.get("question", ""),
                "yes_probability": yes_pct,
                "no_probability": no_pct,
                "volume_usd": round(volume, 2),
                "volume_display": _format_volume(volume),
                "liquidity_usd": round(liquidity, 2),
                "signal_strength": signal_strength,
                "end_date": market.get("endDate", ""),
            })
    markets.sort(key=lambda x: x["volume_usd"], reverse=True)
    return markets


def _market_volume(market: dict) -> float:
    """Gamma 接口成交量字段不统一，按现用字段取第一个有效正数。"""
    for key in ("volumeNum", "volume24hr", "volume"):
        raw = market.get(key)
        if raw is None or raw == "":
            continue
        try:
            n = float(str(raw).replace(",", ""))
        except (TypeError, ValueError):
            continue
        if n > 0:
            return n
    return 0.0


def _format_volume(volume: float) -> str:
    if volume >= 1_000_000_000:
        return f"${volume / 1_000_000_000:.1f}B"
    if volume >= 1_000_000:
        return f"${volume / 1_000_000:.1f}M"
    if volume >= 1_000:
        return f"${volume / 1_000:.1f}K"
    return f"${volume:.0f}"


def detect_smart_money_signals(markets: list[dict]) -> list[dict]:
    if not markets:
        return []
    volumes = [m["volume_usd"] for m in markets if m["volume_usd"] > 0]
    if not volumes:
        return []
    avg_volume = sum(volumes) / len(volumes)
    signals = []
    for m in markets:
        reasons = []
        if m["volume_usd"] > avg_volume * 3:
            reasons.append(f"交易量 {m['volume_display']} 远超均值 {_format_volume(avg_volume)}")
        if m["yes_probability"] >= 85 or m["yes_probability"] <= 15:
            direction = "Yes" if m["yes_probability"] >= 85 else "No"
            prob = m["yes_probability"] if direction == "Yes" else m["no_probability"]
            reasons.append(f"概率高度倾向 {direction}({prob}%)")
        if m["liquidity_usd"] > 1_000_000 and (m["yes_probability"] >= 70 or m["yes_probability"] <= 30):
            reasons.append(f"高流动性 {_format_volume(m['liquidity_usd'])}")
        if reasons:
            signals.append({
                "question": m["question"],
                "yes_probability": m["yes_probability"],
                "volume": m["volume_display"],
                "signal_reasons": reasons,
                "alert_level": "高" if len(reasons) >= 2 else "中",
            })
    return signals


def generate_reminders(markets: list[dict]) -> list[dict]:
    """资产情绪建议改为提醒，不映射仓位系数。"""
    reminders = []
    seen = set()
    for m in markets:
        q = (m.get("question") or "").lower()
        for event_type, texts in EVENT_REMINDER_MAP.items():
            if event_type not in q:
                continue
            key = (event_type, m.get("market_id"))
            if key in seen:
                continue
            seen.add(key)
            prob = m["yes_probability"]
            if prob >= 60:
                body = texts["high_prob"]
            elif prob <= 30:
                body = texts["low_prob"]
            else:
                continue
            reminders.append({
                "trigger": f"{m['question']} (Yes {prob}%)",
                "volume": m["volume_display"],
                "body": f"{body}。仅提醒，不改仓。",
            })
            break
    return reminders


def _dedupe_markets(markets: list[dict]) -> list[dict]:
    seen: set[str] = set()
    unique: list[dict] = []
    for m in markets:
        mid = str(m.get("market_id") or "")
        if mid and mid in seen:
            continue
        if mid:
            seen.add(mid)
        unique.append(m)
    return unique


def run_polymarket_snapshot(settings: dict | None = None) -> dict[str, Any]:
    cfg = ((settings or {}).get("intel") or {}).get("polymarket") or {}
    keywords = list(cfg.get("keywords") or DEFAULT_KEYWORDS)
    min_volume = float(cfg.get("min_volume", 10000))
    top_n = int(cfg.get("top_n", 20))
    proxy_url = str(cfg.get("proxy_url") or PMA_PROXY)

    all_markets: list[dict] = []
    errors: list[str] = []
    for keyword in keywords:
        try:
            events = fetch_events(keyword, limit=top_n, proxy_url=proxy_url)
        except Exception as e:
            errors.append(f"{keyword}: {type(e).__name__}: {e}")
            continue
        if not events:
            continue
        all_markets.extend(parse_markets(events, min_volume=min_volume))
    all_markets = _dedupe_markets(all_markets)
    signals = detect_smart_money_signals(all_markets)
    reminders = generate_reminders(all_markets)

    for s in signals:
        if s.get("alert_level") == "高":
            append_alert(
                "WARN",
                "Polymarket 聪明钱",
                f"{s['question'][:80]} Yes={s['yes_probability']}% {s['volume']}。仅提醒。",
                source="polymarket",
            )
    for r in reminders[:5]:
        append_alert("INFO", "预测市场观察", f"{r['trigger']} → {r['body']}", source="polymarket")

    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "keywords": keywords,
        "min_volume": min_volume,
        "source": "polymarketanalytics pm-proxy / public-search",
        "total_markets": len(all_markets),
        "markets": all_markets[:30],
        "smart_money_signals": signals[:15],
        "reminders": reminders,
        "errors": errors,
        "note": "预测市场不映射自动仓位；见提醒流。",
    }
    if errors and not all_markets:
        payload["error"] = "；".join(errors)
        payload["ok"] = False
    else:
        payload["ok"] = True
    out_dir = OUTPUT_DIR / "alerts"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "polymarket_latest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["file"] = "alerts/polymarket_latest.json"
    return payload


def load_polymarket_latest() -> dict | None:
    path = OUTPUT_DIR / "alerts" / "polymarket_latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
