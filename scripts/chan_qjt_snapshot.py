# -*- coding: utf-8 -*-
"""
多周期缠论快照：周线+日线区间套，出结构图并打印当前趋势。
默认三只持有候选。不改账本仓位。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.backtest.technique_backtest import _build_feed
from src.chart.chan_adapter import (
    OHLCV_COLS,
    _klu_to_ts,
    _pop_df_cache,
    _bsp_signal_value,
    build_cchan_qjt,
    chan_structure_stats,
    compute_weekly_trend_on_daily,
    plot_chan_structure,
    resample_weekly_ohlcv,
)
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR

DEFAULT_CODES = ["563020.SH", "520550.SH", "510300.SH"]
TREND_CN = {1: "上升", -1: "下跌", 0: "震荡"}


def _dir_cn(obj) -> str:
    if obj.is_up():
        return "上"
    if obj.is_down():
        return "下"
    return "?"


def _describe_bi(bi) -> str:
    t0 = _klu_to_ts(bi.get_begin_klu()).date()
    t1 = _klu_to_ts(bi.get_end_klu()).date()
    sure = "确定" if bi.is_sure else "未完成"
    return (
        f"笔{bi.idx} {_dir_cn(bi)} {t0}→{t1} "
        f"{float(bi.get_begin_val()):.3f}→{float(bi.get_end_val()):.3f} {sure}"
    )


def _describe_seg(seg) -> str:
    t0 = _klu_to_ts(seg.get_begin_klu()).date()
    t1 = _klu_to_ts(seg.get_end_klu()).date()
    sure = "确定" if seg.is_sure else "未完成"
    return (
        f"线段{seg.idx} {_dir_cn(seg)} {t0}→{t1} "
        f"{float(seg.get_begin_val()):.3f}→{float(seg.get_end_val()):.3f} {sure}"
    )


def _last_zs(kl):
    if not kl.zs_list:
        return None
    return kl.zs_list[-1]


def _zs_pos(close: float, zs) -> str:
    zg, zd = float(zs.high), float(zs.low)
    if close > zg:
        return f"离开中枢上方（收盘 {close:.3f} > ZG {zg:.3f}）"
    if close < zd:
        return f"离开中枢下方（收盘 {close:.3f} < ZD {zd:.3f}）"
    return f"还在中枢内（ZD {zd:.3f} ≤ {close:.3f} ≤ ZG {zg:.3f}）"


def _last_bsps(kl, n: int = 3) -> list[str]:
    items = list(kl.bs_point_lst.bsp_iter_v2())
    out = []
    for bsp in items[-n:]:
        sig = _bsp_signal_value(bsp)
        types = ",".join(str(t) for t in bsp.type)
        side = "买" if bsp.is_buy else "卖"
        ts = _klu_to_ts(bsp.klu).date()
        out.append(f"{ts} {side} signal={sig} [{types}]")
    return out


def _judge(weekly_now: int, close: float, zs_day, last_bi_day, last_seg_day) -> str:
    """周线定方向，日线定位置。不把未完成笔当成反转。"""
    w = TREND_CN.get(int(weekly_now), "震荡")
    if zs_day is None:
        return f"周线{w}，日线中枢尚未成型，只作观察"
    pos = _zs_pos(close, zs_day)
    bi_txt = _dir_cn(last_bi_day) if last_bi_day is not None else "?"
    if weekly_now == 1 and close > float(zs_day.high):
        return f"周线上升，日线{pos}，当前偏多。最后一笔向{bi_txt}，不是新开仓信号"
    if weekly_now == -1 and close < float(zs_day.low):
        return f"周线下跌，日线{pos}，当前偏空。最后一笔向{bi_txt}"
    if weekly_now == 1:
        return f"周线仍上升，日线{pos}，属于上升里的回抽或震荡，不是趋势已经转空"
    if weekly_now == -1:
        return f"周线仍下跌，日线{pos}，属于下跌里的反弹或震荡，不是趋势已经转多"
    return f"周线震荡，日线{pos}，最后一笔向{bi_txt}，按震荡对待"


def snapshot_one(code: str, settings: dict, hub: DataHub, x_range: int) -> Path:
    tech = settings.get("technique") or {}
    chan_cfg = (tech.get("strategies") or {}).get("chan_third_buy", {}).get("chan_config") or {}
    bt = settings["backtest"]
    bars = hub.bars(code)
    start_s = max(str(bars.index[0].date()), bt["start_date"])
    feed = _build_feed(hub, code, start_s, None, settings)
    ohlcv = feed[list(OHLCV_COLS)].copy()
    name = hub.name_of(code)

    print("=" * 60)
    print(f"{code} {name} | {start_s} ~ {ohlcv.index[-1].date()} | 日K {len(ohlcv)}")

    try:
        chan, kl_w, kl_d = build_cchan_qjt(ohlcv, code, chan_cfg)
        wt = compute_weekly_trend_on_daily(ohlcv, code, chan_cfg, kl_week=kl_w)
        weekly_now = int(wt.iloc[-1]) if len(wt) else 0
        close = float(ohlcv["close"].iloc[-1])
        asof = ohlcv.index[-1].date()

        sw = chan_structure_stats(kl_w)
        sd = chan_structure_stats(kl_d)
        print(f"周线 笔{sw['bi_count']} 中枢{sw['zs_count']} 买卖点{sw['bsp_count']}")
        print(f"日线 笔{sd['bi_count']} 中枢{sd['zs_count']} 买卖点{sd['bsp_count']}")
        print(f"收盘 {close:.3f}  ({asof})")
        print(f"周线趋势（中枢平移口径）: {TREND_CN[weekly_now]} ({weekly_now})")

        if kl_w.bi_list:
            print("周线末笔:", _describe_bi(kl_w.bi_list[-1]))
        if kl_w.seg_list:
            print("周线末段:", _describe_seg(kl_w.seg_list[-1]))
        zs_w = _last_zs(kl_w)
        if zs_w is not None:
            print("周线末中枢:", _zs_pos(close, zs_w), f"ZG {float(zs_w.high):.3f} / ZD {float(zs_w.low):.3f}")

        last_bi_d = kl_d.bi_list[-1] if kl_d.bi_list else None
        last_seg_d = kl_d.seg_list[-1] if kl_d.seg_list else None
        if last_bi_d is not None:
            print("日线末笔:", _describe_bi(last_bi_d))
        if last_seg_d is not None:
            print("日线末段:", _describe_seg(last_seg_d))
        zs_d = _last_zs(kl_d)
        if zs_d is not None:
            print("日线末中枢:", _zs_pos(close, zs_d))
        bsps = _last_bsps(kl_d)
        if bsps:
            print("日线近端买卖点:")
            for line in bsps:
                print("  ", line)
        print("结论:", _judge(weekly_now, close, zs_d, last_bi_d, last_seg_d))

        safe = code.replace(".", "_")
        out = OUTPUT_DIR / "chan_structure" / f"{safe}_qjt_full.png"
        path = plot_chan_structure(chan, out, preset="full", x_range=x_range)
        print(f"结构图: {path}")
        return path
    finally:
        _pop_df_cache(code)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", nargs="+", default=DEFAULT_CODES)
    parser.add_argument("--x-range", type=int, default=180, dest="x_range")
    args = parser.parse_args()
    settings = load_settings()
    codes = list(dict.fromkeys(args.codes))
    hub = DataHub(settings, codes=codes)
    missing = [c for c in codes if not hub.has_bars(c)]
    if missing:
        raise SystemExit("本地无日线: " + " ".join(missing))
    for code in codes:
        snapshot_one(code, settings, hub, args.x_range)


if __name__ == "__main__":
    main()
