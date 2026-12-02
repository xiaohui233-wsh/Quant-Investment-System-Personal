# -*- coding: utf-8 -*-
"""ATR 网格回测；区间默认取 settings backtest。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.grid_backtest import grid_codes, run_grid_backtest
from src.backtest.sleeve_backtest import _print_stats
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import artifact_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="网格组合回测")
    parser.add_argument("--start", default=None, help="开始日期，默认 settings backtest.start_date")
    parser.add_argument("--end", default=None, help="结束日期，默认 settings backtest.end_date（空为最新）")
    args = parser.parse_args()

    settings = load_settings()
    if args.start is not None:
        settings["backtest"]["start_date"] = args.start
    if args.end is not None:
        settings["backtest"]["end_date"] = args.end

    bt = settings["backtest"]
    start_s = bt["start_date"]
    end_s = bt.get("end_date") or ""
    label = f"{start_s} ~ {end_s or '最新'}"

    codes = grid_codes(settings)
    if not codes:
        raise RuntimeError("未配置网格回测标的，请传 code 或设置 technique.code / grid_research")

    print("=" * 50)
    print(f"网格回测 | {label}")
    hub = DataHub(settings, codes=codes)
    for code in codes:
        stats = run_grid_backtest(
            settings, hub=hub, code=code, write=True,
            out_dir=artifact_dir("grid", code, start=bt["start_date"], end=bt.get("end_date")),
        )
        _print_stats(f"{code} 完成", stats)
        print(f"结果目录: {stats.get('_out_dir', 'outputs/grid')}")


if __name__ == "__main__":
    main()
