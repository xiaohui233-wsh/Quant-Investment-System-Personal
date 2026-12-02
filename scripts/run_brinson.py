# -*- coding: utf-8 -*-
"""账本 vs 沪深300 的 Brinson 归因。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.review.brinson import run_brinson_from_ledger


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--lookback", type=int, default=None, help="交易日窗口，默认 settings.review.brinson_lookback")
    args = p.parse_args()
    out = run_brinson_from_ledger(lookback=args.lookback)
    print(json.dumps({k: v for k, v in out.items() if k != "by_industry"}, ensure_ascii=False, indent=2))
    if out.get("ok", True) and out.get("file"):
        print("行业明细见", out.get("file"))
    sys.exit(0 if out.get("ok", True) else 1)


if __name__ == "__main__":
    main()
