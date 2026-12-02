# -*- coding: utf-8 -*-
"""
miniQMT 只读 + dry-run：对照最新建议单打印拟下单参数，不向交易所发单。
"""
from __future__ import annotations

from src.config import load_settings
from src.suggestions.store import list_suggestions


def qmt_dryrun(settings: dict | None = None) -> dict:
    settings = settings or load_settings()
    xt_ok = False
    xt_msg = ""
    try:
        import xtquant  # noqa: F401

        xt_ok = True
        xt_msg = "柜台试算组件可用"
    except ImportError:
        xt_msg = "柜台试算组件未安装"

    items = list_suggestions(3)
    latest = items[0] if items else None
    lines = []
    if latest:
        lines.append(
            f"试算 {latest.get('action')} {latest.get('ts_code')} "
            f"{latest.get('shares', 0)} 股 @ 参考价 {latest.get('price', '—')}"
        )
    else:
        lines.append("无最新建议单，仅检查组件连通")

    return {
        "ok": True,
        "xtquant": xt_ok,
        "xtquant_message": xt_msg,
        "qmt_send_disabled": True,
        "suggestion": latest,
        "dry_run_lines": lines,
        "note": "本仓库禁止向交易所发单；此处只做拟下单预览",
    }
