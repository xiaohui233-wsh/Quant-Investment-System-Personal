# -*- coding: utf-8 -*-
"""VIX 快照 + 提醒文案（研究工具，不自动改仓）。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import httpx

from src.alerts.store import append_alert
from src.paths import OUTPUT_DIR

# 东方财富全球指数：CBOE 延迟 CSV 停在上一交易日，JSON 对本机 403
EM_VIX_SECID = "167.VIX"
EM_KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"

VIX_THRESHOLDS = [
    ("极度恐慌", 35),
    ("恐慌", 25),
    ("焦虑", 20),
    ("正常", 15),
    ("平静", 0),
]


def _classify_vix(v: float) -> str:
    for name, th in VIX_THRESHOLDS:
        if v >= th:
            return name
    return "平静"


def _parse_kline(raw: str) -> tuple[str, float] | None:
    parts = str(raw).split(",")
    if len(parts) < 3:
        return None
    asof = parts[0].strip()
    try:
        close = float(parts[2])
    except ValueError:
        return None
    if close != close:
        return None
    return asof, close


def fetch_vix(secid: str = EM_VIX_SECID) -> dict[str, Any]:
    """拉东方财富 VIX 日K，取最近一根有效收盘。"""
    resp = httpx.get(
        EM_KLINE_URL,
        params={
            "secid": secid,
            "klt": "101",
            "fqt": "1",
            "lmt": "5",
            "end": "20500101",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57",
        },
        timeout=15,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    resp.raise_for_status()
    klines = ((resp.json().get("data") or {}).get("klines")) or []
    parsed: list[tuple[str, float]] = []
    for raw in klines:
        row = _parse_kline(raw)
        if row is not None:
            parsed.append(row)
    if not parsed:
        raise ValueError("东方财富 VIX 日K 为空")
    asof, val = parsed[-1]
    out: dict[str, Any] = {
        "indicator": "VIX",
        "value": round(val, 2),
        "risk_level": _classify_vix(val),
        "asof": asof,
        "source": f"eastmoney {secid}",
    }
    if len(parsed) >= 2:
        prev = parsed[-2][1]
        if prev:
            out["chg"] = round(val - prev, 2)
            out["chg_pct"] = round((val / prev - 1.0) * 100.0, 2)
    return out


def run_fear_snapshot(settings: dict | None = None) -> dict:
    cfg = ((settings or {}).get("intel") or {}).get("vix") or {}
    secid = str(cfg.get("secid") or EM_VIX_SECID)
    error = None
    try:
        vix = fetch_vix(secid)
    except Exception as e:
        vix = None
        error = f"{type(e).__name__}: {e}"

    reminder = "VIX 仅作观察，不自动改仓。"
    if vix and vix["value"] >= 25:
        reminder = f"VIX={vix['value']}（{vix['risk_level']}）：建议审慎开新仓，见控制台提醒流。"
        append_alert("WARN", "VIX 阈值", reminder, source="fear_index")
    elif vix and vix["value"] >= 20:
        reminder = f"VIX={vix['value']}（{vix['risk_level']}）：偏高时仅作暂停开新仓类提醒，须人工确认。"
        append_alert("INFO", "VIX 观察", reminder, source="fear_index")

    payload: dict[str, Any] = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "vix": vix,
        "reminder": reminder,
        "ok": vix is not None,
    }
    if error:
        payload["error"] = error
    out_dir = OUTPUT_DIR / "alerts"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "fear_latest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return payload
