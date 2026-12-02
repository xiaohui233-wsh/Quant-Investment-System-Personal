# -*- coding: utf-8 -*-
"""ML 增强海龟：突破事件特征、多票训练、为回测生成按日预测概率（DataHub 行情）。"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import talib

from src.factors.ml_engine import fit_classifier, pick_ml_engine
from src.factors.tech_features import calc_features, merge_panel_into_events


def compute_breakout_features(
    df: pd.DataFrame,
    *,
    entry_period: int = 20,
    atr_period: int = 20,
) -> tuple[pd.DataFrame, np.ndarray]:
    """在唐奇安突破日提取特征；标签为突破后 5 日内最高涨幅是否 >2%。"""
    high = df["high"].values.astype(np.float64)
    low = df["low"].values.astype(np.float64)
    close = df["close"].values.astype(np.float64)
    volume = df["volume"].values.astype(np.float64)

    atr = talib.ATR(high, low, close, timeperiod=atr_period)
    adx = talib.ADX(high, low, close, timeperiod=14)
    rsi = talib.RSI(close, timeperiod=14)
    vol_ma = talib.SMA(volume, timeperiod=20)
    donchian_high = pd.Series(high).rolling(entry_period).max().shift(1).values

    min_idx = max(entry_period, atr_period, 14) + 20
    features_list: list[dict[str, float]] = []
    labels_list: list[float] = []
    breakout_indices: list[int] = []

    for i in range(min_idx, len(df)):
        if close[i] <= donchian_high[i]:
            continue
        if np.isnan(atr[i]) or atr[i] <= 0:
            continue
        if np.isnan(adx[i]) or np.isnan(rsi[i]):
            continue
        if np.isnan(vol_ma[i]) or vol_ma[i] <= 0:
            continue

        momentum_5d = close[i] / close[i - 5] - 1 if i >= 5 else 0.0
        consolidation_days = 0
        for j in range(i - 1, max(i - 60, min_idx), -1):
            if close[j] > donchian_high[j]:
                break
            consolidation_days += 1
        atr_change = 0.0
        if i >= 5 and not np.isnan(atr[i - 5]) and atr[i - 5] > 0:
            atr_change = atr[i] / atr[i - 5] - 1

        features_list.append({
            "atr_ratio": atr[i] / close[i],
            "adx": adx[i],
            "vol_ratio": volume[i] / vol_ma[i],
            "rsi": rsi[i],
            "breakout_strength": (close[i] - donchian_high[i]) / atr[i],
            "momentum_5d": momentum_5d,
            "consolidation_days": float(consolidation_days),
            "atr_change": atr_change,
        })
        breakout_indices.append(i)
        if i + 5 < len(df):
            future_max = np.max(close[i + 1 : i + 6])
            labels_list.append(1.0 if (future_max / close[i] - 1) > 0.02 else 0.0)
        else:
            labels_list.append(np.nan)

    if not features_list:
        return pd.DataFrame(), np.array([], dtype=int)

    features_df = pd.DataFrame(
        features_list,
        index=[df.index[i] for i in breakout_indices],
    )
    panel = calc_features(df)
    features_df = merge_panel_into_events(features_df, panel)
    labels = np.array(labels_list)
    valid = ~np.isnan(labels)
    return features_df[valid], labels[valid].astype(int)


def collect_multi_stock_features(
    qfq_by_code: dict[str, pd.DataFrame],
    *,
    entry_period: int,
    atr_period: int,
) -> tuple[pd.DataFrame, np.ndarray]:
    """合并多标的突破样本（索引为日期，含多票）。"""
    frames: list[pd.DataFrame] = []
    labels_parts: list[np.ndarray] = []
    for df in qfq_by_code.values():
        feat, lab = compute_breakout_features(
            df, entry_period=entry_period, atr_period=atr_period
        )
        if len(feat) == 0:
            continue
        frames.append(feat)
        labels_parts.append(lab)
    if not frames:
        return pd.DataFrame(), np.array([], dtype=int)
    combined = pd.concat(frames).sort_index()
    combined_labels = np.concatenate(labels_parts)
    return combined, combined_labels


def predictions_from_model(model: Any, features_df: pd.DataFrame) -> dict[Any, float]:
    """突破日 -> 真突破概率。"""
    if features_df.empty:
        return {}
    probas = model.predict_proba(features_df)[:, 1]
    out: dict[Any, float] = {}
    for date, prob in zip(features_df.index, probas):
        d = date.date() if hasattr(date, "date") else date
        out[d] = float(prob)
    return out


def prepare_turtle_ml_predictions(
    settings: dict,
    hub: Any,
    target_code: str,
    start_s: str,
    end_s: str | None,
    cfg: dict,
) -> dict[Any, float]:
    """训练多票突破模型，并对目标标的全样本突破日给出概率（供 turtle_ml 策略查询）。"""
    from src.backtest.technique_backtest import _build_feed

    entry_period = int(cfg.get("entry_period", 20))
    atr_period = int(cfg.get("atr_period", settings["account"]["atr_period"]))
    split_date = pd.Timestamp(cfg.get("train_split", "2025-01-01"))
    feature_start = str(cfg.get("feature_start") or start_s)
    exclude_target = bool(cfg.get("exclude_target_from_train", False))

    train_codes: list[str] = list(cfg.get("train_codes") or [])
    if not exclude_target and target_code not in train_codes:
        train_codes = [target_code, *train_codes]

    codes_for_train = (
        [c for c in train_codes if c != target_code]
        if exclude_target
        else train_codes
    )
    if not codes_for_train:
        raise ValueError("turtle_ml 训练票列表为空，请配置 train_codes 或关闭 exclude_target_from_train")

    qfq_by_code: dict[str, pd.DataFrame] = {}
    for code in codes_for_train:
        if not hub.has_bars(code):
            continue
        qfq_by_code[code] = _build_feed(hub, code, feature_start, end_s, settings)

    features_df, labels = collect_multi_stock_features(
        qfq_by_code,
        entry_period=entry_period,
        atr_period=atr_period,
    )
    min_train = int(cfg.get("min_train_events", 5))
    min_test = int(cfg.get("min_test_events", 3))
    min_total = int(cfg.get("min_total_events", 10))
    if len(features_df) < min_total:
        raise ValueError(
            f"turtle_ml 突破样本不足（{len(features_df)}<{min_total}），"
            f"请扩大 train_codes 或回测区间"
        )

    train_mask = np.asarray(features_df.index < split_date, dtype=bool)
    n_train = int(train_mask.sum())
    n_test = int((~train_mask).sum())
    if n_train < min_train or n_test < min_test:
        raise ValueError(
            f"turtle_ml 时间分割后样本不足：训练{n_train}（需>={min_train}），"
            f"测试{n_test}（需>={min_test}），请调整 train_split 或区间"
        )

    ml_cfg = settings.get("tech_factors", {}).get("ml", {})
    engine = pick_ml_engine(ml_cfg.get("model_type"))
    model = fit_classifier(
        features_df.iloc[train_mask],
        labels[train_mask],
        engine,
        profile="event",
        params=ml_cfg.get("event_params"),
    )

    target_df = _build_feed(hub, target_code, feature_start, end_s, settings)
    target_feat, _ = compute_breakout_features(
        target_df,
        entry_period=entry_period,
        atr_period=atr_period,
    )
    # 回测区间可能晚于 feature_start：只保留回测起点之后的突破预测
    if start_s:
        bt_start = pd.Timestamp(start_s)
        target_feat = target_feat[target_feat.index >= bt_start]
    return predictions_from_model(model, target_feat)
