# -*- coding: utf-8 -*-
"""技术因子合成 score 的月度调仓回测（研究工具，不改账本）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.backtest.select_backtest import run_select_backtest
from src.config import load_settings
from src.data.hub import DataHub
from src.factors.tech_ic import score_tech_universe
from src.paths import OUTPUT_DIR, artifact_dir


def _load_ic_summary() -> pd.DataFrame | None:
    path = OUTPUT_DIR / "factors" / "ic_summary.csv"
    if not path.exists():
        return None
    return pd.read_csv(path)


def main() -> None:
    settings = load_settings()
    hub = DataHub(settings)
    ic_summary = _load_ic_summary()

    def scorer(h, d, s):
        return score_tech_universe(h, d, s, ic_summary=ic_summary)

    bt = settings["backtest"]
    uni = str(settings["universe"]["index_code"])
    stats = run_select_backtest(
        settings,
        hub=hub,
        score_fn=scorer,
        out_dir=artifact_dir("select_tech", uni, start=bt["start_date"], end=bt.get("end_date")),
        summary_title="技术因子月度调仓",
    )
    print("=" * 50)
    print("技术因子选股回测完成")
    for k, v in stats.items():
        if k.startswith("_"):
            continue
        if isinstance(v, float):
            if "return" in k or "drawdown" in k:
                print(f"  {k}: {v:.4%}")
            else:
                print(f"  {k}: {v:,.4f}")
        else:
            print(f"  {k}: {v}")
    print(f"结果目录: {stats.get('_out_dir', '')}")


if __name__ == "__main__":
    main()
