# -*- coding: utf-8 -*-
"""项目路径常量。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / "config" / "settings.yaml"
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "outputs"
LEDGER_DIR = ROOT / "ledger"


def backtest_range_tag(start: str, end: str | None = None) -> str:
    """目录用区间标签，如 20190101_latest。"""
    end_s = (end or "").strip() or "latest"
    return f"{str(start).replace('-', '')}_{end_s.replace('-', '')}"


def backtest_range_label(start: str, end: str | None = None) -> str:
    """展示用区间，如 2018-01-01 ~ 最新。"""
    start_s = (start or "").strip()
    if not start_s:
        return ""
    end_s = (end or "").strip() or "最新"
    return f"{start_s} ~ {end_s}"


def artifact_dir(*parts: str, start: str, end: str | None = None) -> Path:
    """outputs/<策略层级>/<代码>/区间。parts 最后一项是标的代码（组合回测用指数代码）。"""
    return OUTPUT_DIR.joinpath(*parts) / backtest_range_tag(start, end)
