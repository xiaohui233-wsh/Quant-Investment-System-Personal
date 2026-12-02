# -*- coding: utf-8 -*-
"""团队工作流：终点建议单，不发单。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.workflow.team import run_team_workflow


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("ts_code", help="如 600519.SH")
    p.add_argument("--side", default="buy")
    p.add_argument("--amount", type=float, default=None)
    p.add_argument("--price", type=float, default=None)
    args = p.parse_args()
    out = run_team_workflow(args.ts_code, side=args.side, amount=args.amount, price=args.price)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
