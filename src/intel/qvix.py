# -*- coding: utf-8 -*-
"""A 股 50ETF 平值期权 IV 快照。宏观情绪门控，只出提醒。"""
from __future__ import annotations

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx

from src.alerts.store import append_alert
from src.paths import OUTPUT_DIR
from src.risk.kris import MacroGate

# 东方财富期权列表：optbbs QVIX 文件已停更
EM_CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
EM_FS = "m:10+c:510050"
EM_MIN_DTE = 7
SOURCE = "eastmoney 50etf atm iv"


def _parse_expire(raw) -> date | None:
    try:
        s = f"{int(raw):08d}"
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except (TypeError, ValueError):
        return None


def _to_float(raw) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val != val:
        return None
    return val


def fetch_qvix(fs: str = EM_FS, min_dte: int = EM_MIN_DTE) -> dict:
    """50ETF 最近到期（剩余>=min_dte）平值购沽 IV 均值。"""
    resp = httpx.get(
        EM_CLIST_URL,
        params={
            "fid": "f12",
            "po": "1",
            "pz": "200",
            "pn": "1",
            "np": "1",
            "fltt": "2",
            "invt": "2",
            "ut": "b2884a393a59ad64002292a3e90d46a5",
            "fields": "f12,f14,f161,f249,f301,f334",
            "fs": fs,
        },
        timeout=15,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    resp.raise_for_status()
    payload = resp.json().get("data") or {}
    items = payload.get("diff")
    if not isinstance(items, list) or not items:
        raise RuntimeError("50ETF 期权列表为空")

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    rows: list[tuple[int, date, float, str, float]] = []
    spot = None
    for item in items:
        iv = _to_float(item.get("f249"))
        strike = _to_float(item.get("f161"))
        expire = _parse_expire(item.get("f301"))
        name = str(item.get("f14") or "")
        if iv is None or iv <= 0 or strike is None or expire is None:
            continue
        if "购" in name:
            side = "call"
        elif "沽" in name:
            side = "put"
        else:
            continue
        dte = (expire - today).days
        if dte < min_dte:
            continue
        spot = _to_float(item.get("f334"))
        rows.append((dte, expire, strike, side, iv))
    if not rows or spot is None:
        raise RuntimeError("无剩余期限足够的 50ETF 期权 IV")

    near_dte = min(r[0] for r in rows)
    near = [r for r in rows if r[0] == near_dte]
    atm_k = min({r[2] for r in near}, key=lambda k: abs(k - spot))
    ivs = [r[4] for r in near if r[2] == atm_k]
    val = sum(ivs) / len(ivs)
    expire = next(r[1] for r in near if r[2] == atm_k)
    out = {
        "indicator": "QVIX",
        "value": round(val, 2),
        "asof": today.isoformat(),
        "source": SOURCE,
        "strike": atm_k,
        "spot": round(spot, 3),
        "expire": expire.isoformat(),
        "dte": near_dte,
    }
    prev_asof, prev_val = _prev_same_source()
    if prev_asof and prev_asof != out["asof"] and prev_val:
        out["chg"] = round(val - prev_val, 2)
        out["chg_pct"] = round((val / prev_val - 1.0) * 100.0, 2)
    return out


def _prev_same_source() -> tuple[str | None, float | None]:
    path = OUTPUT_DIR / "alerts" / "qvix_latest.json"
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None, None
    row = data.get("qvix") or {}
    if row.get("source") != SOURCE:
        return None, None
    val = _to_float(row.get("value"))
    asof = str(row.get("asof") or "") or None
    return asof, val


def run_qvix_snapshot(settings: dict | None = None) -> dict:
    cfg = ((settings or {}).get("intel") or {}).get("qvix") or {}
    fs = str(cfg.get("fs") or EM_FS)
    min_dte = int(cfg.get("min_dte") or EM_MIN_DTE)
    try:
        row = fetch_qvix(fs=fs, min_dte=min_dte)
    except Exception as e:
        return {
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "qvix": None,
            "reminder": "QVIX 仅作宏观观察，不自动改仓。",
        }

    gate = MacroGate()
    coef = gate.update_qvix(row["value"])
    d = gate.check()
    row["risk_level"] = gate.risk_level
    row["suggest_coef"] = round(coef, 2)
    reminder = d.reason + " 仅提醒，不锁账户。"
    level = "WARN" if d.decision.value in ("warn", "halt", "reject") else "INFO"
    append_alert(level, "QVIX 宏观门控", reminder, source="qvix")
    payload = {
        "ok": True,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "qvix": row,
        "reminder": reminder,
    }
    out = OUTPUT_DIR / "alerts"
    out.mkdir(parents=True, exist_ok=True)
    (out / "qvix_latest.json").write_text(
        json.dumps({k: v for k, v in payload.items() if k != "ok"}, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    return payload


def load_qvix_latest() -> dict | None:
    path = OUTPUT_DIR / "alerts" / "qvix_latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
