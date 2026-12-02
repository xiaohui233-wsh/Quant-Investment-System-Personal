# -*- coding: utf-8 -*-
"""
宏观与利率采集：AKShare -> trade_macro_indicator / trade_rate_daily。

列名用关键词片段匹配，规避 akshare 全角括号等标点差异导致的取列失败。
每个指标源只更新自己负责的列（partial upsert），互不覆盖。
"""
from __future__ import annotations

import pandas as pd

from src.db.collect._util import month_end, to_num, to_date


def _col(df: pd.DataFrame, *fragments: str) -> str:
    """返回同时包含所有片段的首个列名。"""
    for c in df.columns:
        if all(frag in str(c) for frag in fragments):
            return c
    raise KeyError(f"未找到包含 {fragments} 的列，现有列: {list(df.columns)}")


def _collect_source(client, ak_fn, value_map: dict, columns: list[str], source_tag: str,
                    date_frags: tuple = ("月",)) -> int:
    """
    通用月度源 -> macro_indicator 局部 upsert。
    value_map: {目标列: 源列关键词片段tuple}；date_frags 定位日期列（多数为“月份”，M2 为“统计时间”）。
    """
    df = ak_fn()
    if df is None or df.empty:
        return 0
    date_col = _col(df, *date_frags)
    value_cols = columns[1:-1]  # 去掉 indicator_date 与 data_source
    resolved = {target: _col(df, *frags) for target, frags in value_map.items()}
    rows = []
    for _, r in df.iterrows():
        ind_date = month_end(r[date_col])
        if ind_date is None:
            continue
        vals = [to_num(r[resolved[t]]) for t in value_cols]
        if all(v is None for v in vals):
            continue
        rows.append(tuple([ind_date] + vals + [source_tag]))
    return client.upsert_many("trade_macro_indicator", columns, rows)


def _clear_macro_cols(client, cols: tuple[str, ...]) -> None:
    """清空指定列，避免旧中国通胀与美国数混在同一字段。"""
    sets = ", ".join(f"`{c}`=NULL" for c in cols)
    client.execute(f"UPDATE trade_macro_indicator SET {sets}")


def _eastmoney_usa_df(indicator_id: str) -> "pd.DataFrame":
    """东方财富美国宏观序列；列与 ak.macro_usa_cpi_yoy 一致（时间/现值）。"""
    from akshare.utils import http

    r = http.get(
        "https://datacenter-web.eastmoney.com/api/data/v1/get",
        params={
            "reportName": "RPT_ECONOMICVALUE_USA",
            "columns": "ALL",
            "filter": f'(INDICATOR_ID="{indicator_id}")',
            "pageNumber": "1",
            "pageSize": "2000",
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        },
    )
    data_list = ((r.json().get("result") or {}).get("data")) or []
    temp_df = pd.DataFrame(
        data_list, columns=["REPORT_DATE", "PUBLISH_DATE", "VALUE", "PRE_VALUE"]
    )
    temp_df = temp_df.rename(
        columns={
            "REPORT_DATE": "时间",
            "PUBLISH_DATE": "发布日期",
            "VALUE": "现值",
            "PRE_VALUE": "前值",
        }
    )
    temp_df["时间"] = pd.to_datetime(temp_df["时间"], errors="coerce").dt.date
    temp_df["现值"] = pd.to_numeric(temp_df["现值"], errors="coerce")
    return temp_df


def collect_usa_inflation(client) -> dict[str, int]:
    """美国 CPI 同比、核心 PPI 同比；有数才清旧中国通胀再写入。"""
    import akshare as ak

    cpi_df = ak.macro_usa_cpi_yoy()
    ppi_df = _eastmoney_usa_df("EMG00177799")
    result = {"cpi": 0, "ppi": 0}
    if cpi_df is not None and not cpi_df.empty:
        _clear_macro_cols(client, ("cpi_yoy", "cpi_mom"))
        result["cpi"] = _collect_source(
            client, lambda: cpi_df,
            {"cpi_yoy": ("现值",)},
            ["indicator_date", "cpi_yoy", "data_source"], "macro_usa_cpi_yoy",
            date_frags=("时间",),
        )
    if ppi_df is not None and not ppi_df.empty:
        _clear_macro_cols(client, ("ppi_yoy", "ppi_mom"))
        result["ppi"] = _collect_source(
            client, lambda: ppi_df,
            {"ppi_yoy": ("现值",)},
            ["indicator_date", "ppi_yoy", "data_source"], "macro_usa_core_ppi",
            date_frags=("时间",),
        )
    return result


def collect_macro(client) -> dict[str, int]:
    """采集美国通胀，中国 PMI/M2/社融/LPR。"""
    import akshare as ak

    result = collect_usa_inflation(client)
    result["pmi"] = _collect_source(
        client, ak.macro_china_pmi,
        {"pmi": ("制造业", "指数")},
        ["indicator_date", "pmi", "data_source"], "macro_china_pmi",
    )
    result["m2"] = _collect_source(
        client, ak.macro_china_supply_of_money,
        {"m2_yoy": ("M2", "同比"), "m1_yoy": ("M1", "同比")},
        ["indicator_date", "m2_yoy", "m1_yoy", "data_source"], "macro_china_supply_of_money",
        date_frags=("统计时间",),
    )
    result["shrzgm"] = _collect_source(
        client, ak.macro_china_shrzgm,
        {"shrzgm": ("社会融资", "增量")},
        ["indicator_date", "shrzgm", "data_source"], "macro_china_shrzgm",
    )
    result["lpr"] = _collect_lpr(client, ak)
    return result


def _collect_lpr(client, ak) -> int:
    """LPR 是日频，取每月最后一笔落到月度表。"""
    df = ak.macro_china_lpr()
    if df is None or df.empty:
        return 0
    date_col = _col(df, "TRADE_DATE")
    work = df.copy()
    work["_d"] = pd.to_datetime(work[date_col].astype(str), errors="coerce")
    work = work.dropna(subset=["_d"])
    work = work.sort_values("_d")
    rows = []
    for (year, mon), g in work.groupby([work["_d"].dt.year, work["_d"].dt.month]):
        last = g.iloc[-1]
        rows.append((month_end(f"{year}年{mon:02d}月"),
                     to_num(last[_col(df, "LPR1Y")]), to_num(last[_col(df, "LPR5Y")]),
                     "macro_china_lpr"))
    return client.upsert_many(
        "trade_macro_indicator",
        ["indicator_date", "lpr_1y", "lpr_5y", "data_source"], rows,
    )


def collect_rate(client, start_date: str = "20150101") -> int:
    """中美国债收益率 -> trade_rate_daily。"""
    import akshare as ak

    df = ak.bond_zh_us_rate(start_date=start_date)
    if df is None or df.empty:
        return 0
    d_col = _col(df, "日期")
    cn10 = _col(df, "中国国债收益率", "10年")
    cn2 = _col(df, "中国国债收益率", "2年")
    spread = _col(df, "中国国债收益率", "10年-2年")
    us10 = _col(df, "美国国债收益率", "10年")
    rows = []
    for _, r in df.iterrows():
        rd = to_date(r[d_col])
        if rd is None:
            continue
        rows.append((rd, to_num(r[cn10]), to_num(r[cn2]), to_num(r[us10]),
                     to_num(r[spread]), "bond_zh_us_rate"))
    return client.upsert_many(
        "trade_rate_daily",
        ["rate_date", "cn_bond_10y", "cn_bond_2y", "us_bond_10y", "spread_10y_2y", "data_source"],
        rows,
    )
