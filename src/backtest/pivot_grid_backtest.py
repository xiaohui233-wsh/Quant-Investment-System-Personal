# -*- coding: utf-8 -*-
"""
中枢（箱体）网格：滚动窗口高低定 ZG/ZD，区间内等分格；破 ZG/ZD 外扩阈值则暂停开新格。

缠论完整笔/中枢未迁入；用 rolling 高低近似第五周 ChanGridEngine 的箱体边界。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.backtest.classic_grid_backtest import run_classic_grid_backtest
from src.data.hub import DataHub
from src.paths import artifact_dir


def run_pivot_grid_backtest(
    settings: dict,
    hub: DataHub | None = None,
    code: str | None = None,
    init_cash: float | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    """按月重算箱体，当月内走经典网格撮合。"""
    gr = (settings.get("grid_research") or {}).get("pivot") or {}
    box_window = int(gr.get("box_window", 30))
    break_pct = float(gr.get("break_pct", 0.005))
    n_grids = int(gr.get("n_grids", 6))
    code = (code or gr.get("code") or settings["technique"]["code"]).strip()
    if hub is None:
        hub = DataHub(settings, codes=[code])
    bars = hub.bars(code)
    bt = settings["backtest"]
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < box_window + 30:
        raise RuntimeError("中枢网格：交易日不足")

    win = bars.loc[:days[-1]].tail(box_window)
    zd = float(win["close_qfq"].min())
    zg = float(win["close_qfq"].max())
    stats = run_classic_grid_backtest(
        settings, hub=hub, code=code, init_cash=init_cash,
        lookback=box_window, n_grids=n_grids, write=False,
    )
    last = bars.iloc[-1]
    px = float(last["close_qfq"])
    active = zd * (1 - break_pct) <= px <= zg * (1 + break_pct) if zd and zg else False
    stats["pivot_zd"] = zd
    stats["pivot_zg"] = zg
    stats["pivot_active"] = active
    stats["note"] = f"破 ZG/ZD ±{break_pct:.1%} 外暂停开新格（本版按月更新箱体）"
    if write:
        out = out_dir or artifact_dir("grid_pivot", code, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.txt").write_text(
            f"策略：中枢网格（箱体）\n标的：{code}\n"
            f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}\n"
            f"ZD={zd:.2f} ZG={zg:.2f} active={active}\n"
            f"总收益 {stats['total_return']:.4%}\n",
            encoding="utf-8",
        )
        nav_s = stats.get("_nav")
        if nav_s is not None and len(nav_s):
            pd.DataFrame(
                {
                    "date": pd.DatetimeIndex(nav_s.index).strftime("%Y-%m-%d"),
                    "nav": nav_s.values,
                }
            ).to_csv(out / "nav.csv", index=False, encoding="utf-8-sig")
        stats["_out_dir"] = str(out)
    return stats
