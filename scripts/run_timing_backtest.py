# -*- coding: utf-8 -*-
"""阶段2/3：选股 + ADX趋势择时（震荡空仓）+ ATR 回测。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.timing_backtest import run_timing_backtest
from src.config import load_settings


def main() -> None:
    settings = load_settings()
    stats = run_timing_backtest(settings)
    print("=" * 50)
    print("择时回测完成")
    for k, v in stats.items():
        if k.startswith("_"):
            continue
        if isinstance(v, float):
            if "return" in k or "drawdown" in k:
                print(f"  {k}: {v:.4%}")
            else:
                print(f"  {k}: {v:,.4f}")
        else:
            print(f"  {k}: {v}")
    print("结果目录: outputs/timing")


if __name__ == "__main__":
    main()
