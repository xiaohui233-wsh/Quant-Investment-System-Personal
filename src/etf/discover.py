# -*- coding: utf-8 -*-
"""
从 fund_basic 名录中发现主仓还没有的 ETF 候选，按近期流动性粗筛后入库。

流程：名录 -> 过滤名称与上市年限 -> 按募集规模取候选 -> 拉近一年日线算日均额
-> 达标者补全历史并写入主仓。全历史只给达标品种拉，省接口流量。
"""
from __future__ import annotations

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.tushare_client import TushareClient
from src.data.update_pipeline import update_etf_market
from src.data.warehouse import Warehouse
from src.market_rules import is_etf

KEEP_COLS = ["ts_code", "name", "list_date", "fund_type", "issue_amount", "market"]


def _fund_universe(client: TushareClient) -> pd.DataFrame:
    df = client.call("fund_basic", market="E")
    if df is None or df.empty:
        raise RuntimeError("fund_basic 返回空表")
    cols = [c for c in KEEP_COLS if c in df.columns]
    df = df[cols].copy()
    name = df["name"].astype(str)
    df = df[name.str.contains("ETF", case=False, na=False)]
    return df[df["ts_code"].astype(str).apply(is_etf)]


def _liquidity(client: TushareClient, codes: list[str], start: str, end: str,
               min_amount_yi: float, sleep: float) -> pd.DataFrame:
    """用近一年日线粗筛流动性，amount 单位为千元。"""
    rows = []
    for code in codes:
        df = client.call("fund_daily", ts_code=code, start_date=start, end_date=end)
        if df is None or df.empty:
            continue
        amt = pd.to_numeric(df["amount"], errors="coerce")
        rows.append({"ts_code": code, "rows": len(df), "amount_yi": float(amt.tail(120).mean()) / 1e5})
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out[out["amount_yi"] >= min_amount_yi].sort_values("amount_yi", ascending=False)


def discover(
    codes_limit: int = 40,
    candidate_multiple: int = 3,
    settings: dict | None = None,
    hub: DataHub | None = None,
) -> list[str]:
    """返回本轮新入库的 ETF 代码。"""
    settings = settings or load_settings()
    cfg = settings["etf_screen"]
    hub = hub or DataHub(settings)
    wh = Warehouse(settings)
    client = TushareClient(sleep_seconds=float(settings["data"]["sleep_seconds"]))

    universe = _fund_universe(client)
    have = set(hub.daily["ts_code"])
    universe = universe[~universe["ts_code"].isin(have)].copy()
    # 上市不满判定所需年限的品种指标全是噪声，直接排除
    cutoff = (pd.Timestamp.today() - pd.DateOffset(years=int(cfg["min_years"]))).strftime("%Y%m%d")
    universe = universe[universe["list_date"].astype(str) <= cutoff]
    universe["issue_amount"] = pd.to_numeric(universe.get("issue_amount"), errors="coerce")
    universe = universe.sort_values("issue_amount", ascending=False)
    n_probe = max(int(codes_limit) * int(candidate_multiple), 10)
    probe = universe["ts_code"].head(n_probe).tolist()
    if not probe:
        print("fund_basic 无符合条件的新品种")
        return []
    print(f"名录候选 {len(probe)} 只，拉近一年日线粗筛流动性")

    end = pd.Timestamp.today().strftime("%Y%m%d")
    start = (pd.Timestamp.today() - pd.DateOffset(years=1)).strftime("%Y%m%d")
    liquid = _liquidity(
        client, probe, start, end, float(cfg["min_amount_yi"]),
        float(settings["data"]["sleep_seconds"]),
    )
    if liquid.empty:
        print("无品种通过流动性粗筛")
        return []
    chosen = liquid["ts_code"].head(int(codes_limit)).tolist()
    print(liquid.head(int(codes_limit)).to_string(index=False))
    print(f"拉取全量历史 {len(chosen)} 只")
    update_etf_market(
        client, wh, settings, settings["data"]["start_date"], end,
        extra_codes=chosen, force_full=True,
    )
    return chosen
