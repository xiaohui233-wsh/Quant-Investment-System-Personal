# -*- coding: utf-8 -*-
"""主力识别 demo：仅模拟 tick。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.research.microstructure import run_microstructure_demo


def main() -> None:
    out = run_microstructure_demo()
    print(json.dumps({
        "ok": out.get("ok"),
        "n_samples": out.get("n_samples"),
        "train_acc": out.get("train_acc"),
        "test_acc": out.get("test_acc"),
        "file": out.get("file"),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
