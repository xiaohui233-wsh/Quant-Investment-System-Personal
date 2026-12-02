# -*- coding: utf-8 -*-
"""缠论结构图：DataHub 行情 + CChan/CPlotDriver，图层 preset 与内置缠论展示脚本一致。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.chart.chan_adapter import (
    OHLCV_COLS,
    build_cchan,
    build_cchan_qjt,
    chan_structure_stats,
    plot_chan_structure,
    _pop_df_cache,
)
from src.config import load_settings
from src.data.hub import DataHub
from src.backtest.technique_backtest import _build_feed
from src.paths import OUTPUT_DIR


def main() -> None:
    parser = argparse.ArgumentParser(description="缠论结构可视化（CPlotDriver）")
    parser.add_argument("--code", default=None, help="标的代码，默认 settings technique.code")
    parser.add_argument("--start", default=None, help="开始日期")
    parser.add_argument("--end", default=None, help="结束日期")
    parser.add_argument(
        "--preset",
        default="full",
        choices=["fx", "bi", "zs", "bsp", "full"],
        help="图层预设：fx/bi/zs/bsp/full",
    )
    parser.add_argument("--x-range", type=int, default=200, dest="x_range", help="图窗 K 线根数")
    parser.add_argument("--out", default=None, help="输出 png 路径，默认 outputs/chan_structure/<code>_<preset>.png")
    parser.add_argument(
        "--qjt", action="store_true",
        help="双级区间套 lv_list=[周线,日线]，图内上下两级",
    )
    args = parser.parse_args()

    settings = load_settings()
    tech = settings.get("technique") or {}
    code = args.code or tech.get("code", "600519.SH")
    bt = settings["backtest"]
    start_s = args.start or bt["start_date"]
    end_s = args.end or bt.get("end_date")

    chan_cfg = (tech.get("strategies") or {}).get("chan_third_buy", {}).get("chan_config") or {}

    hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise SystemExit(f"本地无日线数据: {code}，请先更新数据")

    feed = _build_feed(hub, code, start_s, end_s, settings)
    ohlcv = feed[list(OHLCV_COLS)].copy()

    print("=" * 50)
    print(f"缠论结构图 | {code} | {start_s} ~ {end_s or '最新'} | preset={args.preset}")
    print(f"日线 K 线: {len(ohlcv)} 根")

    try:
        if args.qjt:
            chan, kl_w, kl_d = build_cchan_qjt(ohlcv, code, chan_cfg)
            kl = kl_d
            print(f"区间套联立 | 周线笔: {len(kl_w.bi_list)} | 日线笔: {len(kl_d.bi_list)}")
        else:
            chan, kl = build_cchan(ohlcv, code, chan_cfg)
        stats = chan_structure_stats(kl)
        print(
            f"合并K: {stats['klc_count']} | 分型(约): {stats['fractal_count']} | "
            f"笔: {stats['bi_count']} | 中枢: {stats['zs_count']} | 买卖点: {stats['bsp_count']}"
        )

        safe_code = code.replace(".", "_")
        out = Path(args.out) if args.out else OUTPUT_DIR / "chan_structure" / f"{safe_code}_{args.preset}.png"
        path = plot_chan_structure(chan, out, preset=args.preset, x_range=args.x_range)
        print(f"已保存: {path}")
    finally:
        _pop_df_cache(code)


if __name__ == "__main__":
    main()
