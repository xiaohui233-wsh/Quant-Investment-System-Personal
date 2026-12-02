# -*- coding: utf-8 -*-
"""
申万一级板块轮动（研究工具）。

行业强度 MOM_21 / RS_60 / VOL_RATIO，改为用成分股等权（本库无板块指数表）。
只出候选与提醒，不晋升唯一运行规则。
"""
from __future__ import annotations

import pandas as pd

from src.alerts.store import append_alert
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR

PHASE_BONUS = {
    "accel_up": 3.0,
    "decel_down": 2.0,
    "decel_up": 0.5,
    "accel_down": -2.0,
    "neutral": 0.0,
}


def _zscore(s: pd.Series) -> pd.Series:
    std = s.std(ddof=0)
    if std == 0 or pd.isna(std):
        return s * 0.0
    return (s - s.mean()) / std


def _phase(mom: float, mom_prev: float) -> str:
    if pd.isna(mom) or pd.isna(mom_prev):
        return "neutral"
    if mom > 0 and mom >= mom_prev:
        return "accel_up"
    if mom > 0 and mom < mom_prev:
        return "decel_up"
    if mom < 0 and mom <= mom_prev:
        return "accel_down"
    if mom < 0 and mom > mom_prev:
        return "decel_down"
    return "neutral"


def run_rotation_scan(settings: dict, top: int = 10) -> dict:
    hub = DataHub(settings)
    asof = pd.Timestamp(hub.daily["trade_date"].max())
    days = hub.trading_days(str((asof - pd.Timedelta(days=180)).date()), str(asof.date()))
    if len(days) < 70:
        raise RuntimeError("交易日不足，无法算板块强度")
    days = days[-70:]
    bench = hub.index_close().reindex(days).dropna()
    if len(bench) < 62:
        raise RuntimeError("指数基准不足")

    rows = []
    for code, bars in hub.bars_items():
        hist = bars["close"].reindex(days).astype(float)
        amt = bars["amount"].reindex(days).astype(float) if "amount" in bars.columns else None
        if hist.dropna().shape[0] < 62:
            continue
        ind = hub.industry_of(code, asof)
        if not ind:
            continue
        rows.append({"ts_code": code, "industry": ind, "close": hist, "amount": amt})

    if not rows:
        raise RuntimeError("无带行业标签的日线")

    by_ind: dict[str, list] = {}
    for r in rows:
        by_ind.setdefault(r["industry"], []).append(r)

    recs = []
    b0, b21, b60 = float(bench.iloc[-1]), float(bench.iloc[-22]), float(bench.iloc[-61])
    bench_ret_60 = b0 / b60 - 1.0
    for ind, members in by_ind.items():
        if len(members) < 3:
            continue
        closes = pd.concat([m["close"] for m in members], axis=1)
        eq = closes.mean(axis=1).dropna()
        if len(eq) < 62:
            continue
        mom_21 = float(eq.iloc[-1] / eq.iloc[-22] - 1.0)
        mom_21_prev = float(eq.iloc[-6] / eq.iloc[-27] - 1.0) if len(eq) >= 27 else mom_21
        rs_60 = float(eq.iloc[-1] / eq.iloc[-61] - 1.0) - bench_ret_60
        vol_ratio = float("nan")
        amts = [m["amount"] for m in members if m["amount"] is not None]
        if amts:
            aeq = pd.concat(amts, axis=1).mean(axis=1)
            long_v = float(aeq.iloc[-60:].mean())
            rec_v = float(aeq.iloc[-5:].mean())
            vol_ratio = rec_v / long_v if long_v > 0 else float("nan")
        phase = _phase(mom_21, mom_21_prev)
        recs.append({
            "industry": ind,
            "n": len(members),
            "mom_21": mom_21,
            "rs_60": rs_60,
            "vol_ratio": vol_ratio,
            "phase": phase,
        })

    df = pd.DataFrame(recs)
    if df.empty:
        return {"ok": True, "asof": str(asof.date()), "preview": [], "hits": 0}
    df["z_mom"] = _zscore(df["mom_21"])
    df["z_rs"] = _zscore(df["rs_60"])
    df["z_vol"] = _zscore(df["vol_ratio"].fillna(df["vol_ratio"].median()))
    df["score"] = (df["z_mom"] + df["z_rs"] + df["z_vol"]) / 3.0
    df["phase_bonus"] = df["phase"].map(PHASE_BONUS).fillna(0.0)
    df["composite"] = df["score"] + df["phase_bonus"]
    df = df.sort_values("composite", ascending=False)
    preview = []
    for _, r in df.head(top).iterrows():
        preview.append({
            "industry": r["industry"],
            "n": int(r["n"]),
            "mom_21": round(float(r["mom_21"]) * 100, 2),
            "rs_60": round(float(r["rs_60"]) * 100, 2),
            "phase": r["phase"],
            "score": round(float(r["composite"]), 3),
        })
    out_dir = OUTPUT_DIR / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_dir / "rotation_latest.csv", index=False, encoding="utf-8-sig")
    if preview:
        append_alert(
            "INFO",
            "板块轮动",
            f"{asof.date()} Top {preview[0]['industry']}（{preview[0]['phase']}）。研究名单，不改仓。",
            source="rotation",
        )
    return {
        "ok": True,
        "asof": str(asof.date()),
        "hits": len(df),
        "preview": preview,
        "file": "research/rotation_latest.csv",
        "note": "申万一级行业成分等权合成；仅供研究参考。",
    }
