# -*- coding: utf-8 -*-
"""复盘层网页接口：账本绩效、因子 IC（研究工具，不改 ledger）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.factors.tech_ic import run_ic_report
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.review.ledger_nav import load_fills, build_portfolio_nav
from src.review.report import calc_quantstats_metrics, nav_to_returns

_METRIC_KEYS = (
    "total_return",
    "cagr",
    "volatility",
    "max_drawdown",
    "sharpe",
    "sortino",
    "calmar",
    "win_rate",
    "profit_factor",
)


def _json_num(v: Any) -> Any:
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if hasattr(v, "item"):
        return v.item()
    return str(v)


def ledger_perf_snapshot() -> dict:
    """从 ledger/fills.csv 重建净值并计算 QuantStats 核心指标。"""
    fills_path = LEDGER_DIR / "fills.csv"
    if not fills_path.is_file():
        return {"ok": False, "message": "尚无成交记录，请先在实盘页入账后再试"}
    settings = load_settings()
    init_cash = float(settings["account"]["init_cash"])
    try:
        fills = load_fills(fills_path)
        codes = fills["ts_code"].unique().tolist()
        hub = DataHub(settings, codes=codes)
        nav, daily = build_portfolio_nav(hub, fills, init_cash)
        rets = nav_to_returns(nav)
        metrics = calc_quantstats_metrics(rets)
        slim = {k: _json_num(metrics.get(k)) for k in _METRIC_KEYS if k in metrics}
        last = daily.iloc[-1]
        return {
            "ok": True,
            "fills": len(fills),
            "codes": codes,
            "start": str(daily.index[0].date()),
            "end": str(daily.index[-1].date()),
            "init_cash": init_cash,
            "final_nav_abs": _json_num(last["nav"]),
            "metrics": slim,
            "note": "完整报告可在本页生成",
        }
    except Exception as e:
        return {"ok": False, "message": str(e)[:300]}


def run_factor_ic_api(start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    hub = DataHub(settings)
    out_dir = OUTPUT_DIR / "factors"
    out_dir.mkdir(parents=True, exist_ok=True)
    summary, daily = run_ic_report(hub, settings, start=start, end=end)
    sum_path = out_dir / "ic_summary.csv"
    summary.to_csv(sum_path, index=False, encoding="utf-8-sig")
    if not daily.empty:
        daily.to_csv(out_dir / "ic_daily.csv", index=False, encoding="utf-8-sig")
    asof = pd.Timestamp(hub.daily["trade_date"].max())
    horizon = int((settings.get("tech_factors") or {}).get("score_horizon", 20))
    preview: list[dict] = []
    if not summary.empty:
        h20 = summary[summary["horizon"] == horizon]
        view = h20.sort_values("icir", ascending=False).head(15)
        preview = view.fillna("").astype(str).to_dict(orient="records")
    return {
        "ok": True,
        "asof": str(asof.date()),
        "factor_count": len(summary),
        "files": ["factors/ic_summary.csv", "factors/ic_daily.csv"] if not daily.empty else ["factors/ic_summary.csv"],
        "ic_preview": preview,
        "note": "技术选股回测需先跑本步骤",
    }


def run_brinson_api(lookback: int | None = None) -> dict:
    from src.review.brinson import run_brinson_from_ledger
    out = run_brinson_from_ledger(lookback=lookback)
    if not out.get("ok", True):
        return out
    for k in (
        "portfolio_return", "benchmark_return", "excess_return",
        "allocation_effect", "selection_effect", "interaction_effect",
    ):
        if k in out:
            out[k] = _json_num(out[k])
    return out


def run_walk_forward_api(
    code: str | None = None,
    strategy: str = "double_ma",
    train_window: int | None = None,
    test_window: int | None = None,
) -> dict:
    from src.review.walk_forward import run_walk_forward
    out = run_walk_forward(
        code=code, strategy=strategy,
        train_window=train_window, test_window=test_window,
    )
    for k in ("avg_train_sharpe", "avg_test_sharpe", "is_oos_ratio", "overfit_score"):
        if k in out:
            out[k] = _json_num(out[k])
    return out


def run_lifecycle_api() -> dict:
    from src.review.lifecycle import run_lifecycle
    out = run_lifecycle()
    rows = []
    for r in out.get("strategies") or []:
        rows.append({k: _json_num(v) for k, v in r.items()})
    out["strategies"] = rows
    migs = []
    for m in out.get("migrations") or []:
        migs.append({k: _json_num(v) for k, v in m.items()})
    out["migrations"] = migs
    return out
