# -*- coding: utf-8 -*-
"""基本面财务筛选：绝对阈值漏斗 + 行业内打分制，输出达标清单，不回测。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.factors.course_screen import screen_industry_rank, screen_threshold
from src.paths import OUTPUT_DIR

VIEW_THRESHOLD = [
    "ts_code", "name", "industry", "end_date", "score",
    "roe", "netprofit_yoy", "grossprofit_margin", "debt_to_assets", "ocf_to_profit",
]
VIEW_INDUSTRY = VIEW_THRESHOLD + [
    "roe_score", "netprofit_yoy_score", "grossprofit_margin_score",
    "debt_to_assets_score", "ocf_to_profit_score",
]


def main() -> None:
    settings = load_settings()
    hub = DataHub(settings)
    # 交易日历含未来开市日，基准日封顶到行情表实际存在的最新交易日
    asof = pd.Timestamp(hub.daily["trade_date"].max())
    print(f"筛选基准日: {asof.date()}（财务按公告日对齐）")

    out_dir = OUTPUT_DIR / "screen"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    th = screen_threshold(hub, asof, settings)
    path = out_dir / "course_threshold.csv"
    th.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"筛选1达标 {len(th)} 只，已保存 {path}")
    cols = [c for c in VIEW_THRESHOLD if c in th.columns]
    print(th[cols].head(20).to_string(index=False))

    print("=" * 60)
    ind = screen_industry_rank(hub, asof, settings)
    path = out_dir / "course_industry.csv"
    ind.to_csv(path, index=False, encoding="utf-8-sig")
    print(f"筛选2达标 {len(ind)} 只，已保存 {path}")
    cols = [c for c in VIEW_INDUSTRY if c in ind.columns]
    pd.set_option("display.width", 200)
    print(ind[cols].head(20).to_string(index=False))


if __name__ == "__main__":
    main()
