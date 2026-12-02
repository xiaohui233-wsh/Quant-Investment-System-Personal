# -*- coding: utf-8 -*-
"""阶段1：四因子月度调仓回测。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.select_backtest import run_select_backtest
from src.config import load_settings


def main() -> None:
    settings = load_settings()
    stats = run_select_backtest(settings)
    print("=" * 50)
    print("选股回测完成")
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
    print(f"结果目录: {stats.get('_out_dir', '')}")


if __name__ == "__main__":
    main()
