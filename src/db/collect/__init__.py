# -*- coding: utf-8 -*-
"""外部数据采集：宏观/利率/新闻/日历/催化剂/研报/现货/股东/政策。"""
from src.db.collect.calendar import collect_calendar, collect_calendar_range, collect_catalyst
from src.db.collect.holder import collect_holder_trades, collect_repurchase, collect_share_issue
from src.db.collect.macro import collect_macro, collect_rate
from src.db.collect.news import collect_news
from src.db.collect.policy import collect_policy_items
from src.db.collect.research import collect_consensus
from src.db.collect.spot import collect_spot_daily

__all__ = [
    "collect_macro", "collect_rate", "collect_news",
    "collect_calendar", "collect_calendar_range", "collect_catalyst", "collect_consensus",
    "collect_spot_daily", "collect_holder_trades", "collect_repurchase", "collect_share_issue",
    "collect_policy_items",
]
