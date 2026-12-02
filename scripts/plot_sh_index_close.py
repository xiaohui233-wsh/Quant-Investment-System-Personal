# -*- coding: utf-8 -*-
"""上证指数 000001.SH：从 1991 起拉全历史并输出收盘价长图。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from src.config import load_settings
from src.data.tushare_client import TushareClient
from src.data.warehouse import Warehouse
from src.paths import OUTPUT_DIR

CODE = "000001.SH"
START = "19910101"


def main() -> None:
    end = datetime.now().strftime("%Y%m%d")
    settings = load_settings()
    client = TushareClient(float(settings["data"]["sleep_seconds"]))
    wh = Warehouse(settings)

    df = client.call("index_daily", ts_code=CODE, start_date=START, end_date=end)
    if df is None or df.empty:
        raise SystemExit("TuShare 无数据，请检查 TUSHARE_TOKEN 与积分")

    wh.save("index_daily", df)
    print(f"index_daily 写入/合并 {len(df)} 行（{CODE}）")

    df = df.sort_values("trade_date").copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"].astype(str), format="%Y%m%d")
    close = pd.to_numeric(df["close"], errors="coerce")
    d0 = df["trade_date"].iloc[0].date()
    d1 = df["trade_date"].iloc[-1].date()

    out_dir = OUTPUT_DIR / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_png = out_dir / "index_000001_SH_close_1991_latest.png"

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    fig, ax = plt.subplots(figsize=(16, 5.5), dpi=150)
    ax.plot(df["trade_date"], close, color="#c23616", linewidth=0.9, label="收盘")
    ax.fill_between(df["trade_date"], close, alpha=0.08, color="#c23616")

    hi_i = close.idxmax()
    lo_i = close.idxmin()
    hi_dt = df.loc[hi_i, "trade_date"]
    lo_dt = df.loc[lo_i, "trade_date"]
    ax.scatter(hi_dt, close.loc[hi_i], color="#27ae60", s=28, zorder=5)
    ax.scatter(lo_dt, close.loc[lo_i], color="#2980b9", s=28, zorder=5)
    ax.annotate(
        f"最高 {close.loc[hi_i]:.0f}\n{hi_dt.date()}",
        xy=(hi_dt, close.loc[hi_i]),
        fontsize=8,
        xytext=(8, 12),
        textcoords="offset points",
    )
    ax.annotate(
        f"最低 {close.loc[lo_i]:.0f}\n{lo_dt.date()}",
        xy=(lo_dt, close.loc[lo_i]),
        fontsize=8,
        xytext=(8, -18),
        textcoords="offset points",
    )

    ax.set_title(
        f"上证指数 000001.SH 收盘价（{d0} ~ {d1}，共 {len(df)} 个交易日）",
        fontsize=13,
        fontweight="bold",
    )
    ax.set_ylabel("收盘点位")
    ax.grid(True, alpha=0.25, linestyle="--")
    ax.xaxis.set_major_locator(mdates.YearLocator(2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.legend(loc="upper left", framealpha=0.9)
    fig.text(
        0.99,
        0.01,
        f"最新 {close.iloc[-1]:.2f}  |  数据源 TuShare index_daily",
        ha="right",
        va="bottom",
        fontsize=8,
        color="#555",
    )
    plt.tight_layout()
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)

    print(f"图表: {out_png}")
    print(f"区间: {d0} ~ {d1}")
    print(f"首日收盘 {float(close.iloc[0]):.2f}  最新 {float(close.iloc[-1]):.2f}")


if __name__ == "__main__":
    main()