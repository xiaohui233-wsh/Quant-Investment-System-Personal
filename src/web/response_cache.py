# -*- coding: utf-8 -*-
"""进程内短 TTL 缓存：减轻重复打开页面时的 MySQL 压力。"""
from __future__ import annotations

import time
from threading import Lock
from typing import Any, Callable, TypeVar

from src.data.hub_cache import invalidate_hub_cache

T = TypeVar("T")

_lock = Lock()
_store: dict[str, tuple[float, Any]] = {}


def get_cached(key: str, ttl_sec: float, builder: Callable[[], T]) -> T:
    now = time.time()
    with _lock:
        hit = _store.get(key)
        if hit and now - hit[0] < ttl_sec:
            return hit[1]
    val = builder()
    with _lock:
        _store[key] = (now, val)
    return val


def drop_cached(prefix: str) -> None:
    """删掉 key 以此前缀开头的缓存（名单改写后立刻失效）。"""
    with _lock:
        for k in [k for k in _store if k.startswith(prefix)]:
            _store.pop(k, None)


# 行情写完必须重算的派生缓存；名单变了只需要重算 ADX 与看板，不涉及 hub 水位
_DERIVED_KEYS = ("market_overview", "risk_snapshot", "kline:", "regime:")


def drop_after_data_change() -> None:
    """网页这边写完行情或账本：派生结果与 DataHub 缓存一起作废，下一次请求当场重算。"""
    for prefix in _DERIVED_KEYS:
        drop_cached(prefix)
    invalidate_hub_cache()
