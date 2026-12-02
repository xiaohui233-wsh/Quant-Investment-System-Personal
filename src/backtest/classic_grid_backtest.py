# -*- coding: utf-8 -*-
"""
经典等距网格（第五周 GridEngine 口径简化版）。

用回测起点前 lookback 日高低定区间，等分 n_grids；价格下穿格线买入、上穿格线卖出。
次日开盘成交，费用走 broker。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, fill_pending
from src.backtest.metrics import summarize
from src.data.hub import DataHub
from src.market_rules import lot_size, round_lot
from src.paths import artifact_dir

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

LEG = "classic_grid"


def _init_range(bars: pd.DataFrame, asof: pd.Timestamp, lookback: int, buffer: float) -> tuple[float, float]:
    hist = bars.loc[:asof].tail(lookback)
    if len(hist) < lookback:
        raise RuntimeError("经典网格：lookback 内 K 线不足")
    lo = float(hist["close_qfq"].min())
    hi = float(hist["close_qfq"].max())
    pad = (hi - lo) * buffer
    return lo - pad, hi + pad


def run_classic_grid_backtest(
    settings: dict,
    hub: DataHub | None = None,
    code: str | None = None,
    init_cash: float | None = None,
    lookback: int | None = None,
    n_grids: int | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    gr = (settings.get("grid_research") or {}).get("classic") or {}
    lookback = int(lookback or gr.get("lookback", 60))
    n_grids = int(n_grids or gr.get("n_grids", 8))
    buffer = float(gr.get("range_buffer", 0.02))
    code = (code or gr.get("code") or settings["technique"]["code"]).strip()
    if hub is None:
        hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无 {code} 日线")
    cash0 = float(settings["account"]["init_cash"] if init_cash is None else init_cash)
    bt = settings["backtest"]
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < lookback + 10:
        raise RuntimeError("回测交易日不足")

    bars = hub.bars(code)
    close_qfq = bars["close_qfq"].astype(float)
    raw_close = bars["close"].astype(float)
    lot = lot_size(code)
    trade_start = None
    for d in days:
        if len(bars.loc[:d]) >= lookback:
            trade_start = d
            break
    if trade_start is None:
        raise RuntimeError("经典网格：K 线不足 lookback，无法定区间")
    lower, upper = _init_range(bars, trade_start, lookback, buffer)
    step = (upper - lower) / n_grids
    buy_lines = [lower + step * i for i in range(1, n_grids)]
    sell_lines = [lower + step * i for i in range(1, n_grids)]

    pf = Portfolio(cash=cash0, settings=settings)
    level = 0
    prev_close = None
    nav_rows = []
    first_px = float(raw_close.loc[trade_start])
    cell_shares = round_lot(int(cash0 * 0.9 / n_grids / first_px), code)
    if cell_shares < lot:
        cell_shares = lot

    for date in days:
        if date < trade_start:
            continue
        fill_pending(pf, hub, date)
        if date not in bars.index:
            continue
        px = float(raw_close.loc[date])
        cq = float(close_qfq.loc[date])
        nav_rows.append({"date": date, "nav": pf.nav(hub, date), "cash": pf.cash})
        if any(o.ts_code == code for o in pf.pending):
            prev_close = cq
            continue
        if prev_close is not None:
            for i, line in enumerate(buy_lines):
                if level <= i and prev_close > line and cq <= line:
                    pf.queue(PendingOrder(
                        ts_code=code, side="buy", shares=cell_shares,
                        reason=f"经典网格下穿 {line:.2f}", signal_date=date,
                        atr=px * 0.02, leg=LEG, grid_level=level + 1,
                    ))
                    level += 1
                    break
            for i, line in enumerate(sell_lines):
                if level > i and prev_close < line and cq >= line and code in pf.positions:
                    pf.queue(PendingOrder(
                        ts_code=code, side="sell", shares=cell_shares,
                        reason=f"经典网格上穿 {line:.2f}", signal_date=date,
                        atr=0.0, leg=LEG, grid_level=level - 1,
                    ))
                    level = max(0, level - 1)
                    break
        prev_close = cq

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades = pd.DataFrame(pf.trades)
    stats = summarize(nav_s, trades, cash0)
    stats["ts_code"] = code
    stats["lower"] = lower
    stats["upper"] = upper
    stats["n_grids"] = n_grids
    stats["_nav"] = nav_s
    stats["_trades"] = trades
    if write:
        out = out_dir or artifact_dir("grid_classic", code, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(nav_rows).to_csv(out / "nav.csv", index=False, encoding="utf-8-sig")
        (out / "summary.txt").write_text(
            f"策略：经典等距网格\n标的：{code}\n"
            f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}\n"
            f"价格区间 [{lower:.2f},{upper:.2f}] {n_grids} 格\n"
            f"总收益 {stats['total_return']:.4%} 回撤 {stats['max_drawdown']:.4%}\n",
            encoding="utf-8",
        )
        stats["_out_dir"] = str(out)
    return stats
