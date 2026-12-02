# -*- coding: utf-8 -*-
"""策略生命周期评估：阶段写 JSON，资金建议只进提醒流。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.review.lifecycle import run_lifecycle


def main() -> None:
    print(json.dumps(run_lifecycle(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
