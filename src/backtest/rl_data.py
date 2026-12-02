# -*- coding: utf-8 -*-
"""RL 训练用日线表：从 DataHub 取前复权 OHLCV。"""
from __future__ import annotations

import pandas as pd

from src.data.hub import DataHub


def load_rl_bars(
    hub: DataHub,
    code: str,
    start: str | None = None,
    end: str | None = None,
) -> pd.DataFrame:
    if not hub.has_bars(code):
        raise KeyError(f"本地无日线: {code}")
    bars = hub.bars(code)
    if start:
        bars = bars[bars.index >= pd.Timestamp(start)]
    if end:
        bars = bars[bars.index <= pd.Timestamp(end)]
    if len(bars) < 300:
        raise RuntimeError(f"{code} RL 样本不足 300 日")
    df = pd.DataFrame({
        "open": bars["open_qfq"].astype(float),
        "high": bars["high_qfq"].astype(float),
        "low": bars["low_qfq"].astype(float),
        "close": bars["close_qfq"].astype(float),
        "volume": bars["vol"].astype(float) if "vol" in bars.columns else 0.0,
    }, index=bars.index)
    return df.sort_index()
