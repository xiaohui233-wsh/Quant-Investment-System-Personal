# -*- coding: utf-8 -*-
"""
Walk-Forward 滚动验证。去掉 xtdata CLI，数据走 DataHub。
数据走 DataHub；研究工具，不改仓。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR


@dataclass
class WalkForwardWindow:
    window_id: int
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    best_params: dict
    train_sharpe: float
    test_sharpe: float
    train_ret: float
    test_ret: float


@dataclass
class WalkForwardReport:
    windows: list[WalkForwardWindow]
    avg_train_sharpe: float
    avg_test_sharpe: float
    is_oos_ratio: float
    overfit_score: float
    by_window: pd.DataFrame

    def __str__(self):
        verdict = (
            "无明显过拟合" if self.overfit_score < 0.3
            else "存在过拟合" if self.overfit_score < 0.7
            else "严重过拟合"
        )
        return (
            f"窗口数        : {len(self.windows)}\n"
            f"平均 IS Sharpe : {self.avg_train_sharpe:>+.3f}\n"
            f"平均 OOS Sharpe: {self.avg_test_sharpe:>+.3f}\n"
            f"OOS/IS 比例    : {self.is_oos_ratio:.2f}  (1.0 完美, < 0.5 过拟合)\n"
            f"过拟合分数     : {self.overfit_score:>+.2%}  -> {verdict}"
        )


def walk_forward_analysis(
    df: pd.DataFrame,
    strategy_fn: Callable,
    param_grid: list[dict],
    train_window: int = 60,
    test_window: int = 20,
    risk_free: float = 0.025,
) -> WalkForwardReport:
    n = len(df)
    if n < train_window + test_window:
        raise ValueError(f"数据不足, 至少需要 {train_window + test_window} 行")
    windows = []
    window_id = 0
    cursor = 0
    while cursor + train_window + test_window <= n:
        train_df = df.iloc[cursor: cursor + train_window]
        test_df = df.iloc[cursor + train_window: cursor + train_window + test_window]
        best_params = None
        best_score = (-np.inf, -np.inf)
        best_train_sharpe = 0.0
        best_train_ret = 0.0
        for params in param_grid:
            trades = strategy_fn(train_df, params)
            sharpe, ret = _sharpe_and_ret(trades, len(train_df), risk_free)
            score = (sharpe, ret)
            if score > best_score:
                best_score = score
                best_train_sharpe = sharpe
                best_train_ret = ret
                best_params = params
        if best_params is None:
            best_params = param_grid[0]
        oos_trades = strategy_fn(test_df, best_params)
        test_sharpe, test_ret = _sharpe_and_ret(oos_trades, len(test_df), risk_free)
        windows.append(WalkForwardWindow(
            window_id=window_id,
            train_start=str(train_df.index[0])[:10],
            train_end=str(train_df.index[-1])[:10],
            test_start=str(test_df.index[0])[:10],
            test_end=str(test_df.index[-1])[:10],
            best_params=best_params,
            train_sharpe=best_train_sharpe,
            test_sharpe=test_sharpe,
            train_ret=best_train_ret,
            test_ret=test_ret,
        ))
        window_id += 1
        cursor += test_window

    avg_train = float(np.mean([w.train_sharpe for w in windows]))
    avg_test = float(np.mean([w.test_sharpe for w in windows]))
    is_oos_ratio = avg_test / avg_train if avg_train > 0 else 0.0
    overfit = (avg_train - avg_test) / avg_train if avg_train > 0 else 0.0
    by_window_df = pd.DataFrame([
        {
            "window": w.window_id,
            "train": f"{w.train_start}~{w.train_end}",
            "test": f"{w.test_start}~{w.test_end}",
            "best_params": str(w.best_params),
            "train_sharpe": round(w.train_sharpe, 2),
            "test_sharpe": round(w.test_sharpe, 2),
            "train_ret": f"{w.train_ret:.2%}",
            "test_ret": f"{w.test_ret:.2%}",
        }
        for w in windows
    ])
    return WalkForwardReport(
        windows=windows,
        avg_train_sharpe=avg_train,
        avg_test_sharpe=avg_test,
        is_oos_ratio=is_oos_ratio,
        overfit_score=overfit,
        by_window=by_window_df,
    )


def _sharpe_and_ret(trades: list, n_days: int, risk_free: float = 0.025) -> tuple:
    if not trades:
        return 0.0, 0.0
    rets = np.array([t.get("return_pct", 0) / 100 for t in trades])
    if len(rets) < 2:
        return 0.0, float(rets.sum())
    annual_ret = rets.mean() * 250
    annual_vol = rets.std(ddof=1) * math.sqrt(250)
    if annual_vol == 0:
        return 0.0, float(rets.sum())
    sharpe = (annual_ret - risk_free) / annual_vol
    return float(sharpe), float(rets.sum())


def double_ma_strategy(df: pd.DataFrame, params: dict) -> list:
    short = params.get("ma_short", 5)
    long_ = params.get("ma_long", 20)
    if len(df) < long_ + 1:
        return []
    close = df["close"].astype(float).values
    ma_s = pd.Series(close).rolling(short).mean().values
    ma_l = pd.Series(close).rolling(long_).mean().values
    trades = []
    in_pos = False
    entry_price = 0.0
    for i in range(long_, len(close)):
        prev_diff = ma_s[i - 1] - ma_l[i - 1]
        curr_diff = ma_s[i] - ma_l[i]
        if prev_diff <= 0 and curr_diff > 0 and not in_pos:
            in_pos = True
            entry_price = close[i]
        elif prev_diff >= 0 and curr_diff < 0 and in_pos:
            trades.append({"return_pct": (close[i] - entry_price) / entry_price * 100})
            in_pos = False
    return trades


def bollinger_reversion_strategy(df: pd.DataFrame, params: dict) -> list:
    window = int(params.get("window", 20))
    std_n = float(params.get("std_n", 2.0))
    if len(df) < window + 1:
        return []
    close = df["close"].astype(float).values
    s = pd.Series(close)
    mid = s.rolling(window).mean().values
    std = s.rolling(window).std(ddof=0).values
    upper = mid + std_n * std
    lower = mid - std_n * std
    trades = []
    in_pos = False
    entry_price = 0.0
    for i in range(window, len(close)):
        if not in_pos and close[i] <= lower[i]:
            in_pos = True
            entry_price = close[i]
        elif in_pos and close[i] >= upper[i]:
            trades.append({"return_pct": (close[i] - entry_price) / entry_price * 100})
            in_pos = False
    return trades


STRATEGIES = {
    "double_ma": (
        double_ma_strategy,
        [
            {"ma_short": 5, "ma_long": 20},
            {"ma_short": 5, "ma_long": 30},
            {"ma_short": 10, "ma_long": 30},
            {"ma_short": 10, "ma_long": 60},
            {"ma_short": 20, "ma_long": 60},
            {"ma_short": 20, "ma_long": 120},
        ],
    ),
    "bollinger": (
        bollinger_reversion_strategy,
        [
            {"window": 20, "std_n": 2.0},
            {"window": 20, "std_n": 1.5},
            {"window": 30, "std_n": 2.0},
        ],
    ),
}


def run_walk_forward(
    settings: dict | None = None,
    code: str | None = None,
    strategy: str = "double_ma",
    train_window: int | None = None,
    test_window: int | None = None,
    write: bool = True,
) -> dict:
    settings = settings or load_settings()
    wf_cfg = (settings.get("review") or {}).get("walk_forward") or {}
    code = (code or wf_cfg.get("code") or settings.get("technique", {}).get("code") or "600519.SH").strip()
    train_window = int(train_window or wf_cfg.get("train_window", 60))
    test_window = int(test_window or wf_cfg.get("test_window", 20))
    if strategy not in STRATEGIES:
        raise KeyError(f"未知 WF 策略 {strategy}，可选 {list(STRATEGIES)}")
    fn, grid = STRATEGIES[strategy]
    hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise RuntimeError(f"本地无 {code} 日线")
    bars = hub.bars(code)
    df = pd.DataFrame({"close": bars["close_qfq"].astype(float)}).dropna()
    df.index = bars.index
    report = walk_forward_analysis(df, fn, grid, train_window=train_window, test_window=test_window)
    by = report.by_window
    out = {
        "ok": True,
        "ts_code": code,
        "strategy": strategy,
        "train_window": train_window,
        "test_window": test_window,
        "n_windows": len(report.windows),
        "avg_train_sharpe": report.avg_train_sharpe,
        "avg_test_sharpe": report.avg_test_sharpe,
        "is_oos_ratio": report.is_oos_ratio,
        "overfit_score": report.overfit_score,
        "verdict": str(report).split("->")[-1].strip() if "->" in str(report) else "",
        "summary": str(report),
        "by_window": by.fillna("").astype(str).to_dict(orient="records") if not by.empty else [],
        "note": "IS 上选参、OOS 评估；过拟合分数仅研究用，不改仓。",
    }
    if write:
        d = OUTPUT_DIR / "review" / "walk_forward"
        d.mkdir(parents=True, exist_ok=True)
        by.to_csv(d / f"{code}_{strategy}.csv", index=False, encoding="utf-8-sig")
        out["file"] = f"review/walk_forward/{code}_{strategy}.csv"
    return out
