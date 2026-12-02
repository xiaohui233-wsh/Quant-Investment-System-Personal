# -*- coding: utf-8 -*-
"""数据库体检：连接、逐表行数、单只标的跨源抽样。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.db.connector import DbClient

TABLES = [
    "trade_stock_basic", "trade_stock_daily", "trade_stock_daily_basic", "trade_stock_fina_indicator",
    "trade_stock_cashflow", "trade_sw_member", "trade_index_daily", "trade_fund_basic",
    "trade_trading_calendar", "trade_stock_adj_factor", "trade_stock_stk_limit", "trade_index_weight",
    "trade_macro_indicator", "trade_rate_daily", "trade_spot_daily", "trade_stock_news",
    "trade_report_consensus", "trade_calendar_event", "trade_catalyst_event",
    "trade_holder_trade", "trade_repurchase", "trade_share_issue", "trade_intel_fetch", "trade_policy_item",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="", help="对指定 ts_code 做跨源抽样，如 600519.SH")
    args = parser.parse_args()

    settings = load_settings()
    with DbClient(settings) as db:
        ver = db.query_one("SELECT VERSION() AS v")
        print(f"连接成功  MySQL {ver['v']}")
        print("\n各表行数:")
        for t in TABLES:
            if not db.table_exists(t):
                print(f"  {t:<26} [缺表]")
                continue
            n = db.query_one(f"SELECT COUNT(*) AS c FROM `{t}`")["c"]
            print(f"  {t:<26} {n:>10,}")

        if args.code:
            print(f"\n{args.code} 行情尾部 3 条:")
            for r in db.query(
                "SELECT trade_date, `close`, pe_ttm, turnover_rate FROM trade_stock_daily_basic "
                "WHERE ts_code=%s ORDER BY trade_date DESC LIMIT 3", (args.code,)
            ):
                print("  ", dict(r))
            print(f"{args.code} 财务尾部 3 条:")
            for r in db.query(
                "SELECT end_date, roe, debt_to_assets, netprofit_yoy FROM trade_stock_fina_indicator "
                "WHERE ts_code=%s ORDER BY end_date DESC LIMIT 3", (args.code,)
            ):
                print("  ", dict(r))
            print(f"{args.code} 新闻 3 条（含LLM情感）:")
            for r in db.query(
                "SELECT title, sentiment, is_important FROM trade_stock_news "
                "WHERE ts_code=%s ORDER BY published_at DESC LIMIT 3", (args.code,)
            ):
                print("  ", dict(r))


if __name__ == "__main__":
    main()
