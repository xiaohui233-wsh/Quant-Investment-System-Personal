# -*- coding: utf-8 -*-
"""生成晨会 Markdown。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import argparse

from src.config import load_settings
from src.morning.brief import build_morning_markdown


def main() -> None:
    parser = argparse.ArgumentParser(description="生成晨会 Markdown")
    parser.add_argument("--refresh-intel", action="store_true", help="先拉利率、日历、增减持与回购、到期政策格、VIX/QVIX/预测市场再写简报")
    args = parser.parse_args()
    settings = load_settings()
    text, path = build_morning_markdown(settings, refresh_intel=args.refresh_intel)
    print(text)
    print(f"\n已写入: {path}")


if __name__ == "__main__":
    main()
