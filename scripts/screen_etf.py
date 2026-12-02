# -*- coding: utf-8 -*-
"""
筛选主仓 ETF 适合网格还是趋势。

--discover 先从 fund_basic 名录发现新品种并按流动性入库，再出判定表；
不带 --discover 时只用主仓已入库品种，不产生任何接口调用。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.etf.screen import run_screen
from src.paths import OUTPUT_DIR

VIEW = [
    "ts_code", "name", "strategy", "regime", "t0",
    "hurst", "swing_per_year", "swing_ref", "step_pct", "levels", "atr_pct", "er60",
    "adx_now", "ma_dev_pct", "range_pos", "amount_yi", "tick_of_step", "close",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", nargs="+", default=[], help="只判定指定代码")
    parser.add_argument("--discover", action="store_true", help="先从 fund_basic 发现新品种并入库")
    parser.add_argument("--limit", type=int, default=40, help="--discover 时最多入库只数")
    parser.add_argument("--all", action="store_true", help="输出含未通过闸门的品种")
    args = parser.parse_args()

    settings = load_settings()
    if args.discover:
        from src.etf.discover import discover
        discover(codes_limit=args.limit, settings=settings)

    hub = DataHub(settings)
    codes = args.codes or None
    df = run_screen(hub, settings, codes, include_blocked=args.all)
    if df.empty:
        print("无可判定品种，先运行 scripts/update_data.py --etf --etf-codes ...")
        return

    pd.set_option("display.width", 240, "display.max_columns", 30, "display.unicode.east_asian_width", True)
    out_dir = OUTPUT_DIR / "screen"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = out_dir / "etf_screen.csv"
    df.to_csv(csv, index=False, encoding="utf-8-sig")

    view = [c for c in VIEW if c in df.columns]
    for strategy in ("网格", "底仓加网格", "观察", "趋势", "持有"):
        part = df[df["strategy"] == strategy]
        if part.empty:
            continue
        print(f"\n【{strategy}】{len(part)} 只")
        print(part[view].round(3).to_string(index=False))

    blocked = df[~df["gate_pass"]] if "gate_pass" in df.columns else pd.DataFrame()
    if not blocked.empty:
        print(f"\n【闸门未过】{len(blocked)} 只")
        print(blocked[["ts_code", "name", "gate_reason"]].to_string(index=False))

    print(f"\n全量明细：{csv}")
    print("摆动/年为突破重置式计数，仅作横向排序，成交笔数需回测逐日判定")


if __name__ == "__main__":
    main()
