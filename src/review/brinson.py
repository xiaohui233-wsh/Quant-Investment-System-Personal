# -*- coding: utf-8 -*-
"""
Brinson-Hood-Beebower 归因。

Brinson 归因引擎；组合侧用 ledger 持仓，基准用沪深 300 成分 + 申万一级。
研究工具，不改仓。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.review.ledger_nav import load_fills, replay_holdings


@dataclass
class BrinsonResult:
    portfolio_return: float
    benchmark_return: float
    excess_return: float
    allocation_effect: float
    selection_effect: float
    interaction_effect: float
    by_industry: pd.DataFrame

    def __str__(self):
        ex = self.excess_return
        return (
            f"组合收益 {self.portfolio_return:>+.2%}  "
            f"基准收益 {self.benchmark_return:>+.2%}  "
            f"超额 {self.excess_return:>+.2%}\n"
            f"  配置效应 {self.allocation_effect:>+.4%}  "
            f"({self.allocation_effect / ex * 100 if ex else 0:>+.0f}%)\n"
            f"  选股效应 {self.selection_effect:>+.4%}  "
            f"({self.selection_effect / ex * 100 if ex else 0:>+.0f}%)\n"
            f"  交互效应 {self.interaction_effect:>+.4%}  "
            f"({self.interaction_effect / ex * 100 if ex else 0:>+.0f}%)"
        )


def brinson_attribution(
    portfolio_weights: Dict[str, float],
    benchmark_weights: Dict[str, float],
    portfolio_returns: Dict[str, float],
    benchmark_returns: Dict[str, float],
) -> BrinsonResult:
    """经典 BHB 三因子：AE=(Wp-Wb)*Rb，SE=Wb*(Rp-Rb)，IE=(Wp-Wb)*(Rp-Rb)。"""
    industries = sorted(set(portfolio_weights) | set(benchmark_weights))
    rows = []
    total_ae = total_se = total_ie = 0.0
    for ind in industries:
        wp = portfolio_weights.get(ind, 0)
        wb = benchmark_weights.get(ind, 0)
        rp = portfolio_returns.get(ind, 0)
        rb = benchmark_returns.get(ind, 0)
        ae = (wp - wb) * rb
        se = wb * (rp - rb)
        ie = (wp - wb) * (rp - rb)
        total_ae += ae
        total_se += se
        total_ie += ie
        rows.append({
            "industry": ind,
            "Wp": round(wp, 4),
            "Wb": round(wb, 4),
            "Rp": round(rp, 4),
            "Rb": round(rb, 4),
            "allocation": round(ae, 6),
            "selection": round(se, 6),
            "interaction": round(ie, 6),
            "total": round(ae + se + ie, 6),
        })
    by_industry = pd.DataFrame(rows).sort_values("total", ascending=False)
    rp_total = sum(portfolio_weights[i] * portfolio_returns.get(i, 0) for i in portfolio_weights)
    rb_total = sum(benchmark_weights[i] * benchmark_returns.get(i, 0) for i in benchmark_weights)
    return BrinsonResult(
        portfolio_return=rp_total,
        benchmark_return=rb_total,
        excess_return=rp_total - rb_total,
        allocation_effect=total_ae,
        selection_effect=total_se,
        interaction_effect=total_ie,
        by_industry=by_industry,
    )


def _close_on(hub: DataHub, code: str, day: pd.Timestamp) -> float | None:
    if not hub.has_bars(code):
        return None
    px = hub.bars(code)["close"]
    hist = px[px.index <= day]
    if hist.empty:
        return None
    return float(hist.iloc[-1])


def _industry(hub: DataHub, code: str, asof: pd.Timestamp) -> str:
    name = hub.industry_of(code, asof)
    if name:
        return str(name)
    return "ETF" if code.endswith((".SH", ".SZ")) and code[:2] in ("51", "15", "56") else "其他"


def _period_ret(hub: DataHub, code: str, start: pd.Timestamp, end: pd.Timestamp) -> float | None:
    p0 = _close_on(hub, code, start)
    p1 = _close_on(hub, code, end)
    if p0 is None or p1 is None or p0 <= 0:
        return None
    return p1 / p0 - 1.0


def _index_weights(hub: DataHub, asof: pd.Timestamp) -> dict[str, float]:
    w = hub.index_weight[hub.index_weight["index_code"] == hub.index_code]
    w = w[w["trade_date"] <= asof]
    if w.empty:
        raise RuntimeError(f"{hub.index_code} 在 {asof.date()} 之前无成分权重")
    last = w["trade_date"].max()
    snap = w[w["trade_date"] == last][["con_code", "weight"]].copy()
    snap["weight"] = pd.to_numeric(snap["weight"], errors="coerce").fillna(0.0)
    total = float(snap["weight"].sum())
    if total <= 0:
        n = len(snap)
        return {str(r.con_code): 1.0 / n for r in snap.itertuples()}
    return {str(r.con_code): float(r.weight) / total for r in snap.itertuples()}


def run_brinson_from_ledger(
    settings: dict | None = None,
    lookback: int | None = None,
    write: bool = True,
) -> dict:
    settings = settings or load_settings()
    lookback = int(lookback or (settings.get("review") or {}).get("brinson_lookback", 20))
    fills_path = LEDGER_DIR / "fills.csv"
    if not fills_path.is_file():
        return {
            "ok": False,
            "message": "尚无成交记录，请先在实盘页入账后再试",
        }
    fills = load_fills(fills_path)
    init_cash = float(settings["account"]["init_cash"])
    codes = fills["ts_code"].unique().tolist()
    hub = DataHub(settings, codes=None)
    last_bar = max(hub.bars(c).index.max() for c in codes if hub.has_bars(c))
    days = hub.trading_days(str(fills["fill_date"].min().date()), str(pd.Timestamp(last_bar).date()))
    need = lookback + 1
    if len(days) < 2:
        return {
            "ok": False,
            "message": f"账本覆盖交易日仅 {len(days)} 天，Brinson 至少需要 2 天",
            "trading_days": len(days),
            "requested_lookback": lookback,
        }
    effective = min(lookback, len(days) - 1)
    if len(days) < need:
        note_short = (
            f"账本仅 {len(days)} 个交易日，已自动将 lookback 从 {lookback} 缩至 {effective}"
        )
    else:
        note_short = None
    start, end = days[-effective - 1], days[-1]
    cash, holdings = replay_holdings(fills, start, init_cash)
    if not holdings:
        raise RuntimeError(f"{start.date()} 持仓为空，无法归因")

    mv: dict[str, float] = {}
    for code, shares in holdings.items():
        px = _close_on(hub, code, start)
        if px is None:
            continue
        mv[code] = shares * px
    nav = cash + sum(mv.values())
    if nav <= 0:
        raise RuntimeError("期初净值为非正")

    stock_w: dict[str, float] = {}
    stock_r: dict[str, float] = {}
    for c, v in mv.items():
        r = _period_ret(hub, c, start, end)
        if r is None:
            continue
        stock_w[c] = v / nav
        stock_r[c] = r

    pf_w: dict[str, float] = {}
    pf_r_num: dict[str, float] = {}
    for c, w in stock_w.items():
        ind = _industry(hub, c, start)
        pf_w[ind] = pf_w.get(ind, 0.0) + w
        pf_r_num[ind] = pf_r_num.get(ind, 0.0) + w * stock_r[c]
    cash_w = max(cash / nav, 0.0)
    if cash_w > 1e-8:
        pf_w["现金"] = pf_w.get("现金", 0.0) + cash_w
        pf_r_num["现金"] = pf_r_num.get("现金", 0.0)
    pf_ret = {ind: (pf_r_num[ind] / pf_w[ind] if pf_w[ind] else 0.0) for ind in pf_w}

    bw_raw = _index_weights(hub, start)
    bm_w: dict[str, float] = {}
    bm_r_num: dict[str, float] = {}
    for c, w in bw_raw.items():
        r = _period_ret(hub, c, start, end)
        if r is None:
            continue
        ind = _industry(hub, c, start)
        bm_w[ind] = bm_w.get(ind, 0.0) + w
        bm_r_num[ind] = bm_r_num.get(ind, 0.0) + w * r
    bm_sum = sum(bm_w.values())
    if bm_sum <= 0:
        raise RuntimeError("基准区间内无有效成分收益")
    bm_ret = {ind: (bm_r_num[ind] / bm_w[ind] if bm_w[ind] else 0.0) for ind in bm_w}
    bm_w = {k: v / bm_sum for k, v in bm_w.items()}

    result = brinson_attribution(pf_w, bm_w, pf_ret, bm_ret)
    by = result.by_industry
    out = {
        "ok": True,
        "start": str(start.date()),
        "end": str(end.date()),
        "lookback": effective,
        "requested_lookback": lookback,
        "benchmark": hub.index_code,
        "portfolio_return": result.portfolio_return,
        "benchmark_return": result.benchmark_return,
        "excess_return": result.excess_return,
        "allocation_effect": result.allocation_effect,
        "selection_effect": result.selection_effect,
        "interaction_effect": result.interaction_effect,
        "by_industry": by.fillna("").astype(object).to_dict(orient="records") if not by.empty else [],
        "holdings": [
            {"ts_code": c, "shares": s, "industry": _industry(hub, c, start)}
            for c, s in holdings.items()
        ],
        "note": (
            (note_short + "。" if note_short else "")
            + "期初权重 × 区间收益；现金记为行业「现金」、收益 0。仅提醒用，不改仓。"
        ),
    }
    if write:
        d = OUTPUT_DIR / "review" / "brinson"
        d.mkdir(parents=True, exist_ok=True)
        by.to_csv(d / "by_industry.csv", index=False, encoding="utf-8-sig")
        out["file"] = "review/brinson/by_industry.csv"
    return out
