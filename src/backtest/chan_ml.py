# -*- coding: utf-8 -*-
"""ML 增强缠论三买：三买事件特征、多票训练、回测日预测概率。"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import talib

from src.chart.chan_adapter import (
    OHLCV_COLS,
    _apply_chan_columns,
    _bsp_signal_value,
    _klu_to_ts,
    _pop_df_cache,
    bi_slope_before_date,
    build_cchan,
    zs_features_at_bi,
)
from src.backtest.turtle_ml import predictions_from_model
from src.factors.ml_engine import fit_classifier, pick_ml_engine
from src.factors.tech_features import calc_features, merge_panel_into_events


def _third_buy_events(kl) -> list[tuple[pd.Timestamp, int]]:
    """返回 (信号日, 对应笔 idx) 列表，仅第三类买点。"""
    events: list[tuple[pd.Timestamp, int]] = []
    for bsp in kl.bs_point_lst.bsp_iter_v2():
        if _bsp_signal_value(bsp) != 3:
            continue
        events.append((_klu_to_ts(bsp.klu), int(bsp.bi.idx)))
    return events


def extract_chan_third_buy_features(
    df: pd.DataFrame,
    kl,
    *,
    min_idx: int = 30,
    label_horizon: int = 20,
    label_min_return: float = 0.05,
) -> tuple[pd.DataFrame, np.ndarray]:
    """在三买日落盘特征；标签为未来 label_horizon 日内最高涨幅是否超过 label_min_return。"""
    high = df["high"].values.astype(np.float64)
    low = df["low"].values.astype(np.float64)
    close = df["close"].values.astype(np.float64)
    volume = df["volume"].values.astype(np.float64)

    atr = talib.ATR(high, low, close, timeperiod=14)
    adx = talib.ADX(high, low, close, timeperiod=14)
    rsi = talib.RSI(close, timeperiod=14)
    vol_ma = talib.SMA(volume, timeperiod=20)
    _, _, macd_hist = talib.MACD(close, fastperiod=12, slowperiod=26, signalperiod=9)

    index = df.index
    features_list: list[dict[str, float]] = []
    labels_list: list[float] = []
    dates_list: list[pd.Timestamp] = []

    for sig_date, bi_idx in _third_buy_events(kl):
        if sig_date not in index:
            pos = index.searchsorted(sig_date)
            if pos >= len(index):
                continue
            sig_date = index[pos]
        idx = index.get_loc(sig_date)
        if isinstance(idx, slice):
            continue
        if idx < min_idx:
            continue

        price = float(close[idx])
        if np.isnan(atr[idx]) or atr[idx] <= 0:
            continue
        if np.isnan(adx[idx]) or np.isnan(rsi[idx]):
            continue

        zs_height_ratio, zs_width, bi_in_zs = zs_features_at_bi(kl, bi_idx + 1, price)
        bi_slope = bi_slope_before_date(kl, sig_date)
        momentum_10d = close[idx] / close[max(0, idx - 10)] - 1 if idx >= 10 else 0.0
        vol_ratio_val = (
            volume[idx] / vol_ma[idx]
            if not np.isnan(vol_ma[idx]) and vol_ma[idx] > 0
            else 1.0
        )
        macd_val = float(macd_hist[idx]) if not np.isnan(macd_hist[idx]) else 0.0

        features_list.append({
            "zs_height_ratio": zs_height_ratio,
            "zs_width": float(zs_width),
            "bi_in_zs": float(bi_in_zs),
            "bi_slope": bi_slope,
            "atr_ratio": atr[idx] / price,
            "adx": float(adx[idx]),
            "vol_ratio": float(vol_ratio_val),
            "rsi": float(rsi[idx]),
            "macd_hist": macd_val / price * 100.0,
            "momentum_10d": float(momentum_10d),
        })

        if idx + label_horizon < len(df):
            future_max = np.max(close[idx + 1 : idx + 1 + label_horizon])
            labels_list.append(1.0 if (future_max / price - 1) > label_min_return else 0.0)
        else:
            labels_list.append(np.nan)
        dates_list.append(sig_date)

    if not features_list:
        return pd.DataFrame(), np.array([], dtype=int)

    features_df = pd.DataFrame(features_list, index=dates_list)
    panel = calc_features(df)
    features_df = merge_panel_into_events(features_df, panel)
    labels = np.array(labels_list)
    valid = ~np.isnan(labels)
    return features_df[valid], labels[valid].astype(int)


def _features_for_code(
    df: pd.DataFrame,
    ts_code: str,
    chan_config: dict | None,
) -> tuple[pd.DataFrame, np.ndarray]:
    work = df.copy()
    work["chan_signal"] = 0
    work["chan_zg"] = np.nan
    work["chan_zd"] = np.nan
    try:
        _, kl = build_cchan(work[list(OHLCV_COLS)], ts_code, chan_config)
        _apply_chan_columns(work, kl)
        return extract_chan_third_buy_features(work, kl)
    finally:
        _pop_df_cache(ts_code)


def collect_multi_stock_chan_features(
    qfq_by_code: dict[str, pd.DataFrame],
    chan_config: dict | None,
) -> tuple[pd.DataFrame, np.ndarray]:
    frames: list[pd.DataFrame] = []
    label_parts: list[np.ndarray] = []
    for code, df in qfq_by_code.items():
        feat, lab = _features_for_code(df, code, chan_config)
        if len(feat) == 0:
            continue
        frames.append(feat)
        label_parts.append(lab)
    if not frames:
        return pd.DataFrame(), np.array([], dtype=int)
    combined = pd.concat(frames).sort_index()
    labels = np.concatenate(label_parts)
    return combined, labels


def prepare_chan_ml_predictions(
    settings: dict,
    hub: Any,
    target_code: str,
    start_s: str,
    end_s: str | None,
    cfg: dict,
) -> dict[Any, float]:
    """多票训练三买过滤器，对目标票三买日落盘输出概率。"""
    from src.backtest.technique_backtest import _build_feed

    split_date = pd.Timestamp(cfg.get("train_split", "2025-01-01"))
    feature_start = str(cfg.get("feature_start") or start_s)
    exclude_target = bool(cfg.get("exclude_target_from_train", False))
    chan_config = cfg.get("chan_config") or {}

    train_codes: list[str] = list(cfg.get("train_codes") or [])
    if not exclude_target and target_code not in train_codes:
        train_codes = [target_code, *train_codes]

    codes_for_train = (
        [c for c in train_codes if c != target_code]
        if exclude_target
        else train_codes
    )
    if not codes_for_train:
        raise ValueError(
            "chan_third_buy_ml 训练票列表为空，请配置 train_codes 或关闭 exclude_target_from_train"
        )

    qfq_by_code: dict[str, pd.DataFrame] = {}
    for code in codes_for_train:
        if not hub.has_bars(code):
            continue
        qfq_by_code[code] = _build_feed(hub, code, feature_start, end_s, settings)

    features_df, labels = collect_multi_stock_chan_features(qfq_by_code, chan_config)
    min_train = int(cfg.get("min_train_events", 5))
    min_test = int(cfg.get("min_test_events", 3))
    min_total = int(cfg.get("min_total_events", 10))
    if len(features_df) < min_total:
        raise ValueError(
            f"chan_third_buy_ml 三买样本不足（{len(features_df)}<{min_total}），"
            f"请扩大 train_codes 或回测区间"
        )

    train_mask = np.asarray(features_df.index < split_date, dtype=bool)
    n_train = int(train_mask.sum())
    n_test = int((~train_mask).sum())
    if n_train < min_train or n_test < min_test:
        raise ValueError(
            f"chan_third_buy_ml 时间分割后样本不足：训练{n_train}（需>={min_train}），"
            f"测试{n_test}（需>={min_test}），请调整 train_split 或区间"
        )

    y_train = labels[train_mask]
    if len(np.unique(y_train)) < 2:
        raise ValueError(
            f"chan_third_buy_ml 训练集标签仅一类（n={len(y_train)}，"
            f"正例={int(y_train.sum())}），请扩大 train_codes/区间或调整 train_split"
        )

    ml_cfg = settings.get("tech_factors", {}).get("ml", {})
    engine = pick_ml_engine(ml_cfg.get("model_type"))
    model = fit_classifier(
        features_df.iloc[train_mask],
        y_train,
        engine,
        profile="event",
        params=ml_cfg.get("event_params"),
    )

    target_df = _build_feed(hub, target_code, feature_start, end_s, settings)
    target_feat, _ = _features_for_code(target_df, target_code, chan_config)
    if start_s:
        bt_start = pd.Timestamp(start_s)
        target_feat = target_feat[target_feat.index >= bt_start]
    return predictions_from_model(model, target_feat)
