# -*- coding: utf-8 -*-
"""根据 ADX 输出单票趋势/震荡快照（JSON），数据仅走 DataHub。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.tools.regime import regime_snapshot


def main() -> None:
    parser = argparse.ArgumentParser(description="ADX 趋势/震荡判定（JSON）")
    parser.add_argument("ts_code", help="标的代码，如 510300.SH")
    parser.add_argument("--period", type=int, default=None, help="ADX 周期，默认 settings.timing.adx_period")
    parser.add_argument("--trend-th", type=float, default=None, help="趋势阈值，默认 settings.timing.adx_trend_th")
    parser.add_argument("--range-th", type=float, default=15.0, help="震荡上界（灰区下界），默认 15")
    args = parser.parse_args()

    settings = load_settings()
    out = regime_snapshot(
        settings,
        args.ts_code.strip(),
        adx_period=args.period,
        trend_th=args.trend_th,
        range_th=args.range_th,
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if "error" in out:
        sys.exit(1)


if __name__ == "__main__":
    main()
