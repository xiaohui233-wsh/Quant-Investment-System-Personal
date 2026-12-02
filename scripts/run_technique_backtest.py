# -*- coding: utf-8 -*-
"""技术策略回测：自研 broker 撮合 + 项目仓位/止损/数据/费用。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.technique_backtest import available_strategies, run_technique_backtest
from src.config import load_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="技术策略回测")
    parser.add_argument(
        "--strategy", default="all",
        help="all 批量跑内置+自定义（不含 turtle_ml、chan_third_buy* 等重型预处理）；单策略写键名如 chan_third_buy_trail",
    )
    parser.add_argument("--code", default=None, help="标的代码，默认取 settings technique.code")
    parser.add_argument("--start", default=None, help="开始日期，默认取 settings backtest.start_date")
    parser.add_argument("--end", default=None, help="结束日期，默认取 settings backtest.end_date")
    args = parser.parse_args()

    settings = load_settings()
    if args.strategy == "all":
        keys = available_strategies(settings, batch=True)
    else:
        keys = [args.strategy]
    for key in keys:
        print("=" * 50)
        print(f"策略: {key}")
        stats = run_technique_backtest(
            settings, key, code=args.code, start=args.start, end=args.end,
        )
        print(
            f"  总收益: {stats['total_return']:.4%} | 年化: {stats['annual_return']:.4%} | "
            f"最大回撤: {stats['max_drawdown']:.4%} | 夏普: {stats['sharpe']:.2f}"
        )
        print(
            f"  基准: {stats['benchmark_return']:.4%} | 交易: {stats['n_trades']}次 | "
            f"胜率: {stats['win_rate']:.1%} | 盈亏比: {stats['profit_loss_ratio']:.2f}"
        )
        print(f"  结果目录: {stats.get('_out_dir', '')}")


if __name__ == "__main__":
    main()
