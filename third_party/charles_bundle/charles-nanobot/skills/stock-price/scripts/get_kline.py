#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
日 K 线获取（本仓库版）：从 xiaohui_trade 主库读取，不接 MiniQMT/xtquant。
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# charles-nanobot/skills/stock-price/scripts -> 项目根 ..../.. (6 层)
ROOT = Path(__file__).resolve().parents[6]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from src.charles.kline import fetch_daily_kline


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "请提供股票代码，如 600519.SH"}, ensure_ascii=False))
        sys.exit(1)

    stock_code = sys.argv[1]
    period = sys.argv[2] if len(sys.argv) > 2 else "1d"
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 100

    if period != "1d":
        print(
            json.dumps(
                {
                    "error": f"本仓库仅支持日 K（1d），不支持 {period}（无日内/逐笔）",
                    "hint": "请使用 1d，或联网搜索查看盘中价",
                },
                ensure_ascii=False,
            )
        )
        sys.exit(1)

    os.environ.setdefault("PYTHONUTF8", "1")
    result = fetch_daily_kline(stock_code, count=count)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("error"):
        sys.exit(1)


if __name__ == "__main__":
    main()
