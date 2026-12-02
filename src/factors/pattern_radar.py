# -*- coding: utf-8 -*-
"""
形态选股雷达：截面扫描 MACD 底背离 + 看涨 K 线形态 + 量比，
双重共振个股作为次日关注池。只筛选不回测，输出 outputs/radar/。

口径：
  - 扫描范围：主仓内全部有日线标的（当前为沪深300成分 + 指数仓 ETF），
    排除北交所/ST/上市不足一年的沿用 universe 段规则
  - MACD 底背离：价格创 lookback 日新低而 DIF 未创 lookback 日新低
  - 看涨形态：TA-Lib CDL 函数当日输出 +100（原始未复权 OHLC 计算，避免复权因子破坏 K 线结构）
  - 量比：当日成交量 / 前 5 日均量
  - 指标计算走 TA-Lib（批量截面计算与形态识别不用逐只 Python 循环）
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import talib

from src.data.hub import DataHub
from src.market_rules import is_bse, is_st_name
from src.paths import OUTPUT_DIR

# 10 种看涨 K 线形态（雷达口径）：(名称, TA-Lib 函数)，输出 +100 看涨 / -100 看跌 / 0 无
BULLISH_PATTERNS: list[tuple[str, object]] = [
    ("看涨吞没", talib.CDLENGULFING),
    ("锤子线", talib.CDLHAMMER),
    ("倒锤子线", talib.CDLINVERTEDHAMMER),
    ("早晨之星", talib.CDLMORNINGSTAR),
    ("曙光初现", talib.CDLPIERCING),
    ("三白兵", talib.CDL3WHITESOLDIERS),
    ("看涨孕线", talib.CDLHARAMI),
    ("蜻蜓十字", talib.CDLDRAGONFLYDOJI),
    ("三外部上涨", talib.CDL3OUTSIDE),
    ("三内部上涨", talib.CDL3INSIDE),
]

VOL_MA_N = 5          # 量比分母：前 5 日均量
MACD_NEED = 35        # MACD(12,26,9) 出首个有效值所需最少 K 线数


def detect_bottom_divergence(low: np.ndarray, dif: np.ndarray, lookback: int) -> tuple[float, float] | None:
    """MACD 底背离：最新价创 lookback 日新低而 DIF 未创新低。返回 (DIF期间最低, DIF最新) 或 None。"""
    if len(low) < lookback + 1:
        return None
    win_low = low[-lookback:]
    if win_low[-1] > win_low.min():
        return None  # 最新价未创 lookback 日新低
    win_dif = dif[-lookback:]
    if np.isnan(win_dif).all():
        return None
    dif_min = float(np.nanmin(win_dif))
    dif_last = float(dif[-1])
    if np.isnan(dif_last) or dif_last > dif_min:
        return dif_min, dif_last
    return None


def scan_one(
    code: str,
    bars: pd.DataFrame,
    asof: pd.Timestamp,
    lookback: int,
) -> dict | None:
    """单只标的完整扫描：MACD 底背离 + 看涨形态 + 量比。无命中返回 None。"""
    hist = bars.loc[:asof]
    if len(hist) < max(MACD_NEED, lookback + 5):
        return None
    # MACD 用前复权收盘（与项目回测口径一致），形态用原始 OHLC（K 线结构不受复权缩放影响）
    dif, _, _ = talib.MACD(
        hist["close_qfq"].to_numpy(dtype=float),
        fastperiod=12, slowperiod=26, signalperiod=9,
    )
    o = hist["open"].to_numpy(dtype=float)
    h = hist["high"].to_numpy(dtype=float)
    l = hist["low"].to_numpy(dtype=float)
    c = hist["close"].to_numpy(dtype=float)

    names = [name for name, func in BULLISH_PATTERNS if float(func(o, h, l, c)[-1]) > 0]
    div = detect_bottom_divergence(l, dif, lookback)
    if not names and div is None:
        return None

    vol = hist["vol"].to_numpy(dtype=float)
    prev_vol = vol[-VOL_MA_N - 1:-1]
    vol_ratio = float(vol[-1] / prev_vol.mean()) if prev_vol.mean() > 0 else 0.0
    row = {
        "ts_code": code,
        "pct_chg": float(c[-1] / c[-2] - 1.0),
        "vol_ratio": vol_ratio,
        "patterns": "+".join(names),
        "n_patterns": len(names),
        "divergence": div is not None,
        "macd_from": round(div[0], 4) if div else "",
        "macd_to": round(div[1], 4) if div else "",
        "close": float(c[-1]),
    }
    return row


def run_radar(
    settings: dict,
    asof: str | None = None,
    lookback: int = 30,
    top: int = 30,
    codes: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.Timestamp, Path | None, dict]:
    """全市场扫描，按信号强度分级：双重共振 > 单底背离 > 单形态。

    返回 (命中明细, 截止日, 输出文件路径)；无命中时文件不落盘。
    """
    hub = DataHub(settings)
    days = hub.trading_days(settings["data"]["start_date"], None)
    # 日历表含未来开市日，扫描截止日收敛到主仓行情实际最新日
    data_last = hub.daily["trade_date"].max()
    days = days[days <= data_last]
    if asof is None:
        asof_ts = days[-1]
    else:
        asof_ts = pd.Timestamp(asof)
        days = days[days <= asof_ts]
        asof_ts = days[-1]

    uni = settings["universe"]
    basic = hub.stock_basic.set_index("ts_code")
    only = {str(c).strip().upper() for c in (codes or []) if str(c).strip()}

    rows = []
    scanned = 0
    for code, bars in hub.bars_items():
        if only and code.upper() not in only:
            continue
        if uni["exclude_bse"] and is_bse(code):
            continue
        if code not in basic.index:
            continue  # 主仓内非股票标的（ETF 等）走 fund_basic 名称
        row_basic = basic.loc[code]
        if isinstance(row_basic, pd.DataFrame):
            row_basic = row_basic.iloc[0]
        name = str(row_basic["name"])
        if uni["exclude_st"] and is_st_name(name):
            continue
        list_date = row_basic["list_date"]
        if pd.isna(list_date) or (asof_ts - list_date).days < int(uni["min_list_days"]):
            continue
        if asof_ts not in bars.index or float(bars.loc[asof_ts, "vol"]) <= 0:
            continue
        scanned += 1
        hit = scan_one(code, bars, asof_ts, lookback)
        if hit is not None:
            hit["name"] = name
            hit["industry"] = hub.industry_of(code, asof_ts)
            rows.append(hit)

    df = pd.DataFrame(rows)
    n_div = int(df["divergence"].sum()) if not df.empty else 0
    n_pat = int((df["n_patterns"] > 0).sum()) if not df.empty else 0
    n_both = int(((df["divergence"]) & (df["n_patterns"] > 0)).sum()) if not df.empty else 0

    out = None
    if not df.empty:
        # 分级：双重共振 > 底背离 > 形态；同级按 形态数 > 量比 排序
        df["tier"] = np.where(
            df["divergence"] & (df["n_patterns"] > 0), "双重共振",
            np.where(df["divergence"], "底背离", "形态"),
        )
        tier_order = {"双重共振": 0, "底背离": 1, "形态": 2}
        df = (
            df.assign(_t=df["tier"].map(tier_order))
            .sort_values(["_t", "n_patterns", "vol_ratio"], ascending=[True, False, False])
            .drop(columns="_t")
            .reset_index(drop=True)
        )
        cols = ["tier", "ts_code", "name", "industry", "pct_chg", "vol_ratio",
                "patterns", "divergence", "macd_from", "macd_to", "close"]
        out_dir = OUTPUT_DIR / "radar"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"radar_{asof_ts.strftime('%Y%m%d')}.csv"
        df[cols].to_csv(out, index=False, encoding="utf-8-sig")

    scope = f"指定池 {len(only)} 只" if only else "全市场"
    print(f"形态选股雷达 {asof_ts.date()}：扫描 {scanned} 只（{scope}，剔除北交所/ST/次新）")
    print(f"  MACD底背离: {n_div} 只 | 看涨K线形态: {n_pat} 只 | 双重共振: {n_both} 只")
    if out is not None:
        print(f"  结果: {out}，前 {min(top, len(df))} 行预览：")
        print(df.head(min(top, len(df))).to_string(index=False))
    else:
        print("  无命中")
    stats = {
        "scanned": scanned,
        "hits": len(df),
        "divergence": n_div,
        "patterns": n_pat,
        "both": n_both,
        "pool_size": len(only) if only else None,
    }
    return df, asof_ts, out, stats
