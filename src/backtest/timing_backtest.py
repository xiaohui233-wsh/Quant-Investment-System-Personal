# -*- coding: utf-8 -*-
"""阶段2/3：选股池内 ADX 趋势腿，震荡空仓，T+1 次日开盘撮合，ATR 仓位与止损。"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, check_stops, fill_pending
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.data.calendar import month_ends
from src.data.hub import DataHub
from src.factors.compute import allow_new_entry, score_universe
from src.paths import OUTPUT_DIR
from src.risk.atr_sizer import size_shares
from src.select.score import pick_top
from src.timing.signals import eval_signal

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False


def run_timing_backtest(
    settings: dict,
    hub: DataHub | None = None,
    init_cash: float | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    if hub is None:
        hub = DataHub(settings)
    bt = settings["backtest"]
    start = bt["start_date"]
    end = bt["end_date"] or None
    days = hub.trading_days(start, end)
    rebalance_days = set(month_ends(days))
    acc = settings["account"]
    cash0 = float(acc["init_cash"] if init_cash is None else init_cash)
    pf = Portfolio(cash=cash0, settings=settings)
    nav_rows = []
    pick_rows = []
    sig_rows = []
    watch: list[str] = []
    picks = pd.DataFrame()
    leg_pnl = {"trend": 0.0, "range": 0.0, "select": 0.0}

    for i, date in enumerate(days):
        fill_pending(pf, hub, date)
        check_stops(pf, hub, date)
        nav = pf.nav(hub, date)
        nav_rows.append({"date": date, "nav": nav, "cash": pf.cash, "n_pos": len(pf.positions)})

        if date in rebalance_days and i < len(days) - 1:
            scores = score_universe(hub, date, settings)
            picks = pick_top(scores, int(acc["top_n"]))
            watch = picks["ts_code"].tolist()
            for _, row in picks.iterrows():
                pick_rows.append({
                    "date": date,
                    "ts_code": row["ts_code"],
                    "name": row["name"],
                    "industry": row["industry"],
                    "score": row["score"],
                    "allow_entry": bool(row["allow_entry"]),
                    "pe_ttm": row["pe_ttm"],
                    "pe_median": row["pe_median"],
                    "peg": row["peg"],
                })
            for code in list(pf.positions.keys()):
                if code not in watch:
                    pos = pf.positions[code]
                    pf.queue(PendingOrder(
                        ts_code=code, side="sell", shares=0,
                        reason="月度调出选股池", signal_date=date,
                        atr=0.0, leg=pos.leg, grid_level=0,
                    ))

        names = set(watch) | set(pf.positions.keys())
        pending_codes = {o.ts_code for o in pf.pending}
        for code in names:
            if code in pending_codes:
                continue
            if not hub.has_bars(code):
                continue
            bars = hub.bars(code)
            if date not in bars.index:
                continue
            pos = pf.positions.get(code)
            held = 0 if pos is None else pos.shares
            level = 0 if pos is None else pos.grid_level
            try:
                sig = eval_signal(bars, date, settings, held, level)
            except ValueError:
                continue
            sig_rows.append({
                "date": date, "ts_code": code, "side": sig.side,
                "leg": sig.leg, "reason": sig.reason, "adx": sig.adx, "atr": sig.atr,
            })
            if sig.side == "sell" and pos is not None:
                pf.queue(PendingOrder(
                    ts_code=code, side="sell", shares=0,
                    reason=sig.reason, signal_date=date,
                    atr=sig.atr, leg=sig.leg, grid_level=sig.grid_level or 0,
                ))
            elif sig.side == "buy" and pos is None and code in watch:
                if picks.empty or not allow_new_entry(picks, code):
                    continue
                px = float(bars.loc[date, "close"])
                shares = size_shares(
                    nav, px, sig.atr, code, settings,
                    current_gross=pf.gross(hub, date),
                    n_held=len(pf.positions),
                )
                if shares <= 0:
                    continue
                pf.queue(PendingOrder(
                    ts_code=code, side="buy", shares=shares,
                    reason=sig.reason, signal_date=date,
                    atr=sig.atr, leg=sig.leg, grid_level=sig.grid_level or 1,
                ))

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades = pd.DataFrame(pf.trades)
    if not trades.empty:
        # 用已实现卖出金额减买入金额近似分腿贡献（教学核对用）
        for _, t in trades.iterrows():
            sign = 1 if t["side"] == "sell" else -1
            leg = t.get("leg", "select")
            if leg not in leg_pnl:
                leg_pnl[leg] = 0.0
            leg_pnl[leg] += (
                sign * t["amount"] - t["commission"]
                - t.get("transfer_fee", 0.0) - t.get("stamp_tax", 0.0)
            )

    stats = summarize(nav_s, trades, cash0)
    bench = hub.index_close().reindex(nav_s.index).dropna()
    aligned = nav_s.loc[bench.index]
    bench_ret = bench.iloc[-1] / bench.iloc[0] - 1.0
    stats["benchmark_return"] = float(bench_ret)
    stats["excess_return"] = float((aligned.iloc[-1] / aligned.iloc[0] - 1.0) - bench_ret)
    stats["leg_trend_flow"] = float(leg_pnl.get("trend", 0.0))
    # 网格腿损益不再用低 ADX 清仓现金流近似，真实口径见 src/backtest/grid_backtest.py

    stats["_nav"] = nav_s
    stats["_trades"] = trades
    stats["_picks"] = pd.DataFrame(pick_rows)
    stats["_nav_rows"] = pd.DataFrame(nav_rows)
    stats["_signals"] = pd.DataFrame(sig_rows)
    if write:
        out = out_dir or (OUTPUT_DIR / "timing")
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, pd.DataFrame(nav_rows), bench=bench, bench_label=settings["universe"]["index_name"])
        pd.DataFrame(pick_rows).to_csv(out / "picks.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(sig_rows).to_csv(out / "signals.csv", index=False, encoding="utf-8-sig")
        if not trades.empty:
            trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings)
        _plot_nav(aligned, bench, settings["universe"]["index_name"], out / "nav_chart.png")
    return stats


def _write_summary(path: Path, stats: dict, settings: dict) -> None:
    lines = [
        "选股+择时+ATR 回测",
        "=" * 50,
        f"股票池：{settings['universe']['index_name']}",
        f"回测区间：{settings['backtest']['start_date']} 至 {settings['backtest']['end_date'] or '最新'}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"基准收益：{stats['benchmark_return']:.4%}",
        f"超额收益：{stats['excess_return']:.4%}",
        f"年化换手：{stats['annual_turnover']:.2f}",
        f"交易次数：{stats['n_trades']}",
        f"趋势腿现金流：{stats['leg_trend_flow']:,.2f}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_nav(nav: pd.Series, bench: pd.Series, bench_name: str, path: Path) -> None:
    nav_n = nav / nav.iloc[0]
    bench_n = bench / bench.iloc[0]
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(nav_n.index, nav_n.values, label="策略")
    ax.plot(bench_n.index, bench_n.values, label=bench_name)
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_title("净值（起始=1）")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
