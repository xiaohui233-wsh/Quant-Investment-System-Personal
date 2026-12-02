# -*- coding: utf-8 -*-
"""申万一级板块轮动扫描。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_settings
from src.select.rotation import run_rotation_scan


def main() -> None:
    out = run_rotation_scan(load_settings())
    print(json.dumps({
        "ok": out.get("ok"),
        "asof": out.get("asof"),
        "top": (out.get("preview") or [])[:5],
        "file": out.get("file"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
