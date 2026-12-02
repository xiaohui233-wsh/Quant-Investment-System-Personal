# -*- coding: utf-8 -*-
"""
兼容启动：等价于 scripts/app.py。
推荐日常：python scripts/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE))

from app import main

if __name__ == "__main__":
    main()
