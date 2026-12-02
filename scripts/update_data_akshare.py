# -*- coding: utf-8 -*-
"""AkShare 增量更新行情镜像（TuShare 不可用时的备份）。默认持仓+观察。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.data.akshare_update import run_update_akshare


def main() -> None:
    parser = argparse.ArgumentParser(description="AkShare 行情增量（daily/adj_factor）")
    parser.add_argument("--maotai", action="store_true", help="只更新 600519.SH 并导出预览 CSV")
    parser.add_argument("--etf", action="store_true", help="只更新账户相关 ETF/标的（与默认相同，显式标注）")
    parser.add_argument(
        "--etf-codes", nargs="+", default=[],
        help="临时追加 ETF 代码",
    )
    parser.add_argument("--codes", nargs="+", default=None, help="指定 ts_code 列表")
    parser.add_argument(
        "--hs300", action="store_true",
        help="对本地沪深300成分并集全量增量（重操作，需已有 index_weight）",
    )
    args = parser.parse_args()

    settings = load_settings()
    if args.maotai:
        run_update_akshare(settings, maotai_only=True)
        return
    if args.hs300:
        run_update_akshare(settings, hs300=True)
        return
    if args.codes:
        run_update_akshare(settings, codes=args.codes)
        return
    run_update_akshare(
        settings,
        etf_only=args.etf or True,
        etf_codes_extra=args.etf_codes or None,
    )


if __name__ == "__main__":
    main()
