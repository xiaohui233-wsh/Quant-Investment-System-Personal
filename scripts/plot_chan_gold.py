# -*- coding: utf-8 -*-
"""
COMEX 黄金 GC（美元）缠论结构图：AkShare 直连，不写 MySQL。

示例:
  python scripts/plot_chan_gold.py --start 2023-01-01 --preset bsp
  python scripts/plot_chan_gold.py --start 2020-01-01 --qjt --preset full
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.chart.chan_adapter import (
    build_cchan,
    build_cchan_qjt,
    chan_structure_stats,
    plot_chan_structure,
    _pop_df_cache,
)
from src.chart.gold_market import CACHE_SYMBOL, fetch_gc_daily
from src.config import load_settings
from src.paths import OUTPUT_DIR


def main() -> None:
    parser = argparse.ArgumentParser(description="GC 黄金缠论结构图（AkShare，不入库）")
    parser.add_argument("--start", default="2020-01-01", help="开始日期 YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="结束日期，默认最新")
    parser.add_argument(
        "--preset",
        default="full",
        choices=["fx", "bi", "zs", "bsp", "full"],
        help="图层：fx/bi/zs/bsp/full",
    )
    parser.add_argument("--x-range", type=int, default=200, dest="x_range", help="图窗 K 线根数")
    parser.add_argument(
        "--qjt", action="store_true",
        help="多周期区间套：lv_list=[周线,日线] 联立出图",
    )
    parser.add_argument("--out", default=None, help="输出 png；默认 outputs/chan_structure/GC_USD_<preset>.png")
    args = parser.parse_args()

    settings = load_settings()
    chan_cfg = (
        (settings.get("technique") or {}).get("strategies") or {}
    ).get("chan_third_buy", {}).get("chan_config") or {}

    ohlcv = fetch_gc_daily(args.start, args.end)
    end_s = str(ohlcv.index[-1].date()) if args.end is None else args.end

    print("=" * 50)
    print(f"GC 黄金(美元) | {args.start} ~ {end_s} | preset={args.preset} | qjt={args.qjt}")
    print(f"日线 K 线: {len(ohlcv)} 根 | 收盘约 {float(ohlcv['close'].iloc[-1]):.2f}")

    try:
        if args.qjt:
            chan, kl_w, kl_d = build_cchan_qjt(ohlcv, CACHE_SYMBOL, chan_cfg)
            kl = kl_d
            print(f"区间套 | 周线笔: {len(kl_w.bi_list)} | 日线笔: {len(kl_d.bi_list)}")
        else:
            chan, kl = build_cchan(ohlcv, CACHE_SYMBOL, chan_cfg)
        stats = chan_structure_stats(kl)
        print(
            f"合并K: {stats['klc_count']} | 分型(约): {stats['fractal_count']} | "
            f"笔: {stats['bi_count']} | 中枢: {stats['zs_count']} | 买卖点: {stats['bsp_count']}"
        )
        out = Path(args.out) if args.out else OUTPUT_DIR / "chan_structure" / f"GC_USD_{args.preset}.png"
        if args.qjt and args.out is None:
            out = OUTPUT_DIR / "chan_structure" / f"GC_USD_qjt_{args.preset}.png"
        path = plot_chan_structure(chan, out, preset=args.preset, x_range=args.x_range)
        print(f"已保存: {path}")
    finally:
        _pop_df_cache(CACHE_SYMBOL)


if __name__ == "__main__":
    main()
