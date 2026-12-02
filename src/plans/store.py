# -*- coding: utf-8 -*-
"""个股交易计划：ledger/plans/<ts_code>.md；止损/止盈供风控对照收盘。"""
from __future__ import annotations

import re
from pathlib import Path

from src.paths import LEDGER_DIR

_PLANS = LEDGER_DIR / "plans"
_CODE_RE = re.compile(r"^[A-Z0-9]+(\.[A-Z0-9]+)+$", re.I)
_STOP_RE = re.compile(r"止损\s*[:：]\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_TARGET_RE = re.compile(r"止盈(?:/减仓)?\s*[:：]\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_TRIGGER_RE = re.compile(r"触发价\s*[:：]\s*([0-9][0-9,]*(?:\.[0-9]+)?)")
_SIZE_RE = re.compile(r"仓位占账户\s*[:：]\s*([0-9][0-9,]*(?:\.[0-9]+)?)")


def _path(ts_code: str) -> Path:
    code = ts_code.strip().upper()
    if not _CODE_RE.match(code):
        raise ValueError(f"非法代码: {code}")
    return _PLANS / f"{code}.md"


def _fmt_num(value: float | None) -> str:
    if value is None:
        return ""
    v = float(value)
    if v == int(v):
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def _parse_num(md: str, pattern: re.Pattern) -> float | None:
    m = pattern.search(md)
    if not m:
        return None
    return float(m.group(1).replace(",", ""))


def _section_body(md: str, title: str) -> str:
    pat = re.compile(rf"^##\s+{re.escape(title)}\s*$", re.M)
    m = pat.search(md)
    if not m:
        return ""
    rest = md[m.end():]
    nxt = re.search(r"^##\s+", rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    return body.strip()


def parse_plan_prices(md: str) -> dict:
    """从计划正文抽出风控要用的价。"""
    return {
        "stop": _parse_num(md, _STOP_RE),
        "target": _parse_num(md, _TARGET_RE),
        "trigger": _parse_num(md, _TRIGGER_RE),
        "size_pct": _parse_num(md, _SIZE_RE),
    }


def _extract_notes(md: str) -> str:
    text = (md or "").strip()
    if not text:
        return ""
    if "## 进场" not in text and "止损" not in text:
        return text
    parts = []
    logic = _section_body(text, "逻辑")
    remark = _section_body(text, "备注")
    if logic:
        parts.append(logic)
    if remark:
        parts.append(remark)
    return "\n\n".join(parts).strip()


def compose_plan_markdown(
    *,
    ts_code: str,
    name: str = "",
    trigger: float | None = None,
    stop: float | None = None,
    target: float | None = None,
    size_pct: float | None = None,
    notes: str = "",
) -> str:
    """写成风控能解析的固定结构；自由备注放在「备注」。"""
    code = ts_code.strip().upper()
    label = (name or "").strip() or code
    size_line = f"- 仓位占账户：{_fmt_num(size_pct)}%"
    return (
        f"# {label}（{code}）\n\n"
        f"## 逻辑\n\n"
        f"## 进场\n"
        f"- 触发价：{_fmt_num(trigger)}\n"
        f"{size_line}\n\n"
        f"## 出场\n"
        f"- 止损：{_fmt_num(stop)}\n"
        f"- 止盈/减仓：{_fmt_num(target)}\n\n"
        f"## 到价提醒\n\n"
        f"## 备注\n"
        f"{(notes or '').strip()}\n"
    )


def list_plans() -> list[dict]:
    _PLANS.mkdir(parents=True, exist_ok=True)
    out: list[dict] = []
    for p in sorted(_PLANS.glob("*.md")):
        out.append(
            {
                "file": p.name,
                "ts_code": p.stem,
                "mtime": p.stat().st_mtime,
                "size": p.stat().st_size,
            }
        )
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out


def list_plan_prices() -> dict[str, dict]:
    """每份计划的止损/止盈/触发价，供风控对照。"""
    out: dict[str, dict] = {}
    for item in list_plans():
        code = str(item.get("ts_code") or "").strip().upper()
        if not code:
            continue
        got = read_plan(code)
        if not got.get("ok"):
            continue
        out[code] = {
            "stop": got.get("stop"),
            "target": got.get("target"),
            "trigger": got.get("trigger"),
            "has_plan": True,
        }
    return out


def read_plan(ts_code: str) -> dict:
    code = ts_code.strip().upper()
    p = _path(code)
    empty = {
        "ok": False,
        "message": "尚无计划",
        "ts_code": code,
        "markdown": "",
        "stop": None,
        "target": None,
        "trigger": None,
        "size_pct": None,
        "notes": "",
    }
    if not p.is_file():
        return empty
    md = p.read_text(encoding="utf-8")
    prices = parse_plan_prices(md)
    return {
        "ok": True,
        "ts_code": code,
        "markdown": md,
        "notes": _extract_notes(md),
        **prices,
    }


def write_plan_fields(
    ts_code: str,
    *,
    name: str = "",
    trigger: float | None = None,
    stop: float | None = None,
    target: float | None = None,
    size_pct: float | None = None,
    notes: str = "",
) -> dict:
    code = ts_code.strip().upper()
    _PLANS.mkdir(parents=True, exist_ok=True)
    md = compose_plan_markdown(
        ts_code=code,
        name=name,
        trigger=trigger,
        stop=stop,
        target=target,
        size_pct=size_pct,
        notes=notes,
    )
    p = _path(code)
    p.write_text(md, encoding="utf-8")
    return {
        "ok": True,
        "ts_code": code,
        "path": str(p.relative_to(LEDGER_DIR)),
        "stop": stop,
        "target": target,
        "trigger": trigger,
        "size_pct": size_pct,
        "notes": (notes or "").strip(),
    }


def delete_plan(ts_code: str) -> dict:
    p = _path(ts_code)
    if p.is_file():
        p.unlink()
    return {"ok": True, "ts_code": ts_code.strip().upper()}
