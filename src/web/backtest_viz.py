# -*- coding: utf-8 -*-
"""回测 nav.csv 读取，供网页 Plotly 曲线。只读产物文件，不加载 DataHub。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.paths import OUTPUT_DIR


def _safe_rel(rel: str) -> Path:
    rel = rel.replace("\\", "/").strip("/")
    if ".." in rel or not rel:
        raise ValueError("非法路径")
    base = (OUTPUT_DIR / rel).resolve()
    if not str(base).startswith(str(OUTPUT_DIR.resolve())):
        raise ValueError("非法路径")
    return base


def load_nav_series(output_rel: str) -> dict:
    """output_rel 为 outputs 下目录，如 technique/rsi/XAUUSD.SPOT/20190101_latest。"""
    folder = _safe_rel(output_rel)
    nav_path = folder / "nav.csv"
    if not nav_path.is_file():
        return {"ok": False, "message": f"该次回测没有净值文件：{output_rel}"}
    df = pd.read_csv(nav_path, encoding="utf-8-sig")
    if "date" not in df.columns or "nav" not in df.columns:
        return {"ok": False, "message": "nav.csv 列不完整"}
    df = df.dropna(subset=["date", "nav"])
    if df.empty:
        return {"ok": False, "message": "nav.csv 无有效行"}
    points = [
        {"date": str(r["date"])[:10], "nav": float(r["nav"])}
        for _, r in df.iterrows()
    ]
    nav0 = points[0]["nav"] if points else 1.0
    for p in points:
        p["nav_norm"] = round(p["nav"] / nav0, 6) if nav0 else p["nav"]
    # 若 nav.csv 存了 bench（收盘价），归一化后作为买入持有基准线
    bench_points: list[dict] = []
    bench_label = ""
    if "bench" in df.columns:
        bdf = df.dropna(subset=["bench"])
        if len(bdf) >= 2:
            b0 = float(bdf["bench"].iloc[0])
            bench_points = [
                {
                    "date": str(r["date"])[:10],
                    "nav_norm": round(float(r["bench"]) / b0, 6) if b0 else float(r["bench"]),
                }
                for _, r in bdf.iterrows()
            ]
            bench_label = "买入持有"
            label_file = folder / "bench_label.txt"
            if label_file.is_file():
                bench_label = label_file.read_text(encoding="utf-8").strip() or "买入持有"
    return {
        "ok": True,
        "output_rel": output_rel,
        "points": points,
        "bench_points": bench_points,
        "bench_label": bench_label,
        "start": points[0]["date"] if points else "",
        "end": points[-1]["date"] if points else "",
    }
