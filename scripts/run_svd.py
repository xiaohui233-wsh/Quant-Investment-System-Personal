# -*- coding: utf-8 -*-
"""SVD 隐因子与滚动市场状态。研究工具，不改仓位。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

from src.config import load_settings
from src.data.hub import DataHub
from src.factors.svd import (
    DEFAULT_POOL,
    build_return_matrix,
    compress_features,
    decompose,
    diagnose_regime,
    loadings_table,
    plot_factor_timeseries,
    plot_rolling,
    plot_scree,
    residual_table,
    rolling_concentration,
    trace_components,
)
from src.paths import OUTPUT_DIR
from src.review.commentary import generate_svd_comment


def _parse_codes(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_POOL)
    codes = [c.strip() for c in raw.replace("，", ",").split(",") if c.strip()]
    if len(codes) < 3:
        raise SystemExit("至少指定 3 只股票")
    return codes


def main() -> None:
    parser = argparse.ArgumentParser(description="SVD 隐因子与市场状态")
    parser.add_argument("--codes", default=None, help="逗号分隔代码，默认内置跨行业 15 只样本")
    parser.add_argument("--start", default="2023-01-01", help="起始日")
    parser.add_argument("--end", default=None, help="结束日，默认最新")
    parser.add_argument("--window", type=int, default=120, help="滚动窗口交易日")
    parser.add_argument("--step", type=int, default=20, help="滚动步长")
    parser.add_argument("--compress", action="store_true", help="对单票 52 因子做 SVD 压缩对照")
    parser.add_argument("--compress-code", default=None, help="压缩对照标的，默认样本第一只")
    parser.add_argument("--llm", action="store_true", help="调用大模型写评语，不改仓位")
    parser.add_argument("--out", default=None, help="输出目录，默认 outputs/svd")
    args = parser.parse_args()

    settings = load_settings()
    codes = _parse_codes(args.codes)
    hub_codes = list(codes)
    if args.compress:
        extra = args.compress_code or codes[0]
        if extra not in hub_codes:
            hub_codes.append(extra)
    hub = DataHub(settings, codes=hub_codes)
    out_dir = Path(args.out) if args.out else OUTPUT_DIR / "svd"
    out_dir.mkdir(parents=True, exist_ok=True)

    returns_df, stock_info = build_return_matrix(hub, codes, args.start, args.end)
    print(f"收益矩阵: {returns_df.shape[1]} 只 x {len(returns_df)} 日")
    print(f"区间: {returns_df.index[0].date()} ~ {returns_df.index[-1].date()}")

    u, sigma, vt, r_centered, explained, cumulative = decompose(returns_df)
    n80 = int(np.searchsorted(cumulative, 0.80) + 1)
    n90 = int(np.searchsorted(cumulative, 0.90) + 1)
    print(f"前3因子解释 {cumulative[min(2, len(cumulative) - 1)]:.1%}")
    print(f"累积方差 80% 需 {n80} 个因子，90% 需 {n90} 个")

    loadings = loadings_table(u, sigma, returns_df, stock_info)
    loadings.to_csv(out_dir / "loadings.csv", index=False, encoding="utf-8-sig")
    residuals = residual_table(u, sigma, vt, r_centered, returns_df, stock_info)
    residuals.to_csv(out_dir / "residuals.csv", index=False, encoding="utf-8-sig")

    plot_scree(explained, cumulative, out_dir / "scree.png")
    plot_factor_timeseries(vt, sigma, returns_df, out_dir / "factor_ts.png")

    roll_df = rolling_concentration(returns_df, window=args.window, step=args.step)
    roll_df.to_csv(out_dir / "rolling.csv", encoding="utf-8-sig")
    plot_rolling(roll_df, out_dir / "rolling.png")
    diagnosis = diagnose_regime(roll_df, returns_df.shape[1], len(returns_df))
    print(f"当前状态: {diagnosis['current_state']}  F1={diagnosis['current_f1_ratio']:.1%}")
    print(diagnosis["advice"])

    if args.llm:
        print("  正在生成 LLM 评语...")
        comment = generate_svd_comment(settings, diagnosis)
        (out_dir / "llm_comment.txt").write_text(comment, encoding="utf-8")
        print(comment)

    if args.compress:
        code = args.compress_code or codes[0]
        print(f"因子压缩对照: {code}")
        cmp_df, vt_feat, s_feat, feat_cols = compress_features(hub, code, args.start, args.end)
        cmp_df.to_csv(out_dir / "compress.csv", index=False, encoding="utf-8-sig")
        print(cmp_df.to_string(index=False))
        trace = trace_components(vt_feat, s_feat, feat_cols)
        trace.to_csv(out_dir / "pc_trace.csv", index=False, encoding="utf-8-sig")

    print(f"结果目录: {out_dir}")


if __name__ == "__main__":
    main()
