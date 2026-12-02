# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.grid_compare import run_grid_compare
from src.config import load_settings


def main() -> None:
    p = argparse.ArgumentParser(description="经典/中枢/ATR 网格对照")
    p.add_argument("--code", default=None)
    args = p.parse_args()
    out = run_grid_compare(load_settings(), code=args.code, write=True)
    print(out.get("file", ""))
    for row in out.get("rows") or []:
        print(row)


if __name__ == "__main__":
    main()
