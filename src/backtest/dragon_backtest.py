# -*- coding: utf-8 -*-
"""
龙头战法 T+1 持有回测（数据走 DataHub）。

每日收盘筛 Top K，次日开盘买，H 日后收盘卖；只统计，不写 ledger。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.backtest.metrics import calculate_max_drawdown
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR, artifact_dir
from src.select.dragon import _listed_days, calc_dragon_score, filter_dragon_candidates


def _daily_rows(hub: DataHub, asof: pd.Timestamp) -> list[dict]:
    rows: list[dict] = []
    for code, bars in hub.bars_items():
        hist = bars[bars.index <= asof]
        if len(hist) < 61:
            continue
        last, prev = hist.iloc[-1], hist.iloc[-2]
        close, pre = float(last["close"]), float(prev["close"])
        if pre <= 0:
            continue
        amt = hist["amount"].astype(float)
        vol_ratio = float(amt.iloc[-5:].mean() / (amt.iloc[-60:].mean() + 1e-9))
        circ = None
        if not hub.daily_basic.empty:
            db = hub.daily_basic[(hub.daily_basic["ts_code"] == code) & (hub.daily_basic["trade_date"] <= asof)]
            if not db.empty:
                hit = db.sort_values("trade_date").iloc[-1]
                if pd.notna(hit.get("circ_mv")):
                    circ = float(hit["circ_mv"]) * 10000.0
        industry = hub.industry_of(code, asof) or ""
        rows.append({
            "code": code,
            "ts_code": code,
            "name": hub.name_of(code),
            "industry": industry,
            "day_change_pct": close / pre - 1.0,
            "price": close,
            "volume_ratio": vol_ratio,
            "float_market_cap": circ or 0.0,
            "listed_days": _listed_days(hub, code, asof),
        })
    by_ind: dict[str, list[float]] = {}
    for r in rows:
        ind = r.get("industry") or ""
        if ind:
            by_ind.setdefault(ind, []).append(r["day_change_pct"])
    ind_stats = {
        ind: {
            "sector_change_pct": float(sum(v) / len(v)),
            "sector_rise_ratio": sum(1 for x in v if x > 0) / len(v),
        }
        for ind, v in by_ind.items()
    }
    for r in rows:
        st = ind_stats.get(r.get("industry") or "", {})
        r.update(st)
    return rows


def run_dragon_backtest(
    settings: dict | None = None,
    top: int = 3,
    hold: int = 3,
    write: bool = True,
) -> dict:
    settings = settings or load_settings()
    bt = settings["backtest"]
    hub = DataHub(settings)
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < hold + 65:
        raise RuntimeError("龙头回测：交易日不足")
    trades: list[dict] = []
    for i in range(60, len(days) - hold - 1):
        sig_date = days[i]
        buy_date = days[i + 1]
        sell_date = days[i + hold + 1]
        rows = _daily_rows(hub, sig_date)
        cand = filter_dragon_candidates(rows, require_sector_resonance=True)
        picks = cand[:top]
        for p in picks:
            code = p["ts_code"]
            if not hub.has_bars(code):
                continue
            bars = hub.bars(code)
            if buy_date not in bars.index or sell_date not in bars.index:
                continue
            buy_px = float(bars.loc[buy_date, "open"])
            sell_px = float(bars.loc[sell_date, "close"])
            if buy_px <= 0:
                continue
            ret = sell_px / buy_px - 1.0
            trades.append({
                "signal_date": sig_date,
                "buy_date": buy_date,
                "sell_date": sell_date,
                "ts_code": code,
                "score": p.get("dragon_score"),
                "return": ret,
            })
    if not trades:
        return {"ok": True, "n_trades": 0, "message": "无样本交易"}
    df = pd.DataFrame(trades)
    rets = df["return"].astype(float)
    nav = (1 + rets).cumprod()
    stats = {
        "ok": True,
        "n_trades": len(df),
        "win_rate": float((rets > 0).mean()),
        "avg_return": float(rets.mean()),
        "median_return": float(rets.median()),
        "total_return": float(nav.iloc[-1] - 1.0) if len(nav) else 0.0,
        "max_drawdown": float(calculate_max_drawdown(nav)) if len(nav) else 0.0,
        "top": top,
        "hold_days": hold,
    }
    if write:
        d = artifact_dir("research", "dragon", "全市场", start=bt["start_date"], end=bt.get("end_date"))
        d.mkdir(parents=True, exist_ok=True)
        df.to_csv(d / "trades.csv", index=False, encoding="utf-8-sig")
        (d / "summary.txt").write_text(
            f"策略：龙头战法\n标的：全市场\n"
            f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}\n"
            f"交易次数：{stats['n_trades']}\n",
            encoding="utf-8",
        )
        stats["file"] = d.relative_to(OUTPUT_DIR).as_posix() + "/trades.csv"
        stats["output_rel"] = d.relative_to(OUTPUT_DIR).as_posix()
    stats["preview"] = df.tail(10).fillna("").astype(str).to_dict(orient="records")
    return stats
