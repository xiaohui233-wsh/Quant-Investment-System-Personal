# -*- coding: utf-8 -*-
"""袖套对照信号（默认权重 0，无输出）。日常在网页实盘记账。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.signal.generate import generate_signals


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default="", help="信号日 YYYY-MM-DD，默认本地数据最新交易日")
    args = parser.parse_args()
    settings = load_settings()
    path = generate_signals(settings, asof=args.date or None)
    print(f"交易清单已写入: {path}")
    chart = path.with_suffix(".png")
    if chart.exists():
        print(f"信号图已写入: {chart}")


if __name__ == "__main__":
    main()
