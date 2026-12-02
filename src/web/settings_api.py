# -*- coding: utf-8 -*-
"""控制台改配置：风控、选股门槛、technique 默认代码。"""
from __future__ import annotations

import yaml

from src.config import load_settings, update_settings_scalars
from src.factors.course_screen import POOL_MODES
from src.market_rules import normalize_ts_code
from src.paths import CONFIG_FILE


def course_screen_settings_get() -> dict:
    settings = load_settings()
    cs = settings.get("course_screen") or {}
    th = cs.get("threshold") or {}
    ir = cs.get("industry_rank") or {}
    uni = settings.get("universe") or {}
    return {
        "ok": True,
        "threshold": {
            "roe_min": float(th.get("roe_min", 15.0)),
            "netprofit_yoy_min": float(th.get("netprofit_yoy_min", 10.0)),
            "gross_margin_min": float(th.get("gross_margin_min", 30.0)),
            "debt_max": float(th.get("debt_max", 60.0)),
            "ocf_to_profit_min": float(th.get("ocf_to_profit_min", 0.8)),
        },
        "industry_rank": {"score_min": float(ir.get("score_min", 18))},
        "pool_mode": str(cs.get("pool_mode") or "threshold"),
        "universe_label": str(uni.get("index_name") or "沪深300"),
        "exclude_st": bool(uni.get("exclude_st", True)),
        "exclude_bse": bool(uni.get("exclude_bse", True)),
        "min_list_days": int(uni.get("min_list_days", 365)),
        "note": "保存后下次「运行基本面筛选」按新门槛执行；改过关口径会立刻换表，不必重跑财务。",
    }


def patch_course_screen_settings(body: dict) -> dict:
    updates: dict[tuple[str, ...], object] = {}
    floats = {
        "roe_min": ("course_screen", "threshold", "roe_min"),
        "netprofit_yoy_min": ("course_screen", "threshold", "netprofit_yoy_min"),
        "gross_margin_min": ("course_screen", "threshold", "gross_margin_min"),
        "debt_max": ("course_screen", "threshold", "debt_max"),
        "ocf_to_profit_min": ("course_screen", "threshold", "ocf_to_profit_min"),
        "score_min": ("course_screen", "industry_rank", "score_min"),
    }
    for key, path in floats.items():
        if body.get(key) is not None:
            updates[path] = float(body[key])
    if body.get("min_list_days") is not None:
        updates[("universe", "min_list_days")] = int(body["min_list_days"])
    if body.get("exclude_st") is not None:
        updates[("universe", "exclude_st")] = bool(body["exclude_st"])
    if body.get("exclude_bse") is not None:
        updates[("universe", "exclude_bse")] = bool(body["exclude_bse"])
    if body.get("pool_mode") is not None:
        mode = str(body["pool_mode"]).strip().lower()
        if mode not in POOL_MODES:
            raise ValueError("过关口径只能是 threshold / industry / intersect / union")
        updates[("course_screen", "pool_mode")] = mode
    if not updates:
        raise ValueError("没有可保存的选股规则")
    update_settings_scalars(updates)
    return {"ok": True, "message": "选股规则已保存"}


def _pct_to_unit(value: float, field: str) -> float:
    v = float(value)
    if v <= 0 or v > 100:
        raise ValueError(f"{field} 须在 0 到 100 之间（百分数）")
    return round(v / 100.0, 6)


def patch_risk_settings(body: dict) -> dict:
    """把风控页表单写回 account / risk.kris，键必须已在 yaml 里。"""
    updates: dict[tuple[str, ...], object] = {}
    if body.get("init_cash") is not None:
        cash = float(body["init_cash"])
        if cash <= 0:
            raise ValueError("初始资金必须为正")
        updates[("account", "init_cash")] = cash
    if body.get("max_stocks") is not None:
        n = int(body["max_stocks"])
        if n < 1:
            raise ValueError("最多持股数至少为 1")
        updates[("account", "max_stocks")] = n
    if body.get("max_stock_weight_pct") is not None:
        updates[("account", "max_stock_weight")] = _pct_to_unit(
            body["max_stock_weight_pct"], "单票上限"
        )
    if body.get("max_gross_weight_pct") is not None:
        updates[("account", "max_gross_weight")] = _pct_to_unit(
            body["max_gross_weight_pct"], "合计仓位上限"
        )
    if body.get("risk_pct") is not None:
        updates[("account", "risk_pct")] = _pct_to_unit(body["risk_pct"], "单笔风险")
    if body.get("atr_period") is not None:
        period = int(body["atr_period"])
        if period < 2:
            raise ValueError("ATR 周期至少为 2")
        updates[("account", "atr_period")] = period
    if body.get("atr_stop_mult") is not None:
        mult = float(body["atr_stop_mult"])
        if mult <= 0:
            raise ValueError("止损倍数必须为正")
        updates[("account", "atr_stop_mult")] = mult
    if body.get("max_daily_loss_pct") is not None:
        updates[("risk", "kris", "circuit_breaker", "max_daily_loss_pct")] = _pct_to_unit(
            body["max_daily_loss_pct"], "单日亏损熔断"
        )
    if body.get("atr_stop_multiplier") is not None:
        km = float(body["atr_stop_multiplier"])
        if km <= 0:
            raise ValueError("风控止损倍数必须为正")
        updates[("risk", "kris", "circuit_breaker", "atr_stop_multiplier")] = km
    if body.get("max_order_amount") is not None:
        updates[("risk", "kris", "pre_trade", "max_order_amount")] = float(
            body["max_order_amount"]
        )
    if body.get("price_collar_pct") is not None:
        updates[("risk", "kris", "pre_trade", "price_collar_pct")] = _pct_to_unit(
            body["price_collar_pct"], "价格偏离"
        )
    if body.get("atr_risk_pct") is not None:
        updates[("risk", "kris", "pre_trade", "atr_risk_pct")] = _pct_to_unit(
            body["atr_risk_pct"], "ATR 仓位风险"
        )
    if body.get("atr_overshoot_ratio") is not None:
        ratio = float(body["atr_overshoot_ratio"])
        if ratio <= 0:
            raise ValueError("ATR 超配倍数必须为正")
        updates[("risk", "kris", "pre_trade", "atr_overshoot_ratio")] = ratio
    if not updates:
        raise ValueError("没有可保存的风控字段")
    update_settings_scalars(updates)
    return {"ok": True, "message": "风控规则已保存"}


def patch_technique_code(ts_code: str) -> dict:
    code = normalize_ts_code(ts_code.strip())
    settings = load_settings()
    settings.setdefault("technique", {})["code"] = code
    _save_settings(settings)
    return {"ok": True, "ts_code": code}


def _save_settings(settings: dict) -> None:
    # 全量写回；保注释需 ruamel，此处用 safe_dump
    CONFIG_FILE.write_text(
        yaml.safe_dump(settings, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
