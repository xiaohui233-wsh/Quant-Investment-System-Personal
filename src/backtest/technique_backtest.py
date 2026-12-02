# -*- coding: utf-8 -*-
"""
技术策略回测（自研 broker 引擎）。
旧 Backtrader 实现见 technique_backtest_bt_archive.py，仅供对照。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.technique_logic import LOGIC_BY_KEY, TechniqueLogic
from src.backtest.technique_native import make_logic_for_strategy, run_native_technique
from src.data.hub import DataHub
from src.timing.adx import atr as atr_series

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

ROOT = Path(__file__).resolve().parents[2]

STRATEGIES = {
    "double_ma": {
        "name": "双均线趋势（金叉买·死叉卖）", "category": "趋势跟踪",
        "desc": "快线上穿慢线买入，下穿卖出",
        "params": {"fast": 10, "slow": 30},
    },
    "macd": {
        "name": "MACD 趋势（金叉买·死叉卖）", "category": "趋势跟踪",
        "desc": "DIF上穿DEA买入，下穿卖出",
        "params": {"short": 12, "long": 26, "signal": 9},
    },
    "rsi": {
        "name": "RSI 摆动（超卖买·超买卖）", "category": "超买超卖",
        "desc": "RSI低于超卖线买入，高于超买线卖出",
        "params": {"period": 14, "oversold": 30.0, "overbought": 70.0},
    },
    "bollinger": {
        "name": "布林带（下轨买·上轨卖）", "category": "波动率",
        "desc": "收盘跌破下轨买入，升破上轨卖出",
        "params": {"period": 20, "devfactor": 2.0},
    },
    "bias": {
        "name": "乖离率超跌反弹", "category": "均值回归",
        "desc": "BIAS低于买入阈值买入，高于卖出阈值卖出",
        "params": {"period": 20, "buy_threshold": -6.0, "sell_threshold": 3.0},
    },
    "momentum": {
        "name": "动量追涨（N日涨幅阈值）", "category": "动量因子",
        "desc": "N日涨幅超阈值买入，跌幅超阈值卖出",
        "params": {"period": 20, "threshold": 5.0},
    },
    "macd_divergence": {
        "name": "MACD 底背离抄底", "category": "背离",
        "desc": "价格创N日新低而MACD未创新低且DIF>DEA买入，死叉卖出",
        "params": {"lookback": 30, "fast": 12, "slow": 26, "signal": 9},
    },
    "macd_vol": {
        "name": "MACD 金叉放量（回落止盈）", "category": "趋势跟踪",
        "desc": "放量金叉买入，盈利达阈值后自高点回落锁定利润",
        "params": {
            "short": 12, "long": 26, "signal": 9,
            "vol_mult": 0.9, "vol_period": 20, "sell_vol_filter": False,
            "profit_trigger": 5.0, "pullback_exit": 3.0,
        },
    },
    "bollinger_mid": {
        "name": "布林带（下轨买·中轨止损）", "category": "波动率",
        "desc": "下轨买入，越过中轨确认后跌回中轨立即止损，触及上轨止盈",
        "params": {"period": 20, "devfactor": 2.0},
    },
    "adaptive": {
        "name": "ADX 自适应（趋势MACD·震荡RSI）", "category": "自适应",
        "desc": "ADX>25趋势市用MACD，ADX<20震荡市用RSI回穿",
        "params": {
            "adx_period": 14, "trend_th": 25.0, "range_th": 20.0,
            "short": 12, "long": 26, "signal": 9,
            "rsi_period": 14, "rsi_low": 30.0, "rsi_high": 70.0,
        },
    },
    "turtle_simple": {
        "name": "唐奇安通道突破（创新高买）", "category": "突破",
        "desc": "突破N日高买入、跌破M日低卖出",
        "params": {"entry_period": 20, "exit_period": 10},
    },
    "turtle_adx": {
        "name": "唐奇安突破（ADX 过滤）", "category": "突破",
        "desc": "唐奇安突破且ADX>阈值才新开仓",
        "params": {"entry_period": 20, "exit_period": 10, "adx_period": 14, "adx_min": 15.0},
    },
    "turtle_mtf": {
        "name": "唐奇安突破（周线定向·日线入场）", "category": "突破",
        "desc": "周线定方向，日线突破",
        "params": {"daily_entry": 20, "daily_exit": 10, "weekly_period": 8},
        "resample_weekly": True,
    },
    "turtle_ml": {
        "name": "唐奇安突破（机器学习过滤）", "category": "突破",
        "desc": "唐奇安突破+ML概率过滤",
        "params": {
            "entry_period": 20, "exit_period": 10, "atr_period": 20,
            "ml_threshold": 0.5, "feature_start": "2024-01-01",
            "train_split": "2025-01-01", "exclude_target_from_train": True,
            "min_total_events": 10, "min_train_events": 5, "min_test_events": 3,
            "train_codes": [
                "600519.SH", "300750.SZ", "510300.SH",
                "688981.SH", "601318.SH", "159941.SZ",
            ],
        },
        "requires_ml_prep": True,
    },
    "chan_third_buy": {
        "name": "缠论三买（基础）", "category": "缠论",
        "desc": "形态三买入场，ZG止损或比例兜底",
        "params": {
            "take_profit_pct": 0.15, "use_chan_stop": True,
            "fallback_stop_pct": 0.93, "use_chandelier_stop": False,
        },
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_trail": {
        "name": "缠论三买（阶梯止盈跟踪）", "category": "缠论",
        "desc": "三买+阶梯保本锁盈+ATR跟踪",
        "params": {
            "atr_exit_mult": 2.5, "breakeven_pct": 0.05,
            "lock_profit_pct": 0.10, "lock_amount_pct": 0.05,
            "use_chan_stop": True, "fallback_stop_pct": 0.93, "use_chandelier_stop": False,
        },
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_mtf": {
        "name": "缠论三买（周线上升·日线入场）", "category": "缠论",
        "desc": "周线上升时采纳日线三买",
        "params": {
            "take_profit_pct": 0.15, "use_chan_stop": True,
            "fallback_stop_pct": 0.93, "use_chandelier_stop": False, "mtf_engine": "resample",
        },
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_qjt": {
        "name": "缠论三买（区间套过滤）", "category": "缠论",
        "desc": "区间套联立过滤",
        "params": {
            "take_profit_pct": 0.15, "use_chan_stop": True,
            "fallback_stop_pct": 0.93, "use_chandelier_stop": False, "mtf_engine": "qjt",
        },
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_ml": {
        "name": "缠论三买（机器学习过滤）", "category": "缠论",
        "desc": "三买+ML过滤",
        "params": {
            "take_profit_pct": 0.15, "use_chan_stop": True,
            "fallback_stop_pct": 0.93, "use_chandelier_stop": False,
            "ml_threshold": 0.5, "feature_start": "2015-01-01",
            "train_split": "2022-01-01", "exclude_target_from_train": True,
            "min_total_events": 10, "min_train_events": 5, "min_test_events": 3,
            "train_codes": [
                "600519.SH", "300750.SZ", "510300.SH",
                "688981.SH", "601318.SH", "159941.SZ",
            ],
        },
        "requires_chan_prep": True,
        "requires_ml_prep": True,
        "exclude_from_all": True,
    },
}


def load_custom_strategies(settings: dict) -> dict:
    """扫描 technique.custom_dir：须 STRATEGY_META + 继承 TechniqueLogic 的 Strategy 类。"""
    customs = {}
    rel = (settings.get("technique") or {}).get("custom_dir", "strategies")
    custom_dir = ROOT / rel
    if not custom_dir.exists():
        return customs
    for py in sorted(custom_dir.glob("*.py")):
        if py.name.startswith("_"):
            continue
        mod_name = f"technique_custom_{py.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, py)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception as exc:
            print(f"跳过 {py.name}: 加载失败 {exc}")
            continue
        meta = getattr(mod, "STRATEGY_META", None)
        cls = getattr(mod, "Strategy", None)
        if not isinstance(meta, dict) or not (
            isinstance(cls, type) and issubclass(cls, TechniqueLogic)
        ):
            print(f"跳过 {py.name}: 须 STRATEGY_META 且 Strategy 继承 TechniqueLogic")
            continue
        customs[py.stem] = {
            "name": meta.get("name", py.stem),
            "category": meta.get("category", "custom"),
            "desc": meta.get("desc", meta.get("logic", "")),
            "params": meta.get("params", {}) or {},
            "logic_class": cls,
        }
        LOGIC_BY_KEY[py.stem] = cls
        print(f"加载自定义策略: {py.stem} ({customs[py.stem]['name']})")
    return customs


def available_strategies(settings: dict, batch: bool = True) -> list[str]:
    reg = dict(STRATEGIES)
    reg.update(load_custom_strategies(settings))
    keys = list(STRATEGIES) + sorted(load_custom_strategies(settings))
    if not batch:
        return keys
    out: list[str] = []
    for k in keys:
        info = reg.get(k) or {}
        if info.get("exclude_from_all"):
            continue
        if info.get("requires_chan_prep") or info.get("requires_ml_prep"):
            continue
        out.append(k)
    return out


def resolve_strategy(settings: dict, key: str) -> tuple[dict, dict]:
    reg = dict(STRATEGIES)
    reg.update(load_custom_strategies(settings))
    if key not in reg:
        raise KeyError(f"未知策略: {key}，可用: {', '.join(reg)}")
    info = reg[key]
    cfg = dict(info.get("params", {}))
    cfg.update(((settings.get("technique") or {}).get("strategies") or {}).get(key, {}) or {})
    return info, cfg


def prepare_bound_logic(
    settings: dict,
    strategy: str,
    code: str,
    hub: DataHub | None = None,
    *,
    end_s: str | None = None,
):
    """加载参数、缠论/ML 预处理，并把逻辑 bind 到可用日线。"""
    info, cfg = resolve_strategy(settings, strategy)
    codes = [code]
    if info.get("requires_ml_prep"):
        codes = sorted(set([code] + list(cfg.get("train_codes") or [])))
    if hub is None or any(not hub.has_bars(c) for c in codes):
        hub = DataHub(settings, codes=codes)
    if not hub.has_bars(code):
        raise ValueError(f"本地无日线数据: {code}，请先运行数据更新")

    bars = hub.bars(code)
    start_s = str(pd.Timestamp(bars.index[0]).date())
    if info.get("requires_ml_prep") and cfg.get("feature_start"):
        start_s = str(cfg["feature_start"])
    if end_s is None:
        end_s = str(pd.Timestamp(bars.index[-1]).date())

    feed_df = _build_feed(hub, code, start_s, end_s, settings)
    if info.get("requires_chan_prep"):
        from src.chart.chan_adapter import prepare_chan_feed
        feed_df = prepare_chan_feed(
            feed_df, code,
            cchan_config=cfg.get("chan_config"),
            mtf_engine=str(cfg.get("mtf_engine", "resample")),
        )

    predictions: dict = {}
    if info.get("requires_ml_prep"):
        ml_keys = {
            "entry_period", "atr_period", "train_split", "train_codes",
            "feature_start", "exclude_target_from_train",
            "min_total_events", "min_train_events", "min_test_events",
            "ml_threshold", "chan_config",
        }
        ml_cfg = {k: cfg[k] for k in ml_keys if k in cfg}
        if info.get("requires_chan_prep"):
            from src.backtest.chan_ml import prepare_chan_ml_predictions
            predictions = prepare_chan_ml_predictions(settings, hub, code, start_s, end_s, ml_cfg)
        else:
            from src.backtest.turtle_ml import prepare_turtle_ml_predictions
            predictions = prepare_turtle_ml_predictions(settings, hub, code, start_s, end_s, ml_cfg)

    if "logic_class" in info:
        logic = info["logic_class"](cfg, settings)
        if hasattr(logic, "_pred"):
            logic._pred = predictions
    else:
        logic = make_logic_for_strategy(strategy, cfg, settings, feed_df, predictions)
    logic.bind(code, feed_df)
    return info, cfg, feed_df, logic, hub


def _build_feed(hub: DataHub, code: str, start_s: str, end_s: str | None, settings: dict) -> pd.DataFrame:
    bars = hub.bars(code)
    days = hub.trading_days(start_s, end_s)
    if len(days) == 0:
        raise ValueError(f"{code} 在 {start_s}~{end_s or '最新'} 区间无交易日")
    qfq = pd.DataFrame(index=bars.index)
    qfq["open"] = bars["open_qfq"]
    qfq["high"] = bars["high_qfq"]
    qfq["low"] = bars["low_qfq"]
    qfq["close"] = bars["close_qfq"]
    if "vol" in bars.columns:
        qfq["volume"] = bars["vol"]
    n_atr = int(settings["account"]["atr_period"])
    qfq["atr"] = atr_series(bars["high_qfq"], bars["low_qfq"], bars["close_qfq"], n_atr)
    qfq["chan_signal"] = 0
    qfq["chan_zg"] = float("nan")
    qfq["chan_zd"] = float("nan")
    qfq["weekly_trend"] = 0
    qfq["chan_qjt"] = 0
    return qfq.loc[days[0]:days[-1]]


def run_technique_backtest(
    settings: dict,
    strategy: str,
    code: str | None = None,
    hub: DataHub | None = None,
    init_cash: float | None = None,
    start: str | None = None,
    end: str | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    """运行单个技术策略回测（自研 broker）。"""
    info, cfg = resolve_strategy(settings, strategy)
    if strategy not in LOGIC_BY_KEY and "logic_class" not in info:
        raise KeyError(f"策略 {strategy} 尚未注册自研逻辑")
    tech = settings.get("technique") or {}
    code = code or tech.get("code", "600519.SH")
    bt_cfg = settings["backtest"]
    start_s = start or bt_cfg["start_date"]
    end_s = end or (bt_cfg.get("end_date") or None)

    if info.get("requires_ml_prep"):
        hub_codes = sorted(set([code] + list(cfg.get("train_codes") or [])))
        hub = DataHub(settings, codes=hub_codes)
    elif hub is None:
        hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise ValueError(f"本地无日线数据: {code}，请先运行数据更新")

    feed_start = start_s
    if info.get("requires_ml_prep") and cfg.get("feature_start"):
        feed_start = str(cfg["feature_start"])
    feed_df = _build_feed(hub, code, feed_start, end_s, settings)
    if info.get("requires_chan_prep"):
        from src.chart.chan_adapter import prepare_chan_feed
        feed_df = prepare_chan_feed(
            feed_df, code,
            cchan_config=cfg.get("chan_config"),
            mtf_engine=str(cfg.get("mtf_engine", "resample")),
        )

    predictions: dict = {}
    if info.get("requires_ml_prep"):
        ml_keys = {
            "entry_period", "atr_period", "train_split", "train_codes",
            "feature_start", "exclude_target_from_train",
            "min_total_events", "min_train_events", "min_test_events",
            "ml_threshold", "chan_config",
        }
        ml_cfg = {k: cfg[k] for k in ml_keys if k in cfg}
        if info.get("requires_chan_prep"):
            from src.backtest.chan_ml import prepare_chan_ml_predictions
            predictions = prepare_chan_ml_predictions(settings, hub, code, start_s, end_s, ml_cfg)
        else:
            from src.backtest.turtle_ml import prepare_turtle_ml_predictions
            predictions = prepare_turtle_ml_predictions(settings, hub, code, start_s, end_s, ml_cfg)

    cash0 = float(settings["account"]["init_cash"] if init_cash is None else init_cash)
    eval_start = pd.Timestamp(start_s)
    if feed_start < start_s:
        eval_start = pd.Timestamp(start_s)

    if "logic_class" in info:
        logic = info["logic_class"](cfg, settings)
        if hasattr(logic, "_pred"):
            logic._pred = predictions
    else:
        logic = make_logic_for_strategy(strategy, cfg, settings, feed_df, predictions)

    return run_native_technique(
        settings,
        strategy,
        code,
        feed_df,
        hub,
        logic,
        eval_start=eval_start,
        init_cash=cash0,
        write=write,
        out_dir=out_dir,
        info=info,
        start_s=start_s,
        end_s=end_s,
    )


def _write_summary(path: Path, stats: dict) -> None:
    lines = [
        "技术策略回测（自研撮合）",
        "=" * 50,
        f"策略：{stats['name']}（{stats['category']}）",
        f"标的：{stats['ts_code']}",
        f"回测区间：{stats['start_date']} 至 {stats.get('end_date') or '最新'}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"基准收益：{stats['benchmark_return']:.4%}",
        f"超额收益：{stats['excess_return']:.4%}",
        f"夏普比率：{stats.get('sharpe', 0):.4f}",
        f"交易次数：{stats['n_trades']}",
        f"年化换手：{stats['annual_turnover']:.2f}",
        "口径：前复权价 + ATR 风险仓位 + ATR 止损 + 佣金/过户费/印花税（market_rules）",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
