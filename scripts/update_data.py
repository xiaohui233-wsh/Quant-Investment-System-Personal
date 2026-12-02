# -*- coding: utf-8 -*-
"""增量更新行情/财务到 MySQL 主仓。先 --maotai 核对链路，再全量沪深300。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.data.update_pipeline import run_update


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--maotai", action="store_true", help="只更新 600519.SH 并导出预览CSV")
    parser.add_argument("--fina", action="store_true", help="删除并重拉 fina_indicator 宽表，不改 cashflow")
    parser.add_argument("--etf", action="store_true", help="只更新指数仓 ETF 日线/复权/涨跌停")
    parser.add_argument(
        "--etf-codes", nargs="+", default=[],
        help="临时追加 ETF 代码（需配合 --etf），如 --etf-codes 512880.SH 513180.SH",
    )
    args = parser.parse_args()
    settings = load_settings()
    run_update(
        settings,
        maotai_only=args.maotai,
        fina_only=args.fina,
        etf_only=args.etf,
        etf_codes_extra=args.etf_codes,
    )


if __name__ == "__main__":
    main()
