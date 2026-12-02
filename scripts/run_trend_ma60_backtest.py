# -*- coding: utf-8 -*-
"""MA60+ADX 趋势回测。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.trend_ma60_backtest import run_trend_ma60_backtest
from src.backtest.sleeve_backtest import _print_stats
from src.config import load_settings


def main() -> None:
    p = argparse.ArgumentParser(description="MA60+ADX 趋势回测")
    p.add_argument("--code", default=None, help="标的，默认 sleeves.etf_code")
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    args = p.parse_args()

    settings = load_settings()
    if args.start is not None:
        settings["backtest"]["start_date"] = args.start
    if args.end is not None:
        settings["backtest"]["end_date"] = args.end
    code = (args.code or settings["sleeves"]["etf_code"]).strip()
    stats = run_trend_ma60_backtest(settings, code=code, write=True)
    _print_stats(f"{code} MA60+ADX 趋势", stats)
    print(f"结果目录: {stats.get('_out_dir', '')}")


if __name__ == "__main__":
    main()
