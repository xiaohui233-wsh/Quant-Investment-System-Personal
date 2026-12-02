# -*- coding: utf-8 -*-
"""盘后信号图：均线依据 + 当日买卖。"""
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
from matplotlib.gridspec import GridSpec

from src.backtest.etf_backtest import etf_trend_long
from src.data.hub import DataHub

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

PLOT_DAYS = 400


def plot_signal_chart(
    hub: DataHub,
    settings: dict,
    asof: pd.Timestamp,
    rows: list[dict],
    path: Path,
) -> None:
    slv = settings["sleeves"]
    code = slv["etf_code"]
    if float(slv["etf_core_weight"]) <= 0 and float(slv["etf_trend_weight"]) <= 0:
        return
    if not hub.has_bars(code) or asof not in hub.bars(code).index:
        return
    bars = hub.bars(code)
    ma_n = int(slv["etf_ma_period"])
    close = bars.loc[:asof, "close_qfq"].astype(float)
    ma = close.rolling(ma_n).mean()
    if len(close) < 2:
        return
    win = close.iloc[-min(PLOT_DAYS, len(close)):]
    ma_w = ma.reindex(win.index)
    long = (close > ma) & ma.notna()
    long_w = long.reindex(win.index).eq(True)
    prev = long.shift(1)
    buys = long & (prev == False)
    sells = (~long) & (prev == True)
    buy_w = buys.reindex(win.index).eq(True)
    sell_w = sells.reindex(win.index).eq(True)

    raw_close = float(bars.loc[asof, "close"])
    qfq_close = float(close.loc[asof])
    ma_now = float(ma.loc[asof]) if pd.notna(ma.loc[asof]) else float("nan")
    want = etf_trend_long(bars, asof, ma_n)
    gap = (qfq_close / ma_now - 1.0) if ma_now == ma_now and ma_now != 0 else float("nan")
    streak = _streak(long.loc[:asof])

    fig = plt.figure(figsize=(12, 9))
    gs = GridSpec(3, 1, height_ratios=[3.2, 0.9, 1.4], hspace=0.28)
    ax = fig.add_subplot(gs[0])
    ax_st = fig.add_subplot(gs[1], sharex=ax)
    ax_tb = fig.add_subplot(gs[2])

    ax.plot(win.index, win.values, label="收盘（前复权）", color="#1f4e79", linewidth=1.4)
    ax.plot(win.index, ma_w.values, label=f"MA{ma_n}", color="#c45911", linewidth=1.4)
    ax.fill_between(win.index, win.values, ma_w.values, where=long_w.values, color="#548235", alpha=0.18)
    ax.fill_between(win.index, win.values, ma_w.values, where=~long_w.values, color="#c00000", alpha=0.12)
    if buy_w.any():
        ax.scatter(win.index[buy_w], win[buy_w], marker="^", s=42, color="#548235", zorder=5, label="风控买入")
    if sell_w.any():
        ax.scatter(win.index[sell_w], win[sell_w], marker="v", s=42, color="#c00000", zorder=5, label="风控卖出")
    ax.axvline(asof, color="#7f7f7f", linestyle="--", linewidth=1)
    ax.scatter([asof], [qfq_close], marker="o", s=56, color="#1f4e79", zorder=6)
    ax.legend(loc="upper left")
    ax.grid(True, alpha=0.3)
    name = slv.get("etf_name", code)
    ax.set_title(f"{name} 风控依据（收盘 vs MA{ma_n}）")
    ax.set_ylabel("价格")

    state = long_w.astype(float)
    ax_st.fill_between(win.index, 0, state, color="#548235", alpha=0.55, label="多头（应持有）")
    ax_st.fill_between(win.index, 0, 1 - state, color="#c00000", alpha=0.25, label="空头（应空仓）")
    ax_st.set_ylim(-0.05, 1.15)
    ax_st.set_yticks([0, 1])
    ax_st.set_yticklabels(["空仓", "持有"])
    ax_st.set_ylabel("风控仓")
    ax_st.grid(True, alpha=0.3)
    ax_st.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))

    gap_s = f"{gap:.2%}" if gap == gap else "—"
    side = "均线上方" if want else "均线下方"
    ax_st.set_title(
        f"{asof.date()}  未复权收盘 {raw_close:.3f}  前复权 {qfq_close:.3f}  "
        f"MA{ma_n} {ma_now:.3f}  偏离 {gap_s}  连续{streak}日{side}"
    )

    ax_tb.axis("off")
    if rows:
        cell = []
        for r in rows:
            lim = r.get("limit_price") or "—"
            est = r.get("est_amount") or 0
            frz = r.get("freeze_amount") or 0
            cell.append([
                r["sleeve"], r["action"], r["shares"], lim,
                f"{est:,.0f}" if est else "—",
                f"{frz:,.0f}" if frz else "—",
            ])
        table = ax_tb.table(
            cellText=cell,
            colLabels=["仓位", "动作", "数量", "挂单价", "预估成交", "冻结资金"],
            loc="center",
            cellLoc="center",
        )
        table.auto_set_font_size(False)
        table.set_fontsize(9)
        table.scale(1, 1.8)
        _color_actions(table, rows)
    ax_tb.set_title("买挂涨停只为排队，成交按开盘价；冻结按挂单价，成交后多冻的会释放")

    fig.savefig(path, dpi=140, bbox_inches="tight")
    plt.close(fig)


def _streak(long: pd.Series) -> int:
    if long.empty or pd.isna(long.iloc[-1]):
        return 0
    cur = bool(long.iloc[-1])
    n = 0
    for v in reversed(long.tolist()):
        if pd.isna(v) or bool(v) != cur:
            break
        n += 1
    return n


def _color_actions(table, rows: list[dict]) -> None:
    colors = {"买": "#c6efce", "卖": "#ffc7ce", "持有": "#bdd7ee", "观望": "#f2f2f2"}
    for i, row in enumerate(rows):
        fill = colors.get(str(row["action"]), "#ffffff")
        table[(i + 1, 1)].set_facecolor(fill)
    for j in range(6):
        table[(0, j)].set_facecolor("#d6dce4")
