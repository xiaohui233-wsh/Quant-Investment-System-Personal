# -*- coding: utf-8 -*-
"""阶段1：基本面漏斗月度调仓，等权持有 Top N，相对沪深300。不含择时。"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, fill_pending
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.data.calendar import month_ends
from src.data.hub import DataHub
from src.factors.compute import allow_new_entry, score_universe
from src.market_rules import lot_size, round_lot
from src.paths import artifact_dir
from src.select.score import pick_top

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False


def _equal_shares(nav: float, n: int, price: float, ts_code: str, weight_cap: float, gross_cap: float) -> int:
    budget = min(nav * gross_cap / n, nav * weight_cap)
    return round_lot(int(budget / price), ts_code)


def run_select_backtest(
    settings: dict,
    hub: DataHub | None = None,
    init_cash: float | None = None,
    picker=None,
    score_fn=None,
    write: bool = True,
    out_dir: Path | None = None,
    summary_title: str | None = None,
) -> dict:
    if hub is None:
        hub = DataHub(settings)
    bt = settings["backtest"]
    start = bt["start_date"]
    end = bt["end_date"] or None
    days = hub.trading_days(start, end)
    if len(days) < 60:
        raise RuntimeError("回测区间交易日不足")
    rebalance_days = set(month_ends(days))
    acc = settings["account"]
    cash0 = float(acc["init_cash"] if init_cash is None else init_cash)
    pick_fn = picker or (lambda df: pick_top(df, int(acc["top_n"])))
    scorer = score_fn or (lambda h, d, s: score_universe(h, d, s))
    pf = Portfolio(cash=cash0, settings=settings)
    nav_rows = []
    pick_rows = []
    watch: list[str] = []

    for i, date in enumerate(days):
        fill_pending(pf, hub, date)
        nav = pf.nav(hub, date)
        nav_rows.append({"date": date, "nav": nav, "cash": pf.cash})

        if date not in rebalance_days:
            continue
        if i == len(days) - 1:
            continue
        scores = scorer(hub, date, settings)
        picks = pick_fn(scores)
        watch = picks["ts_code"].tolist()
        for _, row in picks.iterrows():
            pick_rows.append({
                "date": date,
                "ts_code": row["ts_code"],
                "name": row["name"],
                "industry": row["industry"],
                "score": row["score"],
                "allow_entry": bool(row["allow_entry"]),
            })
        target = set(watch)
        held = set(pf.positions.keys())
        for code in held - target:
            pf.queue(PendingOrder(
                ts_code=code, side="sell", shares=0,
                reason="月度调出", signal_date=date, atr=0.0, leg="select",
            ))
        buyable = [c for c in watch if c in held or allow_new_entry(picks, c)]
        n = len(buyable)
        if n == 0:
            continue
        for code in buyable:
            if code in pf.positions:
                continue
            bars = hub.bars(code)
            if date not in bars.index:
                continue
            px = float(bars.loc[date, "close"])
            shares = _equal_shares(nav, n, px, code, acc["max_stock_weight"], acc["max_gross_weight"])
            if shares < lot_size(code):
                continue
            atr_guess = px * 0.02
            pf.queue(PendingOrder(
                ts_code=code, side="buy", shares=shares,
                reason="月度调入", signal_date=date, atr=atr_guess, leg="select",
            ))

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades = pd.DataFrame(pf.trades)
    stats = summarize(nav_s, trades, cash0)
    bench = hub.index_close().reindex(nav_s.index).dropna()
    aligned = nav_s.loc[bench.index]
    bench_ret = bench.iloc[-1] / bench.iloc[0] - 1.0
    stats["benchmark_return"] = float(bench_ret)
    stats["excess_return"] = float((aligned.iloc[-1] / aligned.iloc[0] - 1.0) - bench_ret)

    stats["_nav"] = nav_s
    stats["_trades"] = trades
    stats["_picks"] = pd.DataFrame(pick_rows)
    stats["_nav_rows"] = pd.DataFrame(nav_rows)
    if write:
        uni = str(settings["universe"]["index_code"])
        out = out_dir or artifact_dir("select", uni, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, pd.DataFrame(nav_rows), bench=bench, bench_label=settings["universe"]["index_name"])
        pd.DataFrame(pick_rows).to_csv(out / "picks.csv", index=False, encoding="utf-8-sig")
        if not trades.empty:
            trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings, title=summary_title)
        stats["_out_dir"] = str(out)
        _plot_nav(
            aligned,
            bench,
            settings["universe"]["index_name"],
            out / "nav_chart.png",
            nav_label=summary_title or "漏斗选股",
        )
    return stats


def _write_summary(path: Path, stats: dict, settings: dict, *, title: str | None = None) -> None:
    uni = settings["universe"]
    bt = settings["backtest"]
    lines = [
        title or "基本面月度调仓",
        "=" * 50,
        f"策略：{title or '基本面月度调仓'}",
        f"标的：{uni['index_code']} {uni['index_name']}",
        f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}",
        f"股票池：{uni['index_name']}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"基准收益：{stats['benchmark_return']:.4%}",
        f"超额收益：{stats['excess_return']:.4%}",
        f"年化换手：{stats['annual_turnover']:.2f}",
        f"交易次数：{stats['n_trades']}",
        f"交易日数：{stats['n_days']}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_nav(
    nav: pd.Series,
    bench: pd.Series,
    bench_name: str,
    path: Path,
    *,
    nav_label: str = "漏斗选股",
) -> None:
    nav_n = nav / nav.iloc[0]
    bench_n = bench / bench.iloc[0]
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(nav_n.index, nav_n.values, label=nav_label)
    ax.plot(bench_n.index, bench_n.values, label=bench_name)
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_title("净值（起始=1）")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
