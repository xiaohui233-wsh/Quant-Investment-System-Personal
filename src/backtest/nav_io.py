# -*- coding: utf-8 -*-
"""回测产物 nav.csv 统一写出：附带基准列（买入持有或指数），供网页净值图对比。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def write_nav_csv(
    out_dir: Path,
    nav_df: pd.DataFrame,
    *,
    bench: pd.Series | None = None,
    bench_label: str | None = None,
) -> None:
    """写 nav.csv。

    bench 为基准原始值序列（按日期索引，如收盘价或指数收盘），落成一列供网页归一化对比；
    bench_label 为基准显示名（指数类传入，买入持有类留空由前端默认）。
    """
    df = nav_df.copy()
    has_bench = bench is not None and len(bench) >= 2
    if has_bench:
        df["bench"] = pd.to_datetime(df["date"]).map(bench)
    df.to_csv(out_dir / "nav.csv", index=False, encoding="utf-8-sig")
    label_path = out_dir / "bench_label.txt"
    if has_bench and bench_label:
        label_path.write_text(bench_label, encoding="utf-8")
    elif label_path.is_file():
        label_path.unlink()
