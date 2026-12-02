# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.classic_grid_backtest import run_classic_grid_backtest
from src.backtest.sleeve_backtest import _print_stats
from src.config import load_settings


def main() -> None:
    p = argparse.ArgumentParser(description="经典等距网格回测")
    p.add_argument("--code", default=None)
    p.add_argument("--start", default=None)
    p.add_argument("--end", default=None)
    args = p.parse_args()
    settings = load_settings()
    if args.start:
        settings["backtest"]["start_date"] = args.start
    if args.end is not None:
        settings["backtest"]["end_date"] = args.end
    gr = (settings.get("grid_research") or {}).get("classic") or {}
    code = (args.code or gr.get("code", settings["technique"]["code"])).strip()
    stats = run_classic_grid_backtest(settings, code=code, write=True)
    _print_stats(f"{code} 经典网格", stats)


if __name__ == "__main__":
    main()
