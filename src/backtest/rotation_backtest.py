# -*- coding: utf-8 -*-
"""
板块轮动月度调仓回测：每月首个交易日选 Top1 行业，等权持有其成分股约 20 个交易日。
简化口径：成分取行业内市值可得的至多 10 只，收益为等权持有收益（不含精细撮合）。
"""
from __future__ import annotations

import pandas as pd

from src.backtest.metrics import calculate_max_drawdown
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR, artifact_dir
from src.select.rotation import run_rotation_scan


def _month_chunks(days: pd.DatetimeIndex, hold: int = 20) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    starts: list[pd.Timestamp] = []
    prev = None
    for d in days:
        mk = (d.year, d.month)
        if mk != prev:
            starts.append(d)
            prev = mk
    chunks: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else days[-1]
        end_idx = days.get_indexer([s])[0]
        stop = days[min(end_idx + hold, len(days) - 1)]
        if stop > s:
            chunks.append((s, stop))
    return chunks


def run_rotation_backtest(settings: dict | None = None, write: bool = True) -> dict:
    settings = settings or load_settings()
    bt = settings["backtest"]
    hub = DataHub(settings)
    days = hub.trading_days(bt["start_date"], bt["end_date"] or None)
    if len(days) < 120:
        raise RuntimeError("轮动回测需要更长区间")
    period_rets: list[float] = []
    log: list[dict] = []
    for start, end in _month_chunks(days):
        scan = run_rotation_scan(settings, top=1)
        if not scan.get("preview"):
            continue
        ind = scan["preview"][0]["industry"]
        codes = [c for c, _ in hub.bars_items() if hub.industry_of(c, start) == ind][:10]
        if not codes:
            continue
        rs = []
        for code in codes:
            bars = hub.bars(code)
            if start not in bars.index or end not in bars.index:
                continue
            rs.append(float(bars.loc[end, "close"]) / float(bars.loc[start, "close"]) - 1.0)
        if not rs:
            continue
        period_rets.append(float(sum(rs) / len(rs)))
        log.append({"start": str(start.date()), "end": str(end.date()), "industry": ind, "n": len(rs)})
    if not period_rets:
        return {"ok": True, "n_periods": 0}
    nav = (1 + pd.Series(period_rets)).cumprod()
    stats = {
        "ok": True,
        "n_periods": len(period_rets),
        "avg_period_return": float(pd.Series(period_rets).mean()),
        "total_return": float(nav.iloc[-1] - 1.0),
        "max_drawdown": float(calculate_max_drawdown(nav)),
        "rebalance_preview": log[-6:],
    }
    if write:
        d = artifact_dir("research", "rotation", "行业", start=bt["start_date"], end=bt.get("end_date"))
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(log).to_csv(d / "rebalance.csv", index=False, encoding="utf-8-sig")
        (d / "summary.txt").write_text(
            f"策略：板块轮动\n标的：行业\n"
            f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}\n"
            f"调仓期数：{stats['n_periods']}\n",
            encoding="utf-8",
        )
        stats["file"] = d.relative_to(OUTPUT_DIR).as_posix() + "/rebalance.csv"
        stats["output_rel"] = d.relative_to(OUTPUT_DIR).as_posix()
    return stats
