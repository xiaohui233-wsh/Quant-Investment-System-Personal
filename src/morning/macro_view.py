# -*- coding: utf-8 -*-
"""晨会用的宏观与利率读数。中美国债日历不同，各序列用各自最近有效日。"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from src.db.connector import DbClient

# 利率 / 通胀 / 就业；不含每日持仓与 EIA 库存
_CAL_FOCUS = re.compile(
    r"利率|非农|CPI|PPI|PCE|通胀|联储|FOMC|议息|降息|加息|ADP|失业|LPR|MLF|核心PCE",
    re.I,
)
_CAL_SKIP = re.compile(
    r"每日更新|持仓变动-每日|库存-每日|EIA|机械制造PPI|扣除食品能源和贸易|"
    r"4星期国债|8周国债|四周均值|国债竞拍|"
    r"费城联储(?!制造业指数)"
)
_CAL_REGION = ("美国", "中国")


def _asof(v) -> str | None:
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return str(v.isoformat())[:10]
    return str(v)[:10]


def _num(v) -> float | None:
    if v is None:
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if n != n:  # NaN
        return None
    return n


def _chg_bp(cur: float | None, prev: float | None) -> float | None:
    """收益率已是百分数，1bp = 0.01 个百分点。"""
    if cur is None or prev is None:
        return None
    return round((cur - prev) * 100.0, 1)


def _series_last2(db: DbClient, column: str) -> list[dict]:
    rows = db.query(
        f"SELECT rate_date AS asof, `{column}` AS value "
        "FROM trade_rate_daily "
        f"WHERE `{column}` IS NOT NULL "
        "ORDER BY rate_date DESC LIMIT 2"
    )
    out = []
    for r in rows or []:
        out.append({"asof": _asof(r.get("asof")), "value": _num(r.get("value"))})
    return out


def _pack_series(rows: list[dict]) -> dict:
    cur = rows[0] if rows else None
    prev = rows[1] if len(rows) > 1 else None
    value = cur["value"] if cur else None
    prev_v = prev["value"] if prev else None
    return {
        "value": value,
        "asof": cur["asof"] if cur else None,
        "prev_value": prev_v,
        "prev_asof": prev["asof"] if prev else None,
        "chg_bp": _chg_bp(value, prev_v),
    }


def _higher_side(cn: float | None, us: float | None) -> str | None:
    if cn is None or us is None:
        return None
    if us > cn:
        return "us"
    if cn > us:
        return "cn"
    return "flat"


def _abs_gap(a: float | None, b: float | None) -> float | None:
    """高的减低的，单位与收益率相同（百分点）。"""
    if a is None or b is None:
        return None
    return round(abs(a - b), 4)


def load_rate_snapshot(db: DbClient) -> dict[str, Any]:
    """
    中国/美国 10Y 各自最近有效日。
    中美利差取绝对值（高的减低的）；变动看缺口扩大或收窄。
    spread_10y_2y 是中国期限利差，不得标成中美利差。
    """
    cn10 = _pack_series(_series_last2(db, "cn_bond_10y"))
    us10 = _pack_series(_series_last2(db, "us_bond_10y"))
    cn_term = _pack_series(_series_last2(db, "spread_10y_2y"))

    cn_us = _abs_gap(cn10["value"], us10["value"])
    cn_us_prev = _abs_gap(cn10["prev_value"], us10["prev_value"])

    same_day = (
        cn10["asof"] is not None
        and us10["asof"] is not None
        and cn10["asof"] == us10["asof"]
    )
    return {
        "cn_10y": cn10,
        "us_10y": us10,
        "cn_us_10y": {
            "value": cn_us,
            "prev_value": cn_us_prev,
            "chg_bp": _chg_bp(cn_us, cn_us_prev),
            "higher": _higher_side(cn10["value"], us10["value"]),
            "cn_asof": cn10["asof"],
            "us_asof": us10["asof"],
            "same_day": same_day,
            "definition": "绝对值（高的减低的），单位百分点；变动为缺口扩大或收窄",
        },
        "cn_term_10y_2y": cn_term,
    }


def load_macro_snapshot(db: DbClient) -> dict[str, Any]:
    """月度指标发布时间不同，每个字段用各自最近非空月。"""
    fields = [
        ("cpi_yoy", "美国 CPI"),
        ("ppi_yoy", "美国核心 PPI"),
        ("pmi", "中国 PMI"),
        ("m2_yoy", "中国 M2"),
        ("lpr_1y", "中国 LPR 1Y"),
    ]
    items = []
    for col, label in fields:
        rows = db.query(
            f"SELECT indicator_date AS asof, `{col}` AS value "
            "FROM trade_macro_indicator "
            f"WHERE `{col}` IS NOT NULL "
            "ORDER BY indicator_date DESC LIMIT 2"
        ) or []
        cur = rows[0] if rows else None
        prev = rows[1] if len(rows) > 1 else None
        value = _num(cur.get("value")) if cur else None
        prev_v = _num(prev.get("value")) if prev else None
        chg = None
        if value is not None and prev_v is not None:
            chg = round(value - prev_v, 2)
        items.append({
            "key": col,
            "label": label,
            "value": value,
            "prev_value": prev_v,
            "chg": chg,
            "asof": _asof(cur.get("asof")) if cur else None,
            "suffix": "" if col == "pmi" else "%",
        })
    return {"items": items}


def _calendar_focus(row: dict) -> bool:
    title = str(row.get("title") or "")
    if _CAL_SKIP.search(title):
        return False
    importance = int(row.get("importance") or 0)
    country = str(row.get("country") or "")
    if importance >= 3 and country in _CAL_REGION:
        return True
    if country not in _CAL_REGION:
        return False
    return bool(_CAL_FOCUS.search(title))


def load_calendar_events(
    db: DbClient,
    *,
    lookback_days: int = 1,
    forward_days: int = 7,
    limit: int = 16,
) -> list[dict[str, Any]]:
    start = date.today() - timedelta(days=max(0, int(lookback_days)))
    end = date.today() + timedelta(days=max(0, int(forward_days)))
    rows = db.query(
        "SELECT event_date, event_time, country, title, importance, "
        "previous_value, forecast_value, actual_value, status "
        "FROM trade_calendar_event "
        "WHERE event_date BETWEEN %s AND %s "
        "ORDER BY event_date ASC, importance DESC, id ASC",
        (start, end),
    )
    out = []
    for r in rows or []:
        if not _calendar_focus(r):
            continue
        out.append({
            "event_date": _asof(r.get("event_date")),
            "event_time": r.get("event_time") or "",
            "country": r.get("country") or "",
            "title": r.get("title") or "",
            "importance": int(r.get("importance") or 0),
            "previous": r.get("previous_value"),
            "forecast": r.get("forecast_value"),
            "actual": r.get("actual_value"),
            "status": r.get("status") or "",
        })
        if len(out) >= limit:
            break
    return out


def refresh_macro_inputs(settings: dict) -> dict:
    """增量更新近三个月利率、美国通胀与近七日财经日历。"""
    from src.db.collect import collect_calendar_range, collect_rate
    from src.db.collect.macro import collect_usa_inflation

    sleep = float((settings.get("data") or {}).get("sleep_seconds", 0.4))
    rate_start = (date.today() - timedelta(days=90)).strftime("%Y%m%d")
    cal_start = date.today() - timedelta(days=1)
    cal_end = date.today() + timedelta(days=7)
    out = {"rate_rows": 0, "calendar_rows": 0, "usa_inflation": {}, "errors": []}
    try:
        with DbClient(settings) as db:
            try:
                out["rate_rows"] = int(collect_rate(db, rate_start) or 0)
            except Exception as e:
                out["errors"].append(f"利率：{e}")
            try:
                out["usa_inflation"] = collect_usa_inflation(db)
            except Exception as e:
                out["errors"].append(f"美国通胀：{e}")
            try:
                out["calendar_rows"] = int(
                    collect_calendar_range(db, cal_start, cal_end, sleep_seconds=sleep) or 0
                )
            except Exception as e:
                out["errors"].append(f"日历：{e}")
    except Exception as e:
        out["errors"].append(str(e))
    return out
