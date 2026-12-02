# -*- coding: utf-8 -*-
"""AkShare 行情客户端：限速、重试、与 Tushare 同路径写 api_calls 日志。"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable

import pandas as pd

from src.paths import DATA_DIR


class AkshareClient:
    """薄封装 AkShare 拉取，日志 api 列前缀 akshare:"""

    def __init__(self, sleep_seconds: float = 0.4):
        self.sleep_seconds = sleep_seconds
        self.log_path = DATA_DIR / "logs" / "api_calls.csv"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def call(self, api_name: str, func: Callable[..., Any], **kwargs) -> pd.DataFrame:
        """执行 callable，失败重试 3 次。"""
        last_err: Exception | None = None
        for attempt in range(4):
            time.sleep(self.sleep_seconds)
            t0 = time.time()
            try:
                out = func(**kwargs)
                if out is None:
                    df = pd.DataFrame()
                elif isinstance(out, pd.DataFrame):
                    df = out
                else:
                    raise TypeError(f"AkShare {api_name} 返回类型非 DataFrame: {type(out)}")
                self._log(f"akshare:{api_name}", kwargs, len(df), time.time() - t0, "ok")
                return df
            except Exception as exc:
                last_err = exc
                self._log(f"akshare:{api_name}", kwargs, 0, time.time() - t0, str(exc)[:200])
                time.sleep(min(2.0 * (attempt + 1), 8.0))
        raise RuntimeError(f"AkShare 接口 {api_name} 连续失败: {last_err}") from last_err

    def _log(self, api_name: str, kwargs: dict, rows: int, seconds: float, status: str) -> None:
        line = pd.DataFrame([{
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "api": api_name,
            "params": str(kwargs),
            "rows": rows,
            "seconds": round(seconds, 3),
            "status": status,
        }])
        header = not self.log_path.exists()
        line.to_csv(self.log_path, mode="a", index=False, header=header, encoding="utf-8-sig")
