# -*- coding: utf-8 -*-
"""研究页：库状态、单票快照、近期筛选产物。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from src.config import load_settings
from src.data.hub import DataHub
from src.db.connector import DbClient
from src.paths import OUTPUT_DIR

_MIRROR_TABLES = (
    "trade_stock_daily",
    "trade_stock_daily_basic",
    "trade_stock_fina_indicator",
    "trade_fund_basic",
    "trade_index_daily",
    "trade_spot_daily",
)


def data_summary() -> dict:
    settings = load_settings()
    with DbClient(settings) as db:
        tables = []
        for t in _MIRROR_TABLES:
            if not db.table_exists(t):
                tables.append({"table": t, "rows": None, "status": "缺表"})
                continue
            n = db.query_one(f"SELECT COUNT(*) AS c FROM `{t}`")["c"]
            tables.append({"table": t, "rows": int(n), "status": "正常"})
        last_bar = None
        if db.table_exists("trade_stock_daily"):
            row = db.query_one("SELECT MAX(trade_date) AS d FROM trade_stock_daily")
            last_bar = str(row["d"]) if row and row.get("d") else None
        last_spot = None
        if db.table_exists("trade_spot_daily"):
            row = db.query_one("SELECT MAX(trade_date) AS d FROM trade_spot_daily")
            last_spot = str(row["d"]) if row and row.get("d") else None
    return {
        "ok": True,
        "database": settings["db"]["database"],
        "last_daily": last_bar,
        "last_spot": last_spot,
        "tables": tables,
    }


def symbol_snapshot(ts_code: str) -> dict:
    code = ts_code.strip().upper()
    if not code:
        return {"ok": False, "message": "请填写代码，例如 518880.SH、600519.SH 或 XAUUSD.SPOT"}
    settings = load_settings()
    hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        return {
            "ok": False,
            "message": "本地没有该标的的日线数据，请先在「系统」中更新行情后再试。",
        }
    name = hub.name_of(code)
    tail = hub.bars(code).sort_index().tail(5)
    bars = []
    for dt, row in tail.iterrows():
        bars.append(
            {
                "trade_date": dt.strftime("%Y-%m-%d"),
                "close": round(float(row["close_qfq"]), 3),
                "vol": int(row.get("vol", 0) or 0),
            }
        )
    bars.reverse()
    basic: list = []
    fina: list = []
    with DbClient(settings) as db:
        if db.table_exists("trade_stock_daily_basic"):
            basic = db.query(
                "SELECT trade_date, pe_ttm, pb, turnover_rate, total_mv "
                "FROM trade_stock_daily_basic WHERE ts_code=%s ORDER BY trade_date DESC LIMIT 3",
                (code,),
            )
        if db.table_exists("trade_stock_fina_indicator"):
            fina = db.query(
                "SELECT end_date, roe, debt_to_assets, netprofit_yoy "
                "FROM trade_stock_fina_indicator WHERE ts_code=%s ORDER BY end_date DESC LIMIT 2",
                (code,),
            )
    latest = hub.bars(code).sort_index().iloc[-1]
    asof = hub.bars(code).sort_index().index[-1].strftime("%Y-%m-%d")
    return {
        "ok": True,
        "ts_code": code,
        "name": name,
        "asof": asof,
        "last_close": round(float(latest["close_qfq"]), 3),
        "bars": bars,
        "daily_basic": [dict(r) for r in basic],
        "fina": [dict(r) for r in fina],
    }


_SCREEN_FILE_LABELS = {
    "course_threshold.csv": "基本面阈值漏斗",
    "course_industry.csv": "基本面行业打分",
    "etf_screen.csv": "ETF 筛选",
    "etf_alloc.csv": "ETF 配置",
    "etf_alloc_full.csv": "ETF 配置全量",
    "etf_hold_div.csv": "ETF 持有分红",
    "etf_hold_compare.csv": "ETF 持有对比",
}


def _screen_file_label(name: str) -> str:
    if name in _SCREEN_FILE_LABELS:
        return _SCREEN_FILE_LABELS[name]
    if name.startswith("radar_") and name.endswith(".csv"):
        return f"形态雷达 {name[6:-4]}"
    return name


def list_screen_outputs(limit: int = 12) -> list[dict]:
    out: list[dict] = []
    for sub in ("screen", "radar"):
        d = OUTPUT_DIR / sub
        if not d.is_dir():
            continue
        for p in d.glob("*.csv"):
            mtime = p.stat().st_mtime
            out.append(
                {
                    "name": p.name,
                    "label": _screen_file_label(p.name),
                    "path": p.relative_to(OUTPUT_DIR).as_posix(),
                    "mtime": mtime,
                    "mtime_text": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"),
                }
            )
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out[:limit]
