# -*- coding: utf-8 -*-
"""网页生成 QuantStats 账本绩效 HTML。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.review.ledger_nav import analyze_by_stock, analyze_costs, build_portfolio_nav, load_fills
from src.review.report import (
    calc_quantstats_metrics,
    close_to_returns,
    generate_chinese_report,
    nav_to_returns,
)


def generate_ledger_perf_html(*, with_llm: bool = False) -> dict:
    fills_path = LEDGER_DIR / "fills.csv"
    if not fills_path.is_file():
        return {"ok": False, "message": "尚无成交记录，请先在实盘页入账"}
    settings = load_settings()
    init_cash = float(settings["account"]["init_cash"])
    fills = load_fills(fills_path)
    codes = fills["ts_code"].unique().tolist()
    hub = DataHub(settings, codes=codes)
    nav, daily = build_portfolio_nav(hub, fills, init_cash)
    if len(daily) < 2:
        return {"ok": False, "message": "净值序列不足 2 日，无法出报告"}
    out_dir = OUTPUT_DIR / "perf" / "ledger"
    out_dir.mkdir(parents=True, exist_ok=True)
    daily.to_csv(out_dir / "daily_nav.csv", encoding="utf-8-sig")
    analyze_by_stock(fills, hub).to_csv(out_dir / "stock_pnl.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame([analyze_costs(fills)]).to_csv(out_dir / "costs.csv", index=False, encoding="utf-8-sig")

    returns = nav_to_returns(nav)
    bench = close_to_returns(hub.index_close())
    metrics = calc_quantstats_metrics(returns, benchmark=bench)
    commentary = None
    if with_llm:
        from src.review.commentary import generate_metrics_comment

        commentary = generate_metrics_comment(settings, metrics, "账本组合绩效")

    html_main = OUTPUT_DIR / "chinese_report.html"
    html_copy = out_dir / "report.html"
    title = "账本组合绩效"
    generate_chinese_report(
        returns,
        benchmark=bench,
        title=title,
        output_path=str(html_main),
        commentary=commentary,
    )
    generate_chinese_report(
        returns,
        benchmark=bench,
        title=title,
        output_path=str(html_copy),
        commentary=commentary,
    )
    slim = {k: float(metrics[k]) if k in metrics else None for k in (
        "total_return", "cagr", "max_drawdown", "sharpe",
    ) if k in metrics}
    return {
        "ok": True,
        "title": title,
        "fills": len(fills),
        "start": str(daily.index[0].date()),
        "end": str(daily.index[-1].date()),
        "html_path": "outputs/chinese_report.html",
        "html_api": "/api/review/perf-html",
        "metrics": slim,
    }
