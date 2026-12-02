# -*- coding: utf-8 -*-
"""按综合分取 Top N。"""
from __future__ import annotations

import pandas as pd


def pick_top(score_df: pd.DataFrame, n: int) -> pd.DataFrame:
    if score_df.empty:
        raise RuntimeError("打分表为空，无法选股")
    return score_df.head(n).copy()


def pick_leaders(
    score_df: pd.DataFrame,
    n: int,
    finance_industries: set[str],
) -> pd.DataFrame:
    """主力仓：合格金融按分最多取 n 只，不够则有几只拿几只。"""
    if score_df.empty:
        return score_df.copy()
    return score_df[score_df["industry"].isin(finance_industries)].head(int(n)).copy()


def pick_quality(
    score_df: pd.DataFrame,
    n: int,
    finance_industries: set[str],
) -> pd.DataFrame:
    """质量仓：非金融按分取 Top n。"""
    if score_df.empty:
        raise RuntimeError("打分表为空，无法选股")
    other = score_df[~score_df["industry"].isin(finance_industries)].head(int(n))
    if other.empty:
        raise RuntimeError("质量仓选股结果为空")
    return other.copy()


def pick_core(
    score_df: pd.DataFrame,
    n: int,
    finance_industries: set[str],
    finance_n: int,
) -> pd.DataFrame:
    """金融按分最多取 finance_n 只，其余名额从非金融按分补齐。"""
    if score_df.empty:
        raise RuntimeError("打分表为空，无法选股")
    take_fin = pick_leaders(score_df, finance_n, finance_industries)
    remain = int(n) - len(take_fin)
    other = score_df[~score_df["industry"].isin(finance_industries)].head(max(remain, 0))
    out = pd.concat([take_fin, other], ignore_index=True)
    if out.empty:
        raise RuntimeError("核心仓选股结果为空")
    return out.sort_values("score", ascending=False).reset_index(drop=True)
