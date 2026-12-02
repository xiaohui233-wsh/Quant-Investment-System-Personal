# -*- coding: utf-8 -*-
"""
ETF ATR 网格回测：格距（ATR 倍数夹上下限）、挂单梯子（收盘基准 n_side 档）、
每格对应卖单；整手与费用走 market_rules / costs，涨跌停同源。

broker.fill_pending 是市价次日开盘语义，不适用限价梯子撮合，因此撮合循环在此实现，
费用与涨跌停检查复用 broker 的 helper；绩效统计复用 metrics.summarize。

与实盘口径的三点差异（summary 中同步说明）：
- IOPV 溢价<2% 前提未回测：盘中实时 IOPV 无历史数据，官方净值为美股收盘后口径，
  直接使用会引入未来数据，该前提由实盘人工执行。
- T+0 当日回转不建模：当日买入格的对应卖单次日起生效（保守）。
- 滑点与卖出挂单夹不建模：按限价与更优开盘价精确成交。
"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

# 同包内复用 broker 的费用与涨跌停检查（市价撮合引擎之外的公共件）
from src.backtest.broker import _buy_cost, _can_buy, _can_sell, _sell_cost
from src.backtest.metrics import summarize
from src.backtest.nav_io import write_nav_csv
from src.data.hub import DataHub
from src.etf.metrics import atr_pct, grid_step
from src.market_rules import lot_size, price_decimals, round_lot
from src.paths import artifact_dir

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

LEG = "grid"


def grid_codes(settings: dict) -> list[str]:
    """ATR 网格回测默认标的：grid_research / sleeves / technique。"""
    out: list[str] = []
    gr = settings.get("grid_research") or {}
    for key in ("compare_code",):
        c = str(gr.get(key) or "").strip()
        if c:
            out.append(c)
    sleeve = str((settings.get("sleeves") or {}).get("etf_code") or "").strip()
    if sleeve:
        out.append(sleeve)
    tech = str((settings.get("technique") or {}).get("code") or "").strip()
    if tech:
        out.append(tech)
    return list(dict.fromkeys(out))


def run_grid_backtest(
    settings: dict,
    hub: DataHub | None = None,
    code: str | None = None,
    init_cash: float | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    if code is None:
        codes = grid_codes(settings)
        if not codes:
            raise RuntimeError("未指定网格回测标的，请传 code 或配置 technique.code")
        code = codes[0]
    if hub is None:
        hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无 {code} 日线，请先在系统页更新行情")

    scr = settings["etf_screen"]
    n_side = int(settings["timing"]["grid_n_side"])
    cell = 35000.0
    acc = settings.get("account") or {}
    cash0 = float(acc.get("init_cash", 1_000_000.0) if init_cash is None else init_cash)
    bt = settings["backtest"]
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < 30:
        raise RuntimeError("回测区间交易日不足")

    bars = hub.bars(code)
    close_qfq = bars["close_qfq"].astype(float)
    high_qfq = bars["high_qfq"].astype(float)
    low_qfq = bars["low_qfq"].astype(float)
    raw_close = bars["close"].astype(float)
    dec = price_decimals(code)
    lot = lot_size(code)

    cash = cash0
    cells: list[dict] = []   # 持仓格，每格恰有一个对应卖单（target）
    orders: list[dict] = []  # 次日生效的买单，每日收盘以新基准重建
    nav_rows: list[dict] = []
    trades: list[dict] = []
    cell_pnl = 0.0           # 已实现格损益（卖净得 - 买含费成本）
    skipped_buys = 0
    last_close: float | None = None
    last_step = float("nan")
    last_cell_shares = 0

    for date in days:
        bar = bars.loc[date] if date in bars.index else None
        if bar is not None:
            open_px = float(bar["open"])
            # 先卖后买：卖出释放的现金当日可用于买入（T+0 资金口径）
            for cell_info in [c for c in cells]:
                if float(bar["high"]) < cell_info["target"] or not _can_sell(bar):
                    continue
                fill = max(open_px, cell_info["target"])
                amount = fill * cell_info["shares"]
                comm, xfer, stamp = _sell_cost(amount, date, settings, code)
                net = amount - comm - xfer - stamp
                cash += net
                cell_pnl += net - cell_info["cost_total"]
                trades.append({
                    "date": date, "ts_code": code, "side": "sell",
                    "price": fill, "shares": cell_info["shares"], "amount": amount,
                    "commission": comm, "transfer_fee": xfer, "stamp_tax": stamp,
                    "reason": cell_info["sell_reason"], "leg": LEG,
                })
                cells.remove(cell_info)
            for order in orders:
                if order["market"]:
                    if not _can_buy(bar):
                        continue
                    fill = open_px
                else:
                    if float(bar["low"]) > order["price"] or not _can_buy(bar):
                        continue
                    fill = min(open_px, order["price"])
                shares = order["shares"]
                amount = fill * shares
                comm, xfer = _buy_cost(amount, settings, code)
                total = amount + comm + xfer
                if total > cash:
                    skipped_buys += 1
                    continue
                cash -= total
                # 梯子格卖单按挂单价定死；首格卖单在成交日收盘按新格距刷新
                cells.append({
                    "shares": shares,
                    "target": None if order["first"] else round(order["price"] * (1 + order["step"]), dec),
                    "first": order["first"],
                    "cost_total": total,
                    "sell_reason": "首格止盈" if order["first"] else f"{order['reason']}止盈",
                })
                trades.append({
                    "date": date, "ts_code": code, "side": "buy",
                    "price": fill, "shares": shares, "amount": amount,
                    "commission": comm, "transfer_fee": xfer, "stamp_tax": 0.0,
                    "reason": order["reason"], "leg": LEG,
                })
            orders = []

        if bar is not None:
            last_close = float(bar["close"])
        shares_now = sum(c["shares"] for c in cells)
        nav_rows.append({
            "date": date,
            "nav": cash + shares_now * (last_close or 0.0),
            "cash": cash,
            "shares": shares_now,
        })

        # 收盘生成次日订单：格距与梯子以当日收盘为基准（盘后口径）
        if bar is None or date not in close_qfq.index:
            continue
        px = float(raw_close.loc[date])
        atr = atr_pct(high_qfq.loc[:date], low_qfq.loc[:date], close_qfq.loc[:date])
        step = grid_step(atr, scr["atr_mult"], scr["min_step_pct"], scr["max_step_pct"])
        if pd.isna(step) or step <= 0:
            continue
        last_step = step
        cell_shares = round_lot(cell / px, code)
        last_cell_shares = cell_shares
        if not cells:
            if cell_shares >= lot:
                orders.append({
                    "market": True, "price": None, "shares": cell_shares,
                    "reason": "首格买入", "first": True, "step": step,
                })
        else:
            for c in cells:
                if c["first"]:
                    # 首格止盈卖单每日按收盘刷新（挂卖单 px*(1+step)）
                    c["target"] = round(px * (1 + step), dec)
            for i in range(1, n_side + 1):
                buy_px = round(px * (1 - step * i), dec)
                lots = round_lot(cell / buy_px, code)
                if lots >= lot:
                    orders.append({
                        "market": False, "price": buy_px, "shares": lots,
                        "reason": f"网格买第{i}档", "first": False, "step": step,
                    })

    nav_s = pd.Series([r["nav"] for r in nav_rows], index=[r["date"] for r in nav_rows])
    trades_df = pd.DataFrame(trades)
    stats = summarize(nav_s, trades_df, cash0)
    bh = raw_close.reindex(nav_s.index).dropna()
    if len(bh) >= 2:
        stats["benchmark_return"] = float(bh.iloc[-1] / bh.iloc[0] - 1.0)
        stats["excess_return"] = float(stats["total_return"] - stats["benchmark_return"])
    stats["grid_cell_pnl"] = float(cell_pnl)
    stats["grid_max_capital"] = float((n_side + 1) * cell)
    stats["skipped_buys"] = skipped_buys
    stats["_nav"] = nav_s
    stats["_trades"] = trades_df
    stats["_nav_rows"] = pd.DataFrame(nav_rows)

    if write:
        out = out_dir or artifact_dir("grid", code, start=bt["start_date"], end=bt.get("end_date"))
        out.mkdir(parents=True, exist_ok=True)
        write_nav_csv(out, pd.DataFrame(nav_rows), bench=bh)
        if not trades_df.empty:
            trades_df.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings, code, hub.name_of(code),
                       last_step, last_cell_shares, n_side, cell)
        _plot_nav(nav_s, bh, code, out / "nav_chart.png")
        stats["_out_dir"] = str(out)
    return stats


def _write_summary(
    path: Path,
    stats: dict,
    settings: dict,
    code: str,
    name: str,
    step: float,
    cell_shares: int,
    n_side: int,
    cell: float,
) -> None:
    bt = settings["backtest"]
    scr = settings["etf_screen"]
    lines = [
        "ATR 网格交易回测（与实盘 ATR 网格一致）",
        "=" * 50,
        "策略：ATR 网格交易",
        f"标的：{code} {name}",
        f"回测区间：{bt['start_date']} 至 {bt['end_date'] or '最新'}",
        f"格距：{step * 100:.2f}%（ATR 倍数 {scr['atr_mult']}，夹在 {scr['min_step_pct']:.2%}~{scr['max_step_pct']:.2%}）",
        f"单格：{cell_shares} 份（单格金额 {cell:,.0f}）；梯子单侧 {n_side} 档",
        f"满梯占用资金：约 {stats['grid_max_capital']:,.0f}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
    ]
    if "benchmark_return" in stats:
        lines.append(f"买入持有（同期，不含费）：{stats['benchmark_return']:.4%}")
        lines.append(f"超额（vs 买入持有）：{stats['excess_return']:.4%}")
    lines.append(f"已实现格损益（净费）：{stats['grid_cell_pnl']:,.2f}")
    lines.append(f"交易次数：{stats['n_trades']}")
    trades = stats["_trades"]
    if not trades.empty:
        counts = trades["reason"].value_counts()
        lines.append("  " + "、".join(f"{r} {n} 次" for r, n in counts.items()))
    lines.append(f"年化换手：{stats['annual_turnover']:.2f}")
    lines.append(f"现金不足跳过买单：{stats['skipped_buys']} 次")
    lines.extend([
        "说明：",
        "- 限价撮合：买单 low<=挂单价按 min(开盘,挂单价) 成交；卖单 high>=目标价按 max(开盘,目标价) 成交",
        "- IOPV 溢价<2% 前提未回测（实时 IOPV 无历史数据，官方净值含美股收盘未来信息），实盘人工执行",
        "- T+0 当日回转未建模，当日买入格的卖单次日起生效；滑点与卖出挂单夹未建模",
        "- 首格卖出后剩余持仓不重复挂 trailing 止盈（严格每格对应卖单；实盘人工取舍）",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _plot_nav(nav: pd.Series, bh: pd.Series, code: str, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(nav.index, (nav / nav.iloc[0]).values, label="ATR 网格交易")
    if len(bh) >= 2:
        ax.plot(bh.index, (bh / bh.iloc[0]).values, label=f"{code} 买入持有")
    ax.legend()
    ax.grid(True, alpha=0.3)
    ax.set_title("净值（起始=1）")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
