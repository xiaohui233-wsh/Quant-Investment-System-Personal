# -*- coding: utf-8 -*-
"""
配置仓 ETF 筛选：先近一年粗筛，再按需拉全历史。

不改账本仓位。网格/趋势判定仍走 scripts/screen_etf.py。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.db.config import load_env
from src.etf.alloc import full_hold_stats, screen_alloc
from src.paths import OUTPUT_DIR

VIEW = [
    "ts_code", "name", "sleeve", "index_key", "keep", "gate_reason",
    "ter", "amount_yi", "vol", "ann_ret", "max_dd", "list_years", "src",
]


def _pct(s: pd.Series) -> pd.Series:
    return s.map(lambda x: f"{x*100:.2f}%" if pd.notna(x) else "")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pull", action="store_true", help="给入选品种补齐全历史")
    args = parser.parse_args()

    load_env()
    settings = load_settings()
    ranked, keepers = screen_alloc(settings, pull=args.pull)
    if ranked.empty:
        print("无名录或探针为空")
        return

    out_dir = OUTPUT_DIR / "screen"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = out_dir / "etf_alloc.csv"
    ranked.to_csv(csv, index=False, encoding="utf-8-sig")

    pd.set_option("display.width", 220, "display.max_columns", 30, "display.unicode.east_asian_width", True)
    ranked = ranked.sort_values(["keep", "sleeve", "amount_yi"], ascending=[False, True, False])
    view = ranked[[c for c in VIEW if c in ranked.columns]].copy()
    for col in ("ter", "vol", "ann_ret", "max_dd"):
        if col in view.columns:
            view[col] = _pct(view[col])
    view["amount_yi"] = view["amount_yi"].map(lambda x: f"{x:.1f}" if pd.notna(x) else "")

    print("\n【入选】同一指数只留费率最低且过流动性门槛的一只")
    kept = view[view["keep"]]
    print(kept.to_string(index=False) if not kept.empty else "无")

    print("\n【探针未入选】")
    rest = view[~view["keep"]]
    print(rest.to_string(index=False) if not rest.empty else "无")
    print(f"\n明细：{csv}")

    if args.pull and keepers:
        hub = DataHub(settings, codes=keepers)
        full = full_hold_stats(hub, keepers)
        if not full.empty:
            full_csv = out_dir / "etf_alloc_full.csv"
            full.to_csv(full_csv, index=False, encoding="utf-8-sig")
            show = full.copy()
            for col in ("ann_ret", "vol", "max_dd"):
                show[col] = _pct(show[col])
            print("\n【入选品种完整前复权区间】管理费已在净值里")
            print(show.to_string(index=False))
            print(f"全历史明细：{full_csv}")
            print("分红与 MA60 对比：python scripts/compare_etf_hold.py --codes " + " ".join(keepers))


if __name__ == "__main__":
    main()
