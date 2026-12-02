# -*- coding: utf-8 -*-
"""
配置仓 ETF 粗筛：从 discover 拷贝名录与近一年日线流程，改成按资产桶筛选。

现有 screen_etf 判定网格/趋势，本模块回答「规模、流动性、波动能不能当底仓」。
同一指数过流动性门槛后取综合费率最低的一只，再按桶保留前几名。
近一年未复权收益只作观察，不作为硬门槛，避免追近一年赢家。
"""
from __future__ import annotations

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.tushare_client import TushareClient
from src.data.update_pipeline import update_etf_market
from src.data.warehouse import Warehouse
from src.etf import metrics
from src.etf.discover import KEEP_COLS
from src.market_rules import is_etf

# 名录多取费率，供同一指数比价
ALLOC_COLS = KEEP_COLS + ["management", "m_fee", "c_fee", "status"]

# 已持有或上一轮对比过的代码，避免被「按募集规模取探针」漏掉
SEED_CODES = [
    "510300.SH", "518880.SH", "513050.SH", "510050.SH",
    "512890.SH", "563020.SH", "520550.SH", "159545.SZ",
    "510880.SH", "515080.SH", "515180.SH", "159920.SZ", "513180.SH",
    "159934.SZ", "518850.SH", "511260.SH", "511010.SH", "511090.SH",
    "510500.SH", "159915.SZ", "588000.SH",
]

SKIP_TAGS = ("货币", "同业存单", "理财", "增强", "策略")

# 先匹配长词，避免「中证A500」被切成「中证A50」
INDEX_RULES = [
    ("黄金", "黄金", "黄金"),
    ("恒生港股通红利低波", "港股", "恒生港股通红利低波动"),
    ("恒生港股通红利低波动", "港股", "恒生港股通红利低波动"),
    ("中证A500红利低波", "红利", "中证A500红利低波动"),
    ("沪深300红利低波", "红利", "沪深300红利低波动"),
    ("红利低波动100", "红利", "中证红利低波动100"),
    ("红利低波动", "红利", "中证红利低波动"),
    ("红利低波", "红利", "中证红利低波动"),
    ("上证红利", "红利", "上证红利"),
    ("中证红利", "红利", "中证红利"),
    ("30年", "债券", "30年国债"),
    ("10年", "债券", "10年国债"),
    ("5-10年", "债券", "5至10年国债"),
    ("5年", "债券", "5年国债"),
    ("0-3年", "债券", "短债"),
    ("1-3年", "债券", "短债"),
    ("恒生科技", "港股", "恒生科技"),
    ("中概", "港股", "中概互联网"),
    ("恒生", "港股", "恒生"),
    ("港股", "港股", "港股"),
    ("国债", "债券", "利率债"),
    ("政金债", "债券", "利率债"),
    ("沪深300", "宽基", "沪深300"),
    ("中证A500", "宽基", "中证A500"),
    ("中证A50", "宽基", "中证A50"),
    ("中证500", "宽基", "中证500"),
    ("中证1000", "宽基", "中证1000"),
    ("上证50", "宽基", "上证50"),
    ("创业板50", "宽基", "创业板50"),
    ("创业板", "宽基", "创业板"),
    ("科创50", "宽基", "科创50"),
    ("科创100", "宽基", "科创100"),
]


def _cfg(settings: dict) -> dict:
    return settings["etf_alloc"]


def classify(name: str) -> tuple[str, str] | None:
    """返回 (资产桶, 指数键)。行业主题与货基返回 None。"""
    n = str(name or "").replace(" ", "")
    if any(tag in n for tag in SKIP_TAGS):
        return None
    if "联接" in n or "LOF" in n:
        return None
    if "黄金产业" in n or "黄金股票" in n:
        return None
    if "做市" in n:
        return None
    for tag, sleeve, index_key in INDEX_RULES:
        if tag in n:
            return sleeve, index_key
    return None


def _universe(client: TushareClient) -> pd.DataFrame:
    raw = client.call("fund_basic", market="E")
    if raw is None or raw.empty:
        raise RuntimeError("fund_basic 返回空表")
    cols = [c for c in ALLOC_COLS if c in raw.columns]
    df = raw[cols].copy()
    name = df["name"].astype(str)
    df = df[name.str.contains("ETF", case=False, na=False)]
    df = df[df["ts_code"].astype(str).apply(is_etf)]
    if "status" in df.columns:
        st = df["status"].astype(str).str.upper()
        df = df[~st.isin(["D", "DELISTED"])]
    tagged = df["name"].map(classify)
    df = df.loc[tagged.notna()].copy()
    tagged = tagged.loc[df.index]
    df["sleeve"] = tagged.map(lambda x: x[0])
    df["index_key"] = tagged.map(lambda x: x[1])
    df["m_fee"] = pd.to_numeric(df.get("m_fee"), errors="coerce")
    df["c_fee"] = pd.to_numeric(df.get("c_fee"), errors="coerce")
    df["ter"] = (df["m_fee"].fillna(0.0) + df["c_fee"].fillna(0.0)) / 100.0
    df["issue_amount"] = pd.to_numeric(df.get("issue_amount"), errors="coerce")
    return df


def _stats_from_frame(df: pd.DataFrame, close_col: str = "close") -> dict | None:
    """amount 单位千元；收益与波动用收盘（探针未复权，本地可用前复权）。"""
    if df is None or df.empty:
        return None
    work = df.copy()
    if "trade_date" in work.columns:
        work["trade_date"] = pd.to_datetime(work["trade_date"], errors="coerce")
        work = work.dropna(subset=["trade_date"]).sort_values("trade_date")
        work = work.set_index("trade_date")
    close = pd.to_numeric(work[close_col], errors="coerce").dropna()
    if len(close) < 60:
        return None
    amt = pd.to_numeric(work["amount"], errors="coerce") if "amount" in work.columns else pd.Series(dtype=float)
    daily = close.pct_change().dropna()
    years = len(close) / metrics.TRADING_DAYS
    total = float(close.iloc[-1] / close.iloc[0] - 1.0)
    ann = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 and total > -1 else total
    vol = float(daily.std() * (metrics.TRADING_DAYS ** 0.5)) if len(daily) else float("nan")
    max_dd = float((close / close.cummax() - 1.0).min())
    amount_yi = float(amt.tail(120).mean()) / 1e5 if len(amt.dropna()) else float("nan")
    return {
        "n_days": int(len(close)),
        "years": round(years, 2),
        "amount_yi": amount_yi,
        "ann_ret": ann,
        "vol": vol,
        "max_dd": max_dd,
        "start": close.index[0].strftime("%Y-%m-%d"),
        "end": close.index[-1].strftime("%Y-%m-%d"),
    }


def _probe_codes(
    universe: pd.DataFrame, hub: DataHub, client: TushareClient,
    start: str, end: str, per_sleeve: int,
) -> pd.DataFrame:
    """每桶先按募集规模取探针，再并入种子代码；本地已有日线的不重复打接口。"""
    picks = []
    for sleeve, part in universe.groupby("sleeve"):
        ranked = part.sort_values("issue_amount", ascending=False)
        picks.extend(ranked.head(int(per_sleeve))["ts_code"].tolist())
    picks.extend(c for c in SEED_CODES if c in set(universe["ts_code"]))
    picks = list(dict.fromkeys(picks))
    meta = universe.set_index("ts_code")
    rows = []
    for i, code in enumerate(picks, 1):
        src = "probe"
        stats = None
        if hub.has_bars(code):
            bars = hub.bars(code)
            tail = bars.loc[pd.Timestamp(start):pd.Timestamp(end)] if len(bars) else bars
            stats = _stats_from_frame(tail.reset_index(), close_col="close_qfq")
            if stats is None:
                stats = _stats_from_frame(tail.reset_index(), close_col="close")
            src = "local"
        if stats is None:
            df = client.call("fund_daily", ts_code=code, start_date=start, end_date=end)
            stats = _stats_from_frame(df)
            src = "probe"
        if stats is None:
            print(f"  [{i}/{len(picks)}] {code} 无近一年日线")
            continue
        row = meta.loc[code]
        list_dt = pd.to_datetime(str(row.get("list_date", "")), errors="coerce")
        list_years = (
            (pd.Timestamp.today() - list_dt).days / 365.25
            if pd.notna(list_dt) else float(stats["years"])
        )
        rec = {
            "ts_code": code,
            "name": str(row["name"]),
            "sleeve": row["sleeve"],
            "index_key": row["index_key"],
            "ter": float(row["ter"]) if pd.notna(row["ter"]) else float("nan"),
            "list_years": round(float(list_years), 2),
            "src": src,
            **stats,
        }
        rows.append(rec)
        print(
            f"  [{i}/{len(picks)}] {code} {row['sleeve']}/{row['index_key']} "
            f"额{stats['amount_yi']:.1f}亿 波{stats['vol']*100:.1f}% {src}"
        )
    return pd.DataFrame(rows)


def _vol_band(sleeve: str, cfg: dict) -> tuple[float, float]:
    if sleeve == "债券":
        return float(cfg["min_vol_bond"]), float(cfg["max_vol_bond"])
    if sleeve == "黄金":
        return float(cfg["min_vol"]), float(cfg["max_vol_gold"])
    return float(cfg["min_vol"]), float(cfg["max_vol"])


def _pass_gate(row: pd.Series, cfg: dict) -> str:
    """硬门槛卡上市年限、日均成交、波动带。近一年收益只展示，不当门槛。"""
    reasons = []
    list_years = float(row.get("list_years", row["years"]))
    if list_years < float(cfg["min_list_years"]):
        reasons.append(f"上市{list_years:.1f}年<{cfg['min_list_years']}")
    if float(row["amount_yi"]) < float(cfg["min_amount_yi"]):
        reasons.append(f"日均额{row['amount_yi']:.1f}亿<{cfg['min_amount_yi']}")
    vol = float(row["vol"])
    lo, hi = _vol_band(str(row["sleeve"]), cfg)
    if not (lo <= vol <= hi):
        reasons.append(f"波动{vol*100:.1f}%不在{lo*100:.0f}-{hi*100:.0f}")
    return "；".join(reasons)


def _pick_keepers(probed: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """同指数：过门槛后取费率最低，费率相同取成交更厚。每桶最多 keep_per_sleeve 只。"""
    work = probed.copy()
    work["gate_reason"] = work.apply(lambda r: _pass_gate(r, cfg), axis=1)
    work["gate_pass"] = work["gate_reason"] == ""
    passed = work[work["gate_pass"]].copy()
    if passed.empty:
        work["keep"] = False
        return work
    passed = passed.sort_values(["ter", "amount_yi"], ascending=[True, False])
    passed = passed.drop_duplicates("index_key", keep="first")
    keep_idx = []
    for sleeve, part in passed.groupby("sleeve"):
        # 红利/黄金要波动可控，同桶按波动从低到高；其余按成交
        if sleeve in ("红利", "黄金"):
            part = part.sort_values(["vol", "amount_yi"], ascending=[True, False])
        else:
            part = part.sort_values("amount_yi", ascending=False)
        keep_idx.extend(part.head(int(cfg["keep_per_sleeve"])).index.tolist())
    work["keep"] = False
    work.loc[keep_idx, "keep"] = True
    return work


def screen_alloc(
    settings: dict | None = None,
    hub: DataHub | None = None,
    pull: bool = False,
) -> tuple[pd.DataFrame, list[str]]:
    """返回探针表与入选代码。pull=True 时只给入选品种拉全历史。"""
    settings = settings or load_settings()
    cfg = _cfg(settings)
    hub = hub or DataHub(settings)
    client = TushareClient(sleep_seconds=float(settings["data"]["sleep_seconds"]))

    print("读取场内 ETF 名录并按资产桶打标")
    universe = _universe(client)
    counts = universe.groupby("sleeve").size().to_dict()
    print("名录桶内数量：", counts)

    end = pd.Timestamp.today().strftime("%Y%m%d")
    start = (pd.Timestamp.today() - pd.DateOffset(years=1)).strftime("%Y%m%d")
    print(f"近一年探针 {start}–{end}，每桶最多 {cfg['probe_per_sleeve']} 只加种子")
    probed = _probe_codes(
        universe, hub, client, start, end, int(cfg["probe_per_sleeve"]),
    )
    if probed.empty:
        return probed, []
    ranked = _pick_keepers(probed, cfg)
    keepers = ranked.loc[ranked["keep"], "ts_code"].tolist()
    print(f"入选 {len(keepers)} 只：{' '.join(keepers) if keepers else '无'}")

    if pull and keepers:
        missing = [c for c in keepers if not hub.has_bars(c)]
        # 已有日线也增量补到最新，不 force_full，避免把本地长历史重拉一遍
        print(f"拉取/补齐历史 {len(keepers)} 只（其中本地尚无 {len(missing)} 只）")
        wh = Warehouse(settings)
        update_etf_market(
            client, wh, settings,
            settings["data"]["start_date"], end,
            extra_codes=keepers, force_full=False,
        )
    return ranked, keepers


def full_hold_stats(hub: DataHub, codes: list[str]) -> pd.DataFrame:
    """入选后再用本地前复权算完整区间，给配置对比用。"""
    rows = []
    for code in codes:
        if not hub.has_bars(code):
            continue
        bars = hub.bars(code)
        stats = _stats_from_frame(bars.reset_index(), close_col="close_qfq")
        if stats is None:
            continue
        rows.append({"ts_code": code, "name": hub.name_of(code), **stats})
    return pd.DataFrame(rows)
