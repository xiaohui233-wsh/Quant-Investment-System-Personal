# -*- coding: utf-8 -*-
"""
龙头候选（研究工具）。

龙头截面打分与过滤：用 DataHub 日频截面，
不做开盘 9:35 日内、不自动开仓。候选进提醒，默认不晋升运行信号。
"""
from __future__ import annotations

from typing import List

import pandas as pd


def calc_dragon_score(stock_data: dict) -> float:
    """
    龙头综合分 -- v1 5 法则等权打分 + v2 板块共振加分

    输入:
        {
            "day_change_pct":   0.072,    # 当日涨幅
            "volume_ratio":     4.2,      # 量比 (vs 60 日均)
            "float_market_cap": 80e8,     # 流通市值 (元)
            "price":            15.6,     # 当前价
            "rank_in_top":      3,        # 当日涨幅榜排名 (1-100)
            # v2 新增 (来自 trade_sector_daily, 见 calc_sector_resonance)
            "sector_change_pct":  0.025,  # 所在 sector_2 当日涨幅 (小数, 如 0.025=2.5%)
            "sector_rise_ratio":  0.62,   # 板块上涨家数占比 (0-1)
        }
    """
    score = 0
    # 涨幅: 越大越好 (但 > 9% 边际效应递减, 容易封板, 难买)
    chg = stock_data.get("day_change_pct", 0)
    if chg > 0.09:
        score += 0.5    # 接近涨停, 减分 (买不到 + 第二天高开)
    else:
        score += min(chg * 10, 1.0)   # 5% -> 0.5, 8% -> 0.8

    # 量比: 越大越好, 但 > 8 容易是异常
    vr = stock_data.get("volume_ratio", 0)
    score += min(vr / 5, 1.5)

    # 流通市值: 50-200 亿最佳
    mcap = stock_data.get("float_market_cap", 0)
    if 50e8 <= mcap <= 200e8:
        score += 1.0
    elif 30e8 <= mcap < 50e8 or 200e8 < mcap <= 500e8:
        score += 0.5
    else:
        score += 0.0

    # 涨幅榜排名: 越靠前越好
    rank = stock_data.get("rank_in_top", 100)
    if rank <= 5:
        score += 1.0
    elif rank <= 20:
        score += 0.5
    elif rank <= 50:
        score += 0.2
    else:
        score += 0.0

    # 价格: < 20 加分, 20-30 中性, > 30 减分
    price = stock_data.get("price", 100)
    if price < 20:
        score += 0.5
    elif price <= 30:
        score += 0.2
    else:
        score += 0.0

    # v2 新增: 板块共振加分
    # 站在强势板块里 + 板块内多家齐涨, 才像真龙
    score += calc_sector_resonance_score(stock_data)

    return round(score, 3)


# ============================================================
# v2 新增: 板块共振 (sector resonance)
# ------------------------------------------------------------
# 金融含义:
#   A 股龙头本质是"题材资金", 孤雁难成龙. 一只股涨 7% 但所在 sector_2 当日跌,
#   多半是诱多; 站在强势板块 + 板块内 >= 5 家齐涨, 才是机构资金共识.
# 数据来源:
#   trade_sector_daily (sector_name=sector_2, sector_level=2):
#       change_pct  -- 板块当日等权涨幅 (%)
#       rise_count  -- 板块内上涨家数
#       stock_count -- 板块成份股数
# ============================================================

# 共振硬阈值: 板块当日涨幅 >= 0.5%, 上涨家数占比 >= 40%, 才允许进候选
SECTOR_MIN_CHANGE_PCT = 0.005
SECTOR_MIN_RISE_RATIO = 0.40


def calc_sector_resonance_score(stock_data: dict) -> float:
    """
    板块共振加分 (0 ~ 1.5)
        - 板块涨幅 0.5% -> 0 分; 1% -> 0.2; 3% -> 1.0 (满)
        - 板块上涨家数占比 50% -> 0 分; 70% -> 0.5 (满)
    板块字段缺失 (例如 sector_2 为空) 时不加不减
    """
    s_chg = stock_data.get("sector_change_pct")
    s_rise = stock_data.get("sector_rise_ratio")
    if s_chg is None and s_rise is None:
        return 0.0
    score = 0.0
    if s_chg is not None and s_chg > 0.005:
        score += min((s_chg - 0.005) / 0.025, 1.0)
    if s_rise is not None and s_rise > 0.5:
        score += min((s_rise - 0.5) / 0.2, 1.0) * 0.5
    return round(score, 3)


def passes_sector_resonance(stock_data: dict) -> bool:
    """
    板块共振硬过滤: 板块涨幅 + 上涨家数占比 都达标才放行
    没有板块数据 (sector_2 为空 / 当日无板块行情) 直接淘汰, 不放过孤雁
    """
    s_chg = stock_data.get("sector_change_pct")
    s_rise = stock_data.get("sector_rise_ratio")
    if s_chg is None or s_rise is None:
        return False
    return s_chg >= SECTOR_MIN_CHANGE_PCT and s_rise >= SECTOR_MIN_RISE_RATIO


def filter_dragon_candidates(stocks_today: List[dict],
                             min_change: float = 0.05,
                             max_price: float = 30,
                             mcap_range: tuple = (30e8, 500e8),
                             min_volume_ratio: float = 2.0,
                             require_sector_resonance: bool = True,
                             max_change: float = 0.095,
                             min_listed_days: int = 60) -> List[dict]:
    """
    应用 v1 5 大筛选法则 + v2 硬规则补丁 + 板块共振硬过滤, 返回候选

    v1 5 法则 (老逻辑保留):
        1) 当日涨幅 > min_change
        2) 涨幅榜前 50
        3) 流通市值 mcap_range 区间
        4) 量比 > min_volume_ratio
        5) 排除 ST / 退市

    v2 硬规则补丁 (避免实战漏洞):
        6) 涨幅 < max_change   涨停板 / 一字板买不到, T+1 高开导致回测虚胖
        7) 上市天数 >= min_listed_days  排除次新股 (波动巨大 + 形态不可信)
        8) 板块共振 require_sector_resonance=True 时, 板块涨幅 / 上涨家数占比双达标

    输入: stocks_today = [{
        code, name, day_change_pct, price, volume_ratio, float_market_cap,
        # 可选, v2 用:
        listed_days, sector_change_pct, sector_rise_ratio,
    }, ...]
    """
    # 排序拿涨幅榜前 N 名
    sorted_today = sorted(stocks_today, key=lambda x: x.get("day_change_pct", 0), reverse=True)
    for i, s in enumerate(sorted_today, 1):
        s["rank_in_top"] = i

    candidates = []
    for s in sorted_today[:50]:    # 只看前 50 名
        chg = s.get("day_change_pct", 0)
        # v1 法则 1
        if chg < min_change:
            continue
        # v2 法则 6: 接近涨停的不收 (T+1 高开污染统计)
        if chg > max_change:
            continue
        if s.get("price", 999) > max_price:
            continue
        mcap = s.get("float_market_cap", 0)
        if mcap < mcap_range[0] or mcap > mcap_range[1]:
            continue
        if s.get("volume_ratio", 0) < min_volume_ratio:
            continue
        # v1 法则 5: 排除 ST / 退市
        name = s.get("name", "")
        if "ST" in name.upper() or "*" in name or "退" in name:
            continue
        # v2 法则 7: 排除次新股 (上市不足 N 个交易日)
        ld = s.get("listed_days")
        if ld is not None and ld < min_listed_days:
            continue
        # v2 法则 8: 板块共振硬过滤
        if require_sector_resonance and not passes_sector_resonance(s):
            continue
        # 算分 (v1 5 项 + v2 共振加分)
        s["dragon_score"] = calc_dragon_score(s)
        candidates.append(s)

    candidates.sort(key=lambda x: x.get("dragon_score", 0), reverse=True)
    return candidates


def _listed_days(hub, ts_code: str, asof: pd.Timestamp) -> int | None:
    basic = hub.stock_basic
    row = basic[basic["ts_code"] == ts_code]
    if row.empty:
        return None
    ld = row.iloc[0].get("list_date")
    if ld is None or pd.isna(ld):
        return None
    return int((asof - pd.Timestamp(ld)).days)


def run_dragon_scan(settings: dict, top: int = 15) -> dict:
    """用沪深300并集日频截面筛龙头候选。"""
    from src.alerts.store import append_alert
    from src.data.hub import DataHub
    from src.paths import OUTPUT_DIR

    hub = DataHub(settings)
    asof = pd.Timestamp(hub.daily["trade_date"].max())
    rows: list[dict] = []
    for code, bars in hub.bars_items():
        hist = bars[bars.index <= asof]
        if len(hist) < 61:
            continue
        last = hist.iloc[-1]
        prev = hist.iloc[-2]
        close = float(last["close"])
        pre = float(prev["close"])
        if pre <= 0:
            continue
        amt = hist["amount"].astype(float)
        vol_ratio = float(amt.iloc[-5:].mean() / (amt.iloc[-60:].mean() + 1e-9))
        circ = None
        if not hub.daily_basic.empty:
            db = hub.daily_basic[
                (hub.daily_basic["ts_code"] == code) & (hub.daily_basic["trade_date"] == asof)
            ]
            if db.empty:
                prior = hub.daily_basic[
                    (hub.daily_basic["ts_code"] == code) & (hub.daily_basic["trade_date"] <= asof)
                ]
                if not prior.empty:
                    db = prior.sort_values("trade_date").iloc[[-1]]
            if not db.empty and pd.notna(db.iloc[0].get("circ_mv")):
                circ = float(db.iloc[0]["circ_mv"]) * 10000.0  # 万元 -> 元
        name = hub.name_of(code)
        industry = hub.industry_of(code, asof) or ""
        rows.append({
            "code": code,
            "ts_code": code,
            "name": name,
            "industry": industry,
            "day_change_pct": close / pre - 1.0,
            "price": close,
            "volume_ratio": vol_ratio,
            "float_market_cap": circ or 0.0,
            "listed_days": _listed_days(hub, code, asof),
        })

    # 申万一级等权当日涨跌与上涨家数
    by_ind: dict[str, list[float]] = {}
    for r in rows:
        ind = r.get("industry") or ""
        if not ind:
            continue
        by_ind.setdefault(ind, []).append(r["day_change_pct"])
    ind_stats = {}
    for ind, chgs in by_ind.items():
        n = len(chgs)
        rise = sum(1 for x in chgs if x > 0)
        ind_stats[ind] = {
            "sector_change_pct": float(sum(chgs) / n),
            "sector_rise_ratio": rise / n if n else 0.0,
        }
    for r in rows:
        st = ind_stats.get(r.get("industry") or "", {})
        r["sector_change_pct"] = st.get("sector_change_pct")
        r["sector_rise_ratio"] = st.get("sector_rise_ratio")

    cand = filter_dragon_candidates(rows, require_sector_resonance=True)
    preview = []
    for c in cand[:top]:
        preview.append({
            "ts_code": c["ts_code"],
            "name": c["name"],
            "industry": c.get("industry"),
            "pct": round(c["day_change_pct"] * 100, 2),
            "vol_ratio": round(c["volume_ratio"], 2),
            "score": c.get("dragon_score"),
            "mcap_yi": round(c["float_market_cap"] / 1e8, 1),
        })
    out_dir = OUTPUT_DIR / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(preview)
    path = out_dir / "dragon_latest.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")
    if preview:
        append_alert(
            "INFO",
            "龙头候选",
            f"{asof.date()} 命中 {len(cand)} 只，Top {preview[0]['ts_code']} {preview[0]['name']}。"
            "研究名单，不晋升运行信号。",
            source="dragon",
        )
    return {
        "ok": True,
        "asof": str(asof.date()),
        "hits": len(cand),
        "preview": preview,
        "file": "research/dragon_latest.csv",
        "note": "日频回放，非 9:35 日内；研究工具，不改账本。",
    }


