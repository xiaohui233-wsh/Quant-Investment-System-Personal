# -*- coding: utf-8 -*-
"""申万一级毛利率 / 净利率截面（研究工具，不改仓）。"""
from __future__ import annotations

from statistics import mean, median

from src.config import load_settings
from src.db.connector import DbClient

# 每股取已公告最新报告期，再对齐到样本中最新的同一期末
_LATEST_SQL = """
SELECT f.ts_code, f.end_date, f.grossprofit_margin, f.netprofit_margin, sw.l1_name AS industry
FROM trade_stock_fina_indicator f
INNER JOIN (
  SELECT ts_code, MAX(end_date) AS end_date
  FROM trade_stock_fina_indicator
  WHERE ann_date <= CURDATE()
  GROUP BY ts_code
) e ON f.ts_code = e.ts_code AND f.end_date = e.end_date
INNER JOIN (
  SELECT ts_code, end_date, MAX(ann_date) AS ann_date
  FROM trade_stock_fina_indicator
  WHERE ann_date <= CURDATE()
  GROUP BY ts_code, end_date
) a ON f.ts_code = a.ts_code AND f.end_date = a.end_date AND f.ann_date = a.ann_date
INNER JOIN trade_sw_member sw ON sw.ts_code = f.ts_code AND sw.is_new = 1
"""


def _num(raw) -> float | None:
    if raw is None:
        return None
    val = float(raw)
    if val != val:
        return None
    return val


def _stat(vals: list[float]) -> tuple[float | None, float | None]:
    if not vals:
        return None, None
    return round(median(vals), 1), round(mean(vals), 1)


def industry_margin_table(settings: dict | None = None) -> dict:
    """库内财务 ∩ 申万在册，同一报告期的行业毛利/净利中位数与均值。"""
    cfg = settings or load_settings()
    with DbClient(cfg) as db:
        raw = db.query(_LATEST_SQL)
    if not raw:
        return {"ok": False, "message": "财务或申万行业表为空，请先全市场更新财务。", "rows": []}

    max_end = max(r["end_date"] for r in raw)
    rows = [r for r in raw if r["end_date"] == max_end]
    by_ind: dict[str, dict] = {}
    for r in rows:
        ind = str(r["industry"] or "").strip()
        if not ind:
            continue
        bucket = by_ind.setdefault(ind, {"n": 0, "gm": [], "nm": []})
        bucket["n"] += 1
        gm = _num(r["grossprofit_margin"])
        nm = _num(r["netprofit_margin"])
        if gm is not None:
            bucket["gm"].append(gm)
        if nm is not None:
            bucket["nm"].append(nm)

    out = []
    for ind, bucket in by_ind.items():
        gm_med, gm_avg = _stat(bucket["gm"])
        nm_med, nm_avg = _stat(bucket["nm"])
        out.append({
            "industry": ind,
            "n": int(bucket["n"]),
            "n_gm": len(bucket["gm"]),
            "n_nm": len(bucket["nm"]),
            "gm_median": gm_med,
            "gm_mean": gm_avg,
            "nm_median": nm_med,
            "nm_mean": nm_avg,
        })
    out.sort(key=lambda r: (r["gm_median"] is None, -(r["gm_median"] or 0.0), -(r["nm_median"] or 0.0)))
    end_s = max_end.isoformat() if hasattr(max_end, "isoformat") else str(max_end)
    return {
        "ok": True,
        "end_date": end_s,
        "n": len(rows),
        "note": (
            f"报告期 {end_s}，{len(rows)} 只（沪深300财务库 ∩ 申万在册）。"
            "看中位数；均值会被亏损股拉歪。银行通常无销售毛利率。"
        ),
        "rows": out,
    }
