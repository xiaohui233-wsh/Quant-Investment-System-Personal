# -*- coding: utf-8 -*-
"""
基本面财务筛选：5 层绝对阈值漏斗 + 行业内打分制。
只出达标清单，不接回测；财务按公告日对齐，股票池为沪深300历史成分。
"""
from __future__ import annotations

import pandas as pd

from src.data.hub import DataHub
from src.factors.compute import _filter_universe, _require_cols, _slice_reports

POOL_MODES = ("threshold", "industry", "intersect", "union")
POOL_LABELS = {
    "threshold": "硬门槛",
    "industry": "行业分",
    "intersect": "交集",
    "union": "并集",
}

# 打分制涉及的 5 个指标：True 越高越好，False 越低越好
_RANK_METRICS = [
    ("roe", True),
    ("netprofit_yoy", True),
    ("grossprofit_margin", True),
    ("ocf_to_profit", True),
    ("debt_to_assets", False),
]


def _build_snapshot(hub: DataHub, asof: pd.Timestamp, settings: dict) -> pd.DataFrame:
    """股票池 + 已公告最新一期财务 + 最新年报现金流，合成一张宽表。"""
    codes = hub.constituents(asof)
    codes = _filter_universe(hub, codes, asof, settings)
    if not codes:
        raise RuntimeError(f"{asof.date()} 过滤后股票池为空")

    _require_cols(hub.fina, ["roe", "debt_to_assets", "netprofit_yoy", "grossprofit_margin"], "fina_indicator")
    _require_cols(hub.cashflow, ["n_cashflow_act", "net_profit"], "cashflow")

    latest = _slice_reports(hub.fina, codes, asof, annual=False)
    cf_annual = _slice_reports(hub.cashflow, codes, asof, annual=True)
    if latest.empty or cf_annual.empty:
        raise RuntimeError(f"{asof.date()} 财务样本为空")

    latest = (
        latest.sort_values(["ts_code", "ann_date", "end_date"])
        .groupby("ts_code", as_index=False)
        .tail(1)
        .set_index("ts_code")
    )
    cf_annual = (
        cf_annual.sort_values(["ts_code", "end_date", "ann_date"])
        .groupby("ts_code", as_index=False)
        .tail(1)
        .set_index("ts_code")
    )

    rows = []
    for code, row in latest.iterrows():
        if code not in cf_annual.index:
            continue
        cf = cf_annual.loc[code]
        ocf = pd.to_numeric(cf["n_cashflow_act"], errors="coerce")
        n_income = pd.to_numeric(cf["net_profit"], errors="coerce")
        if pd.isna(ocf) or pd.isna(n_income) or float(n_income) <= 0:
            ocf_ratio = pd.NA
        else:
            ocf_ratio = float(ocf) / float(n_income)
        rows.append({
            "ts_code": code,
            "name": hub.name_of(code),
            "industry": hub.industry_of(code, asof),
            "end_date": row["end_date"].strftime("%Y%m%d"),
            "roe": pd.to_numeric(row["roe"], errors="coerce"),
            "netprofit_yoy": pd.to_numeric(row["netprofit_yoy"], errors="coerce"),
            "grossprofit_margin": pd.to_numeric(row["grossprofit_margin"], errors="coerce"),
            "debt_to_assets": pd.to_numeric(row["debt_to_assets"], errors="coerce"),
            "ocf_to_profit": ocf_ratio,
        })
    if not rows:
        raise RuntimeError(f"{asof.date()} 财务合成样本为空")
    return pd.DataFrame(rows)


def screen_threshold(hub: DataHub, asof: pd.Timestamp, settings: dict) -> pd.DataFrame:
    """筛选1：5 层绝对阈值漏斗，通过者按 ROE 降序。"""
    cfg = settings["course_screen"]["threshold"]
    df = _build_snapshot(hub, asof, settings)
    print(f"筛选1（绝对阈值漏斗）：股票池 {len(df)} 只")

    layers = [
        (f"ROE >= {cfg['roe_min']}", df["roe"] >= float(cfg["roe_min"])),
        (f"净利润同比 >= {cfg['netprofit_yoy_min']}", df["netprofit_yoy"] >= float(cfg["netprofit_yoy_min"])),
        (f"毛利率 >= {cfg['gross_margin_min']}", df["grossprofit_margin"] >= float(cfg["gross_margin_min"])),
        (f"资产负债率 <= {cfg['debt_max']}", df["debt_to_assets"] <= float(cfg["debt_max"])),
        (f"现金流/净利润 >= {cfg['ocf_to_profit_min']}", df["ocf_to_profit"] >= float(cfg["ocf_to_profit_min"])),
    ]
    mask = pd.Series(True, index=df.index)
    for i, (desc, cond) in enumerate(layers, 1):
        mask &= cond.fillna(False)
        print(f"  第{i}层 {desc}: 剩余 {int(mask.sum())} 只")

    out = df[mask].copy()
    if out.empty:
        return out
    out["score"] = out["roe"]
    return out.sort_values("score", ascending=False).reset_index(drop=True)


def _pct_to_score(x: float) -> float:
    """行业内百分位换算 1~5 分：前 20% 得 5 分，依此类推。"""
    if pd.isna(x):
        return pd.NA
    return min(5, max(1, int(x * 5) + 1))


def screen_industry_rank(hub: DataHub, asof: pd.Timestamp, settings: dict) -> pd.DataFrame:
    """筛选2：指标按行业内排名换算 1~5 分，总分达标签入。"""
    cfg = settings["course_screen"]["industry_rank"]
    df = _build_snapshot(hub, asof, settings)
    print(f"筛选2（行业内打分制）：股票池 {len(df)} 只")

    score_cols = []
    for col, higher_better in _RANK_METRICS:
        pct = df.groupby("industry")[col].rank(pct=True, method="average")
        if not higher_better:
            pct = 1 - pct
        score_col = f"{col}_score"
        df[score_col] = pct.apply(_pct_to_score)
        score_cols.append(score_col)

    df["score"] = df[score_cols].sum(axis=1)
    mask = df["score"].notna() & (df["score"] >= float(cfg["score_min"]))
    print(f"  5 项各 1~5 分，总分 >= {cfg['score_min']}: 剩余 {int(mask.sum())} 只")

    out = df[mask].copy()
    if out.empty:
        return out
    return out.sort_values("score", ascending=False).reset_index(drop=True)
