# -*- coding: utf-8 -*-
"""
多本账净值相加。对照回测用：指数底仓持有 + MA60 风控；选股权重为 0 则跳过。
袖套对照回测；sleeves 权重默认 0，改回正数才跑得起来。
资金比例事前固定，各账现金不互抽。
"""
from __future__ import annotations

import copy
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.etf_backtest import run_etf_backtest, run_etf_ma_backtest
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.backtest.select_backtest import run_select_backtest
from src.data.hub import DataHub
from src.paths import artifact_dir
from src.select.score import pick_leaders, pick_quality

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False


def _print_stats(title: str, stats: dict) -> None:
    print(title)
    for k, v in stats.items():
        if k.startswith("_"):
            continue
        if isinstance(v, float):
            if "return" in k or "drawdown" in k:
                print(f"  {k}: {v:.4%}")
            else:
                print(f"  {k}: {v:,.4f}")
        else:
            print(f"  {k}: {v}")


def _tag_trades(trades: pd.DataFrame, sleeve: str) -> pd.DataFrame:
    if trades.empty:
        return trades
    out = trades.copy()
    out["sleeve"] = sleeve
    return out


def _tag_picks(picks: pd.DataFrame, sleeve: str) -> pd.DataFrame:
    if picks.empty:
        return picks
    out = picks.copy()
    out["sleeve"] = sleeve
    return out


def _concat(parts: list[pd.DataFrame]) -> pd.DataFrame:
    keep = [df for df in parts if df is not None and not df.empty]
    if not keep:
        return pd.DataFrame()
    return pd.concat(keep, ignore_index=True)


def run_sleeve_backtest(settings: dict, hub: DataHub | None = None, write: bool = True) -> dict:
    if hub is None:
        hub = DataHub(settings)
    acc = settings["account"]
    slv = settings["sleeves"]
    init = float(acc["init_cash"])
    core_w = float(slv["etf_core_weight"])
    trend_w = float(slv["etf_trend_weight"])
    leader_w = float(slv["leader_weight"])
    quality_w = float(slv["quality_weight"])
    core_cash = init * core_w
    trend_cash = init * trend_w
    leader_cash = init * leader_w
    quality_cash = init * quality_w

    books: list[tuple[str, dict, float]] = []
    if core_w > 0:
        books.append(("core", run_etf_backtest(settings, hub=hub, init_cash=core_cash), core_cash))
    if trend_w > 0:
        books.append(("trend", run_etf_ma_backtest(settings, hub=hub, init_cash=trend_cash), trend_cash))
    if leader_w > 0:
        finance = set(settings["factors"]["skip_debt_industries"])
        leader_n = int(slv["leader_n"])
        leader_cfg = copy.deepcopy(settings)
        leader_cfg["account"]["max_stock_weight"] = 1.0 / leader_n
        leader_cfg["account"]["max_gross_weight"] = 1.0
        leader = run_select_backtest(
            leader_cfg, hub=hub, init_cash=leader_cash,
            picker=lambda df: pick_leaders(df, leader_n, finance), write=False,
        )
        books.append(("leader", leader, leader_cash))
    if quality_w > 0:
        finance = set(settings["factors"]["skip_debt_industries"])
        top_n = int(acc["top_n"])
        quality = run_select_backtest(
            settings, hub=hub, init_cash=quality_cash,
            picker=lambda df: pick_quality(df, top_n, finance), write=False,
        )
        books.append(("quality", quality, quality_cash))
    if not books:
        raise RuntimeError(
            "所有仓位权重为 0，无法回测。"
            "袖套权重为 0；对照回测请把 sleeves.etf_core_weight / etf_trend_weight 改回正数。"
        )

    idx = books[0][1]["_nav"].index
    for _, st, _cash in books[1:]:
        idx = idx.union(st["_nav"].index)
    idx = idx.sort_values()

    nav_map: dict[str, pd.Series] = {}
    comb = pd.Series(0.0, index=idx)
    for name, st, _cash in books:
        nav = st["_nav"].reindex(idx).ffill()
        nav_map[name] = nav
        comb = comb + nav

    trades = _concat([_tag_trades(st["_trades"], name) for name, st, _ in books])
    picks = _concat([_tag_picks(st["_picks"], name) for name, st, _ in books])

    stats = summarize(comb, trades, init)
    bench = hub.index_close().reindex(comb.index).dropna()
    aligned = comb.loc[bench.index]
    bench_ret = float(bench.iloc[-1] / bench.iloc[0] - 1.0)
    stats["benchmark_return"] = bench_ret
    stats["excess_return"] = float((aligned.iloc[-1] / aligned.iloc[0] - 1.0) - bench_ret)
    for name, _st, cash in books:
        nav = nav_map[name]
        stats[f"{name}_return"] = float(nav.iloc[-1] / cash - 1.0)
        stats[f"{name}_final"] = float(nav.iloc[-1])

    nav_rows = pd.DataFrame({"date": comb.index, "nav": comb.values})
    for name, nav in nav_map.items():
        nav_rows[f"{name}_nav"] = nav.values
    stats["_nav"] = comb
    stats["_nav_rows"] = nav_rows
    stats["_trades"] = trades
    stats["_picks"] = picks
    stats["_books"] = {name: st for name, st, _ in books}

    if write:
        bt = settings["backtest"]
        etf = str(settings["sleeves"]["etf_code"])
        out = artifact_dir("sleeves", etf, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, nav_rows, bench=bench, bench_label=settings["universe"]["index_name"])
        if not picks.empty:
            picks.to_csv(out / "picks.csv", index=False, encoding="utf-8-sig")
        if not trades.empty:
            trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings)
        _plot_nav(nav_map, comb, bench, settings["universe"]["index_name"], out / "nav_chart.png")
        stats["_out_dir"] = str(out)
    return stats


def _write_summary(path: Path, stats: dict, settings: dict) -> None:
    slv = settings["sleeves"]
    lines = [
        "仓位回测（指数底仓 + MA60 风控；选股两层可启用）",
        "=" * 50,
        "策略：仓位回测",
        f"标的：{slv['etf_code']} {slv.get('etf_name', '')}",
        f"回测区间：{settings['backtest']['start_date']} 至 {settings['backtest']['end_date'] or '最新'}",
        f"股票池：{settings['universe']['index_name']}",
        f"指数仓标的：{slv['etf_code']} {slv.get('etf_name', '')}",
        (
            f"资金切分：底仓 {slv['etf_core_weight']:.0%} / "
            f"风控 {slv['etf_trend_weight']:.0%} / "
            f"主力 {slv['leader_weight']:.0%} / "
            f"质量 {slv['quality_weight']:.0%}"
        ),
        f"风控均线：MA{slv['etf_ma_period']}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
    ]
    labels = {"core": "指数底仓", "trend": "指数风控", "leader": "主力仓", "quality": "质量仓"}
    for key, label in labels.items():
        ret_k = f"{key}_return"
        fin_k = f"{key}_final"
        if ret_k in stats:
            lines.append(f"  其中{label}：{stats[fin_k]:,.2f}（{stats[ret_k]:.4%}）")
    lines.extend([
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"基准收益：{stats['benchmark_return']:.4%}",
        f"超额收益：{stats['excess_return']:.4%}",
        f"年化换手：{stats['annual_turnover']:.2f}",
        f"交易次数：{stats['n_trades']}",
        f"交易日数：{stats['n_days']}",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_nav(
    nav_map: dict[str, pd.Series],
    comb: pd.Series,
    bench: pd.Series,
    bench_name: str,
    path: Path,
) -> None:
    labels = {"core": "指数底仓", "trend": "指数风控", "leader": "主力仓", "quality": "质量仓"}
    bench_a = bench.reindex(comb.index).dropna()
    idx = comb.index.intersection(bench_a.index)
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(idx, (comb.loc[idx] / comb.loc[idx].iloc[0]).values, label="合计")
    for name, nav in nav_map.items():
        ax.plot(idx, (nav.loc[idx] / nav.loc[idx].iloc[0]).values, label=labels.get(name, name))
    ax.plot(idx, (bench_a.loc[idx] / bench_a.loc[idx].iloc[0]).values, label=bench_name)
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_title("净值（各序列起始=1）")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
