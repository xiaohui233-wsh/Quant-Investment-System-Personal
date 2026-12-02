# -*- coding: utf-8 -*-
"""形态选股雷达：MACD 底背离 + 看涨K线形态 + 量比截面扫描，输出次日关注池。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.factors.pattern_radar import run_radar


def main() -> None:
    parser = argparse.ArgumentParser(description="形态选股雷达（次日关注池，只筛选不回测）")
    parser.add_argument("--asof", default=None, help="截止日期 YYYYMMDD，默认最新交易日")
    parser.add_argument("--lookback", type=int, default=30, help="MACD底背离回看窗口（交易日）")
    parser.add_argument("--top", type=int, default=30, help="终端预览行数")
    args = parser.parse_args()

    settings = load_settings()
    run_radar(settings, asof=args.asof, lookback=args.lookback, top=args.top)


if __name__ == "__main__":
    main()
