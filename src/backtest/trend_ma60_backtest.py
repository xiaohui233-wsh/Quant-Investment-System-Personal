# -*- coding: utf-8 -*-
"""
MA60+ADX 趋势回测。

收盘判定、次日开盘成交（自研 broker）。
- MA60 定方向，ADX 定强弱：空仓且收盘站上 MA60，ADX≥阈值开 1/2 仓，否则 1/4 仓。
- 持仓后不加仓；连续两日收于 MA60 下减至半仓；收盘创新低（低于此前 20 日最低收盘）清仓。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.broker import PendingOrder, Portfolio, fill_pending
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.data.hub import DataHub
from src.etf.screen import _cfg as screen_cfg
from src.market_rules import lot_size, round_lot
from src.paths import artifact_dir
from src.timing.adx import adx_atr

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

LEG = "trend"


def _lots(cash: float, price: float, ts_code: str) -> int:
    if cash <= 0 or price <= 0:
        return 0
    return round_lot(int(cash / price), ts_code)


def run_trend_ma60_backtest(
    settings: dict,
    hub: DataHub | None = None,
    code: str | None = None,
    init_cash: float | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    code = (code or "").strip() or str(settings["sleeves"]["etf_code"])
    if hub is None:
        hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无 {code} 日线，请先更新行情")

    cfg = screen_cfg(settings)
    adx_on = float(cfg["adx_trend_on"])
    adx_n = int(settings["timing"]["adx_period"])
    cash0 = float(settings["account"]["init_cash"] if init_cash is None else init_cash)
    bt = settings["backtest"]
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < 80:
        raise RuntimeError("回测区间交易日不足 80 日")

    bars = hub.bars(code)
    close_qfq = bars["close_qfq"].astype(float)
    ma60 = close_qfq.rolling(60).mean()
    adx_s = adx_atr(
        pd.DataFrame({
            "high": bars["high_qfq"].astype(float),
            "low": bars["low_qfq"].astype(float),
            "close": close_qfq,
        }),
        n=adx_n,
    )["adx"]
    prev20_min = close_qfq.shift(1).rolling(20).min()
    below_ma = close_qfq < ma60
    below2 = below_ma & below_ma.shift(1)
    new_low = close_qfq < prev20_min
    raw_close = bars["close"].astype(float)

    pf = Portfolio(cash=cash0, settings=settings)
    nav_rows = []
    for date in days:
        fill_pending(pf, hub, date)
        nav_rows.append({"date": date, "nav": pf.nav(hub, date), "cash": pf.cash})
        if date not in bars.index:
            continue
        if any(o.ts_code == code for o in pf.pending):
            continue
        if date not in ma60.index or pd.isna(ma60.loc[date]) or pd.isna(adx_s.loc[date]):
            continue
        px = float(raw_close.loc[date])
        adx_now = float(adx_s.loc[date])
        held = code in pf.positions
        shares = pf.positions[code].shares if held else 0

        if not held:
            if px <= float(ma60.loc[date]):
                continue
            frac = 0.5 if adx_now >= adx_on else 0.25
            lots = _lots(cash0 * frac, px, code)
            if lots < lot_size(code):
                continue
            reason = "开仓 1/2" if frac >= 0.5 else "试探开仓 1/4"
            pf.queue(PendingOrder(
                ts_code=code, side="buy", shares=lots,
                reason=reason, signal_date=date, atr=px * 0.02, leg=LEG,
            ))
            continue

        if bool(new_low.loc[date]):
            pf.queue(PendingOrder(
                ts_code=code, side="sell", shares=0,
                reason="20日收盘新低清仓", signal_date=date, atr=0.0, leg=LEG,
            ))
            continue
        if bool(below2.loc[date]) and shares > 0:
            cut = round_lot(int(shares * 0.5), code)
            if cut < lot_size(code):
                continue
            pf.queue(PendingOrder(
                ts_code=code, side="sell", shares=cut,
                reason="连续两日收于 MA60 下减半", signal_date=date, atr=0.0, leg=LEG,
            ))

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades = pd.DataFrame(pf.trades)
    stats = summarize(nav_s, trades, cash0)
    bh = raw_close.reindex(nav_s.index).dropna()
    if len(bh) >= 2:
        stats["benchmark_return"] = float(bh.iloc[-1] / bh.iloc[0] - 1.0)
        stats["excess_return"] = float(stats["total_return"] - stats["benchmark_return"])
    stats["ts_code"] = code
    stats["name"] = hub.name_of(code)
    stats["adx_trend_on"] = adx_on
    stats["_nav"] = nav_s
    stats["_trades"] = trades
    stats["_nav_rows"] = pd.DataFrame(nav_rows)

    if write:
        out = out_dir or artifact_dir("trend_ma60", code, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, pd.DataFrame(nav_rows), bench=bh)
        if not trades.empty:
            trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings, code)
        _plot_nav(nav_s, bh, code, out / "nav_chart.png")
        stats["_out_dir"] = str(out)
    return stats


def _write_summary(path: Path, stats: dict, settings: dict, code: str) -> None:
    bt = settings["backtest"]
    lines = [
        "MA60+ADX 趋势回测（与实盘 MA60+ADX 一致）",
        "=" * 50,
        "策略：MA60+ADX 趋势",
        f"标的：{code} {stats.get('name', '')}",
        f"回测区间：{bt['start_date']} 至 {bt['end_date'] or '最新'}",
        f"规则：MA60 方向 + ADX≥{stats.get('adx_trend_on', 25):.0f} 开 1/2，否则 1/4；"
        "持仓不加仓；两日收于均线下减半；收盘创新低清仓",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"交易次数：{stats['n_trades']}",
        f"年化换手：{stats['annual_turnover']:.2f}",
    ]
    if "benchmark_return" in stats:
        lines.append(f"买入持有（同期，不含费）：{stats['benchmark_return']:.4%}")
        lines.append(f"超额（vs 买入持有）：{stats['excess_return']:.4%}")
    lines.extend([
        "说明：",
        "- 撮合：收盘出信号，次日开盘，T+1、整手、费用与涨跌停走 broker + market_rules",
        "- 止损按收盘相对此前 20 日最低收盘，不用 ATR 吊灯",
        "- 研究工具，不写 ledger",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_nav(nav: pd.Series, bh: pd.Series, code: str, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(nav.index, (nav / nav.iloc[0]).values, label="MA60+ADX 趋势")
    if len(bh) >= 2:
        ax.plot(bh.index, (bh / bh.iloc[0]).values, label=f"{code} 买入持有")
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_title("净值（起始=1）")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
