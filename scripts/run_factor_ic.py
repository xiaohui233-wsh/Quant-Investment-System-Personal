# -*- coding: utf-8 -*-
"""技术因子截面 IC/IR 报告；可选单票时序 RankIC 诊断。只研究，不回测。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.factors.tech_ic import rank_ic_single_stock, run_ic_report
from src.paths import OUTPUT_DIR


def main() -> None:
    parser = argparse.ArgumentParser(description="技术因子 IC 报告")
    parser.add_argument("--start", default=None, help="IC 统计起始日 YYYY-MM-DD")
    parser.add_argument("--end", default=None, help="IC 统计结束日")
    parser.add_argument("--code", default=None, help="单票时序 RankIC 诊断")
    parser.add_argument("--horizon", type=int, default=1, help="--code 模式前瞻天数")
    args = parser.parse_args()

    settings = load_settings()
    hub = DataHub(settings)
    out_dir = OUTPUT_DIR / "factors"
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.code:
        end = args.end or str(hub.daily["trade_date"].max().date())
        start = args.start or "2023-01-01"
        diag = rank_ic_single_stock(
            hub, args.code, start=start, end=end, horizon=args.horizon,
        )
        path = out_dir / f"rankic_{args.code.replace('.', '_')}.csv"
        diag.to_csv(path, index=False, encoding="utf-8-sig")
        print(f"单票 RankIC: {args.code} | 有效因子 {len(diag)} | 已保存 {path}")
        if not diag.empty:
            print(diag.head(15).to_string(index=False))
        return

    summary, daily = run_ic_report(hub, settings, start=args.start, end=args.end)
    sum_path = out_dir / "ic_summary.csv"
    daily_path = out_dir / "ic_daily.csv"
    top_path = out_dir / "top_names.csv"

    summary.to_csv(sum_path, index=False, encoding="utf-8-sig")
    if not daily.empty:
        daily.to_csv(daily_path, index=False, encoding="utf-8-sig")

    asof = pd.Timestamp(hub.daily["trade_date"].max())
    from src.factors.tech_ic import score_tech_universe

    tops = score_tech_universe(hub, asof, settings, ic_summary=summary)
    tops.to_csv(top_path, index=False, encoding="utf-8-sig")

    print(f"IC 报告基准日 {asof.date()} | 因子数 {len(summary)}")
    print(f"汇总: {sum_path}")
    if not daily.empty:
        print(f"逐日 IC: {daily_path}")
    print(f"当日 Top 清单: {top_path}")
    if not summary.empty:
        h20 = summary[summary["horizon"] == int(settings.get("tech_factors", {}).get("score_horizon", 20))]
        view = h20.sort_values("icir", ascending=False).head(12)
        print(view.to_string(index=False))


if __name__ == "__main__":
    main()
