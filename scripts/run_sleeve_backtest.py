# -*- coding: utf-8 -*-
"""袖套对照回测。区间默认取 settings backtest；权重默认 0。"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.sleeve_backtest import _print_stats, run_sleeve_backtest
from src.config import load_settings
from src.data.hub import DataHub


def main() -> None:
    parser = argparse.ArgumentParser(description="袖套对照回测")
    parser.add_argument("--start", default=None, help="开始日期，默认 settings backtest.start_date")
    parser.add_argument("--end", default=None, help="结束日期，默认 settings backtest.end_date（空为最新）")
    args = parser.parse_args()

    settings = load_settings()
    if args.start is not None:
        settings["backtest"]["start_date"] = args.start
    if args.end is not None:
        settings["backtest"]["end_date"] = args.end

    bt = settings["backtest"]
    label = f"{bt['start_date']} ~ {bt.get('end_date') or '最新'}"
    print("=" * 50)
    print(f"袖套回测 | {label}")

    hub = DataHub(settings)
    stats = run_sleeve_backtest(settings, hub=hub, write=True)
    _print_stats("完成", stats)
    print(f"结果目录: {stats.get('_out_dir', 'outputs/sleeves')}")


if __name__ == "__main__":
    main()
