# -*- coding: utf-8 -*-
"""外部数据采集（AKShare + DeepSeek）。按需选择子命令，逐项验证。"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.db.collect import (
    collect_calendar, collect_catalyst, collect_consensus,
    collect_holder_trades, collect_macro, collect_news,
    collect_policy_items, collect_rate, collect_repurchase, collect_share_issue, collect_spot_daily,
)
from src.db.connector import DbClient


def _name_of(db, ts_code: str) -> str:
    row = db.query_one("SELECT name FROM trade_stock_basic WHERE ts_code = %s", (ts_code,))
    if not row:
        row = db.query_one("SELECT name FROM trade_fund_basic WHERE ts_code = %s", (ts_code,))
    return (row or {}).get("name") or ts_code


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--macro", action="store_true", help="采集美国CPI/PPI、中国PMI/M2/社融/LPR")
    parser.add_argument("--rate", action="store_true", help="采集中美国债收益率")
    parser.add_argument("--rate-start", default="20150101")
    parser.add_argument("--news", metavar="TS_CODE", help="采集个股新闻并用 DeepSeek 标注情感")
    parser.add_argument("--consensus", metavar="TS_CODE", help="采集研报评级与盈利预测")
    parser.add_argument("--calendar", action="store_true", help="采集当日财经日历")
    parser.add_argument("--calendar-date", default="", help="YYYYMMDD，默认今天")
    parser.add_argument("--catalyst", action="store_true", help="DeepSeek 推演关键催化剂")
    parser.add_argument("--fear-index", action="store_true", help="VIX 快照与提醒（写 outputs/alerts）")
    parser.add_argument("--polymarket", action="store_true", help="Polymarket 快照与提醒（写 outputs/alerts）")
    parser.add_argument("--qvix", action="store_true", help="50ETF QVIX 快照与宏观门控提醒")
    parser.add_argument("--spot", action="store_true", help="金投网现货黄金日线（XAUUSD.SPOT）")
    parser.add_argument("--holder", action="store_true", help="近七日增减持与回购（国家队/内部人/回购合计）")
    parser.add_argument("--policy", action="store_true", help="中美财政/货币四格强制检索（忽略 cadence）")
    parser.add_argument("--start", default="", help="催化剂窗口起日 YYYY-MM-DD")
    parser.add_argument("--end", default="", help="催化剂窗口止日 YYYY-MM-DD")
    args = parser.parse_args()

    if not any([
        args.macro, args.rate, args.news, args.consensus, args.calendar,
        args.catalyst, args.fear_index, args.polymarket, args.qvix, args.spot,
        args.holder, args.policy,
    ]):
        parser.error("请至少指定一个采集子命令")

    settings = load_settings()
    with DbClient(settings) as db:
        if args.macro:
            print("宏观指标:", collect_macro(db))
        if args.rate:
            print("日频利率:", collect_rate(db, args.rate_start), "行")
        if args.consensus:
            print("研报一致预期:", collect_consensus(db, args.consensus), "行")
        if args.news:
            llm = _llm_client(settings)
            print("个股新闻:", collect_news(db, llm, settings, args.news, _name_of(db, args.news)), "行")
        if args.calendar:
            day = args.calendar_date or datetime.now().strftime("%Y%m%d")
            print("财经日历:", collect_calendar(db, day), "行")
        if args.holder:
            n_h = collect_holder_trades(db, settings)
            n_r = collect_repurchase(db, settings)
            n_i = collect_share_issue(db, settings)
            print("增减持:", n_h, "行；回购:", n_r, "行；增发:", n_i, "行")
            from src.db.collect.holder import load_tape_brief
            tape = load_tape_brief(db, settings)
            print("  国家队", (tape.get("national") or {}).get("line"))
            print("  回购", (tape.get("repurchase") or {}).get("line"))
            print("  增发", (tape.get("issue") or {}).get("line"))
            print("  增持", (tape.get("increase") or {}).get("line"))
            print("  减持", (tape.get("reduce") or {}).get("line"))
        if args.policy:
            out = collect_policy_items(db, settings, force=True)
            print(
                "政策口径:", out.get("rows"), "行；检索",
                ",".join(out.get("searched") or []) or "无",
                "；跳过", ",".join(out.get("skipped") or []) or "无",
            )
            from src.db.collect.policy import load_policy_brief
            for g in load_policy_brief(db, settings):
                print(f"  [{g.get('id')}] {g.get('label')}")
                items = g.get("items") or []
                if not items:
                    print("    （空）")
                    continue
                for it in items:
                    print(f"    {it.get('item_date')} {it.get('title')}")
        if args.catalyst:
            if not args.start or not args.end:
                parser.error("--catalyst 需同时给出 --start 与 --end")
            llm = _llm_client(settings)
            print("关键催化剂:", collect_catalyst(db, llm, settings, args.start, args.end), "行")

    if args.fear_index:
        from src.morning.fear_index import run_fear_snapshot
        snap = run_fear_snapshot()
        print("VIX 快照:", snap.get("vix"))
    if args.polymarket:
        from src.intel.polymarket import run_polymarket_snapshot
        pm = run_polymarket_snapshot(settings)
        print("Polymarket:", pm.get("total_markets"), "个市场，聪明钱", len(pm.get("smart_money_signals") or []))
    if args.qvix:
        from src.intel.qvix import run_qvix_snapshot
        q = run_qvix_snapshot()
        print("QVIX 快照:", q.get("qvix"))
    if args.spot:
        out = collect_spot_daily(settings)
        print(out.get("message"), out.get("asof"))


def _llm_client(settings):
    from src.llm.client import get_client

    return get_client(settings)


if __name__ == "__main__":
    main()
