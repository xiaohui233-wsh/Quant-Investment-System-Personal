# -*- coding: utf-8 -*-
"""
基本面漏斗选股：硬门槛过滤后再打分。
财务用公告日对齐，不用报告期期末，避免未来函数。
"""
from __future__ import annotations

import pandas as pd

from src.data.hub import DataHub
from src.market_rules import is_bse, is_st_name

VALUATION_BLOCK = "估值未到开仓线（PE不低于3年中位且PEG不小于1）"


def _filter_universe(hub: DataHub, codes: list[str], asof: pd.Timestamp, settings: dict) -> list[str]:
    uni = settings["universe"]
    basic = hub.stock_basic.set_index("ts_code")
    kept = []
    for code in codes:
        if uni["exclude_bse"] and is_bse(code):
            continue
        if code not in basic.index:
            continue
        row = basic.loc[code]
        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]
        name = str(row["name"])
        if uni["exclude_st"] and is_st_name(name):
            continue
        list_date = row["list_date"]
        if pd.isna(list_date):
            continue
        if (asof - list_date).days < int(uni["min_list_days"]):
            continue
        if not hub.has_bars(code):
            continue
        bars = hub.bars(code)
        bar_idx = bars.index[bars.index <= asof]
        if bar_idx.empty:
            continue
        bar_date = bar_idx[-1]
        if float(bars.loc[bar_date, "vol"]) <= 0:
            continue
        industry = hub.industry_of(code, asof)
        if industry is None:
            continue
        kept.append(code)
    return kept


def _cs_rank(s: pd.Series) -> pd.Series:
    return s.rank(method="average", pct=True)


def _dedup_latest(df: pd.DataFrame) -> pd.DataFrame:
    """同一股票同一报告期保留最晚公告。"""
    if df.empty:
        return df
    return (
        df.sort_values(["ts_code", "end_date", "ann_date"])
        .drop_duplicates(["ts_code", "end_date"], keep="last")
    )


def _slice_reports(
    df: pd.DataFrame, codes: list[str], asof: pd.Timestamp, annual: bool,
) -> pd.DataFrame:
    if df.empty:
        return df
    sub = df[df["ts_code"].isin(codes) & (df["ann_date"] <= asof)]
    if sub.empty:
        return sub
    if annual:
        sub = sub[sub["end_date"].dt.month == 12]
    return _dedup_latest(sub)


def _require_cols(df: pd.DataFrame, cols: list[str], table: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise RuntimeError(f"{table} 缺少字段 {missing}，请先运行 python scripts/update_data.py --fina")


def allow_new_entry(picks: pd.DataFrame, ts_code: str) -> bool:
    hit = picks.loc[picks["ts_code"] == ts_code, "allow_entry"]
    if hit.empty:
        return False
    return bool(hit.iloc[0])


def score_universe(hub: DataHub, asof: pd.Timestamp, settings: dict) -> pd.DataFrame:
    """硬门槛漏斗后打分，按 score 降序；allow_entry 标记能否新开仓。"""
    cfg = settings["factors"]
    roe_years = int(cfg["roe_years"])
    roe_min = float(cfg["roe_min"])
    roe_min_fin = float(cfg["roe_min_finance"])
    debt_max = float(cfg["debt_max"])
    ocf_min = float(cfg["ocf_to_profit_min"])
    gm_th = float(cfg["gross_margin_pct"])
    pe_years = int(cfg["pe_lookback_years"])
    skip_debt = set(cfg.get("skip_debt_industries") or [])

    codes = hub.constituents(asof)
    codes = _filter_universe(hub, codes, asof, settings)
    if not codes:
        raise RuntimeError(f"{asof.date()} 过滤后股票池为空")

    _require_cols(hub.fina, ["roe", "debt_to_assets", "netprofit_yoy", "grossprofit_margin", "or_yoy"], "fina_indicator")
    _require_cols(hub.cashflow, ["n_cashflow_act", "net_profit"], "cashflow")

    annual = _slice_reports(hub.fina, codes, asof, annual=True)
    latest = _slice_reports(hub.fina, codes, asof, annual=False)
    cf_annual = _slice_reports(hub.cashflow, codes, asof, annual=True)
    if annual.empty or latest.empty or cf_annual.empty:
        raise RuntimeError(f"{asof.date()} 财务样本为空")

    latest = (
        latest.sort_values(["ts_code", "ann_date", "end_date"])
        .groupby("ts_code", as_index=False)
        .tail(1)
        .set_index("ts_code")
    )
    last_n = (
        annual.sort_values(["ts_code", "end_date"])
        .groupby("ts_code", as_index=False)
        .tail(roe_years)
    )
    last_ann = (
        last_n.sort_values(["ts_code", "end_date"])
        .groupby("ts_code", as_index=False)
        .tail(1)
        .set_index("ts_code")
    )
    cf_annual = cf_annual.set_index(["ts_code", "end_date"])

    db = hub.daily_basic
    db_day = db[(db["trade_date"] == asof) & (db["ts_code"].isin(codes))].set_index("ts_code")
    pe_start = asof - pd.DateOffset(years=pe_years)
    pe_win = db[
        (db["ts_code"].isin(codes))
        & (db["trade_date"] > pe_start)
        & (db["trade_date"] <= asof)
    ]
    pe_win = pe_win[pd.to_numeric(pe_win["pe_ttm"], errors="coerce") > 0]
    pe_median = pe_win.groupby("ts_code")["pe_ttm"].median() if not pe_win.empty else pd.Series(dtype=float)

    rows = []
    for code, g in last_n.groupby("ts_code"):
        if code not in latest.index or code not in last_ann.index:
            continue
        if len(g) < roe_years:
            continue
        industry = hub.industry_of(code, asof)
        if industry is None:
            continue
        skip_lev = industry in skip_debt
        roe_cut = roe_min_fin if skip_lev else roe_min
        roe = pd.to_numeric(g["roe"], errors="coerce")
        if roe.isna().any() or (roe < roe_cut).any():
            continue
        yoy = pd.to_numeric(g.tail(2)["or_yoy"], errors="coerce")
        if len(yoy) < 2 or yoy.isna().any():
            continue
        if bool((yoy < 0).all()):
            continue
        cur = latest.loc[code]
        debt = pd.to_numeric(cur["debt_to_assets"], errors="coerce")
        gm = pd.to_numeric(cur["grossprofit_margin"], errors="coerce")
        growth = pd.to_numeric(cur["netprofit_yoy"], errors="coerce")
        if pd.isna(growth) or pd.isna(debt):
            continue
        if not skip_lev:
            if pd.isna(gm) or float(debt) > debt_max:
                continue
        end = last_ann.loc[code, "end_date"]
        if (code, end) not in cf_annual.index:
            continue
        cf_row = cf_annual.loc[(code, end)]
        if isinstance(cf_row, pd.DataFrame):
            cf_row = cf_row.iloc[-1]
        ocf = pd.to_numeric(cf_row["n_cashflow_act"], errors="coerce")
        n_income = pd.to_numeric(cf_row["net_profit"], errors="coerce")
        if pd.isna(ocf) or pd.isna(n_income) or float(n_income) <= 0:
            continue
        if float(ocf) / float(n_income) < ocf_min:
            continue
        if code not in db_day.index:
            continue
        pe = pd.to_numeric(db_day.loc[code, "pe_ttm"], errors="coerce") if "pe_ttm" in db_day.columns else pd.NA
        rows.append({
            "ts_code": code,
            "name": hub.name_of(code),
            "industry": industry,
            "roe_mean": float(roe.mean()),
            "roe": float(roe.iloc[-1]),
            "debt_to_assets": float(debt),
            "grossprofit_margin": float(gm) if pd.notna(gm) else pd.NA,
            "netprofit_yoy": float(growth),
            "ocf_to_profit": float(ocf) / float(n_income),
            "pe_ttm": float(pe) if pd.notna(pe) else pd.NA,
            "pe_median": float(pe_median[code]) if code in pe_median.index else pd.NA,
        })

    if not rows:
        raise RuntimeError(f"{asof.date()} 硬门槛后样本为空")
    df = pd.DataFrame(rows)
    skip_mask = df["industry"].isin(skip_debt)
    df["gm_pct"] = pd.Series(index=df.index, dtype="float64")
    if (~skip_mask).any():
        df.loc[~skip_mask, "gm_pct"] = (
            df.loc[~skip_mask]
            .groupby("industry")["grossprofit_margin"]
            .rank(method="average", pct=True)
        )
    gm_ok = pd.to_numeric(df["gm_pct"], errors="coerce") >= gm_th
    df = df[skip_mask | gm_ok].copy()
    if df.empty:
        raise RuntimeError(f"{asof.date()} 毛利率分位过滤后为空")
    skip_mask = df["industry"].isin(skip_debt)

    pe = pd.to_numeric(df["pe_ttm"], errors="coerce")
    pe_med = pd.to_numeric(df["pe_median"], errors="coerce")
    yoy = pd.to_numeric(df["netprofit_yoy"], errors="coerce")
    peg = pd.Series(index=df.index, dtype="float64")
    peg_ok = (pe > 0) & (yoy > 0)
    peg.loc[peg_ok] = pe[peg_ok] / yoy[peg_ok]
    df["peg"] = peg

    df["roe_s"] = _cs_rank(df["roe_mean"])
    df["margin_s"] = pd.to_numeric(df["gm_pct"], errors="coerce")
    value_s = pd.Series(0.0, index=df.index)
    value_ok = (pe > 0) & (pe_med > 0)
    if value_ok.any():
        value_s.loc[value_ok] = _cs_rank(-(pe[value_ok] / pe_med[value_ok]))
    df["value_s"] = value_s
    peg_s = pd.Series(0.0, index=df.index)
    if peg_ok.any():
        peg_s.loc[peg_ok] = _cs_rank(-peg[peg_ok].astype(float))
    df["peg_s"] = peg_s

    w = cfg["weights"]
    df["score"] = (
        w["roe"] * df["roe_s"]
        + w["margin"] * df["margin_s"].fillna(0.0)
        + w["value"] * df["value_s"]
        + w["peg"] * df["peg_s"]
    )
    skip_w = w["roe"] + w["value"] + w["peg"]
    df.loc[skip_mask, "score"] = (
        w["roe"] * df.loc[skip_mask, "roe_s"]
        + w["value"] * df.loc[skip_mask, "value_s"]
        + w["peg"] * df.loc[skip_mask, "peg_s"]
    ) / skip_w
    pe_cheap = (pe > 0) & (pe_med > 0) & (pe < pe_med)
    peg_cheap = peg_ok & (peg.astype(float) < 1.0)
    df["allow_entry"] = (pe_cheap | peg_cheap).fillna(False)
    return df.sort_values("score", ascending=False).reset_index(drop=True)
