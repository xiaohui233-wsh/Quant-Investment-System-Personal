# -*- coding: utf-8 -*-
"""QuantStats 中文绩效报告：读回测 nav.csv 或 ledger 成交。研究工具，不改仓位。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.review.commentary import generate_metrics_comment
from src.review.ledger_nav import analyze_by_stock, analyze_costs, build_portfolio_nav, load_fills
from src.review.report import (
    calc_quantstats_metrics,
    close_to_returns,
    generate_chinese_report,
    load_nav_csv,
    nav_to_returns,
    print_metrics_table,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="QuantStats 中文绩效报告")
    parser.add_argument("--nav", default=None, help="回测 nav.csv 路径，需含 date、nav 列")
    parser.add_argument("--ledger", action="store_true", help="从 ledger/fills.csv 重建净值")
    parser.add_argument("--fills", default=None, help="成交文件，默认 ledger/fills.csv")
    parser.add_argument("--title", default=None, help="报告标题")
    parser.add_argument("--out", default=None, help="输出目录，默认 outputs/perf/<标签>")
    parser.add_argument("--llm", action="store_true", help="调用大模型写评语，不改仓位")
    args = parser.parse_args()

    if bool(args.nav) == bool(args.ledger):
        raise SystemExit("必须且只能指定 --nav 或 --ledger 之一")

    settings = load_settings()
    init_cash = float(settings["account"]["init_cash"])

    if args.ledger:
        fills_path = Path(args.fills) if args.fills else LEDGER_DIR / "fills.csv"
        fills = load_fills(fills_path)
        codes = fills["ts_code"].unique().tolist()
        hub = DataHub(settings, codes=codes)
        nav, daily = build_portfolio_nav(hub, fills, init_cash)
        tag = "ledger"
        title = args.title or "账本组合绩效"
        out_dir = Path(args.out) if args.out else OUTPUT_DIR / "perf" / tag
        out_dir.mkdir(parents=True, exist_ok=True)
        daily.to_csv(out_dir / "daily_nav.csv", encoding="utf-8-sig")
        analyze_by_stock(fills, hub).to_csv(out_dir / "stock_pnl.csv", index=False, encoding="utf-8-sig")
        costs = analyze_costs(fills)
        pd.DataFrame([costs]).to_csv(out_dir / "costs.csv", index=False, encoding="utf-8-sig")
    else:
        nav_path = Path(args.nav)
        nav = load_nav_csv(nav_path)
        hub = DataHub(settings)
        tag = nav_path.parent.name
        title = args.title or f"{tag} 绩效"
        out_dir = Path(args.out) if args.out else OUTPUT_DIR / "perf" / tag
        out_dir.mkdir(parents=True, exist_ok=True)

    returns = nav_to_returns(nav)
    if returns.empty:
        raise SystemExit(f"净值只有 {len(nav)} 个交易日，至少需要两天才能出绩效报告")
    bench = close_to_returns(hub.index_close())
    metrics = calc_quantstats_metrics(returns, benchmark=bench)
    print_metrics_table(metrics, title)

    commentary = None
    if args.llm:
        print("  正在生成 LLM 评语...")
        commentary = generate_metrics_comment(settings, metrics, title)

    html_path = out_dir / "report.html"
    generate_chinese_report(
        returns, benchmark=bench, title=title,
        output_path=str(html_path), commentary=commentary,
    )
    print(f"报告目录: {out_dir}")


if __name__ == "__main__":
    main()
