# -*- coding: utf-8 -*-
"""
ETF 策略适配度筛选。

三层判定：准入闸门（流动性/价格精度/历史/结算） -> 品种静态适配（网格 or 趋势）
-> 当前状态开关（ADX、MA、区间位置）。阈值全部来自 settings.yaml 的 etf_screen。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.data.hub import DataHub
from src.etf import metrics
from src.market_rules import is_etf
from src.timing.adx import adx_atr

STRATEGY_ORDER = ["网格", "底仓加网格", "趋势", "观察", "回避"]


def _cfg(settings: dict) -> dict:
    return settings["etf_screen"]


def _fund_row(fund_basic: pd.DataFrame, ts_code: str) -> pd.Series | None:
    if fund_basic is None or fund_basic.empty:
        return None
    hit = fund_basic[fund_basic["ts_code"] == ts_code]
    return hit.iloc[0] if not hit.empty else None


def is_t0(ts_code: str, settings: dict, fund: pd.Series | None = None) -> bool:
    """
    场内 ETF 当日回转交易判定，代码前缀不够用：
    513 既有 QDII 跨境（T+0）也有港股通品种（T+1），必须读 fund_basic。
    """
    cfg = _cfg(settings)
    code, exch = ts_code.split(".")
    if fund is None:
        return False
    name = str(fund.get("name", "") or "")
    ftype = str(fund.get("fund_type", "") or "")
    if str(cfg["t0_qdii_tag"]) in name:
        return True
    if exch == "SH":
        return code.startswith(tuple(cfg["t0_sh_prefix"]))
    return bool(cfg.get("t0_sz_non_stock")) and ftype != "股票型"


def local_universe(hub: DataHub) -> list[str]:
    """主仓已入库的场内 ETF 代码。"""
    codes = set(hub.daily["ts_code"]) & set(hub.adj_factor["ts_code"])
    return sorted(c for c in codes if is_etf(c))


def grid_capacity(step: float, cost_rate: float, min_comm: float, min_amount: float,
                  n_side: int = 4) -> dict:
    """
    网格对本金的要求：单格金额既要让佣金过最低门槛，又要大于配置下限。
    总要求按 2*n_side+1 个格子估算（含中间待配对档）。
    """
    comm_floor = float(min_comm) / max(float(cost_rate), 1e-9)
    per_level = max(float(step) * comm_floor, float(min_amount))
    levels = 2 * int(n_side) + 1
    return {"per_level": per_level, "levels": levels, "total": per_level * levels}


def screen_one(
    ts_code: str, bars: pd.DataFrame, name: str, settings: dict,
    fund: pd.Series | None = None,
) -> dict:
    cfg = _cfg(settings)
    n_side = int(settings["timing"].get("grid_n_side", 4))
    df = bars.dropna(subset=["close_qfq", "high_qfq", "low_qfq"])
    out = {
        "ts_code": ts_code,
        "name": name,
        "close": float(df["close"].iloc[-1]),
        "close_qfq": float(df["close_qfq"].iloc[-1]),
        "years": round(len(df) / metrics.TRADING_DAYS, 2),
        "t0": "是" if is_t0(ts_code, settings, fund) else "否",
    }
    if len(df) < 60:
        out.update({"gate_pass": False, "gate_reason": "样本不足", "strategy": "回避", "note": ""})
        return out

    close = df["close_qfq"].astype(float)
    atr = metrics.atr_pct(df["high_qfq"], df["low_qfq"], close)
    step = metrics.grid_step(
        atr, cfg["atr_mult"], cfg["min_step_pct"], cfg["max_step_pct"])
    amount_yi = float(pd.to_numeric(df["amount"], errors="coerce").tail(120).mean()) / 1e5
    px_raw = float(df["close"].iloc[-1])
    tick = metrics.tick_pct(px_raw)
    hurst = metrics.hurst_rs(np.log(close).diff().dropna().values)
    swing = metrics.swings_per_year(close, step)
    swing_ref = metrics.swings_per_year(close, float(cfg["ref_step"]))
    levels = metrics.range_grid_levels(close, step)
    er = metrics.efficiency_ratio(close, 60)

    adx_df = adx_atr(
        pd.DataFrame({
            "high": df["high_qfq"].astype(float),
            "low": df["low_qfq"].astype(float),
            "close": close,
        }),
        n=int(settings["timing"]["adx_period"]),
    )
    adx_now = float(adx_df["adx"].iloc[-1])
    adx_pct = float((adx_df["adx"] <= adx_now).mean())
    ma_n = int(cfg["ma_period"])
    ma = close.rolling(ma_n).mean()
    ma_dev = float(close.iloc[-1] / ma.iloc[-1] - 1.0) if pd.notna(ma.iloc[-1]) else float("nan")
    tail = close.tail(60)
    pos_rng = float((close.iloc[-1] - tail.min()) / (tail.max() - tail.min())) if tail.max() > tail.min() else 0.5
    cap = grid_capacity(
        step, float(cfg["cost_rate"]), float(cfg["min_commission"]),
        float(cfg["min_grid_amount"]), n_side,
    )

    # 准入闸门
    reasons = []
    if out["years"] < float(cfg["min_years"]):
        reasons.append(f"历史{out['years']}年<{cfg['min_years']}年")
    if amount_yi < float(cfg["min_amount_yi"]):
        reasons.append(f"日均额{amount_yi:.1f}亿<{cfg['min_amount_yi']}亿")
    if tick / 100.0 > float(cfg["max_tick_step"]) * step:
        reasons.append(
            f"tick占格宽{tick / (step * 100.0):.1%}>{cfg['max_tick_step']:.0%}")

    # 品种适配度打分
    grid_score = (
        0.40 * _scale(swing, float(cfg["swing_marginal"]), float(cfg["swing_grid"]) * 2.0)
        + 0.25 * _scale(float(cfg["hurst_grid_soft"]) - hurst, 0.0, float(cfg["hurst_grid_soft"]) - 0.45)
        + 0.20 * _scale(levels, float(cfg["levels_fragile"]), float(cfg["levels_safe"]))
        + 0.15 * _scale(1.0 - metrics.grid_round_cost(step, float(cfg["cost_rate"]), 0.0), 0.0, 1.0)
    )
    trend_score = (
        0.45 * _scale(er, 0.08, 0.30)
        + 0.35 * _scale(hurst - 0.50, 0.0, 0.15)
        + 0.20 * _scale(atr, 0.008, 0.035)
    )

    if reasons:
        strategy = "回避"
        note = "；".join(reasons)
    elif swing >= float(cfg["swing_grid"]) and hurst <= float(cfg["hurst_grid_max"]):
        strategy = "网格"
        note = "低持续性且摆动密集"
    elif swing >= float(cfg["swing_grid"]):
        strategy = "底仓加网格"
        note = "摆动密集但偏趋势，纯网格会踏空"
    elif swing >= float(cfg["swing_marginal"]) and levels >= int(cfg["levels_fragile"]) and hurst < float(cfg["hurst_grid_soft"]):
        strategy = "观察" if trend_score > grid_score else "网格"
        note = "边际吞吐，只在震荡期开格"
    else:
        strategy = "趋势"
        note = "摆动不足或格宽过宽，网格无吞吐"
        # 波动本身连最小格宽都撑不起来（债 ETF 常见），只有持有价值
        if atr < float(cfg["min_step_pct"]) and swing < float(cfg["swing_marginal"]):
            strategy = "持有"
            note = "日均ATR低于最小格宽，波动不抵成本"

    if strategy in ("回避",):
        regime = "-"
    elif adx_now >= float(cfg["adx_trend_on"]):
        regime = "开趋势"
    elif adx_now <= float(cfg["adx_grid_on"]):
        regime = "可网格"
    else:
        regime = "中性"

    out.update({
        "gate_pass": not reasons,
        "gate_reason": "；".join(reasons),
        "atr_pct": round(atr * 100, 2),
        "step_pct": round(step * 100, 2),
        "swing_per_year": round(swing, 1),
        "swing_ref": round(swing_ref, 1),
        "hurst": round(hurst, 3),
        "levels": levels,
        "er60": round(er, 3),
        "amount_yi": round(amount_yi, 1),
        "tick_pct": round(tick, 2),
        "tick_of_step": round(tick / 100.0 / step, 3) if step > 0 else None,
        "adx_now": round(adx_now, 1),
        "adx_pctile": round(adx_pct * 100, 0),
        "ma_dev_pct": round(ma_dev * 100, 1) if ma_dev == ma_dev else None,
        "range_pos": round(pos_rng, 2),
        "grid_score": round(grid_score, 3),
        "trend_score": round(trend_score, 3),
        "strategy": strategy,
        "regime": regime,
        "grid_cap_per_level": round(cap["per_level"], 0),
        "grid_cap_total": round(cap["total"], 0),
        "n_side": n_side,
        "note": note,
    })
    return out


def _scale(x: float, lo: float, hi: float) -> float:
    """线性映射到 [0,1]，输入为 NaN 时按 0 处理。"""
    if x is None or x != x:
        return 0.0
    if hi <= lo:
        return 0.0
    return float(min(max((x - lo) / (hi - lo), 0.0), 1.0))


def run_screen(
    hub: DataHub, settings: dict, codes: list[str] | None = None,
    include_blocked: bool = False,
) -> pd.DataFrame:
    """默认只返回通过闸门的品种；include_blocked 保留未达标行供排查。"""
    # T+0 与名称都来自 fund_basic，缺表则判定不可靠，直接拒绝而不是退化成全部 T+1
    fund_basic = hub.fund_basic
    codes = codes if codes else local_universe(hub)
    rows = []
    for code in codes:
        if not is_etf(code) or not hub.has_bars(code):
            continue
        name = hub.name_of(code)
        fund = _fund_row(fund_basic, code)
        if fund is not None and str(fund.get("name", "") or ""):
            name = str(fund["name"])
        rows.append(screen_one(code, hub.bars(code), name, settings, fund=fund))
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    if not include_blocked:
        df = df[df["gate_pass"]]
    df = df.sort_values(["gate_pass", "grid_score"], ascending=[False, False])
    return df.reset_index(drop=True)
