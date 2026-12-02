# -*- coding: utf-8 -*-
"""
Tushare 客户端。

初始化逻辑拷贝自第一周 1-tushare_download_data.py：
只读环境变量 TUSHARE_TOKEN，不写第二数据源。
"""
from __future__ import annotations

import os
import time
from datetime import datetime

import pandas as pd
import tushare as ts

from src.paths import DATA_DIR


class TushareClient:
    """带间隔控制的 Tushare Pro 封装，每次调用记一行日志。"""

    def __init__(self, sleep_seconds: float = 0.4):
        token = os.getenv("TUSHARE_TOKEN")
        if not token:
            raise RuntimeError(
                "未找到环境变量 TUSHARE_TOKEN，请先设置后再下载数据"
            )
        ts.set_token(token)
        self.pro = ts.pro_api()
        self.sleep_seconds = sleep_seconds
        self.log_path = DATA_DIR / "logs" / "api_calls.csv"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def call(self, api_name: str, **kwargs) -> pd.DataFrame:
        """调用 named API，超频时等待后重试同一接口。"""
        func = getattr(self.pro, api_name)
        last_err = None
        for attempt in range(4):
            time.sleep(self.sleep_seconds)
            t0 = time.time()
            try:
                df = func(**kwargs)
                if df is None:
                    df = pd.DataFrame()
                self._log(api_name, kwargs, len(df), time.time() - t0, "ok")
                return df
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                self._log(api_name, kwargs, 0, time.time() - t0, msg[:200])
                if "频率" in msg or "频繁" in msg or "min" in msg.lower():
                    time.sleep(60)
                    continue
                raise
        raise RuntimeError(f"Tushare 接口 {api_name} 连续失败: {last_err}")

    def _log(self, api_name: str, kwargs: dict, rows: int, seconds: float, status: str) -> None:
        summary = {k: v for k, v in kwargs.items() if k != "fields"}
        line = pd.DataFrame([{
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "api": api_name,
            "params": str(summary),
            "rows": rows,
            "seconds": round(seconds, 3),
            "status": status,
        }])
        header = not self.log_path.exists()
        line.to_csv(self.log_path, mode="a", index=False, header=header, encoding="utf-8-sig")
