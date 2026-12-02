# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.rotation_backtest import run_rotation_backtest
from src.backtest.sleeve_backtest import _print_stats
from src.config import load_settings


def main() -> None:
    stats = run_rotation_backtest(load_settings(), write=True)
    _print_stats("板块轮动回测", stats)


if __name__ == "__main__":
    main()
