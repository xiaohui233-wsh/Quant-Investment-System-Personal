# -*- coding: utf-8 -*-
"""Walk-Forward 过拟合检测（默认双均线）。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.review.walk_forward import STRATEGIES, run_walk_forward


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--code", default=None)
    p.add_argument("--strategy", default="double_ma", choices=list(STRATEGIES))
    p.add_argument("--train", type=int, default=None)
    p.add_argument("--test", type=int, default=None)
    args = p.parse_args()
    out = run_walk_forward(
        code=args.code, strategy=args.strategy,
        train_window=args.train, test_window=args.test,
    )
    print(out["summary"])
    print("窗口明细", out.get("file"))
    print(json.dumps({
        "ts_code": out["ts_code"],
        "n_windows": out["n_windows"],
        "is_oos_ratio": out["is_oos_ratio"],
        "overfit_score": out["overfit_score"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
