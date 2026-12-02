# -*- coding: utf-8 -*-
"""
数据访问层：后端为 MySQL xiaohui_trade 主仓（行情/财务镜像表）。

对外契约（下游零改动的前提）：
- load/try_load 返回的 DataFrame 中，日期列为 YYYYMMDD 字符串、数值列为 float，
  因此 DataHub._normalize 与 update_pipeline 的增量比较逻辑无需改动。
- save 走主键 upsert（ON DUPLICATE KEY UPDATE），按主键去重覆盖。
SPECS 是 MySQL 表读写的唯一映射源（列/主键/日期列/整型列）。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pandas as pd

from src.db.connector import DbClient

# 逻辑表名(load/save 的 table 键) -> {mysql_table, columns, key_cols, date_cols, int_cols}
SPECS: dict[str, dict] = {
    "stock_basic": {
        "mysql_table": "trade_stock_basic",
        "key_cols": ["ts_code"],
        "columns": [
            "ts_code", "symbol", "name", "area", "industry", "market",
            "exchange", "list_date", "delist_date", "list_status",
        ],
        "date_cols": ["list_date", "delist_date"],
    },
    "trade_cal": {
        "mysql_table": "trade_trading_calendar",
        "key_cols": ["exchange", "cal_date"],
        "columns": ["exchange", "cal_date", "is_open", "pretrade_date"],
        "date_cols": ["cal_date", "pretrade_date"],
        "int_cols": ["is_open"],
    },
    "sw_member": {
        "mysql_table": "trade_sw_member",
        "key_cols": ["ts_code", "l1_code", "in_date"],
        "columns": [
            "ts_code", "l1_code", "in_date", "name", "l1_name", "l2_code",
            "l2_name", "l3_code", "l3_name", "out_date", "is_new",
        ],
        "date_cols": ["in_date", "out_date"],
        "int_cols": ["is_new"],
    },
    "fund_basic": {
        "mysql_table": "trade_fund_basic",
        "key_cols": ["ts_code"],
        "columns": [
            "ts_code", "name", "management", "custodian", "fund_type",
            "found_date", "list_date", "delist_date", "issue_amount", "m_fee",
            "c_fee", "duration_year", "p_value", "min_amount", "exp_return",
            "benchmark", "status", "invest_type", "type", "trustee",
            "purc_startdate", "redm_startdate", "market",
        ],
        "date_cols": ["found_date", "list_date", "delist_date", "purc_startdate", "redm_startdate"],
    },
    "index_weight": {
        "mysql_table": "trade_index_weight",
        "key_cols": ["index_code", "con_code", "trade_date"],
        "columns": ["index_code", "con_code", "trade_date", "weight"],
        "date_cols": ["trade_date"],
    },
    "daily": {
        "mysql_table": "trade_stock_daily",
        "key_cols": ["ts_code", "trade_date"],
        "columns": [
            "ts_code", "trade_date", "open", "high", "low", "close",
            "pre_close", "vol", "amount",
        ],
        "date_cols": ["trade_date"],
        "int_cols": ["vol"],
    },
    "adj_factor": {
        "mysql_table": "trade_stock_adj_factor",
        "key_cols": ["ts_code", "trade_date"],
        "columns": ["ts_code", "trade_date", "adj_factor"],
        "date_cols": ["trade_date"],
    },
    "daily_basic": {
        "mysql_table": "trade_stock_daily_basic",
        "key_cols": ["ts_code", "trade_date"],
        "columns": [
            "ts_code", "trade_date", "close", "pe_ttm", "pb",
            "turnover_rate", "total_mv", "circ_mv",
        ],
        "date_cols": ["trade_date"],
    },
    "stk_limit": {
        "mysql_table": "trade_stock_stk_limit",
        "key_cols": ["ts_code", "trade_date"],
        "columns": ["ts_code", "trade_date", "up_limit", "down_limit"],
        "date_cols": ["trade_date"],
    },
    "index_daily": {
        "mysql_table": "trade_index_daily",
        "key_cols": ["ts_code", "trade_date"],
        "columns": [
            "ts_code", "trade_date", "open", "high", "low", "close",
            "pre_close", "change", "pct_chg", "vol", "amount",
        ],
        "date_cols": ["trade_date"],
    },
    "fina_indicator": {
        "mysql_table": "trade_stock_fina_indicator",
        "key_cols": ["ts_code", "ann_date", "end_date"],
        "columns": [
            "ts_code", "ann_date", "end_date", "eps", "dt_eps", "bps", "ocfps",
            "undist_profit_ps", "total_revenue_ps", "roe", "roe_waa", "roe_dt",
            "roa", "grossprofit_margin", "netprofit_margin", "profit_to_gr",
            "op_of_gr", "ebit_of_gr", "debt_to_assets", "current_ratio",
            "quick_ratio", "cash_ratio", "netprofit_yoy", "dt_netprofit_yoy",
            "or_yoy", "op_yoy", "ocf_yoy", "bps_yoy", "assets_yoy", "eqt_yoy",
            "assets_turn", "inv_turn", "ar_turn", "ocf_to_opincome",
            "op_income", "ebit", "ebitda",
        ],
        "date_cols": ["ann_date", "end_date"],
    },
    "cashflow": {
        "mysql_table": "trade_stock_cashflow",
        "key_cols": ["ts_code", "ann_date", "end_date"],
        "columns": ["ts_code", "ann_date", "end_date", "n_cashflow_act", "net_profit"],
        "date_cols": ["ann_date", "end_date"],
    },
    "spot_daily": {
        "mysql_table": "trade_spot_daily",
        "key_cols": ["ts_code", "trade_date"],
        "columns": [
            "ts_code", "trade_date", "open", "high", "low", "close",
            "pre_close", "vol", "unit", "data_source", "quote_code",
        ],
        "date_cols": ["trade_date"],
    },
}


def _is_null(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:  # NaN
        return True
    return value is pd.NaT


def _fmt_date(value):
    """MySQL DATE(datetime.date) -> YYYYMMDD 字符串；空值保持 None。"""
    if _is_null(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y%m%d")
    text = str(value).strip()
    return text or None


def _to_key_date(value):
    """YYYYMMDD/带横杠字符串 -> datetime.date，供写入 MySQL DATE 列。"""
    if _is_null(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace("-", "")[:8]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError:
        return None


# Tushare 用 'Y'/'N' 表“是否”，对应 MySQL 里的 TINYINT
_INT_FLAGS = {"Y": 1, "N": 0, "T": 1, "F": 0, "TRUE": 1, "FALSE": 0}


def _to_int(value):
    """int_cols 列取值：'Y'/'N'、布尔、数字字符串统统折成整数。

    Tushare 的成分表用 'Y'/'N' 表“是否最新”，原样传给 TINYINT 列会报 1366。
    """
    if _is_null(value):
        return None
    if isinstance(value, bool):
        return int(value)
    text = str(value).strip().upper()
    if text in _INT_FLAGS:
        return _INT_FLAGS[text]
    return int(float(text))


class Warehouse:
    """MySQL 后端数据仓库，构造时持有一个复用连接。"""

    def __init__(self, settings: dict):
        self.settings = settings
        self.batch_size = int(settings["db"]["batch_size"])
        self.db = DbClient(settings)

    def close(self) -> None:
        self.db.close()

    def exists(self, table: str) -> bool:
        return self.db.table_exists(SPECS[table]["mysql_table"])

    def _select(self, spec: dict, codes: list[str] | None = None) -> pd.DataFrame:
        cols = ", ".join(f"`{c}`" for c in spec["columns"])
        sql = f"SELECT {cols} FROM `{spec['mysql_table']}`"
        params: list | None = None
        # codes=None 全表；codes=[] 明确只要空结果，不能当成全表
        if codes is not None and "ts_code" in spec["columns"]:
            if not codes:
                return pd.DataFrame(columns=spec["columns"])
            marks = ", ".join(["%s"] * len(codes))
            sql += f" WHERE `ts_code` IN ({marks})"
            params = list(codes)
        with self.db.conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
            names = [d[0] for d in cur.description]
        df = pd.DataFrame(rows, columns=names)
        date_cols = set(spec.get("date_cols", []))
        for c in date_cols:
            if c in df.columns:
                df[c] = df[c].map(_fmt_date)
        # 数值列(pymysql 返回 Decimal)转 float，对齐下游 float 契约；文本列不动
        for c in df.columns:
            if c in date_cols or df[c].dtype != object:
                continue
            sample = df[c].dropna()
            if len(sample) and isinstance(sample.iloc[0], Decimal):
                df[c] = pd.to_numeric(df[c], errors="coerce")
        return df

    def load(self, table: str, codes: list[str] | None = None) -> pd.DataFrame:
        """codes 传入时按 ts_code 过滤（仅限含该列的表），供单品种场景轻量加载。"""
        spec = SPECS[table]
        df = self._select(spec, codes)
        if df.empty:
            raise FileNotFoundError(
                f"MySQL 表 {spec['mysql_table']} 无数据，请先运行 scripts/update_data.py 或存量迁移")
        return df

    def try_load(self, table: str, codes: list[str] | None = None) -> pd.DataFrame:
        spec = SPECS[table]
        if not self.exists(table):
            return pd.DataFrame(columns=spec["columns"])
        return self._select(spec, codes)

    def save(self, table: str, df: pd.DataFrame) -> None:
        if df is None or df.empty:
            return
        spec = SPECS[table]
        missing = [c for c in spec["columns"] if c not in df.columns]
        if missing:
            raise KeyError(f"{table} 缺少列 {missing}，无法写入 {spec['mysql_table']}")
        sub = df[spec["columns"]].copy()
        # 主键列不可为空
        sub = sub.dropna(subset=spec["key_cols"])
        if sub.empty:
            return
        date_cols = set(spec.get("date_cols", []))
        int_cols = set(spec.get("int_cols", []))
        records = sub.to_dict(orient="records")
        rows = []
        for rec in records:
            row = []
            for col in spec["columns"]:
                v = rec[col]
                if col in date_cols:
                    row.append(_to_key_date(v))
                elif _is_null(v):
                    row.append(None)
                elif col in int_cols:
                    row.append(_to_int(v))
                elif isinstance(v, Decimal):
                    row.append(float(v))
                else:
                    row.append(v)
            rows.append(tuple(row))
        self.db.upsert_many(spec["mysql_table"], spec["columns"], rows, batch_size=self.batch_size)

    def clear(self, table: str) -> None:
        """清空整表，用于覆盖式写入前清场。"""
        self.db.execute(f"DELETE FROM `{SPECS[table]['mysql_table']}`")

    def max_date(self, table: str, date_col: str, ts_code: str | None = None) -> str | None:
        spec = SPECS[table]
        sql = f"SELECT MAX(`{date_col}`) AS m FROM `{spec['mysql_table']}`"
        params: list = []
        if ts_code is not None and "ts_code" in spec["columns"]:
            sql += " WHERE `ts_code` = %s"
            params.append(ts_code)
        row = self.db.query_one(sql, params)
        return _fmt_date((row or {}).get("m"))

    def date_map(
        self, table: str, date_col: str, how: str = "max",
        codes: list[str] | None = None,
    ) -> dict[str, str]:
        """
        每只标的的水位日期（{ts_code: YYYYMMDD}），全部在 MySQL 侧聚合。

        daily 有 120 万行，载入整表再 pandas groupby 要 21 秒；主键是
        (ts_code, trade_date)，MAX/MIN + GROUP BY 走索引只要 0.01 秒。
        codes 传入时只查这些标的，None 表示全库。
        """
        spec = SPECS[table]
        if "ts_code" not in spec["columns"] or date_col not in spec["columns"]:
            raise KeyError(f"{table} 无 ts_code/{date_col} 列，无法取水位")
        if codes is not None and not codes:
            return {}
        agg = "MAX" if how == "max" else "MIN"
        marks = ""
        params: list | None = None
        if codes is not None:
            marks = f" WHERE `ts_code` IN ({', '.join(['%s'] * len(codes))})"
            params = list(codes)
        sql = (
            f"SELECT `ts_code`, {agg}(`{date_col}`) AS d "
            f"FROM `{spec['mysql_table']}`{marks} GROUP BY `ts_code`"
        )
        out: dict[str, str] = {}
        for row in self.db.query(sql, params):
            key = str(row.get("ts_code") or "").strip()
            val = _fmt_date(row.get("d"))
            if key and val:
                out[key] = val
        return out

    def last_date_map(
        self, table: str, date_col: str, codes: list[str] | None = None
    ) -> dict[str, str]:
        return self.date_map(table, date_col, "max", codes)

    def min_date_map(
        self, table: str, date_col: str, codes: list[str] | None = None
    ) -> dict[str, str]:
        return self.date_map(table, date_col, "min", codes)

    def known_keys(self, table: str, key_col: str, codes: list[str]) -> set[str]:
        """codes 中已存在该表的键集合；只查键列，用于判断基础表是否需要重拉。"""
        if not codes:
            return set()
        spec = SPECS[table]
        marks = ", ".join(["%s"] * len(codes))
        sql = (
            f"SELECT DISTINCT `{key_col}` AS k FROM `{spec['mysql_table']}` "
            f"WHERE `{key_col}` IN ({marks})"
        )
        return {
            str(row.get("k") or "").strip()
            for row in self.db.query(sql, list(codes))
            if row.get("k")
        }
