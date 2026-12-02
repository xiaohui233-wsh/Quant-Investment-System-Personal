# -*- coding: utf-8 -*-
"""拉 VIX 快照并写入 outputs/alerts/。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.morning.fear_index import run_fear_snapshot


def main() -> None:
    payload = run_fear_snapshot(load_settings())
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
