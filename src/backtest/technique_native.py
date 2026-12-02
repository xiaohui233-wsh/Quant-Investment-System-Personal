# -*- coding: utf-8 -*-
"""技术策略：单票日频回测，撮合走 src.backtest.broker。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, check_stops, fill_pending
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.backtest.technique_logic import TechniqueLogic, build_logic
from src.backtest.timing_backtest import _plot_nav
from src.data.hub import DataHub
from src.paths import artifact_dir
from src.risk.atr_sizer import size_shares


def _ratchet_chandelier(pf: Portfolio, code: str, close: float, atr: float) -> None:
    pos = pf.positions.get(code)
    if pos is None or atr <= 0 or pd.isna(atr):
        return
    mult = float(pf.settings["account"]["atr_stop_mult"])
    pos.stop_price = max(pos.stop_price, close - mult * atr)


def run_native_technique(
    settings: dict,
    strategy_key: str,
    code: str,
    feed_df: pd.DataFrame,
    hub: DataHub,
    logic: TechniqueLogic,
    *,
    eval_start: pd.Timestamp,
    init_cash: float,
    write: bool,
    out_dir: Path | None,
    info: dict,
    start_s: str,
    end_s: str | None,
) -> dict:
    """按交易日循环：次日开盘撮合 + 吊灯棘轮止损 + 收盘信号。"""
    cash0 = float(init_cash)
    pf = Portfolio(cash=cash0, settings=settings)
    picks_log: list[dict] = []
    nav_rows: list[dict] = []
    days = feed_df.index[feed_df.index >= eval_start]
    if len(days) == 0:
        raise ValueError("回测区间无交易日")

    logic.bind(code, feed_df)

    for i, date in enumerate(days):
        fill_pending(pf, hub, date)
        check_stops(pf, hub, date)

        row = feed_df.loc[date]
        loc = feed_df.index.get_loc(date)
        prev = feed_df.iloc[loc - 1] if loc > 0 else row
        held = code in pf.positions

        if held:
            logic.on_bar_held(date, row, pf.positions[code])

        side, reason = logic.decide(date, row, prev, held)
        close = float(row["close"])
        atr_val = float(row["atr"]) if pd.notna(row.get("atr")) else 0.0

        picks_log.append({
            "date": date,
            "ts_code": code,
            "side": side,
            "reason": reason,
            "close": close,
        })

        pending_same = any(o.ts_code == code for o in pf.pending)
        if not held and side == "buy" and not pending_same:
            if logic.use_chandelier and (pd.isna(atr_val) or atr_val <= 0):
                pass
            else:
                nav = pf.nav(hub, date)
                try:
                    sh = size_shares(nav, close, atr_val, code, settings, 0.0, 0)
                except ValueError:
                    sh = 0
                if sh > 0:
                    pf.queue(PendingOrder(
                        ts_code=code,
                        side="buy",
                        shares=sh,
                        reason=reason,
                        signal_date=date,
                        atr=atr_val,
                        leg="technique",
                    ))
                    logic.on_buy_signal(date, row, close)

        if held and side == "sell" and not pending_same:
            pf.queue(PendingOrder(
                ts_code=code,
                side="sell",
                shares=0,
                reason=reason,
                signal_date=date,
                atr=atr_val,
                leg="technique",
            ))
            logic.on_sell_signal(date, row)

        if held and logic.use_chandelier:
            _ratchet_chandelier(pf, code, close, atr_val)
        elif held:
            stop = logic.position_stop(close, row)
            if stop is not None and stop > 0:
                pf.positions[code].stop_price = stop

        nav = pf.nav(hub, date)
        nav_rows.append({
            "date": date,
            "nav": nav,
            "cash": pf.cash,
            "n_pos": len(pf.positions),
        })

    nav_df = pd.DataFrame(nav_rows)
    trades_df = pd.DataFrame(pf.trades)
    picks_df = pd.DataFrame(picks_log)
    nav_s = pd.Series(nav_df["nav"].values, index=pd.DatetimeIndex(nav_df["date"]))
    stats = summarize(nav_s, trades_df, cash0)

    closed = 0
    won = 0
    gross_profit = 0.0
    gross_loss = 0.0
    if not trades_df.empty:
        sells = trades_df[trades_df["side"] == "sell"]
        # 简化：按卖出笔数统计
        closed = len(sells)
    bench = feed_df.loc[days[0]:days[-1], "close"]
    bench_ret = float(bench.iloc[-1] / bench.iloc[0] - 1.0) if len(bench) > 1 else 0.0
    stats.update({
        "strategy": strategy_key,
        "name": info["name"],
        "category": info["category"],
        "ts_code": code,
        "sharpe": stats.get("sharpe", 0.0),
        "win_rate": won / closed if closed else 0.0,
        "profit_loss_ratio": 0.0,
        "profit_factor": 0.0,
        "closed_trades": closed,
        "benchmark_return": bench_ret,
        "excess_return": float(stats["total_return"] - bench_ret),
        "start_date": start_s,
        "end_date": end_s or "",
    })

    if write:
        out = out_dir or artifact_dir("technique", strategy_key, code, start=start_s, end=end_s)
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, nav_df, bench=bench)
        picks_df.to_csv(out / "picks.csv", index=False, encoding="utf-8-sig")
        if not trades_df.empty:
            trades_df.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        from src.backtest.technique_backtest import _write_summary
        _write_summary(out / "summary.txt", stats)
        bench_aligned = bench.reindex(pd.DatetimeIndex(nav_df["date"])).dropna()
        _plot_nav(nav_s, bench_aligned, f"{code} 买入持有", out / "nav_chart.png")
        stats["_out_dir"] = str(out)
    return stats


def make_logic_for_strategy(
    strategy_key: str,
    cfg: dict,
    settings: dict,
    feed_df: pd.DataFrame,
    predictions: dict | None,
) -> TechniqueLogic:
    return build_logic(strategy_key, cfg, settings, feed_df, predictions or {})
