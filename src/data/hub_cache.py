# -*- coding: utf-8 -*-
"""
DataHub 复用缓存：同一批标的在同一份行情水位上只构建一次。

轻量 DataHub 单次构建约 0.2 秒，而顶栏、看板、计划、风控会在同一次浏览里
各要一份。缓存键带上 daily 表的最新交易日（SQL 聚合 0.01 秒），所以命令行或
另一个进程写库后，下一次构建自然换到新水位，不需要手工失效。
"""
from __future__ import annotations

import threading
import time
from typing import Iterable

from src.data.hub import DataHub
from src.data.warehouse import Warehouse

TTL_SEC = 60.0
# 水位本身也要查一次 MySQL，而新建连接要 0.07 秒；用 2 秒的小缓存摊掉它，
# 代价是外部进程写库后最多 2 秒才被看到。
VERSION_TTL_SEC = 2.0

_lock = threading.Lock()
_store: dict[str, tuple[float, DataHub]] = {}
_version: tuple[float, str] | None = None


def _watermark(settings: dict) -> str:
    """行情水位：daily 表最新交易日（索引极值，0.0002 秒）。"""
    global _version
    now = time.time()
    if _version is not None and now - _version[0] < VERSION_TTL_SEC:
        return _version[1]
    wh = Warehouse(settings)
    try:
        value = wh.max_date("daily", "trade_date") or "empty"
    finally:
        wh.close()
    _version = (now, value)
    return value


def _cache_key(codes: list[str], watermark: str) -> str:
    return f"{'|'.join(codes)}@{watermark}"


def cached_hub(settings: dict, codes: Iterable[str]) -> DataHub:
    """按 (标的集合 + 行情水位) 缓存 DataHub；取水位与构建都在锁内，并发不会各拉一遍。"""
    use = sorted({str(c).strip().upper() for c in codes if str(c).strip()})
    now = time.time()
    with _lock:
        key = _cache_key(use, _watermark(settings))
        for stale in [k for k, (ts, _) in _store.items() if now - ts >= TTL_SEC]:
            _store.pop(stale, None)
        hit = _store.get(key)
        if hit is not None:
            return hit[1]
        hub = DataHub(settings, codes=use)
        _store[key] = (now, hub)
        return hub


def invalidate_hub_cache() -> None:
    """本进程刚写完行情就调用：水位可能没变（同日补数据），不能等 TTL。"""
    global _version
    with _lock:
        _store.clear()
        _version = None
