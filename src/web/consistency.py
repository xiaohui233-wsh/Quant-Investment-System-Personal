# -*- coding: utf-8 -*-
"""账本与行情一致性（提醒用，不拦操作）。"""
from __future__ import annotations

from src.live.state import get_live_page_state


def live_consistency_check(signal_date: str = "") -> dict:
    del signal_date  # 兼容旧调用签名
    state = get_live_page_state()
    issues: list[str] = []

    if not state.get("data_ready"):
        stale = state.get("stale_codes") or []
        if stale:
            issues.append(f"行情滞后标的: {', '.join(stale[:8])}")
        elif not (state.get("positions") or state.get("watch_rows")):
            pass
        else:
            issues.append("本地行情未覆盖最近交易日，可到系统页更新")

    return {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
        "signal_date": state.get("signal_date") or "",
        "data_ready": state.get("data_ready"),
    }
