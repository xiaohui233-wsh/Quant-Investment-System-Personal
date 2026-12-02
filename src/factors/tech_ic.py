# -*- coding: utf-8 -*-
"""技术因子截面 IC/IR、分层收益与合成打分（第六周研究工具）。"""
from __future__ import annotations

import pandas as pd

from src.data.hub import DataHub
from src.factors.compute import _cs_rank
from src.factors.tech_features import (
    filtered_constituents,
    get_all_feature_cols,
    index_universe_codes,
    panel_for_universe,
    preprocess_cross_section,
    neutralize_cross_section,
)


def _tech_cfg(settings: dict) -> dict:
    return settings.get("tech_factors") or {}


def cross_section_ic_series(
    panel: pd.DataFrame,
    hub: DataHub,
    settings: dict,
    *,
    factor: str,
    horizon: int,
) -> pd.Series:
    """逐日截面 Spearman IC。"""
    cfg = _tech_cfg(settings)
    min_cs = int(cfg.get("min_cross_section", 30))
    fwd_col = f"fwd_ret_{horizon}d"
    if factor not in panel.columns or fwd_col not in panel.columns:
        return pd.Series(dtype=float)

    ic_rows: dict[pd.Timestamp, float] = {}
    for date, group in panel.groupby("trade_date"):
        asof = pd.Timestamp(date)
        codes = filtered_constituents(hub, asof, settings)
        sub = group[group["ts_code"].isin(codes)].copy()
        if len(sub) < min_cs:
            continue
        sub = sub.dropna(subset=[factor, fwd_col])
        if len(sub) < min_cs:
            continue
        ic = sub[factor].corr(sub[fwd_col], method="spearman")
        if pd.isna(ic):
            continue
        ic_rows[asof] = float(ic)
    return pd.Series(ic_rows).sort_index()


def summarize_ic(ic_s: pd.Series) -> dict:
    if ic_s.empty:
        return {"ic_mean": 0.0, "ic_std": 0.0, "icir": 0.0, "ic_positive_rate": 0.0, "n_days": 0}
    mean = float(ic_s.mean())
    std = float(ic_s.std())
    icir = mean / std if std > 0 else 0.0
    return {
        "ic_mean": round(mean, 4),
        "ic_std": round(std, 4),
        "icir": round(icir, 4),
        "ic_positive_rate": round(float((ic_s > 0).mean()), 4),
        "n_days": int(len(ic_s)),
    }


def quantile_spread(panel: pd.DataFrame, factor: str, horizon: int, n_groups: int = 5) -> float:
    """全样本分层：高分组减低分组平均前瞻收益。"""
    fwd_col = f"fwd_ret_{horizon}d"
    sub = panel[[factor, fwd_col]].dropna()
    if len(sub) < n_groups * 10:
        return 0.0
    sub = sub.copy()
    sub["group"] = pd.qcut(sub[factor], n_groups, labels=False, duplicates="drop")
    means = sub.groupby("group")[fwd_col].mean()
    if means.empty:
        return 0.0
    return float(means.iloc[-1] - means.iloc[0])


def run_ic_report(
    hub: DataHub,
    settings: dict,
    *,
    start: str | None = None,
    end: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    生成因子 IC 汇总表与逐日 IC 长表。
    返回 (summary_df, daily_ic_df)。
    """
    cfg = _tech_cfg(settings)
    horizons = [int(x) for x in cfg.get("ic_horizons", [1, 20])]
    lookback = int(cfg.get("ic_lookback_days", 504))
    min_bars = int(cfg.get("panel_min_bars", 120))
    neutralize = bool(cfg.get("neutralize", True))
    preprocess_method = str(cfg.get("preprocess", "mad"))

    asof_end = pd.Timestamp(hub.daily["trade_date"].max())
    start_ts = pd.Timestamp(start) if start else asof_end - pd.Timedelta(days=lookback * 2)
    end_ts = pd.Timestamp(end) if end else asof_end

    codes = index_universe_codes(hub)
    panel = panel_for_universe(hub, codes, start_ts, end_ts, min_bars=min_bars, horizons=horizons)
    if panel.empty:
        raise RuntimeError("技术因子面板为空，请检查行情区间与股票池")

    feat_cols = get_all_feature_cols()
    feat_cols = [c for c in feat_cols if c in panel.columns]
    panel = preprocess_cross_section(panel, feat_cols)

    summary_rows: list[dict] = []
    daily_parts: list[pd.DataFrame] = []

    for horizon in horizons:
        for col in feat_cols:
            work = panel
            if neutralize:
                neut_parts = []
                for date, group in panel.groupby("trade_date"):
                    asof = pd.Timestamp(date)
                    g = group.copy()
                    try:
                        g[col] = neutralize_cross_section(g, col, hub, asof).values
                    except Exception:
                        pass
                    neut_parts.append(g)
                work = pd.concat(neut_parts, ignore_index=True)

            ic_s = cross_section_ic_series(work, hub, settings, factor=col, horizon=horizon)
            stats = summarize_ic(ic_s)
            spread = quantile_spread(work, col, horizon, int(cfg.get("n_quantiles", 5)))
            summary_rows.append({
                "factor": col,
                "horizon": horizon,
                "long_short_spread": round(spread, 6),
                **stats,
            })
            if not ic_s.empty:
                daily_parts.append(
                    pd.DataFrame({
                        "trade_date": ic_s.index,
                        "factor": col,
                        "horizon": horizon,
                        "ic": ic_s.values,
                    })
                )

    summary = pd.DataFrame(summary_rows)
    if not summary.empty:
        summary = summary.sort_values(["horizon", "icir"], ascending=[True, False])
    daily = pd.concat(daily_parts, ignore_index=True) if daily_parts else pd.DataFrame()
    return summary, daily


def rank_ic_single_stock(
    hub: DataHub,
    ts_code: str,
    *,
    start: str,
    end: str,
    horizon: int = 1,
) -> pd.DataFrame:
    """单票时序 RankIC 诊断。"""
    from src.factors.tech_features import bars_to_ohlcv, features_for_code

    feat = features_for_code(
        hub, ts_code,
        start=pd.Timestamp(start),
        end=pd.Timestamp(end),
    )
    if feat.empty:
        return pd.DataFrame()
    close = bars_to_ohlcv(hub, ts_code)["close"].reindex(feat.index)
    fwd = close.shift(-horizon) / close - 1.0
    rows = []
    cols = get_all_feature_cols()
    for col in cols:
        if col not in feat.columns:
            continue
        valid = feat[[col]].join(fwd.rename("fwd"), how="inner").dropna()
        if len(valid) < 30:
            continue
        ic = valid[col].corr(valid["fwd"], method="spearman")
        rows.append({"factor": col, "rank_ic": ic, "n": len(valid)})
    out = pd.DataFrame(rows)
    if not out.empty:
        out["abs_ic"] = out["rank_ic"].abs()
        out = out.sort_values("abs_ic", ascending=False)
    return out


def active_factor_specs(settings: dict, ic_summary: pd.DataFrame | None = None) -> list[tuple[str, int, float]]:
    """
    返回 (因子名, 前瞻 horizon, 方向符号) 列表。
    方向：IC 均值为正则 +1，否则 -1。
    """
    cfg = _tech_cfg(settings)
    manual = cfg.get("score_factors") or []
    if manual:
        default_h = int(cfg.get("score_horizon", 20))
        return [(str(f), default_h, 1.0) for f in manual]

    min_abs = float(cfg.get("ic_min_abs", 0.02))
    max_n = int(cfg.get("score_max_factors", 8))
    default_h = int(cfg.get("score_horizon", 20))

    if ic_summary is None or ic_summary.empty:
        defaults = ["momentum_20d", "rsi_14", "adx_14", "vol_ratio_5d", "ma_bull_score", "macd_hist", "hist_vol_20d", "bbands_position"]
        return [(f, default_h, 1.0) for f in defaults[:max_n]]

    sub = ic_summary[ic_summary["horizon"] == default_h].copy()
    sub = sub[sub["ic_mean"].abs() >= min_abs]
    sub = sub.sort_values("icir", ascending=False).head(max_n)
    specs = []
    for _, row in sub.iterrows():
        sign = 1.0 if row["ic_mean"] >= 0 else -1.0
        specs.append((str(row["factor"]), int(row["horizon"]), sign))
    if not specs:
        defaults = ["momentum_20d", "rsi_14", "adx_14", "vol_ratio_5d"]
        return [(f, default_h, 1.0) for f in defaults]
    return specs


def score_tech_universe(
    hub: DataHub,
    asof: pd.Timestamp,
    settings: dict,
    *,
    ic_summary: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """截面技术因子合成 score，供月度调仓回测。"""
    cfg = _tech_cfg(settings)
    codes = filtered_constituents(hub, asof, settings)
    if not codes:
        return pd.DataFrame()

    feat_cols = get_all_feature_cols()
    rows: list[dict] = []
    for code in codes:
        bars = hub.bars(code)
        if asof not in bars.index:
            continue
        hist = bars.loc[:asof]
        if len(hist) < int(cfg.get("panel_min_bars", 120)):
            continue
        from src.factors.tech_features import bars_to_ohlcv, calc_features

        ohlcv = bars_to_ohlcv(hub, code).loc[:asof]
        feat = calc_features(ohlcv)
        if asof not in feat.index:
            continue
        row = {"ts_code": code, "trade_date": asof}
        for c in feat_cols:
            if c in feat.columns:
                row[c] = float(feat.loc[asof, c])
        rows.append(row)

    if not rows:
        return pd.DataFrame()

    cross = pd.DataFrame(rows)
    cross["trade_date"] = asof
    cross = preprocess_cross_section(cross, [c for c in feat_cols if c in cross.columns])
    if bool(cfg.get("neutralize", True)):
        for col in [c for c in feat_cols if c in cross.columns]:
            try:
                cross[col] = neutralize_cross_section(cross, col, hub, asof).values
            except Exception:
                pass

    specs = active_factor_specs(settings, ic_summary)
    rank_sum = pd.Series(0.0, index=cross.index)
    used = 0
    for fac, _h, sign in specs:
        if fac not in cross.columns:
            continue
        rank_sum = rank_sum + sign * _cs_rank(cross[fac])
        used += 1
    if used == 0:
        return pd.DataFrame()

    cross["score"] = rank_sum / used
    cross = cross.sort_values("score", ascending=False).reset_index(drop=True)
    cross["allow_entry"] = True
    cross["name"] = cross["ts_code"].map(hub.name_of)
    cross["industry"] = cross["ts_code"].map(lambda c: hub.industry_of(c, asof) or "")
    return cross[["ts_code", "name", "industry", "score", "allow_entry"]]
