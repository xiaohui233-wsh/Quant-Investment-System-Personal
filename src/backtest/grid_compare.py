# -*- coding: utf-8 -*-
"""ATR 网格交易、经典等距网格、中枢网格 同区间对照。"""
from __future__ import annotations

import pandas as pd

from src.backtest.classic_grid_backtest import run_classic_grid_backtest
from src.backtest.grid_backtest import run_grid_backtest
from src.backtest.pivot_grid_backtest import run_pivot_grid_backtest
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR, artifact_dir


def run_grid_compare(
    settings: dict | None = None,
    code: str | None = None,
    write: bool = True,
) -> dict:
    settings = settings or load_settings()
    gr = settings.get("grid_research") or {}
    code = (code or gr.get("compare_code") or settings["technique"]["code"]).strip()
    hub = DataHub(settings, codes=[code])
    rows = []
    classic = run_classic_grid_backtest(settings, hub=hub, code=code, write=False)
    rows.append({"kind": "classic", **{k: classic[k] for k in classic if not str(k).startswith("_")}})
    pivot = run_pivot_grid_backtest(settings, hub=hub, code=code, write=False)
    rows.append({"kind": "pivot", **{k: pivot[k] for k in pivot if not str(k).startswith("_")}})
    atr_note = "跳过（未配置可回测网格标的）"
    try:
        atr = run_grid_backtest(settings, hub=hub, code=code, write=False)
        rows.append({"kind": "atr_grid", **{k: atr[k] for k in atr if not str(k).startswith("_")}})
        atr_note = "已跑"
    except RuntimeError as e:
        rows.append({"kind": "atr_grid", "error": str(e)[:120]})

    df = pd.DataFrame(rows)
    bt = settings["backtest"]
    out_dir = artifact_dir("grid_compare", code, start=bt["start_date"], end=bt.get("end_date"))
    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        df.to_csv(out_dir / "compare.csv", index=False, encoding="utf-8-sig")
        (out_dir / "summary.txt").write_text(
            f"策略：三件套网格对照\n标的：{code}\n"
            f"回测区间：{bt['start_date']} 至 {bt.get('end_date') or '最新'}\n"
            f"atr_note：{atr_note}\n",
            encoding="utf-8",
        )
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix() if write else ""
    return {
        "ok": True,
        "ts_code": code,
        "rows": df.fillna("").astype(str).to_dict(orient="records"),
        "file": f"{rel}/compare.csv" if rel else "",
        "output_rel": rel,
        "atr_note": atr_note,
    }
