# -*- coding: utf-8 -*-
"""研究台：选股筛选与 ADX 快照（研究工具）。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.live.scope import update_scope
from src.factors.compute import _filter_universe
from src.factors.course_screen import (
    POOL_LABELS,
    POOL_MODES,
    screen_industry_rank,
    screen_threshold,
)
from src.factors.pattern_radar import run_radar
from src.paths import OUTPUT_DIR
from src.tools.regime import regime_snapshot

VIEW_THRESHOLD = [
    "ts_code", "name", "industry", "end_date", "score",
    "roe", "netprofit_yoy", "grossprofit_margin", "debt_to_assets", "ocf_to_profit",
]
VIEW_INDUSTRY = VIEW_THRESHOLD + [
    "roe_score", "netprofit_yoy_score", "grossprofit_margin_score",
    "debt_to_assets_score", "ocf_to_profit_score",
]


def _df_preview(df: pd.DataFrame, cols: list[str], n: int = 15) -> list[dict]:
    use = [c for c in cols if c in df.columns]
    if not use:
        use = list(df.columns)[:10]
    sub = df[use].head(n)
    return sub.fillna("").astype(str).to_dict(orient="records")


def _resolve_screen_asof(hub: DataHub, settings: dict) -> pd.Timestamp:
    """截面截止日：从全库最新交易日向前找，直到过滤后股票池非空。"""
    global_max = pd.Timestamp(hub.daily["trade_date"].max())
    days = hub.trading_days(settings["data"]["start_date"], None)
    days = days[days <= global_max]
    for ts in reversed(days[-45:]):
        try:
            raw = hub.constituents(ts)
        except RuntimeError:
            continue
        if _filter_universe(hub, raw, ts, settings):
            return ts
    return global_max


def _course_screen_preflight(hub: DataHub, asof: pd.Timestamp, settings: dict) -> str | None:
    """基本面筛选依赖沪深300成分 + 股票日线 + 财务，与本账户 ETF 子集更新不同。"""
    fina = hub.fina
    if fina is None or fina.empty:
        return (
            f"截至 {asof.date()}：本地还没有上市公司财务数据。"
            "基本面筛选需要先做全市场数据更新（含财务与沪深300成分），"
            "系统页的「全量更新本账户数据」只覆盖持仓/观察，不包含这一项。"
        )
    try:
        raw = hub.constituents(asof)
    except RuntimeError:
        return (
            f"截至 {asof.date()}：缺少沪深300历史成分记录。"
            "请先完成全市场数据更新中的指数成分与股票行情。"
        )
    kept = _filter_universe(hub, raw, asof, settings)
    if kept:
        return None
    with_bars = sum(1 for c in raw if hub.has_bars(c))
    stale = 0
    for c in raw:
        if not hub.has_bars(c):
            continue
        bars = hub.bars(c)
        if asof not in bars.index:
            stale += 1
    hint = (
        f"其中约 {stale} 只日线未到 {asof.date()}，"
        if stale > len(raw) // 2
        else ""
    )
    return (
        f"截至 {asof.date()}：指数成分约 {len(raw)} 只，本地有日线的 {with_bars} 只，{hint}"
        "过滤后为 0。请到系统页点「更新沪深300 行情」；基本面筛选再点「更新沪深300 财务指标」；"
        "若仍失败，用命令行做一次完整日更。"
    )


def resolve_pool_mode(which: str | None = None, settings: dict | None = None) -> str:
    raw = (which or "").strip().lower()
    if raw in ("", "auto"):
        settings = settings or load_settings()
        raw = str((settings.get("course_screen") or {}).get("pool_mode") or "").strip().lower()
    if raw not in POOL_MODES:
        raise ValueError(
            "过关口径只能是 threshold / industry / intersect / union，"
            f"当前 {which or raw or '空'}"
        )
    return raw


def _screen_csv(name: str) -> pd.DataFrame:
    path = OUTPUT_DIR / "screen" / name
    if not path.is_file():
        return pd.DataFrame()
    df = pd.read_csv(path, encoding="utf-8-sig")
    if df.empty or "ts_code" not in df.columns:
        return pd.DataFrame()
    df = df.copy()
    df["ts_code"] = df["ts_code"].astype(str).str.strip().str.upper()
    return df


def _code_map(df: pd.DataFrame) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if df.empty:
        return out
    for rec in df.to_dict(orient="records"):
        code = str(rec.get("ts_code") or "").strip().upper()
        if not code:
            continue
        rec["ts_code"] = code
        out[code] = rec
    return out


def _code_order(df: pd.DataFrame) -> list[str]:
    if df.empty or "ts_code" not in df.columns:
        return []
    seen: list[str] = []
    for c in df["ts_code"].astype(str).str.strip().str.upper().tolist():
        if c and c not in seen:
            seen.append(c)
    return seen


def combine_pool_frames(th: pd.DataFrame, ind: pd.DataFrame, mode: str) -> pd.DataFrame:
    """按口径合成一张过关表。"""
    mode = resolve_pool_mode(mode)
    th_map = _code_map(th)
    ind_map = _code_map(ind)
    th_order = _code_order(th)
    ind_order = _code_order(ind)
    if mode == "threshold":
        keep = th_order
    elif mode == "industry":
        keep = ind_order
    elif mode == "intersect":
        ind_set = set(ind_order)
        keep = [c for c in th_order if c in ind_set]
    else:
        keep = th_order + [c for c in ind_order if c not in th_map]

    rows: list[dict] = []
    for code in keep:
        a = th_map.get(code)
        b = ind_map.get(code)
        src = a or b
        if src is None:
            continue
        in_th = a is not None
        in_ind = b is not None
        if in_th and in_ind:
            via = "门槛+行业分"
        elif in_th:
            via = "硬门槛"
        else:
            via = "行业分"
        rows.append({
            "ts_code": code,
            "name": src.get("name") or code,
            "industry": src.get("industry") or "",
            "end_date": src.get("end_date") or "",
            "roe": src.get("roe") if src.get("roe") is not None else "",
            "netprofit_yoy": src.get("netprofit_yoy") if src.get("netprofit_yoy") is not None else "",
            "score": (b or {}).get("score") if in_ind else "",
            "in_threshold": in_th,
            "in_industry": in_ind,
            "via": via,
        })
    return pd.DataFrame(rows)


def run_course_screen_api() -> dict:
    settings = load_settings()
    hub = DataHub(settings)
    if hub.daily.empty:
        return {
            "ok": False,
            "message": "本地还没有任何日线数据，请先到系统页更新行情。",
            "asof": "",
        }
    asof = _resolve_screen_asof(hub, settings)
    pre = _course_screen_preflight(hub, asof, settings)
    if pre:
        return {"ok": False, "message": pre, "asof": str(asof.date())}

    out_dir = OUTPUT_DIR / "screen"
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        th = screen_threshold(hub, asof, settings)
        ind = screen_industry_rank(hub, asof, settings)
    except RuntimeError as e:
        return {
            "ok": False,
            "message": _human_course_screen_runtime(str(e), asof),
            "asof": str(asof.date()),
        }

    th_path = out_dir / "course_threshold.csv"
    th.to_csv(th_path, index=False, encoding="utf-8-sig")
    ind_path = out_dir / "course_industry.csv"
    ind.to_csv(ind_path, index=False, encoding="utf-8-sig")

    mode = resolve_pool_mode("auto", settings)
    pool = combine_pool_frames(th, ind, mode)
    pool_codes = pool["ts_code"].astype(str).str.upper().tolist() if not pool.empty else []
    return {
        "ok": True,
        "asof": str(asof.date()),
        "pool_mode": mode,
        "pool_label": POOL_LABELS[mode],
        "threshold_count": int(len(th)),
        "industry_count": int(len(ind)),
        "pool_count": len(pool_codes),
        "pool_codes": pool_codes,
        "files": [
            "screen/course_threshold.csv",
            "screen/course_industry.csv",
        ],
        "threshold_preview": _df_preview(th, VIEW_THRESHOLD),
        "industry_preview": _df_preview(ind, VIEW_INDUSTRY),
        "pool_preview": _df_preview(pool, ["ts_code", "name", "industry", "via", "score", "roe", "netprofit_yoy"]),
    }


def load_fundamental_pool(which: str = "auto") -> tuple[list[str], str]:
    """读取最近一次基本面筛选结果中的代码列表。"""
    table = load_fundamental_pool_table(which)
    codes = [str(r.get("ts_code") or "").strip().upper() for r in table.get("rows") or []]
    codes = list(dict.fromkeys(c for c in codes if c))
    stamp = str(table.get("mtime") or "")
    return codes, stamp


def load_fundamental_pool_table(which: str = "auto") -> dict:
    """过关池明细表，供网页勾选短名单。"""
    mode = resolve_pool_mode(which)
    th = _screen_csv("course_threshold.csv")
    ind = _screen_csv("course_industry.csv")
    pool = combine_pool_frames(th, ind, mode)
    asof = ""
    mtime = ""
    th_path = OUTPUT_DIR / "screen" / "course_threshold.csv"
    ind_path = OUTPUT_DIR / "screen" / "course_industry.csv"
    if th_path.is_file():
        mtime = str(th_path.stat().st_mtime)
        if not th.empty and "end_date" in th.columns:
            asof = str(th["end_date"].iloc[0])
    elif ind_path.is_file():
        mtime = str(ind_path.stat().st_mtime)
    if pool.empty:
        return {
            "ok": True,
            "pool": mode,
            "pool_label": POOL_LABELS[mode],
            "count": 0,
            "rows": [],
            "threshold_count": int(len(th)),
            "industry_count": int(len(ind)),
            "asof": asof,
            "mtime": mtime,
        }
    preview_cols = [
        c for c in (
            "ts_code", "name", "industry", "via", "score", "roe", "netprofit_yoy",
            "in_threshold", "in_industry",
        ) if c in pool.columns
    ]
    rows = pool[preview_cols].fillna("").astype(str).to_dict(orient="records")
    return {
        "ok": True,
        "pool": mode,
        "pool_label": POOL_LABELS[mode],
        "asof": asof,
        "count": len(rows),
        "rows": rows,
        "threshold_count": int(len(th)),
        "industry_count": int(len(ind)),
        "mtime": mtime,
    }


def clear_fundamental_pool() -> dict:
    """删除上次基本面过关 CSV。短名单不动；选股页不再能载入旧表。"""
    out_dir = OUTPUT_DIR / "screen"
    removed = []
    for name in ("course_threshold.csv", "course_industry.csv"):
        path = out_dir / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    return {"ok": True, "removed": removed, "count": 0}


def _human_course_screen_runtime(msg: str, asof: pd.Timestamp) -> str:
    if "过滤后股票池为空" in msg or "财务样本为空" in msg or "财务合成样本为空" in msg:
        return (
            f"截至 {asof.date()}：{msg.replace('Error: ', '')}。"
            "多为本地股票/财务不全，请先全市场数据更新。"
        )
    if "阈值漏斗后样本为空" in msg or "行业打分后样本为空" in msg:
        return (
            f"截至 {asof.date()}：{msg}。"
            "说明数据已齐，但当前五层阈值过严，当季无达标股。"
        )
    return msg


def run_pattern_radar_api(
    lookback: int = 30,
    top: int = 20,
    *,
    scope: str = "fundamental",
    pool: str = "auto",
) -> dict:
    settings = load_settings()
    codes: list[str] | None = None
    scope = (scope or "fundamental").strip().lower()
    if scope == "fundamental":
        codes, _ = load_fundamental_pool(pool or "auto")
        if not codes:
            return {
                "ok": False,
                "message": "尚无基本面过关名单。请先在本页运行「基本面筛选」并成功出表，再跑形态雷达。",
            }
    elif scope != "full":
        return {"ok": False, "message": "scope 仅支持 fundamental 或 full"}

    df, asof_ts, out_path, stats = run_radar(
        settings, lookback=lookback, top=top, codes=codes,
    )
    rel = None
    if out_path:
        rel = out_path.relative_to(OUTPUT_DIR).as_posix()
    preview = []
    if not df.empty:
        cols = [c for c in df.columns if c in (
            "tier", "ts_code", "name", "industry", "pct_chg", "vol_ratio", "patterns", "divergence", "close"
        )]
        preview = df[cols].head(top).fillna("").astype(str).to_dict(orient="records")
    scanned = int(stats.get("scanned") or 0)
    div_n = int(stats.get("divergence") or 0)
    pat_n = int(stats.get("patterns") or 0)
    both_n = int(stats.get("both") or 0)
    if len(df) == 0:
        note = (
            f"已扫 {scanned} 只：底背离 {div_n}、看涨形态 {pat_n}、双重共振 {both_n}；"
            "最终需至少满足「底背离或看涨形态」才上榜，0 只命中属正常。可增大回看日或放宽基本面池后再试。"
        )
    elif codes:
        mode = resolve_pool_mode(pool or "auto")
        note = (
            f"在基本面「{POOL_LABELS[mode]}」过关池内扫描 {scanned} 只，"
            f"命中 {len(df)} 只。"
        )
    else:
        note = f"全市场扫描 {scanned} 只，命中 {len(df)} 只。"
    return {
        "ok": True,
        "asof": str(asof_ts.date()),
        "hits": len(df),
        "file": rel,
        "preview": preview,
        "scope": scope,
        "pool_size": len(codes) if codes else None,
        "scanned": scanned,
        "stats": stats,
        "note": note,
    }


def course_screen_latest() -> dict:
    """读取上次基本面筛选 CSV 预览。"""
    table = load_fundamental_pool_table("auto")
    th = _screen_csv("course_threshold.csv")
    ind = _screen_csv("course_industry.csv")
    return {
        "ok": True,
        "pool_mode": table.get("pool"),
        "pool_label": table.get("pool_label"),
        "threshold_count": int(len(th)),
        "industry_count": int(len(ind)),
        "pool_count": int(table.get("count") or 0),
        "pool_codes": [r.get("ts_code") for r in table.get("rows") or []],
        "asof": table.get("asof") or "",
        "threshold_preview": _df_preview(th, VIEW_THRESHOLD),
        "industry_preview": _df_preview(ind, VIEW_INDUSTRY),
    }


def run_regime_api(ts_code: str) -> dict:
    settings = load_settings()
    out = regime_snapshot(settings, ts_code.strip())
    if "error" in out:
        return {"ok": False, "message": out["error"], "detail": out}
    return {"ok": True, **out}


def csv_preview(rel_path: str, limit: int = 25) -> dict:
    rel = rel_path.replace("\\", "/").lstrip("/")
    if ".." in rel or rel.startswith("outputs"):
        raise ValueError("非法路径")
    path = OUTPUT_DIR / rel
    if not path.is_file():
        raise FileNotFoundError(f"不存在: {rel}")
    df = pd.read_csv(path, encoding="utf-8-sig")
    rows = df.head(limit).fillna("").astype(str).to_dict(orient="records")
    return {"ok": True, "path": rel, "total": len(df), "rows": rows}


def account_update_targets() -> dict:
    """本账户相关行情：账本持仓（份数>0）+ 观察列表。"""
    scope = update_scope()
    codes = scope["codes"]
    return {
        "ok": True,
        "count": len(codes),
        "codes": codes,
        "holdings": scope["holdings"],
        "watch": scope["watch"],
    }


def list_hold_watch_update_codes() -> list[str]:
    return account_update_targets()["codes"]


def hs300_update_preview() -> dict:
    from src.data.update_pipeline import _hs300_codes_for_update
    from src.data.warehouse import Warehouse

    settings = load_settings()
    wh = Warehouse(settings)
    index_name = (settings.get("universe") or {}).get("index_name") or "沪深300"
    pool = _hs300_codes_for_update(wh, settings, local_existing_only=False)
    local = _hs300_codes_for_update(wh, settings, local_existing_only=True)
    return {
        "ok": True,
        "index_name": index_name,
        "pool_count": len(pool),
        "local_count": len(local),
    }


def _run_spot_update(settings: dict) -> str:
    from src.db.collect.spot import collect_spot_daily

    out = collect_spot_daily(settings)
    return str(out.get("message") or "现货日线已更新")


def run_data_update_api(mode: str) -> dict:
    """网页触发的数据更新子集。"""
    settings = load_settings()
    from src.data.update_pipeline import run_update, update_hs300_universe, update_market_subset
    from src.market_rules import is_spot

    mode = (mode or "").strip().lower()
    if mode in ("hs300_bars", "hs300_fina"):
        kind = "bars" if mode == "hs300_bars" else "fina"
        return update_hs300_universe(settings, local_existing_only=True, kind=kind)
    if mode == "account":
        spot_msg = _run_spot_update(settings)
        codes = [c for c in list_hold_watch_update_codes() if not is_spot(c)]
        if not codes:
            idx_msg = _run_index_strip_update(settings)
            msg = spot_msg
            if idx_msg:
                msg = f"{msg}；{idx_msg}"
            return {"ok": True, "message": msg}
        out = update_market_subset(settings, codes)
        idx_msg = _run_index_strip_update(settings)
        extra = [spot_msg]
        if idx_msg:
            extra.append(idx_msg)
        out["message"] = f"{out.get('message', '')}；{'；'.join(extra)}"
        return out
    if mode == "etf":
        run_update(settings, etf_only=True)
        spot_msg = _run_spot_update(settings)
        label = f"ETF 日线/复权/涨跌停；{spot_msg}"
    elif mode == "maotai":
        run_update(settings, maotai_only=True)
        label = "600519.SH 烟囱测试"
    elif mode == "indices":
        msg = _run_index_strip_update(settings)
        if not msg:
            raise ValueError("未配置顶栏指数")
        label = msg
    else:
        raise ValueError("mode 仅支持 account、hs300_bars、hs300_fina、etf、maotai、indices")
    return {"ok": True, "message": f"已完成：{label}"}


def _run_index_strip_update(settings: dict) -> str:
    from datetime import datetime, timedelta

    from src.data.tushare_client import TushareClient
    from src.data.update_pipeline import update_index_daily
    from src.data.warehouse import Warehouse

    sleep = float((settings.get("data") or {}).get("sleep_seconds", 0.4))
    client = TushareClient(sleep_seconds=sleep)
    wh = Warehouse(settings)
    end = datetime.now().strftime("%Y%m%d")
    start = (datetime.now() - timedelta(days=400)).strftime("%Y%m%d")
    strip = (settings.get("universe") or {}).get("index_strip") or []
    codes: list[str] = []
    for item in strip:
        c = item.get("code") if isinstance(item, dict) else item
        c = str(c or "").strip()
        if c:
            codes.append(c)
    if not codes:
        code = str((settings.get("universe") or {}).get("index_code") or "").strip()
        if code:
            codes = [code]
    if not codes:
        return ""
    for c in codes:
        update_index_daily(client, wh, c, start, end)
    return f"顶栏指数 {len(codes)} 条"
