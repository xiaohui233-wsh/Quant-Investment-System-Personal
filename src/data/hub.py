# -*- coding: utf-8 -*-
"""从 MySQL 主仓组装回测用行情：不复权现价 + 前复权指标价。"""
from __future__ import annotations

import pandas as pd

from src.data.calendar import open_days
from src.data.warehouse import Warehouse
from src.market_rules import is_spot


def _to_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.astype(str).str.replace("-", ""), format="%Y%m%d")


class DataHub:
    def __init__(self, settings: dict, codes: list[str] | None = None):
        self.settings = settings
        self.wh = Warehouse(settings)
        self.index_code = settings["universe"]["index_code"]
        # 轻量模式：只加载指定标的的行情表，跳过指数/财务等大表，供单品种场景使用
        lite = codes is not None
        self._load_codes = [str(c).strip().upper() for c in codes] if lite else None
        equity = None if not lite else [c for c in self._load_codes if not is_spot(c)]
        self.stock_basic = self.wh.try_load("stock_basic", equity if lite else None)
        self.trade_cal = self.wh.load("trade_cal")
        self.sw_member = self.wh.try_load("sw_member", equity if lite else None) if lite else self.wh.load("sw_member")
        self.fund_basic = self.wh.try_load("fund_basic", equity if lite else None)
        # 轻量模式不拉指数权重全表（单票快照、ADX 用不到）
        self.index_weight = pd.DataFrame() if lite else self.wh.load("index_weight")
        if lite and not equity:
            self.daily = self.wh.try_load("daily", self._load_codes)
            self.adj_factor = self.wh.try_load("adj_factor", self._load_codes)
        else:
            self.daily = self.wh.load("daily", equity if lite else None)
            self.adj_factor = self.wh.load("adj_factor", equity if lite else None)
        # daily_basic/stk_limit 只覆盖股票，轻量模式查 ETF 可能为空，用 try_load
        self.daily_basic = self.wh.try_load("daily_basic", equity if lite else None)
        self.stk_limit = self.wh.try_load("stk_limit", equity if lite else None)
        self.index_daily = pd.DataFrame() if lite else self.wh.load("index_daily")
        self.fina = self.wh.try_load("fina_indicator", equity if lite else None) if lite else self.wh.load("fina_indicator")
        self.cashflow = self.wh.try_load("cashflow", equity if lite else None) if lite else self.wh.load("cashflow")
        self._bars: dict[str, pd.DataFrame] = {}
        # 简称字典只建一次：name_of 在报表/表格逐行被调用，不能每次扫全表
        self._name_map = self._build_names()
        self._normalize()
        self._build_bars()

    def _normalize(self) -> None:
        for df, col in (
            (self.daily, "trade_date"),
            (self.adj_factor, "trade_date"),
            (self.daily_basic, "trade_date"),
            (self.stk_limit, "trade_date"),
            (self.index_daily, "trade_date"),
            (self.index_weight, "trade_date"),
            (self.fina, "ann_date"),
            (self.cashflow, "ann_date"),
        ):
            if col in df.columns:
                df[col] = _to_date(df[col])
        for df in (self.fina, self.cashflow):
            if "end_date" in df.columns:
                df["end_date"] = _to_date(df["end_date"])
        if "in_date" in self.sw_member.columns:
            self.sw_member["in_date"] = pd.to_datetime(self.sw_member["in_date"], errors="coerce")
        if "out_date" in self.sw_member.columns:
            self.sw_member["out_date"] = pd.to_datetime(self.sw_member["out_date"], errors="coerce")
        if "list_date" in self.stock_basic.columns:
            self.stock_basic["list_date"] = pd.to_datetime(self.stock_basic["list_date"], errors="coerce")
        self.daily = self.daily.sort_values(["ts_code", "trade_date"])
        self.adj_factor = self.adj_factor.sort_values(["ts_code", "trade_date"])

    def _build_names(self) -> dict[str, str]:
        """{ts_code: 简称}，股票名录优先，再补基金名录与现货配置。"""
        names: dict[str, str] = {}
        for df in (self.stock_basic, self.fund_basic):
            if df is None or df.empty or "name" not in df.columns:
                continue
            codes = df["ts_code"].astype(str)
            labels = df["name"].astype(str)
            for code, label in zip(codes, labels):
                names.setdefault(code, label)
        for item in ((self.settings.get("data") or {}).get("spot") or {}).get("symbols") or []:
            code = str(item.get("ts_code") or "").strip().upper()
            if code:
                names.setdefault(code, str(item.get("name") or code))
        return names

    def _build_bars(self) -> None:
        daily = self.daily.merge(
            self.adj_factor[["ts_code", "trade_date", "adj_factor"]],
            on=["ts_code", "trade_date"],
            how="inner",
        )
        limit_cols = ["ts_code", "trade_date"]
        for extra in ("up_limit", "down_limit"):
            if extra in self.stk_limit.columns:
                limit_cols.append(extra)
        daily = daily.merge(self.stk_limit[limit_cols], on=["ts_code", "trade_date"], how="left")
        for code, g in daily.groupby("ts_code"):
            g = g.sort_values("trade_date").copy()
            last_adj = g["adj_factor"].iloc[-1]
            if last_adj == 0 or pd.isna(last_adj):
                continue
            scale = g["adj_factor"] / last_adj
            for col in ("open", "high", "low", "close"):
                g[f"{col}_qfq"] = g[col] * scale
            g = g.set_index("trade_date")
            self._bars[code] = g
        self._attach_spot()

    def _attach_spot(self) -> None:
        """现货日线只在轻量加载且点名 .SPOT 时并入，不混进全市场股票扫描。"""
        if self._load_codes is None:
            return
        spots = [c for c in self._load_codes if is_spot(c)]
        if not spots or not self.wh.exists("spot_daily"):
            return
        df = self.wh.try_load("spot_daily", spots)
        if df.empty or "trade_date" not in df.columns:
            return
        df = df.copy()
        df["trade_date"] = _to_date(df["trade_date"])
        for code, g in df.groupby("ts_code"):
            g = g.sort_values("trade_date").copy()
            for col in ("open", "high", "low", "close"):
                g[f"{col}_qfq"] = g[col]
            g["adj_factor"] = 1.0
            self._bars[str(code)] = g.set_index("trade_date")

    def trading_days(self, start: str, end: str | None) -> pd.DatetimeIndex:
        return open_days(self.trade_cal, start, end)

    def bars(self, ts_code: str) -> pd.DataFrame:
        if ts_code not in self._bars:
            raise KeyError(f"本地无日线: {ts_code}")
        return self._bars[ts_code]

    def has_bars(self, ts_code: str) -> bool:
        return ts_code in self._bars

    def bars_items(self) -> list[tuple[str, pd.DataFrame]]:
        """全市场日线遍历接口：形态雷达等截面扫描用，替代逐只查询。"""
        return list(self._bars.items())

    def name_of(self, ts_code: str) -> str:
        return self._name_map.get(str(ts_code), str(ts_code))

    def market_of(self, ts_code: str) -> str:
        row = self.stock_basic[self.stock_basic["ts_code"] == ts_code]
        if row.empty:
            return ""
        return str(row.iloc[0].get("market", "") or "")

    def constituents(self, asof: pd.Timestamp) -> list[str]:
        w = self.index_weight[self.index_weight["index_code"] == self.index_code]
        w = w[w["trade_date"] <= asof]
        if w.empty:
            raise RuntimeError(f"{self.index_code} 在 {asof.date()} 之前无成分记录")
        last = w["trade_date"].max()
        codes = w[w["trade_date"] == last]["con_code"].tolist()
        return sorted(set(codes))

    def industry_of(self, ts_code: str, asof: pd.Timestamp) -> str | None:
        m = self.sw_member[self.sw_member["ts_code"] == ts_code]
        if m.empty:
            return None
        hit = m[(m["in_date"].isna() | (m["in_date"] <= asof))]
        if "out_date" in hit.columns:
            hit = hit[hit["out_date"].isna() | (hit["out_date"] > asof)]
        if hit.empty:
            return None
        hit = hit.sort_values("in_date")
        return str(hit.iloc[-1]["l1_name"])

    def index_close(self) -> pd.Series:
        idx = self.index_daily[self.index_daily["ts_code"] == self.index_code].copy()
        idx = idx.sort_values("trade_date")
        return pd.Series(idx["close"].values, index=pd.DatetimeIndex(idx["trade_date"]))
