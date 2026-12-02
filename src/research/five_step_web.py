# -*- coding: utf-8 -*-
"""五步法研报网页入口：调用内置分析引擎，结果落 outputs/research/five_step。"""
from __future__ import annotations

import sys
from pathlib import Path

from src.config import load_settings
from src.paths import OUTPUT_DIR, ROOT


def run_five_step_web(
    stock_name: str,
    focus: str | None = None,
    index_dir: str | None = None,
    output_dir: str | None = None,
) -> dict:
    stock_name = (stock_name or "").strip()
    if not stock_name:
        return {"ok": False, "message": "请填写公司名称（如 贵州茅台）"}

    settings = load_settings()
    rs = (settings.get("research") or {}).get("five_step") or {}
    idx = Path(index_dir or rs.get("index_dir", ""))
    if not idx.is_absolute():
        idx = ROOT / idx
    if not idx.is_dir():
        return {
            "ok": False,
            "message": f"RAG 索引目录不存在: {idx}",
            "hint": "请先通过 read-pdf 技能构建 FAISS 索引",
        }

    out_rel = output_dir or rs.get("output_dir", "outputs/research/five_step")
    out = Path(out_rel)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    script_dir = (
        ROOT
        / "third_party"
        / "charles_bundle"
        / "charles-nanobot"
        / "skills"
        / "write-report"
        / "scripts"
    )
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))

    from five_step_analysis import run_five_step_analysis  # type: ignore[import-not-found]

    result = run_five_step_analysis(
        index_dir=str(idx),
        stock_name=stock_name,
        output_dir=str(out),
        focus=focus,
    )
    steps = result.get("steps") or []
    preview = [
        {
            "step": s.get("step"),
            "name": s.get("name"),
            "excerpt": (s.get("analysis") or "")[:280],
        }
        for s in steps
    ]
    out_file = out / f"{stock_name}_analysis.json"
    return {
        "ok": True,
        "stock_name": stock_name,
        "steps_completed": len(steps),
        "output_file": out_file.relative_to(ROOT).as_posix() if out_file.is_file() else "",
        "preview": preview,
        "note": "深度研报，仅研究；下单仍走人/建议单",
    }
