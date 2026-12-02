# -*- coding: utf-8 -*-
"""
国际现货日线：金投网页使用的集金号 history 接口 -> trade_spot_daily。

日线 style=3，分页参数 currentPage；品种清单只来自 settings.data.spot.symbols。
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import pandas as pd

from src.db.connector import DbClient
from src.market_rules import is_spot

_CN = timezone(timedelta(hours=8))
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def spot_symbols(settings: dict) -> list[dict]:
    cfg = (settings.get("data") or {}).get("spot") or {}
    items = cfg.get("symbols") or []
    if not items:
        raise RuntimeError("settings.data.spot.symbols 未配置")
    return items


def spot_name_of(settings: dict, ts_code: str) -> str | None:
    code = str(ts_code).strip().upper()
    for item in spot_symbols(settings):
        if str(item.get("ts_code") or "").strip().upper() == code:
            return str(item.get("name") or code)
    return None


def _cfg(settings: dict) -> dict:
    cfg = (settings.get("data") or {}).get("spot")
    if not cfg:
        raise RuntimeError("settings.data.spot 未配置")
    return cfg


def _parse_quote(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        raise RuntimeError("集金号历史接口返回空")
    if raw.startswith("var "):
        raw = raw.split("=", 1)[1].strip().rstrip(";")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise RuntimeError("集金号历史接口返回非对象")
    if not data.get("flag"):
        raise RuntimeError(f"集金号历史接口失败: {data.get('message') or data}")
    return data


def _bar_date(ms: int) -> date:
    return datetime.fromtimestamp(int(ms) / 1000, tz=_CN).date()


def _fetch_page(
    client: httpx.Client,
    url: str,
    quote_code: str,
    style: int,
    page_size: int,
    current_page: int,
    referer: str,
) -> dict:
    resp = client.get(
        url,
        params={
            "code": quote_code,
            "style": style,
            "pageSize": page_size,
            "currentPage": current_page,
        },
        headers={
            "User-Agent": _UA,
            "Referer": referer,
            "Accept": "*/*",
        },
    )
    resp.raise_for_status()
    return _parse_quote(resp.text)


def _rows_from_payload(payload: dict, symbol: dict, start: date) -> list[tuple]:
    ts_code = str(symbol["ts_code"]).strip().upper()
    quote_code = str(symbol["quote_code"]).strip()
    unit = str(symbol.get("unit") or "")
    bars = payload.get("data") or []
    tmp: list[dict] = []
    for bar in bars:
        td = _bar_date(int(bar["time"]))
        if td < start:
            continue
        o = float(bar.get("q1") or 0)
        h = float(bar.get("q3") or 0)
        low = float(bar.get("q4") or 0)
        c = float(bar.get("q2") or 0)
        vol = float(bar.get("q60") or 0)
        if c <= 0:
            continue
        high = max(o, h, low, c)
        low = min(o, h, low, c)
        tmp.append({
            "trade_date": td,
            "open": o,
            "high": high,
            "low": low,
            "close": c,
            "vol": vol,
        })
    tmp.sort(key=lambda r: r["trade_date"])
    rows: list[tuple] = []
    prev = None
    for r in tmp:
        rows.append((
            ts_code,
            r["trade_date"],
            r["open"],
            r["high"],
            r["low"],
            r["close"],
            prev,
            r["vol"],
            unit,
            "jijinhao",
            quote_code,
        ))
        prev = r["close"]
    return rows


def _max_date(db: DbClient, ts_code: str):
    if not db.table_exists("trade_spot_daily"):
        raise RuntimeError("缺表 trade_spot_daily，请先运行 python scripts/init_db.py")
    row = db.query_one(
        "SELECT MAX(trade_date) AS d FROM trade_spot_daily WHERE ts_code=%s",
        (ts_code,),
    )
    return row.get("d") if row else None


def collect_spot_daily(settings: dict, codes: list[str] | None = None) -> dict[str, Any]:
    """增量拉取配置中的现货日线。codes 为空则拉全部已登记品种。"""
    cfg = _cfg(settings)
    want = None
    if codes:
        want = {str(c).strip().upper() for c in codes if str(c).strip()}
        bad = [c for c in want if not is_spot(c)]
        if bad:
            raise ValueError(f"现货日线只接受 .SPOT 代码: {bad}")
    symbols = spot_symbols(settings)
    if want is not None:
        symbols = [s for s in symbols if str(s.get("ts_code") or "").upper() in want]
        missing = want - {str(s.get("ts_code") or "").upper() for s in symbols}
        if missing:
            raise ValueError(f"未在 settings.data.spot.symbols 登记: {sorted(missing)}")

    start = pd.Timestamp(str(cfg.get("start_date") or settings["data"]["start_date"])).date()
    url = str(cfg["history_url"])
    style = int(cfg.get("style") or 3)
    page_size = int(cfg.get("page_size") or 500)
    sleep = float((settings.get("data") or {}).get("sleep_seconds") or 0.4)
    cols = [
        "ts_code", "trade_date", "open", "high", "low", "close",
        "pre_close", "vol", "unit", "data_source", "quote_code",
    ]
    out: dict[str, Any] = {"ok": True, "rows": {}, "asof": {}}

    with DbClient(settings) as db, httpx.Client(timeout=30.0, follow_redirects=True) as http:
        for symbol in symbols:
            ts_code = str(symbol["ts_code"]).strip().upper()
            referer = str(symbol.get("referer") or "https://quote.cngold.org/")
            last = _max_date(db, ts_code)
            page = 1
            total_page = 1
            merged: dict[Any, dict] = {}
            while page <= total_page:
                payload = _fetch_page(
                    http, url, str(symbol["quote_code"]).strip(),
                    style, page_size, page, referer,
                )
                total_page = int(payload.get("totalPage") or 1)
                bars = payload.get("data") or []
                for bar in bars:
                    merged[int(bar["time"])] = bar
                oldest = min(_bar_date(int(b["time"])) for b in bars) if bars else start
                if last is not None and oldest <= last:
                    break
                page += 1
                if page <= total_page:
                    time.sleep(sleep)
            rows = _rows_from_payload({"data": list(merged.values())}, symbol, start)
            if last is not None:
                rows = [r for r in rows if r[1] >= last]
            upserted = db.upsert_many("trade_spot_daily", cols, rows) if rows else 0
            newest = max(r[1] for r in rows) if rows else last
            out["rows"][ts_code] = upserted
            out["asof"][ts_code] = str(newest or "")
    parts = [f"{k} {v} 行" for k, v in out["rows"].items()]
    out["message"] = "现货日线：" + ("、".join(parts) if parts else "无变动")
    return out
