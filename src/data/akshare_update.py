# -*- coding: utf-8 -*-
"""
AkShare 增量写入 MySQL 镜像（daily / adj_factor / stk_limit），schema 与 TuShare 一致。

不覆盖财务、申万、指数权重；全市场沪深300日线需 --hs300 且本地已有 index_weight。
"""
from __future__ import annotations

import pandas as pd

from src.data.akshare_client import AkshareClient
from src.data.calendar import ymd
from src.data.update_pipeline import (
    _last_map,
    _start_for,
    export_maotai_csv,
    hs300_codes,
)
from src.data.warehouse import Warehouse
from src.paths import DATA_DIR


def ts_code_to_symbol(ts_code: str) -> str:
    """600519.SH -> 600519"""
    return str(ts_code).split(".")[0]


def account_market_codes(settings: dict, extra: list[str] | None = None) -> list[str]:
    """持仓+观察+袖套默认 ETF，去重保序。"""
    from src.live.scope import update_scope

    codes = list(update_scope()["codes"])
    ec = (settings.get("sleeves") or {}).get("etf_code")
    if ec:
        codes.append(str(ec))
    for c in extra or []:
        c = str(c).strip()
        if c:
            codes.append(c)
    return list(dict.fromkeys(codes))


def _yymmdd_range(start: str, end: str) -> tuple[str, str]:
    return start.replace("-", "")[:8], end.replace("-", "")[:8]


def _frame_to_daily(
    raw: pd.DataFrame,
    qfq: pd.DataFrame,
    ts_code: str,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """东财 hist -> TuShare daily + adj_factor 列。"""
    if raw.empty:
        return pd.DataFrame(), pd.DataFrame()
    r = raw.rename(columns={
        "日期": "trade_date",
        "开盘": "open",
        "收盘": "close",
        "最高": "high",
        "最低": "low",
        "成交量": "vol",
        "成交额": "amount",
    }).copy()
    r["trade_date"] = pd.to_datetime(r["trade_date"]).dt.strftime("%Y%m%d")
    for col in ("open", "high", "low", "close", "vol", "amount"):
        r[col] = pd.to_numeric(r[col], errors="coerce")
    r = r.dropna(subset=["close"])
    r["ts_code"] = ts_code
    r = r.sort_values("trade_date").reset_index(drop=True)
    r["pre_close"] = r["close"].shift(1)

    q = qfq.rename(columns={"日期": "trade_date", "收盘": "close_qfq"}).copy()
    q["trade_date"] = pd.to_datetime(q["trade_date"]).dt.strftime("%Y%m%d")
    q["close_qfq"] = pd.to_numeric(q["close_qfq"], errors="coerce")
    merged = r.merge(q[["trade_date", "close_qfq"]], on="trade_date", how="left")
    ratio = merged["close_qfq"] / merged["close"]
    ratio = ratio.replace([float("inf"), float("-inf")], pd.NA)
    if ratio.notna().any():
        base = float(ratio.dropna().iloc[-1])
        if base <= 0:
            base = 1.0
        merged["adj_factor"] = ratio / base
    else:
        merged["adj_factor"] = 1.0
    merged["adj_factor"] = merged["adj_factor"].fillna(1.0)

    daily_cols = [
        "ts_code", "trade_date", "open", "high", "low", "close",
        "pre_close", "vol", "amount",
    ]
    daily = merged[daily_cols].copy()
    adj = merged[["ts_code", "trade_date", "adj_factor"]].copy()
    return daily, adj


def _stk_limit_from_daily(daily: pd.DataFrame) -> pd.DataFrame:
    if daily.empty or "pre_close" not in daily.columns:
        return pd.DataFrame()
    lim = daily[["ts_code", "trade_date", "pre_close"]].copy()
    pre = pd.to_numeric(lim["pre_close"], errors="coerce")
    lim["up_limit"] = (pre * 1.1).round(3)
    lim["down_limit"] = (pre * 0.9).round(3)
    return lim.dropna(subset=["up_limit", "down_limit"])[
        ["ts_code", "trade_date", "up_limit", "down_limit"]
    ]


def _fetch_stock_hist(client: AkshareClient, ts_code: str, start: str, end: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    import akshare as ak

    sym = ts_code_to_symbol(ts_code)
    s0, s1 = _yymmdd_range(start, end)

    def _raw():
        return ak.stock_zh_a_hist(
            symbol=sym, period="daily", start_date=s0, end_date=s1, adjust="",
        )

    def _qfq():
        return ak.stock_zh_a_hist(
            symbol=sym, period="daily", start_date=s0, end_date=s1, adjust="qfq",
        )

    raw = client.call("stock_zh_a_hist", _raw)
    qfq = client.call("stock_zh_a_hist_qfq", _qfq)
    return _frame_to_daily(raw, qfq, ts_code)


def _fetch_etf_hist(client: AkshareClient, ts_code: str, start: str, end: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    import akshare as ak

    sym = ts_code_to_symbol(ts_code)
    s0, s1 = _yymmdd_range(start, end)

    def _pull():
        return ak.fund_etf_hist_em(
            symbol=sym, period="daily", start_date=s0, end_date=s1, adjust="",
        )

    raw = client.call("fund_etf_hist_em", _pull)
    # 东财 ETF 价与 qfq 通常一致；复权因子统一为 1
    daily, adj = _frame_to_daily(raw, raw, ts_code)
    if not adj.empty:
        adj["adj_factor"] = 1.0
    return daily, adj


def _is_etf_code(ts_code: str) -> bool:
    sym = ts_code_to_symbol(ts_code)
    return sym.startswith(("51", "56", "58", "15", "16"))


def update_codes_market(
    client: AkshareClient,
    wh: Warehouse,
    codes: list[str],
    start: str,
    end: str,
) -> None:
    """批量增量：日线 + 复权因子 + 涨跌停（推算）。"""
    last_daily = _last_map(wh, "daily", "trade_date")
    last_adj = _last_map(wh, "adj_factor", "trade_date")
    total_daily = 0
    for i, code in enumerate(codes, 1):
        start_use = _start_for(last_daily, code, start)
        if start_use > end:
            print(f"  {code} daily 已最新")
            continue
        if _is_etf_code(code):
            daily, adj = _fetch_etf_hist(client, code, start_use, end)
        else:
            daily, adj = _fetch_stock_hist(client, code, start_use, end)
        if daily.empty:
            print(f"  {code} 无新行情")
            continue
        wh.save("daily", daily)
        wh.save("adj_factor", adj)
        lim = _stk_limit_from_daily(daily)
        if not lim.empty:
            wh.save("stk_limit", lim)
        total_daily += len(daily)
        print(f"  {code} 新增 daily {len(daily)} 行")
        if i % 20 == 0:
            print(f"  进度 {i}/{len(codes)}，累计 {total_daily} 行")
    print(f"AkShare 本轮 daily 约新增 {total_daily} 行")


def run_update_akshare(
    settings: dict,
    *,
    maotai_only: bool = False,
    etf_only: bool = False,
    hs300: bool = False,
    codes: list[str] | None = None,
    etf_codes_extra: list[str] | None = None,
) -> None:
    """
    AkShare 行情增量入口。

    默认（无 flags）：持仓+观察+袖套 ETF。
    财务/申万等仍请用 scripts/update_data.py（TuShare）。
    """
    data_cfg = settings["data"]
    start = data_cfg["start_date"]
    end = ymd(pd.Timestamp.today())
    client = AkshareClient(sleep_seconds=float(data_cfg["sleep_seconds"]))
    wh = Warehouse(settings)

    print("=" * 60)
    print("AkShare 增量更新（镜像 daily / adj_factor）")
    print(f"区间 {start} ~ {end}")
    print("财务/申万/指数权重不在此脚本，请仍用 update_data.py（TuShare）")
    print("=" * 60)

    if maotai_only:
        update_codes_market(client, wh, ["600519.SH"], start, end)
        export_maotai_csv(wh)
        preview = DATA_DIR / "preview" / "600519_SH_daily_akshare_note.txt"
        preview.parent.mkdir(parents=True, exist_ok=True)
        preview.write_text("本预览 CSV 由 export_maotai_csv 写出，数据可含 AkShare 增量。\n", encoding="utf-8")
        print("茅台单票 AkShare 更新完成")
        return

    if hs300:
        index_code = settings["universe"]["index_code"]
        universe = hs300_codes(wh, index_code)
        if not universe:
            raise RuntimeError(
                "本地无沪深300成分（index_weight 为空）。请先运行 TuShare update_data 一次，"
                "或后续用 AkShare 回填成分。"
            )
        print(f"沪深300成分并集 {len(universe)} 只（--hs300）")
        update_codes_market(client, wh, universe, start, end)
        print("沪深300 AkShare 日线更新完成")
        return

    if codes:
        update_codes_market(client, wh, list(dict.fromkeys(codes)), start, end)
        print("指定代码 AkShare 更新完成")
        return

    codes_use = account_market_codes(settings, etf_codes_extra)
    if not codes_use:
        raise RuntimeError("持仓与观察均为空，无法确定要更新的代码")
    print(f"账户相关 {codes_use}")
    update_codes_market(client, wh, codes_use, start, end)
    print("账户相关行情 AkShare 更新完成")
