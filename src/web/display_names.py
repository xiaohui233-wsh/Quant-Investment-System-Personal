# -*- coding: utf-8 -*-
"""页面与产物列表用的中文策略名。"""
from __future__ import annotations

import re
from pathlib import Path

from src.backtest.technique_backtest import STRATEGIES
from src.paths import backtest_range_label

OUTPUT_SEGMENT_ZH: dict[str, str] = {
    "trend_ma60": "MA60+ADX 趋势",
    "grid": "ATR 网格交易",
    "grid_classic": "经典等距网格",
    "grid_pivot": "中枢网格（箱体）",
    "grid_trend_link": "网格×趋势联动研究",
    "grid_compare": "三件套网格对照",
    "select": "基本面月度调仓",
    "select_tech": "技术因子月度调仓",
    "sleeves": "仓位回测",
}

_RANGE_TAG_RE = re.compile(r"^(\d{8})_(\d{8}|latest)$", re.I)
_STRAT_PREFIXES = (
    "经典等距网格",
    "中枢网格",
    "ATR 网格交易",
    "MA60+ADX 趋势",
    "基本面漏斗月度调仓",
    "技术因子月度调仓",
)

RESEARCH_KIND_ZH = {
    "dragon": "龙头战法",
    "rotation": "板块轮动",
}

BINDING_STRATEGY_ZH: dict[str, str] = {
    "hold": "配置仓·吃息持有",
    "grid": "ATR 网格（实盘）",
    "trend": "MA60+ADX 趋势",
    "ma_trend": "MA60+ADX 趋势",
    "ma60_adx": "MA60+ADX 趋势",
    "trend_ma60": "MA60+ADX 趋势",
    "classic_grid": "经典等距网格",
}

LEDGER_LEG_ZH: dict[str, str] = {
    "etf_core": "ETF 底仓",
    "etf_trend": "ETF 趋势腿",
    "select": "选股腿",
}

_ALIASES = {
    "ma60_adx": "trend",
    "ma_trend": "trend",
    "trend_ma60": "trend",
}


def canonicalize(strategy: str) -> str:
    key = (strategy or "").strip()
    return _ALIASES.get(key, key)


def strategy_label(strategy: str) -> str:
    key = canonicalize(strategy)
    if not key:
        return "—"
    if key in BINDING_STRATEGY_ZH:
        return BINDING_STRATEGY_ZH[key]
    info = STRATEGIES.get(key) or {}
    if info.get("name"):
        return str(info["name"])
    return key


def binding_strategy_label(strategy: str) -> str:
    return strategy_label(strategy)


def portfolio_mode_label(strategy: str, leg: str = "") -> str:
    key = (strategy or "").strip()
    if key:
        return binding_strategy_label(key)
    leg_key = (leg or "").strip()
    if leg_key.startswith("alloc_"):
        return BINDING_STRATEGY_ZH["hold"]
    if leg_key in LEDGER_LEG_ZH:
        return LEDGER_LEG_ZH[leg_key]
    if leg_key in BINDING_STRATEGY_ZH:
        return BINDING_STRATEGY_ZH[leg_key]
    return leg_key or "—"


def portfolio_status_hint(strategy: str) -> str:
    key = canonicalize(strategy)
    if key == "hold":
        return "观察与阈值提醒；不下自动买卖单"
    if key:
        return "生成次日买卖信号 · 到实盘入账"
    return "到实盘查看"


def technique_display_name(key: str) -> str:
    info = STRATEGIES.get(key) or {}
    return str(info.get("name") or key)


def compose_artifact_label(name: str, code: str, range_text: str) -> str:
    bits = [str(x).strip() for x in (name, code, range_text) if str(x).strip()]
    return " · ".join(bits)


def format_range_tag(tag: str) -> str:
    m = _RANGE_TAG_RE.fullmatch((tag or "").strip())
    if not m:
        return ""
    a, b = m.group(1), m.group(2)
    start = f"{a[:4]}-{a[4:6]}-{a[6:8]}"
    end = "最新" if b.lower() == "latest" else f"{b[:4]}-{b[4:6]}-{b[6:8]}"
    return f"{start} ~ {end}"


def _parts_from_rel(rel: str) -> tuple[str, str, str]:
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return "", "", ""
    root = parts[0]
    rest = parts[1:]
    rng = ""
    if rest and format_range_tag(rest[-1]):
        rng = format_range_tag(rest[-1])
        rest = rest[:-1]
    name = OUTPUT_SEGMENT_ZH.get(root, root)
    code = ""
    if root == "technique" or root.startswith("technique_"):
        if rest:
            key = rest[0]
            name = technique_display_name(key)
            code = rest[1] if len(rest) > 1 else ""
    elif root == "research":
        if rest:
            name = RESEARCH_KIND_ZH.get(rest[0], rest[0])
            code = rest[1] if len(rest) > 1 else ""
    else:
        code = rest[0] if rest else ""
    return name, code, rng


def _parts_from_summary(summary: Path) -> tuple[str, str, str]:
    try:
        text = summary.read_text(encoding="utf-8")
    except OSError:
        return "", "", ""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        for pref in _STRAT_PREFIXES:
            if s.startswith(pref):
                # 已是完整标题
                return s, "", ""
        break
    return "", "", ""


def label_from_output_rel(rel: str) -> str:
    name, code, rng = _parts_from_rel(rel)
    return compose_artifact_label(name, code, rng) or rel


def label_from_artifact(summary: Path, rel: str) -> str:
    title, _, _ = _parts_from_summary(summary)
    if title:
        return title
    return label_from_output_rel(rel)


def label_from_run(name: str, code: str, settings: dict) -> str:
    bt = settings.get("backtest") or {}
    rng = backtest_range_label(bt.get("start_date"), bt.get("end_date"))
    return compose_artifact_label(name, code, rng)
