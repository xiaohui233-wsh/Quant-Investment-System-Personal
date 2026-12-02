# -*- coding: utf-8 -*-
"""
A 股顶底辅助：增减持全市场近窗口 + 回购 + 增发。

国家队按名称命中汇金/证金/社保；其余为股东增减持。不是日频成交明细。
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from src.db.collect._util import to_date, to_num, to_text
from src.db.collect.fetch_log import mark_source_ok
from src.db.config import load_env
from src.db.connector import DbClient


def _cfg(settings: dict) -> dict:
    root = (settings.get("intel") or {}).get("holder")
    if not root:
        raise RuntimeError("settings.yaml 缺少 intel.holder")
    return root


def _name_hit(holder: str, keys: list[str]) -> bool:
    return any(k and k in holder for k in keys)


def _is_in(in_de) -> bool:
    return str(in_de or "").upper() in ("IN", "增持")


def _vol_txt(vol) -> str:
    if vol is None:
        return ""
    try:
        v = abs(float(vol))
    except (TypeError, ValueError):
        return ""
    if v != v:
        return ""
    if v >= 10000:
        wan = v / 10000
        body = f"{round(wan):.0f} 万股" if abs(wan - round(wan)) < 0.05 else f"{wan:.1f} 万股"
        return f" {body}"
    return f" {v:.0f} 股"


def _amount_txt(amount) -> str:
    if amount is None:
        return ""
    try:
        v = abs(float(amount))
    except (TypeError, ValueError):
        return ""
    if v != v or v == 0:
        return ""
    # Tushare repurchase.amount 为元
    if v >= 1e8:
        return f"{v / 1e8:.1f} 亿元"
    if v >= 1e4:
        wan = v / 1e4
        body = f"{wan:.0f}" if abs(wan - round(wan)) < 1e-6 else f"{wan:.1f}"
        return f"{body} 万元"
    return f"{v:.0f} 元"


def collect_holder_trades(db: DbClient, settings: dict, *, lookback_days: int | None = None) -> int:
    """拉取公告日起窗口内全部增减持，写入 trade_holder_trade。"""
    load_env()
    cfg = _cfg(settings)
    days = int(lookback_days if lookback_days is not None else cfg["lookback_days"])
    keys = [str(x) for x in (cfg.get("name_keys") or [])]
    end = date.today()
    start = end - timedelta(days=days)

    from src.data.tushare_client import TushareClient

    sleep = float((settings.get("data") or {}).get("sleep_seconds") or 0.4)
    client = TushareClient(sleep_seconds=sleep)
    df = client.call(
        "stk_holdertrade",
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
    )
    if df is None or df.empty:
        mark_source_ok(db, "holder.trade")
        return 0

    columns = [
        "ts_code", "ann_date", "holder_name", "holder_type", "in_de",
        "change_vol", "change_ratio", "after_share", "avg_price",
        "begin_date", "close_date", "name_hit",
    ]
    rows = []
    seen: set[tuple] = set()
    for _, r in df.iterrows():
        code = to_text(r.get("ts_code"))
        holder = to_text(r.get("holder_name"))
        in_de = to_text(r.get("in_de"))
        ann = to_date(r.get("ann_date"))
        if not code or not holder or not in_de or ann is None:
            continue
        begin = to_date(r.get("begin_date")) or date(1900, 1, 1)
        key = (code, ann, holder, in_de, begin)
        if key in seen:
            continue
        seen.add(key)
        rows.append((
            code, ann, holder, to_text(r.get("holder_type")), in_de,
            to_num(r.get("change_vol")), to_num(r.get("change_ratio")),
            to_num(r.get("after_share")), to_num(r.get("avg_price")),
            begin, to_date(r.get("close_date")),
            1 if _name_hit(holder, keys) else 0,
        ))
    n = db.upsert_many("trade_holder_trade", columns, rows) if rows else 0
    mark_source_ok(db, "holder.trade")
    return n


def collect_repurchase(db: DbClient, settings: dict, *, lookback_days: int | None = None) -> int:
    """拉取窗口内回购公告，写入 trade_repurchase。"""
    load_env()
    cfg = _cfg(settings)
    days = int(lookback_days if lookback_days is not None else cfg["lookback_days"])
    end = date.today()
    start = end - timedelta(days=days)

    from src.data.tushare_client import TushareClient

    sleep = float((settings.get("data") or {}).get("sleep_seconds") or 0.4)
    client = TushareClient(sleep_seconds=sleep)
    df = client.call(
        "repurchase",
        start_date=start.strftime("%Y%m%d"),
        end_date=end.strftime("%Y%m%d"),
    )
    if df is None or df.empty:
        mark_source_ok(db, "holder.repurchase")
        return 0

    columns = ["ts_code", "ann_date", "proc", "vol", "amount", "end_date"]
    rows = []
    seen: set[tuple] = set()
    for _, r in df.iterrows():
        code = to_text(r.get("ts_code"))
        ann = to_date(r.get("ann_date"))
        if not code or ann is None:
            continue
        proc = to_text(r.get("proc")) or ""
        key = (code, ann, proc)
        if key in seen:
            continue
        seen.add(key)
        rows.append((
            code, ann, proc,
            to_num(r.get("vol")), to_num(r.get("amount")),
            to_date(r.get("end_date")),
        ))
    n = db.upsert_many("trade_repurchase", columns, rows) if rows else 0
    mark_source_ok(db, "holder.repurchase")
    return n


def _em_code_to_ts(code: str) -> str | None:
    """东财六位代码转 ts_code。92/4/8 开头为北交所。"""
    s = str(code or "").strip()
    if len(s) != 6 or not s.isdigit():
        return None
    if s.startswith("92") or s.startswith(("4", "8")):
        return f"{s}.BJ"
    if s.startswith(("5", "6", "9")):
        return f"{s}.SH"
    return f"{s}.SZ"


def collect_share_issue(db: DbClient, settings: dict, *, lookback_days: int | None = None) -> int:
    """东财全部增发首页（按发行日倒序），写入窗口内记录。"""
    from akshare.utils import http

    cfg = _cfg(settings)
    days = int(lookback_days if lookback_days is not None else cfg["lookback_days"])
    start = date.today() - timedelta(days=days)
    r = http.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={
            "sortColumns": "ISSUE_DATE",
            "sortTypes": "-1",
            "pageSize": "200",
            "pageNumber": "1",
            "reportName": "RPT_SEO_DETAIL",
            "columns": "ALL",
            "source": "WEB",
            "client": "WEB",
        },
    )
    data_list = ((r.json().get("result") or {}).get("data")) or []
    if not data_list:
        mark_source_ok(db, "holder.issue")
        return 0
    seo_map = {"1": "定向增发", "2": "公开增发"}
    columns = ["ts_code", "issue_date", "seo_type", "issue_num", "issue_price", "amount"]
    rows = []
    seen: set[tuple] = set()
    for item in data_list:
        code = _em_code_to_ts(item.get("SECURITY_CODE"))
        issue_date = to_date(item.get("ISSUE_DATE"))
        if not code or issue_date is None or issue_date < start:
            continue
        seo_type = seo_map.get(str(item.get("SEO_TYPE") or ""), to_text(item.get("SEO_TYPE")) or "")
        key = (code, issue_date, seo_type)
        if key in seen:
            continue
        seen.add(key)
        num = to_num(item.get("ISSUE_NUM"))
        price = to_num(item.get("ISSUE_PRICE"))
        amount = to_num(item.get("TOTAL_RAISE_FUNDS"))
        if amount is None and num is not None and price is not None:
            amount = num * price
        rows.append((code, issue_date, seo_type, num, price, amount))
    n = db.upsert_many("trade_share_issue", columns, rows) if rows else 0
    mark_source_ok(db, "holder.issue")
    return n


def _pack_flow(rows: list[dict], *, max_items: int, empty: str) -> dict:
    in_vol = 0.0
    de_vol = 0.0
    in_codes: set[str] = set()
    de_codes: set[str] = set()
    ranked = []
    for r in rows:
        vol = r.get("change_vol")
        try:
            v = abs(float(vol)) if vol is not None else 0.0
        except (TypeError, ValueError):
            v = 0.0
        if v != v:
            v = 0.0
        code = r.get("ts_code") or ""
        if _is_in(r.get("in_de")):
            in_vol += v
            if code:
                in_codes.add(code)
            side = "增持"
        else:
            de_vol += v
            if code:
                de_codes.add(code)
            side = "减持"
        ranked.append((v, {
            "ann_date": r.get("ann_date"),
            "ts_code": code,
            "stock_name": r.get("stock_name") or code,
            "holder_name": r.get("holder_name"),
            "side": side,
            "vol_txt": _vol_txt(v),
        }))
    ranked.sort(key=lambda x: -x[0])
    items = [item for _, item in ranked[:max_items]]
    net = in_vol - de_vol
    if not rows:
        line = empty
    elif in_vol > 0 and de_vol == 0:
        line = f"{len(in_codes)} 家 ·{_vol_txt(in_vol)}"
    elif de_vol > 0 and in_vol == 0:
        line = f"{len(de_codes)} 家 ·{_vol_txt(de_vol)}"
    elif net > 0:
        line = f"净增持{_vol_txt(net)} · 增 {len(in_codes)} 家 / 减 {len(de_codes)} 家"
    elif net < 0:
        line = f"净减持{_vol_txt(-net)} · 增 {len(in_codes)} 家 / 减 {len(de_codes)} 家"
    else:
        line = f"净额为 0 · 增 {len(in_codes)} 家 / 减 {len(de_codes)} 家"
    return {
        "in_vol": in_vol,
        "de_vol": de_vol,
        "net_vol": net,
        "in_n": len(in_codes),
        "de_n": len(de_codes),
        "count": len(in_codes) if in_vol > 0 and de_vol == 0 else (
            len(de_codes) if de_vol > 0 and in_vol == 0 else len(in_codes | de_codes)
        ),
        "line": line.strip(),
        "items": items,
    }


def _as_date_str(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return str(v.isoformat())[:10]
    return str(v)[:10]


def load_tape_brief(db: DbClient, settings: dict) -> dict:
    """晨报顶底：国家队、上市公司回购/增发、股东增减持。"""
    cfg = _cfg(settings)
    days = int(cfg["lookback_days"])
    start = date.today() - timedelta(days=days)
    holders = db.query(
        "SELECT h.ts_code, h.ann_date, h.holder_name, h.in_de, h.change_vol, h.name_hit, "
        "COALESCE(s.name, h.ts_code) AS stock_name "
        "FROM trade_holder_trade h "
        "LEFT JOIN trade_stock_basic s ON s.ts_code = h.ts_code "
        "WHERE h.ann_date >= %s",
        (start,),
    ) or []
    for r in holders:
        r["ann_date"] = _as_date_str(r.get("ann_date"))
    national = [r for r in holders if int(r.get("name_hit") or 0) == 1]
    others = [r for r in holders if int(r.get("name_hit") or 0) != 1]
    increase = [r for r in others if _is_in(r.get("in_de"))]
    reduce = [r for r in others if not _is_in(r.get("in_de"))]
    nat = _pack_flow(national, max_items=8, empty="近七日无国家队增减持公告")
    inc = _pack_flow(
        increase,
        max_items=int(cfg.get("increase_max_rows") or 3),
        empty="近七日无股东增持公告",
    )
    red = _pack_flow(
        reduce,
        max_items=int(cfg.get("reduce_max_rows") or 3),
        empty="近七日无股东减持公告",
    )

    repos = db.query(
        "SELECT r.ts_code, r.ann_date, r.proc, r.vol, r.amount, "
        "COALESCE(s.name, r.ts_code) AS stock_name "
        "FROM trade_repurchase r "
        "LEFT JOIN trade_stock_basic s ON s.ts_code = r.ts_code "
        "WHERE r.ann_date >= %s "
        "ORDER BY r.ann_date DESC, ABS(r.amount) DESC",
        (start,),
    ) or []
    latest: dict[str, dict] = {}
    for r in repos:
        code = r.get("ts_code") or ""
        if not code or code in latest:
            continue
        try:
            amt = float(r.get("amount") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        if amt != amt:
            amt = 0.0
        latest[code] = {
            "ann_date": _as_date_str(r.get("ann_date")),
            "ts_code": code,
            "stock_name": r.get("stock_name") or code,
            "proc": r.get("proc") or "",
            "amount": abs(amt),
        }
    unique = list(latest.values())
    unique.sort(key=lambda x: -x["amount"])
    amount_sum = sum(x["amount"] for x in unique)
    max_repo = int(cfg.get("repurchase_max_rows") or 4)
    repo_items = []
    for r in unique[:max_repo]:
        repo_items.append({
            "ann_date": r["ann_date"],
            "ts_code": r["ts_code"],
            "stock_name": r["stock_name"],
            "proc": r["proc"],
            "amount_txt": _amount_txt(r["amount"]),
        })
    if not unique:
        repo_line = "近七日无回购公告"
    else:
        repo_line = f"{len(unique)} 家 · 金额 {_amount_txt(amount_sum) or '—'}"

    issues = db.query(
        "SELECT i.ts_code, i.issue_date, i.seo_type, i.amount, "
        "COALESCE(s.name, i.ts_code) AS stock_name "
        "FROM trade_share_issue i "
        "LEFT JOIN trade_stock_basic s ON s.ts_code = i.ts_code "
        "WHERE i.issue_date >= %s "
        "ORDER BY i.issue_date DESC, ABS(i.amount) DESC",
        (start,),
    ) or []
    issue_latest: dict[str, dict] = {}
    for r in issues:
        code = r.get("ts_code") or ""
        if not code or code in issue_latest:
            continue
        try:
            amt = float(r.get("amount") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        if amt != amt:
            amt = 0.0
        issue_latest[code] = {
            "ann_date": _as_date_str(r.get("issue_date")),
            "ts_code": code,
            "stock_name": r.get("stock_name") or code,
            "proc": r.get("seo_type") or "",
            "amount": abs(amt),
        }
    issue_unique = list(issue_latest.values())
    issue_unique.sort(key=lambda x: -x["amount"])
    issue_sum = sum(x["amount"] for x in issue_unique)
    max_issue = int(cfg.get("issue_max_rows") or 3)
    issue_items = []
    for r in issue_unique[:max_issue]:
        issue_items.append({
            "ann_date": r["ann_date"],
            "ts_code": r["ts_code"],
            "stock_name": r["stock_name"],
            "proc": r["proc"],
            "amount_txt": _amount_txt(r["amount"]),
        })
    if not issue_unique:
        issue_line = "近七日无增发"
    else:
        issue_line = f"{len(issue_unique)} 家 · 募资 {_amount_txt(issue_sum) or '—'}"
    return {
        "national": nat,
        "repurchase": {
            "count": len(unique),
            "amount": amount_sum,
            "line": repo_line,
            "items": repo_items,
        },
        "issue": {
            "count": len(issue_unique),
            "amount": issue_sum,
            "line": issue_line,
            "items": issue_items,
        },
        "increase": inc,
        "reduce": red,
    }
