# -*- coding: utf-8 -*-
"""发现页：龙头/板块轮动/形态雷达缓存读取与清除。"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from src.paths import OUTPUT_DIR


def _radar_files() -> list[Path]:
    radar_dir = OUTPUT_DIR / "radar"
    if not radar_dir.is_dir():
        return []
    return sorted(radar_dir.glob("radar_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)


def dragon_latest() -> dict:
    path = OUTPUT_DIR / "research" / "dragon_latest.csv"
    if not path.is_file():
        return {"ok": True, "preview": [], "hits": 0, "message": "尚无龙头结果，请先点「重新扫描」"}
    try:
        df = pd.read_csv(path, encoding="utf-8-sig")
    except pd.errors.EmptyDataError:
        return {"ok": True, "preview": [], "hits": 0, "message": "龙头结果为空，可点「重新扫描」"}
    if df.empty:
        return {"ok": True, "preview": [], "hits": 0, "message": "龙头结果为空，可点「重新扫描」"}
    preview = df.fillna("").astype(str).to_dict(orient="records")
    return {
        "ok": True,
        "preview": preview,
        "hits": len(df),
        "file": "research/dragon_latest.csv",
        "cached": True,
    }


def clear_dragon_latest() -> dict:
    path = OUTPUT_DIR / "research" / "dragon_latest.csv"
    removed = False
    if path.is_file():
        path.unlink()
        removed = True
    return {"ok": True, "removed": removed, "message": "已清除龙头缓存" if removed else "没有可清除的龙头缓存"}


def clear_rotation_latest() -> dict:
    path = OUTPUT_DIR / "research" / "rotation_latest.csv"
    removed = False
    if path.is_file():
        path.unlink()
        removed = True
    return {"ok": True, "removed": removed, "message": "已清除板块轮动缓存" if removed else "没有可清除的轮动缓存"}


def pattern_radar_latest(top: int = 20) -> dict:
    files = _radar_files()
    if not files:
        return {"ok": True, "preview": [], "hits": 0, "message": "尚无扫描结果，请点「在过关池扫描」"}
    path = files[0]
    m = re.search(r"radar_(\d{8})", path.name)
    asof = ""
    if m:
        d = m.group(1)
        asof = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
    try:
        df = pd.read_csv(path, encoding="utf-8-sig")
    except pd.errors.EmptyDataError:
        return {"ok": True, "preview": [], "hits": 0, "asof": asof, "message": "缓存文件为空"}
    if df.empty:
        return {"ok": True, "preview": [], "hits": 0, "asof": asof, "message": "上次扫描无命中"}
    cols = [c for c in df.columns if c in (
        "tier", "ts_code", "name", "industry", "pct_chg", "vol_ratio", "patterns", "divergence", "close"
    )]
    preview = df[cols].head(top).fillna("").astype(str).to_dict(orient="records")
    rel = path.relative_to(OUTPUT_DIR).as_posix()
    return {
        "ok": True,
        "asof": asof,
        "hits": len(df),
        "file": rel,
        "preview": preview,
        "cached": True,
    }


def clear_pattern_radar_latest() -> dict:
    files = _radar_files()
    if not files:
        return {"ok": True, "removed": False, "message": "没有可清除的雷达缓存"}
    path = files[0]
    path.unlink()
    return {"ok": True, "removed": True, "message": f"已清除雷达缓存 {path.name}"}
