# -*- coding: utf-8 -*-
"""龙头候选扫描（日频研究）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.select.dragon import run_dragon_scan


def main() -> None:
    out = run_dragon_scan(load_settings())
    print(json.dumps({
        "ok": out.get("ok"),
        "asof": out.get("asof"),
        "hits": out.get("hits"),
        "top": (out.get("preview") or [])[:5],
        "file": out.get("file"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
