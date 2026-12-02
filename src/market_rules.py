# -*- coding: utf-8 -*-
"""A股交易规则：整手、费用、涨跌停。"""
from __future__ import annotations

import pandas as pd


def is_spot(ts_code: str) -> bool:
    """国际现货研究代码，后缀 .SPOT，如 XAUUSD.SPOT。"""
    return str(ts_code).strip().upper().endswith(".SPOT")


def lot_size(ts_code: str) -> int:
    """现货 1 单位；科创板 200 股，其余 100 股。"""
    if is_spot(ts_code):
        return 1
    if ts_code.startswith("688"):
        return 200
    return 100


def round_lot(shares: int, ts_code: str) -> int:
    lot = lot_size(ts_code)
    return (int(shares) // lot) * lot


def commission_fee(amount: float, rate: float, min_fee: float) -> float:
    return max(amount * rate, min_fee)


def transfer_fee(amount: float, settings: dict) -> float:
    """沪深过户费，买卖双向按成交金额收取。"""
    return amount * float(settings["costs"]["transfer_fee"])


def stamp_rate(trade_date: pd.Timestamp, settings: dict) -> float:
    cut = pd.Timestamp(settings["costs"]["stamp_tax_cut_date"])
    if trade_date >= cut:
        return float(settings["costs"]["stamp_tax"])
    return float(settings["costs"]["stamp_tax_old"])


def is_st_name(name: str) -> bool:
    n = name.upper().replace(" ", "")
    return "ST" in n


def is_bse(ts_code: str) -> bool:
    return ts_code.endswith(".BJ")


def is_etf(ts_code: str) -> bool:
    """场内股票ETF：沪市 51/52/56/58，深市 15/16/18。"""
    prefix = ts_code.split(".")[0][:2]
    return prefix in {"15", "16", "18", "51", "52", "56", "58"}


def instr_kind(ts_code: str) -> str:
    """品种类型中文标签，网页表格统一用它，不再各页自己判前缀。"""
    if is_spot(ts_code):
        return "现货"
    if is_etf(ts_code):
        return "ETF"
    return "股票"


def normalize_ts_code(raw: str) -> str:
    """成交录入用：支持 563020.SH 或 6 位数字。"""
    s = str(raw).strip().upper().replace(" ", "")
    if not s:
        raise ValueError("代码不能为空")
    if "." in s:
        return s
    if len(s) != 6 or not s.isdigit():
        raise ValueError(f"代码格式无效: {raw}")
    if s.startswith(("5", "6", "9")):
        return f"{s}.SH"
    if s.startswith(("0", "1", "2", "3")):
        return f"{s}.SZ"
    if s.startswith(("4", "8")):
        return f"{s}.BJ"
    raise ValueError(f"无法识别交易所后缀: {raw}")


def price_decimals(ts_code: str) -> int:
    """ETF 三位小数，股票两位。"""
    return 3 if is_etf(ts_code) else 2


def day_limit_prices(preclose: float, ts_code: str) -> tuple[float, float]:
    """次日涨跌停：按前收 ±10%，小数位与 ETF/股票一致。"""
    n = price_decimals(ts_code)
    px = float(preclose)
    return round(px * 1.1, n), round(px * 0.9, n)


def auction_limit_price(close: float, side: str, ts_code: str) -> float:
    """集合竞价对手价：买挂次日涨停、卖挂次日跌停，成交按开盘价。"""
    up, down = day_limit_prices(close, ts_code)
    return up if side == "买" else down
