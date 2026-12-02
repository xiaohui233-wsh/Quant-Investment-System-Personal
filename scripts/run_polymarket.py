# -*- coding: utf-8 -*-
"""Polymarket 快照（研究工具）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.intel.polymarket import run_polymarket_snapshot


def main() -> None:
    payload = run_polymarket_snapshot(load_settings())
    print(json.dumps({
        "ok": payload.get("ok"),
        "total_markets": payload.get("total_markets"),
        "signals": len(payload.get("smart_money_signals") or []),
        "file": payload.get("file"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
