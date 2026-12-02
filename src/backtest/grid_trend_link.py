# -*- coding: utf-8 -*-
"""
网格与趋势联动：ADX 低于 grid_on 时允许经典网格；ADX 高于 trend_on 时仅允许趋势减仓/清仓逻辑。

研究工具：网格与趋势分开跑再汇总。
"""
from __future__ import annotations

import pandas as pd

from src.backtest.classic_grid_backtest import run_classic_grid_backtest
from src.backtest.trend_ma60_backtest import run_trend_ma60_backtest
from src.config import load_settings
from src.data.hub import DataHub
from src.etf.screen import _cfg as screen_cfg
from src.paths import OUTPUT_DIR, artifact_dir
from src.timing.adx import adx_atr


def run_grid_trend_link_backtest(
    settings: dict | None = None,
    hub: DataHub | None = None,
    code: str | None = None,
    write: bool = True,
) -> dict:
    """简化联动：分别统计经典等距网格与 MA60+ADX 趋势回测收益，并汇总 ADX 分区交易日天数。"""
    settings = settings or load_settings()
    code = (code or settings["technique"]["code"]).strip()
    write_outputs = bool(write)
    bt = settings["backtest"]
    classic_dir = artifact_dir("grid_classic", code, start=bt["start_date"], end=bt.get("end_date"))
    trend_dir = artifact_dir("trend_ma60", code, start=bt["start_date"], end=bt.get("end_date"))
    gr_stats = run_classic_grid_backtest(
        settings, hub=hub, code=code, write=write_outputs, out_dir=classic_dir if write_outputs else None,
    )
    tr_stats = run_trend_ma60_backtest(
        settings, hub=hub, code=code, write=write_outputs, out_dir=trend_dir if write_outputs else None,
    )
    if hub is None:
        hub = DataHub(settings, codes=[code])
    cfg = screen_cfg(settings)
    bars = hub.bars(code)
    adx_s = adx_atr(
        pd.DataFrame({
            "high": bars["high_qfq"].astype(float),
            "low": bars["low_qfq"].astype(float),
            "close": bars["close_qfq"].astype(float),
        }),
        n=int(settings["timing"]["adx_period"]),
    )["adx"]
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    regime_days = {"grid": 0, "trend": 0, "neutral": 0}
    for d in days:
        if d not in adx_s.index or pd.isna(adx_s.loc[d]):
            continue
        a = float(adx_s.loc[d])
        if a <= float(cfg["adx_grid_on"]):
            regime_days["grid"] += 1
        elif a >= float(cfg["adx_trend_on"]):
            regime_days["trend"] += 1
        else:
            regime_days["neutral"] += 1

    out = {
        "ok": True,
        "ts_code": code,
        "classic_total_return": gr_stats["total_return"],
        "trend_total_return": tr_stats["total_return"],
        "regime_days": regime_days,
        "note": "联动研究：分别统计「经典等距网格」与「MA60+ADX 趋势」收益及 ADX 分区天数；非单一账户撮合。",
    }
    if write:
        d = artifact_dir("grid_trend_link", code, start=bt["start_date"], end=bt.get("end_date"))
        d.mkdir(parents=True, exist_ok=True)
        (d / "summary.txt").write_text(
            "\n".join([
                "策略：网格×趋势联动研究",
                f"标的：{code}",
                f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}",
                *(f"{k}: {v}" for k, v in out.items()),
            ]) + "\n",
            encoding="utf-8",
        )
        src_nav = classic_dir / "nav.csv"
        if src_nav.is_file():
            (d / "nav.csv").write_bytes(src_nav.read_bytes())
        out["meta_rel"] = d.relative_to(OUTPUT_DIR).as_posix()
        out["output_rel"] = classic_dir.relative_to(OUTPUT_DIR).as_posix()
        out["trend_output_rel"] = trend_dir.relative_to(OUTPUT_DIR).as_posix()
    return out
