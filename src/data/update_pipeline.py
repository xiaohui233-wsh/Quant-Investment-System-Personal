# -*- coding: utf-8 -*-
"""
增量更新主仓数据（MySQL）。

日线单票下载流程拷贝自第一周 1-tushare_download_data.py，
扩展为：沪深300历史成分并集 + 财务/行业/涨跌停，按各表 max_date 增量写 MySQL。
"""
from __future__ import annotations

import pandas as pd

from src.data.calendar import next_day, prev_day, ymd
from src.data.tushare_client import TushareClient
from src.data.warehouse import Warehouse
from src.market_rules import is_spot
from src.paths import DATA_DIR


# 与第一周脚本一致的列重命名
DAILY_RENAME = {
    "trade_date": "trade_date",
    "close": "close",
    "open": "open",
    "high": "high",
    "low": "low",
    "vol": "vol",
}

# 字段表拷贝自第二周 财务数据-tushare.py，一次拉齐常用财务指标
FINA_INDICATOR_FIELDS = ",".join([
    "ts_code", "ann_date", "end_date",
    "eps", "dt_eps", "bps", "ocfps", "undist_profit_ps", "total_revenue_ps",
    "roe", "roe_waa", "roe_dt", "roa",
    "grossprofit_margin", "netprofit_margin", "profit_to_gr", "op_of_gr", "ebit_of_gr",
    "debt_to_assets", "current_ratio", "quick_ratio", "cash_ratio",
    "netprofit_yoy", "dt_netprofit_yoy", "or_yoy", "op_yoy", "ocf_yoy",
    "bps_yoy", "assets_yoy", "eqt_yoy",
    "assets_turn", "inv_turn", "ar_turn", "ca_turn", "fa_turn",
    "invturn_days", "arturn_days",
    "fcff", "fcfe", "salescash_to_or", "ocf_to_or", "ocf_to_opincome",
    "op_income", "ebit", "ebitda",
])
FINA_REQUIRED_COLS = ["roe", "debt_to_assets", "netprofit_yoy", "grossprofit_margin", "or_yoy"]
CASHFLOW_FIELDS = "ts_code,ann_date,end_date,n_cashflow_act,net_profit"
CASHFLOW_REQUIRED_COLS = ["n_cashflow_act", "net_profit"]


def reset_table_if_missing_columns(wh: Warehouse, table: str, required: list[str]) -> None:
    """MySQL 表结构由 DDL 固定；缺列说明库表落后，直接报错提示重建，不再兜底重拉。"""
    df = wh.try_load(table)
    if df.empty:
        return
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise RuntimeError(f"{table} 缺少列 {missing}，请运行 python scripts/init_db.py 重建库表")


def _next_start(wh: Warehouse, table: str, date_col: str, ts_code: str | None, data_start: str) -> str:
    last = wh.max_date(table, date_col, ts_code)
    if last is None:
        return data_start
    return next_day(str(last).replace("-", "")[:8])


def _last_map(
    wh: Warehouse, table: str, date_col: str, codes: list[str] | None = None
) -> dict:
    """每只标的的最新水位日期，聚合交给 MySQL（主键前缀索引）而不是整表载入 pandas。"""
    return wh.last_date_map(table, date_col, codes)


def _min_map(
    wh: Warehouse, table: str, date_col: str, codes: list[str] | None = None
) -> dict:
    """每只标的最早的水位日期，用于补财务数据的左端缺口。"""
    return wh.min_date_map(table, date_col, codes)


def _start_for(last_map: dict, code: str, data_start: str) -> str:
    last = last_map.get(code)
    if last is None:
        return data_start
    return next_day(last)


def update_stock_basic(client: TushareClient, wh: Warehouse) -> None:
    frames = []
    for status in ("L", "D", "P"):
        df = client.call(
            "stock_basic",
            exchange="",
            list_status=status,
            fields="ts_code,symbol,name,area,industry,market,exchange,list_date,delist_date,list_status",
        )
        if not df.empty:
            frames.append(df)
    if not frames:
        raise RuntimeError("stock_basic 返回空表")
    # 覆盖写入：基础信息以最新一次全量为准
    combined = pd.concat(frames, ignore_index=True)
    wh.clear("stock_basic")
    wh.save("stock_basic", combined)
    print(f"stock_basic 已更新 {len(combined)} 行")


def update_trade_cal(client: TushareClient, wh: Warehouse, start: str, end: str) -> None:
    df = client.call("trade_cal", exchange="SSE", start_date=start, end_date=end)
    if df.empty:
        raise RuntimeError("trade_cal 返回空表")
    wh.save("trade_cal", df)
    print(f"trade_cal 已更新 {len(df)} 行")


def update_sw_member(client: TushareClient, wh: Warehouse) -> None:
    l1 = client.call("index_classify", level="L1", src="SW2021")
    if l1.empty:
        raise RuntimeError("申万一级行业为空")
    frames = []
    for code in l1["index_code"].tolist():
        l1_code = str(code)
        if not l1_code.endswith(".SI"):
            l1_code = l1_code + ".SI"
        part = client.call("index_member_all", l1_code=l1_code, is_new="Y")
        if not part.empty:
            frames.append(part)
        part_old = client.call("index_member_all", l1_code=l1_code, is_new="N")
        if not part_old.empty:
            frames.append(part_old)
    if not frames:
        raise RuntimeError("申万成分为空")
    df = pd.concat(frames, ignore_index=True)
    wh.clear("sw_member")
    wh.save("sw_member", df)
    print(f"sw_member 已更新 {len(df)} 行")


def update_index_weight(client: TushareClient, wh: Warehouse, index_code: str, start: str, end: str) -> None:
    cal = wh.load("trade_cal")
    sse = cal[(cal["exchange"] == "SSE") & (cal["is_open"] == 1)].copy()
    sse["cal_date"] = pd.to_datetime(sse["cal_date"])
    sse = sse[(sse["cal_date"] >= pd.Timestamp(start)) & (sse["cal_date"] <= pd.Timestamp(end))]
    months = sse.groupby([sse["cal_date"].dt.year, sse["cal_date"].dt.month])["cal_date"].max()
    last = wh.max_date("index_weight", "trade_date")
    for month_end in months:
        ymd_s = month_end.strftime("%Y%m%d")
        if last is not None and ymd_s <= str(last).replace("-", "")[:8]:
            continue
        month_start = month_end.replace(day=1).strftime("%Y%m%d")
        df = client.call(
            "index_weight",
            index_code=index_code,
            start_date=month_start,
            end_date=ymd_s,
        )
        if df.empty:
            continue
        df["index_code"] = index_code
        wh.save("index_weight", df)
    print("index_weight 更新完成")


def hs300_codes(wh: Warehouse, index_code: str) -> list[str]:
    w = wh.load("index_weight")
    w = w[w["index_code"] == index_code]
    return sorted(w["con_code"].dropna().unique().tolist())


def etf_codes(settings: dict, extra: list[str] | None = None) -> list[str]:
    """袖套默认 ETF 与命令行追加品种，去重并保持输入顺序。"""
    codes: list[str] = []
    code = (settings.get("sleeves") or {}).get("etf_code")
    if code:
        codes.append(str(code))
    for c in extra or []:
        c = str(c).strip()
        if c:
            codes.append(c)
    return list(dict.fromkeys(codes))


def update_etf_market(
    client: TushareClient, wh: Warehouse, settings: dict, start: str, end: str,
    extra_codes: list[str] | None = None, force_full: bool = False,
    codes_override: list[str] | None = None,
) -> None:
    """ETF 走 fund_daily / fund_adj；涨跌停按主板 10% 由前收写入 stk_limit。"""
    codes = list(codes_override) if codes_override is not None else etf_codes(settings, extra_codes)
    if not codes:
        return
    tag = "全量" if force_full else "增量"
    print(f"更新 ETF {codes} 日线/复权/涨跌停（{tag}，{len(codes)} 只）")
    # 基金名录不在 stock_basic 里，单独落一张表供 DataHub 解名称。
    # 全量重拉要一次 API + 清表 + 3000 余行重写，只在本次 codes 有缺名时才做。
    want = list(dict.fromkeys(codes))
    have = wh.known_keys("fund_basic", "ts_code", want) if wh.exists("fund_basic") else set()
    if [c for c in want if c not in have]:
        fb = client.call("fund_basic", market="E")
        if fb is not None and not fb.empty:
            wh.clear("fund_basic")
            wh.save("fund_basic", fb)
            print(f"  fund_basic 已更新 {len(fb)} 行")
    last_daily = {} if force_full else _last_map(wh, "daily", "trade_date", want)
    last_adj = {} if force_full else _last_map(wh, "adj_factor", "trade_date", want)
    for code in codes:
        start_use = _start_for(last_daily, code, start)
        if start_use <= end:
            df = client.call("fund_daily", ts_code=code, start_date=start_use, end_date=end)
            if df is not None and not df.empty:
                keep = ["ts_code", "trade_date", "open", "high", "low", "close", "pre_close", "vol", "amount"]
                cols = [c for c in keep if c in df.columns]
                df = df[cols].copy()
                df = df.dropna(subset=["trade_date", "close"])
                wh.save("daily", df)
                lim = df[["ts_code", "trade_date"]].copy()
                pre = pd.to_numeric(df["pre_close"], errors="coerce")
                lim["up_limit"] = (pre * 1.1).round(3)
                lim["down_limit"] = (pre * 0.9).round(3)
                lim = lim.dropna(subset=["up_limit", "down_limit"])
                wh.save("stk_limit", lim)
                print(f"  fund_daily {code} 新增 {len(df)} 行")
            else:
                print(f"  fund_daily {code} 无新数据")
        start_adj = _start_for(last_adj, code, start)
        if start_adj <= end:
            adj = client.call("fund_adj", ts_code=code, start_date=start_adj, end_date=end)
            if adj is not None and not adj.empty:
                keep = [c for c in ("ts_code", "trade_date", "adj_factor") if c in adj.columns]
                wh.save("adj_factor", adj[keep].copy())
                print(f"  fund_adj {code} 新增 {len(adj)} 行")
            else:
                print(f"  fund_adj {code} 无新数据")


def update_index_daily(client: TushareClient, wh: Warehouse, index_code: str, start: str, end: str) -> None:
    start_use = _next_start(wh, "index_daily", "trade_date", index_code, start)
    if start_use > end:
        print("index_daily 已是最新")
        return
    df = client.call("index_daily", ts_code=index_code, start_date=start_use, end_date=end)
    if df.empty:
        print("index_daily 无新数据")
        return
    wh.save("index_daily", df)
    print(f"index_daily 新增 {len(df)} 行")


def _download_daily_one(client: TushareClient, ts_code: str, start: str, end: str) -> pd.DataFrame:
    """单票日线，列处理对齐第一周脚本。"""
    df = client.call("daily", ts_code=ts_code, start_date=start, end_date=end)
    if df is None or df.empty:
        return pd.DataFrame()
    keep = ["ts_code", "trade_date", "open", "high", "low", "close", "pre_close", "vol", "amount"]
    cols = [c for c in keep if c in df.columns]
    df = df[cols].copy()
    df = df.dropna(subset=["trade_date", "close"])
    df = df.sort_values("trade_date").reset_index(drop=True)
    return df


def update_panel_by_code(
    client: TushareClient,
    wh: Warehouse,
    table: str,
    api_name: str,
    codes: list[str],
    start: str,
    end: str,
    date_col: str = "trade_date",
    fields: str | None = None,
) -> None:
    chunks: list[pd.DataFrame] = []
    total_new = 0
    last_map = _last_map(wh, table, date_col, codes)
    for i, code in enumerate(codes, 1):
        start_use = _start_for(last_map, code, start)
        if start_use > end:
            continue
        if table == "daily":
            df = _download_daily_one(client, code, start_use, end)
        else:
            kwargs = {"ts_code": code, "start_date": start_use, "end_date": end}
            if fields:
                kwargs["fields"] = fields
            df = client.call(api_name, **kwargs)
        if df is None or df.empty:
            continue
        if "ts_code" not in df.columns:
            df = df.copy()
            df["ts_code"] = code
        chunks.append(df)
        total_new += len(df)
        if i % 20 == 0:
            print(f"  {table} {i}/{len(codes)} 已拉，本轮累计 {total_new} 行")
    if chunks:
        wh.save(table, pd.concat(chunks, ignore_index=True))
    print(f"{table} 本轮新增约 {total_new} 行")


def _fina_windows(last_map: dict, min_map: dict, code: str, start: str, end: str) -> list[tuple[str, str]]:
    """右端增量，并补上起始日到本地最早公告之间的缺口。"""
    windows: list[tuple[str, str]] = []
    earliest = min_map.get(code)
    if earliest is None:
        windows.append((start, end))
        return windows
    if start < earliest:
        left_end = prev_day(earliest)
        if start <= left_end:
            windows.append((start, left_end))
    start_use = _start_for(last_map, code, start)
    if start_use <= end:
        windows.append((start_use, end))
    return windows


def update_fina_by_code(
    client: TushareClient,
    wh: Warehouse,
    table: str,
    api_name: str,
    codes: list[str],
    start: str,
    end: str,
    fields: str | None = None,
) -> None:
    chunks: list[pd.DataFrame] = []
    total_new = 0
    last_map = _last_map(wh, table, "ann_date", codes)
    min_map = _min_map(wh, table, "ann_date", codes)
    for i, code in enumerate(codes, 1):
        for start_use, end_use in _fina_windows(last_map, min_map, code, start, end):
            kwargs = {"ts_code": code, "start_date": start_use, "end_date": end_use}
            if fields:
                kwargs["fields"] = fields
            df = client.call(api_name, **kwargs)
            if df is None or df.empty:
                continue
            chunks.append(df)
            total_new += len(df)
        if i % 20 == 0:
            print(f"  {table} {i}/{len(codes)}")
        if i % 50 == 0 and chunks:
            wh.save(table, pd.concat(chunks, ignore_index=True))
            chunks = []
            print(f"  {table} {i}/{len(codes)} 已入库，本轮累计 {total_new} 行")
    if chunks:
        wh.save(table, pd.concat(chunks, ignore_index=True))
    print(f"{table} 本轮新增约 {total_new} 行")


def export_maotai_csv(wh: Warehouse) -> None:
    """复现第一周 600519_SH_daily.csv 格式，便于核对。"""
    df = wh.try_load("daily", codes=["600519.SH"])
    if df.empty:
        print("本地尚无 600519.SH 日线，跳过预览导出")
        return
    df = df.copy()
    df["date"] = pd.to_datetime(df["trade_date"])
    df = df.sort_values("date")
    out = df[["date", "close", "open", "high", "low", "vol"]].rename(columns={"vol": "volume"})
    path = DATA_DIR / "preview" / "600519_SH_daily.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"已导出第一周格式预览: {path}")


def run_update(
    settings: dict,
    maotai_only: bool = False,
    fina_only: bool = False,
    etf_only: bool = False,
    etf_codes_extra: list[str] | None = None,
) -> None:
    data_cfg = settings["data"]
    start = data_cfg["start_date"]
    fina_start = str(data_cfg.get("fina_start_date") or start)
    end = ymd(pd.Timestamp.today())
    index_code = settings["universe"]["index_code"]
    client = TushareClient(sleep_seconds=float(data_cfg["sleep_seconds"]))
    wh = Warehouse(settings)

    print("=" * 60)
    print("开始更新本地数据")
    print(f"区间 {start} 至 {end}；财务起始 {fina_start}")
    print("=" * 60)

    if etf_only:
        update_etf_market(client, wh, settings, start, end, extra_codes=etf_codes_extra)
        print("ETF 行情更新完成")
        return

    if fina_only:
        codes = hs300_codes(wh, index_code)
        if not codes:
            raise RuntimeError("沪深300成分代码为空，请先跑全量更新")
        wh.clear("fina_indicator")
        print("已清空 fina_indicator，按宽表字段从财务起始日重拉")
        print(f"历史成分并集 {len(codes)} 只，只重拉 fina_indicator")
        update_fina_by_code(
            client, wh, "fina_indicator", "fina_indicator", codes, fina_start, end,
            fields=FINA_INDICATOR_FIELDS,
        )
        print("财务指标重拉完成")
        return

    update_stock_basic(client, wh)
    update_trade_cal(client, wh, start, end)

    if maotai_only:
        codes = ["600519.SH"]
        update_panel_by_code(client, wh, "daily", "daily", codes, start, end)
        update_panel_by_code(client, wh, "adj_factor", "adj_factor", codes, start, end)
        update_panel_by_code(
            client, wh, "daily_basic", "daily_basic", codes, start, end,
            fields="ts_code,trade_date,close,pe_ttm,pb,turnover_rate,total_mv,circ_mv",
        )
        update_panel_by_code(
            client, wh, "stk_limit", "stk_limit", codes, start, end,
            fields="ts_code,trade_date,up_limit,down_limit",
        )
        update_fina_by_code(
            client, wh, "fina_indicator", "fina_indicator", codes, fina_start, end,
            fields=FINA_INDICATOR_FIELDS,
        )
        update_fina_by_code(
            client, wh, "cashflow", "cashflow", codes, fina_start, end,
            fields=CASHFLOW_FIELDS,
        )
        export_maotai_csv(wh)
        print("茅台单票更新完成")
        return

    update_sw_member(client, wh)
    update_index_weight(client, wh, index_code, start, end)
    update_index_daily(client, wh, index_code, start, end)
    strip = (settings.get("universe") or {}).get("index_strip") or []
    for item in strip:
        extra = item.get("code") if isinstance(item, dict) else item
        extra = str(extra or "").strip()
        if extra and extra != index_code:
            update_index_daily(client, wh, extra, start, end)
    codes = hs300_codes(wh, index_code)
    if not codes:
        raise RuntimeError("沪深300成分代码为空")
    print(f"历史成分并集 {len(codes)} 只")
    update_panel_by_code(client, wh, "daily", "daily", codes, start, end)
    update_panel_by_code(client, wh, "adj_factor", "adj_factor", codes, start, end)
    update_panel_by_code(
        client, wh, "daily_basic", "daily_basic", codes, start, end,
        fields="ts_code,trade_date,close,pe_ttm,pb,turnover_rate,total_mv,circ_mv",
    )
    update_panel_by_code(
        client, wh, "stk_limit", "stk_limit", codes, start, end,
        fields="ts_code,trade_date,up_limit,down_limit",
    )
    update_etf_market(client, wh, settings, start, end, extra_codes=etf_codes_extra)
    reset_table_if_missing_columns(wh, "fina_indicator", FINA_REQUIRED_COLS)
    reset_table_if_missing_columns(wh, "cashflow", CASHFLOW_REQUIRED_COLS)
    update_fina_by_code(
        client, wh, "fina_indicator", "fina_indicator", codes, fina_start, end,
        fields=FINA_INDICATOR_FIELDS,
    )
    update_fina_by_code(
        client, wh, "cashflow", "cashflow", codes, fina_start, end,
        fields=CASHFLOW_FIELDS,
    )
    export_maotai_csv(wh)
    print("全量增量更新完成")


def _etf_code_set(wh: Warehouse, settings: dict) -> set[str]:
    out = set(etf_codes(settings))
    fb = wh.try_load("fund_basic")
    if fb is not None and not fb.empty and "ts_code" in fb.columns:
        out.update(fb["ts_code"].astype(str).str.upper())
    return out


def _split_etf_stock(wh: Warehouse, settings: dict, codes: list[str]) -> tuple[list[str], list[str]]:
    etf_set = _etf_code_set(wh, settings)
    etfs: list[str] = []
    stocks: list[str] = []
    for c in codes:
        cu = c.strip().upper()
        if not cu:
            continue
        sym = cu.split(".")[0]
        is_etf = cu in etf_set or (len(sym) == 6 and sym[:2] in ("51", "15", "56", "58", "52"))
        if is_etf:
            etfs.append(cu)
        else:
            stocks.append(cu)
    return etfs, stocks


def update_market_subset(settings: dict, codes: list[str]) -> dict:
    """增量更新指定代码日线（持仓/观察等），ETF 与 A 股分流。"""
    codes = list(dict.fromkeys([str(c).strip().upper() for c in codes if str(c).strip()]))
    if not codes:
        raise ValueError("当前没有持仓或观察中的代码，请先在实盘登记成交或在选股页加入观察")
    spots = [c for c in codes if is_spot(c)]
    rest = [c for c in codes if not is_spot(c)]
    spot_info = None
    if spots:
        from src.db.collect.spot import collect_spot_daily
        spot_info = collect_spot_daily(settings, codes=spots)
    if not rest:
        return {
            "ok": True,
            "codes": codes,
            "etf": [],
            "stock": [],
            "spot": spots,
            "message": (spot_info or {}).get("message") or "现货日线已更新",
        }
    data_cfg = settings["data"]
    start = data_cfg["start_date"]
    end = ymd(pd.Timestamp.today())
    client = TushareClient(sleep_seconds=float(data_cfg["sleep_seconds"]))
    wh = Warehouse(settings)
    etfs, stocks = _split_etf_stock(wh, settings, rest)
    if etfs:
        update_etf_market(
            client, wh, settings, start, end, force_full=False, codes_override=etfs,
        )
    if stocks:
        update_panel_by_code(client, wh, "daily", "daily", stocks, start, end)
        update_panel_by_code(client, wh, "adj_factor", "adj_factor", stocks, start, end)
        update_panel_by_code(
            client, wh, "stk_limit", "stk_limit", stocks, start, end,
            fields="ts_code,trade_date,up_limit,down_limit",
        )
    parts: list[str] = []
    if etfs:
        parts.append(f"ETF {len(etfs)} 只")
    if stocks:
        parts.append(f"股票 {len(stocks)} 只")
    if spots:
        parts.append((spot_info or {}).get("message") or f"现货 {len(spots)} 只")
    return {
        "ok": True,
        "codes": codes,
        "etf": etfs,
        "stock": stocks,
        "spot": spots,
        "message": f"已完成：{'、'.join(parts)}，共 {len(codes)} 只",
    }


def _hs300_codes_for_update(wh: Warehouse, settings: dict, *, local_existing_only: bool) -> list[str]:
    """沪深300 历史成分并集；local_existing_only 时仅更新本地 daily 里已有代码。"""
    index_code = settings["universe"]["index_code"]
    pool = hs300_codes(wh, index_code)
    if not pool:
        return []
    if not local_existing_only:
        return pool
    # 水位查询只回有行的代码，等价于原来的「daily 表里已有的成分」，但不必载 120 万行
    have = set(_last_map(wh, "daily", "trade_date", pool))
    local = [c for c in pool if c in have]
    return local if local else pool


def update_hs300_universe(settings: dict, *, local_existing_only: bool = True, kind: str) -> dict:
    """
    增量更新沪深300 股票池。kind=bars 行情，kind=fina 财务指标。
    默认只刷新本地库里已有成分（避免首次从网页拉全历史）。
    """
    if kind not in ("bars", "fina"):
        raise ValueError("kind 仅支持 bars、fina")
    data_cfg = settings["data"]
    start = data_cfg["start_date"]
    fina_start = str(data_cfg.get("fina_start_date") or start)
    end = ymd(pd.Timestamp.today())
    index_code = settings["universe"]["index_code"]
    index_name = (settings.get("universe") or {}).get("index_name") or "沪深300"
    client = TushareClient(sleep_seconds=float(data_cfg["sleep_seconds"]))
    wh = Warehouse(settings)

    if kind == "bars":
        update_sw_member(client, wh)
        update_index_weight(client, wh, index_code, start, end)
        update_index_daily(client, wh, index_code, start, end)

    codes = _hs300_codes_for_update(wh, settings, local_existing_only=local_existing_only)
    if not codes:
        raise RuntimeError(
            f"{index_name} 成分代码为空。请先在命令行跑一次完整日更以初始化成分表，或检查 MySQL 连接。"
        )

    label = "行情" if kind == "bars" else "财务指标"
    print(f"更新 {index_name} 池 {len(codes)} 只 {label}（local_existing_only={local_existing_only}）")
    if kind == "bars":
        update_panel_by_code(client, wh, "daily", "daily", codes, start, end)
        update_panel_by_code(client, wh, "adj_factor", "adj_factor", codes, start, end)
        update_panel_by_code(
            client, wh, "daily_basic", "daily_basic", codes, start, end,
            fields="ts_code,trade_date,close,pe_ttm,pb,turnover_rate,total_mv,circ_mv",
        )
        update_panel_by_code(
            client, wh, "stk_limit", "stk_limit", codes, start, end,
            fields="ts_code,trade_date,up_limit,down_limit",
        )
    else:
        reset_table_if_missing_columns(wh, "fina_indicator", FINA_REQUIRED_COLS)
        reset_table_if_missing_columns(wh, "cashflow", CASHFLOW_REQUIRED_COLS)
        update_fina_by_code(
            client, wh, "fina_indicator", "fina_indicator", codes, fina_start, end,
            fields=FINA_INDICATOR_FIELDS,
        )
        update_fina_by_code(
            client, wh, "cashflow", "cashflow", codes, fina_start, end,
            fields=CASHFLOW_FIELDS,
        )
    scope = "本地已有成分" if local_existing_only else "历史成分并集"
    return {
        "ok": True,
        "count": len(codes),
        "index_name": index_name,
        "kind": kind,
        "message": f"已完成：{index_name} {scope} {len(codes)} 只（{label}增量）",
    }
