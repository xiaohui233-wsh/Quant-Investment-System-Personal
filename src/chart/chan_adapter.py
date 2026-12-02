# -*- coding: utf-8 -*-
"""
缠论（chan.py）与项目行情衔接：DataHub 前复权 OHLCV 进 CChan，输出统一信号列。

- 依赖 third_party/chan.py（Vespa314 开源实现），Python 建议 3.11+。
- 后续多周期/ML 等仅扩展本模块与 technique.strategies 中的 chan_config，不改变入口函数名。
"""
from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# third_party/chan.py 根目录加入 path（包内模块名为 Chan、DataAPI 等）
_ROOT = Path(__file__).resolve().parents[2]
_CHAN_ROOT = _ROOT / "third_party" / "chan.py"
if _CHAN_ROOT.is_dir() and str(_CHAN_ROOT) not in sys.path:
    sys.path.insert(0, str(_CHAN_ROOT))

OHLCV_COLS = ("open", "high", "low", "close", "volume")

# CPlotDriver 图层预设（递进展示）
PLOT_PRESET_CONFIG: dict[str, dict[str, bool]] = {
    "fx": {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": False,
        "plot_seg": False,
        "plot_eigen": False,
        "plot_zs": False,
        "plot_macd": False,
        "plot_mean": False,
        "plot_channel": False,
        "plot_bsp": False,
        "plot_extrainfo": False,
        "plot_demark": False,
        "plot_marker": False,
        "plot_rsi": False,
        "plot_kdj": False,
    },
    "bi": {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": True,
        "plot_seg": False,
        "plot_zs": False,
        "plot_bsp": False,
    },
    "zs": {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": True,
        "plot_seg": True,
        "plot_zs": True,
        "plot_bsp": False,
    },
    "bsp": {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": True,
        "plot_seg": True,
        "plot_zs": True,
        "plot_bsp": True,
    },
    "full": {
        "plot_kline": True,
        "plot_kline_combine": True,
        "plot_bi": True,
        "plot_seg": True,
        "plot_eigen": False,
        "plot_zs": True,
        "plot_macd": False,
        "plot_mean": False,
        "plot_channel": False,
        "plot_bsp": True,
        "plot_extrainfo": False,
        "plot_demark": False,
        "plot_marker": False,
        "plot_rsi": False,
        "plot_kdj": False,
    },
}


def _klu_to_ts(klu) -> pd.Timestamp:
    t = klu.time
    return pd.Timestamp(t.year, t.month, t.day)


def _align_to_index(ts: pd.Timestamp, index: pd.DatetimeIndex) -> pd.Timestamp | None:
    if ts in index:
        return ts
    n = ts.normalize()
    if n in index:
        return n
    pos = index.searchsorted(n)
    if pos < len(index):
        return index[pos]
    return None


def _bsp_signal_value(bsp) -> int:
    """chan_signal 取值：3/-3 为三买/三卖，1/2 为一买/二买。"""
    mains = {t.main_type() for t in bsp.type}
    if bsp.is_buy:
        if "3" in mains:
            return 3
        if "2" in mains:
            return 2
        if "1" in mains:
            return 1
        return 0
    if "3" in mains:
        return -3
    return 0


def _df_cache_key(code: str, lv) -> str:
    from DataAPI.DfApi import _df_cache_key as vendor_key
    return vendor_key(code, lv)


def _put_df_cache(code: str, lv, frame: pd.DataFrame) -> None:
    from DataAPI import DfApi as DfApiModule
    DfApiModule._DF_CACHE[_df_cache_key(code, lv)] = frame


def _pop_df_cache(cache_key: str) -> None:
    from DataAPI import DfApi as DfApiModule
    prefix = f"{cache_key}::"
    for key in list(DfApiModule._DF_CACHE):
        if key == cache_key or key.startswith(prefix):
            DfApiModule._DF_CACHE.pop(key, None)


def _split_chan_config(cchan_config: dict | None) -> tuple[dict, dict]:
    """剥离以 '_' 开头的项目侧键，剩余才传入 CChanConfig。"""
    raw = dict(cchan_config or {})
    vendor = {k: v for k, v in raw.items() if not str(k).startswith("_")}
    local = {k: v for k, v in raw.items() if str(k).startswith("_")}
    return vendor, local


def resample_weekly_ohlcv(daily: pd.DataFrame) -> pd.DataFrame:
    """A 股日线聚合为周线（周五标签），便于与 vendor 父子 K 对齐。"""
    return (
        daily[list(OHLCV_COLS)]
        .resample("W-FRI")
        .agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        })
        .dropna()
    )


def build_cchan(
    ohlcv: pd.DataFrame,
    cache_key: str,
    cchan_config: dict | None = None,
) -> tuple[Any, Any]:
    """
    将 OHLCV DataFrame 送入 CChan（日线级别），返回 (chan, kl)。

    调用方负责在用完后 `_pop_df_cache(cache_key)` 清理 DfApi 缓存。
    """
    from Chan import CChan
    from ChanConfig import CChanConfig
    from Common.CEnum import AUTYPE, KL_TYPE
    from DataAPI import DfApi as DfApiModule

    need = set(OHLCV_COLS)
    if not need.issubset(ohlcv.columns):
        raise ValueError(f"build_cchan 缺少列: {need - set(ohlcv.columns)}")

    frame = ohlcv[list(OHLCV_COLS)].copy()
    DfApiModule._DF_CACHE[cache_key] = frame
    _put_df_cache(cache_key, KL_TYPE.K_DAY, frame)
    vendor_cfg, _ = _split_chan_config(cchan_config)
    cfg = CChanConfig(vendor_cfg)
    chan = CChan(
        code=cache_key,
        data_src="custom:DfApi.DfApi",
        lv_list=[KL_TYPE.K_DAY],
        config=cfg,
        autype=AUTYPE.QFQ,
    )
    kl = chan[KL_TYPE.K_DAY]
    return chan, kl


def build_cchan_qjt(
    daily_ohlcv: pd.DataFrame,
    ts_code: str,
    cchan_config: dict | None = None,
) -> tuple[Any, Any, Any]:
    """
    vendor 双级区间套：lv_list=[周线, 日线] 联立 CChan，返回 (chan, kl_week, kl_day)。
    """
    from Chan import CChan
    from ChanConfig import CChanConfig
    from Common.CEnum import AUTYPE, KL_TYPE

    daily = daily_ohlcv[list(OHLCV_COLS)].copy()
    weekly = resample_weekly_ohlcv(daily)
    if len(weekly) < 5:
        raise ValueError("区间套模式需要足够长的日线以合成周线")

    vendor_cfg, local = _split_chan_config(cchan_config)
    vendor_cfg = dict(vendor_cfg)
    # 合成周线与次级别日 K 对齐校验放宽（仍保留父子 K 联立）
    vendor_cfg.setdefault("kl_data_check", False)
    vendor_cfg.setdefault("print_warning", local.get("_print_warning", False))

    _put_df_cache(ts_code, KL_TYPE.K_WEEK, weekly)
    _put_df_cache(ts_code, KL_TYPE.K_DAY, daily)
    cfg = CChanConfig(vendor_cfg)
    chan = CChan(
        code=ts_code,
        data_src="custom:DfApi.DfApi",
        lv_list=[KL_TYPE.K_WEEK, KL_TYPE.K_DAY],
        config=cfg,
        autype=AUTYPE.QFQ,
    )
    return chan, chan[KL_TYPE.K_WEEK], chan[KL_TYPE.K_DAY]


def _latest_zs_before_bi(kl, bi_idx: int):
    """取末端笔索引小于 bi_idx 的最后一个中枢（用于信号日附带 ZG/ZD）。"""
    best = None
    for zs in kl.zs_list:
        eb = zs.end_bi
        if eb is None:
            continue
        if eb.idx < bi_idx:
            if best is None or eb.idx > best.end_bi.idx:
                best = zs
    return best


def _zs_records(kl, index: pd.DatetimeIndex) -> list[dict]:
    """从 CChan 中枢列表抽出周线趋势用的区间记录。"""
    records: list[dict] = []
    for zs in kl.zs_list:
        if zs.begin_bi is None or zs.end_bi is None:
            continue
        t0 = _klu_to_ts(zs.begin_bi.get_begin_klu())
        t1 = _klu_to_ts(zs.end_bi.get_end_klu())
        if t0 > t1:
            t0, t1 = t1, t0
        start = _align_to_index(t0, index)
        if start is None:
            continue
        end = _align_to_index(t1, index) or index[-1]
        bi_cnt = len(zs.bi_lst) if zs.bi_lst else max(1, zs.end_bi.idx - zs.begin_bi.idx + 1)
        records.append({
            "start_date": start,
            "end_date": end,
            "ZG": float(zs.high),
            "ZD": float(zs.low),
            "bi_count": bi_cnt,
        })
    return records


def compute_weekly_trend_series(weekly_df: pd.DataFrame, kl) -> pd.Series:
    """
    在周线索引上计算趋势方向（1 上升 / -1 下跌 / 0 震荡）。
    """
    weekly_trend = pd.Series(0, index=weekly_df.index, dtype=int)
    records = _zs_records(kl, weekly_df.index)

    if len(records) >= 2:
        for i in range(1, len(records)):
            curr, prev = records[i], records[i - 1]
            if curr["ZG"] > prev["ZG"] and curr["ZD"] > prev["ZD"]:
                trend = 1
            elif curr["ZG"] < prev["ZG"] and curr["ZD"] < prev["ZD"]:
                trend = -1
            else:
                trend = 0
            mask = weekly_trend.index >= curr["start_date"]
            weekly_trend.loc[mask] = trend

    if records:
        for zs in records:
            for date in weekly_df.index:
                if date < zs["start_date"]:
                    continue
                if weekly_trend.loc[date] != 0:
                    continue
                close = float(weekly_df.loc[date, "close"])
                if close > zs["ZG"]:
                    weekly_trend.loc[date] = 1
                elif close < zs["ZD"]:
                    weekly_trend.loc[date] = -1

    if len(weekly_df) >= 20:
        ma20 = weekly_df["close"].rolling(20).mean()
        for idx in range(20, len(weekly_df)):
            date = weekly_df.index[idx]
            if weekly_trend.loc[date] != 0:
                continue
            c = float(weekly_df["close"].iloc[idx])
            m = float(ma20.iloc[idx])
            if np.isnan(m):
                continue
            if c > m:
                weekly_trend.loc[date] = 1
            elif c < m:
                weekly_trend.loc[date] = -1

    return weekly_trend


def compute_weekly_trend_on_daily(
    feed_df: pd.DataFrame,
    ts_code: str,
    cchan_config: dict | None = None,
    *,
    kl_week=None,
) -> pd.Series:
    """周线趋势 ffill 到日线；可传入区间套联立后的 kl_week，否则单独跑周线 CChan。"""
    weekly = resample_weekly_ohlcv(feed_df)
    if len(weekly) < 20:
        return pd.Series(0, index=feed_df.index, dtype=int)

    if kl_week is not None:
        wt = compute_weekly_trend_series(weekly, kl_week)
        return wt.reindex(feed_df.index, method="ffill").fillna(0).astype(int)

    cache_key = f"{ts_code}__W"
    try:
        _, kl = build_cchan(weekly, cache_key, cchan_config)
        wt = compute_weekly_trend_series(weekly, kl)
        return wt.reindex(feed_df.index, method="ffill").fillna(0).astype(int)
    finally:
        _pop_df_cache(cache_key)


def _apply_chan_columns(df: pd.DataFrame, kl) -> None:
    """将 kl 的买卖点与中枢映射到 df（原地写入 chan_* 列）。"""
    idx = df.index
    for bsp in kl.bs_point_lst.bsp_iter_v2():
        sig = _bsp_signal_value(bsp)
        if sig == 0:
            continue
        ts = _klu_to_ts(bsp.klu)
        row_dt = _align_to_index(ts, idx)
        if row_dt is None:
            continue
        df.loc[row_dt, "chan_signal"] = sig
        zs = _latest_zs_before_bi(kl, bsp.bi.idx)
        if zs is not None:
            df.loc[row_dt, "chan_zg"] = float(zs.high)
            df.loc[row_dt, "chan_zd"] = float(zs.low)

    for zs in kl.zs_list:
        if zs.begin_bi is None or zs.end_bi is None:
            continue
        t0 = _klu_to_ts(zs.begin_bi.get_begin_klu())
        t1 = _klu_to_ts(zs.end_bi.get_end_klu())
        if t0 > t1:
            t0, t1 = t1, t0
        mask = (idx >= t0) & (idx <= t1)
        zg, zd = float(zs.high), float(zs.low)
        df.loc[mask, "chan_zg"] = df.loc[mask, "chan_zg"].fillna(zg)
        df.loc[mask, "chan_zd"] = df.loc[mask, "chan_zd"].fillna(zd)

    df["chan_zg"] = df["chan_zg"].ffill()
    df["chan_zd"] = df["chan_zd"].ffill()


def prepare_chan_feed(
    feed_df: pd.DataFrame,
    ts_code: str,
    cchan_config: dict | None = None,
    *,
    with_weekly_trend: bool = True,
    mtf_engine: str = "resample",
) -> pd.DataFrame:
    """
    在 _build_feed 得到的 DataFrame 上增加 chan_signal / chan_zg / chan_zd / weekly_trend。

    参数
    ----
    feed_df : 须含 open, high, low, close, volume, atr；索引为交易日 DatetimeIndex。
    ts_code : 标的代码，与 DataHub 一致。
    cchan_config : 传给 chan.py CChanConfig 的字典；`_qjt_mtf: true` 强制区间套联立。
    with_weekly_trend : 是否计算周线趋势列（画图场景可关）。
    mtf_engine : `resample`（默认，日线单级+独立周线）或 `qjt`（双级 lv_list 联立）。

    返回
    ----
    与 feed_df 同索引的副本，附加缠论列；若 CChan 未产生买卖点则 chan_signal 全 0。
    """
    df = feed_df.copy()
    if not set(OHLCV_COLS).issubset(df.columns):
        raise ValueError(f"prepare_chan_feed 缺少列: {set(OHLCV_COLS) - set(df.columns)}")

    ohlcv = df[list(OHLCV_COLS)].copy()
    _, local = _split_chan_config(cchan_config)
    use_qjt = mtf_engine == "qjt" or bool(local.get("_qjt_mtf"))

    df["chan_signal"] = 0
    df["chan_zg"] = np.nan
    df["chan_zd"] = np.nan
    df["weekly_trend"] = 0
    df["chan_qjt"] = 0

    try:
        if use_qjt:
            _, kl_week, kl_day = build_cchan_qjt(ohlcv, ts_code, cchan_config)
            _apply_chan_columns(df, kl_day)
            if with_weekly_trend:
                df["weekly_trend"] = compute_weekly_trend_on_daily(
                    df, ts_code, cchan_config, kl_week=kl_week,
                )
        else:
            _, kl_day = build_cchan(ohlcv, ts_code, cchan_config)
            _apply_chan_columns(df, kl_day)
            if with_weekly_trend:
                df["weekly_trend"] = compute_weekly_trend_on_daily(df, ts_code, cchan_config)

        qjt_mask = (df["chan_signal"] == 3) & (df["weekly_trend"] == 1)
        df.loc[qjt_mask, "chan_qjt"] = 1
    finally:
        _pop_df_cache(ts_code)

    return df


def chan_structure_stats(kl) -> dict[str, int]:
    """控制台统计：合并 K、笔、中枢、买卖点、分型近似数。"""
    klc_count = len(kl.lst)
    bi_count = len(kl.bi_list)
    zs_count = len(kl.zs_list)
    bsp_count = sum(1 for _ in kl.bs_point_lst.bsp_iter_v2())
    fractal_count = 0
    for klc in kl.lst:
        if not hasattr(klc, "fx") or klc.fx is None:
            continue
        fn = klc.fx.name if hasattr(klc.fx, "name") else str(klc.fx)
        fn = fn.upper()
        if "TOP" in fn or "BOTTOM" in fn:
            fractal_count += 1
    return {
        "klc_count": klc_count,
        "bi_count": bi_count,
        "zs_count": zs_count,
        "bsp_count": bsp_count,
        "fractal_count": fractal_count,
    }


def plot_chan_structure(
    chan,
    out_path: Path,
    *,
    preset: str = "full",
    x_range: int = 200,
    plot_para: dict | None = None,
) -> Path:
    """
    使用 vendor CPlotDriver 输出缠论结构图（Agg 后端，无 GUI）。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from Plot.PlotDriver import CPlotDriver

    matplotlib.rcParams["font.sans-serif"] = ["SimHei"]
    matplotlib.rcParams["axes.unicode_minus"] = False

    if preset not in PLOT_PRESET_CONFIG:
        raise ValueError(f"未知 preset: {preset}，可选 {list(PLOT_PRESET_CONFIG)}")

    base_para: dict = {
        "figure": {"x_range": int(x_range)},
        "bi": {},
        "seg": {},
    }
    if plot_para:
        for key in ("figure", "bi", "seg", "bsp", "marker"):
            if key in plot_para:
                base_para[key] = {**base_para.get(key, {}), **plot_para[key]}

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    driver = CPlotDriver(
        chan,
        plot_config=deepcopy(PLOT_PRESET_CONFIG[preset]),
        plot_para=base_para,
    )
    driver.save2img(str(out_path))
    plt.close(driver.figure)
    return out_path


def bi_slope_before_date(kl, sig_date: pd.Timestamp) -> float:
    """三买日前最后一笔向上笔的日均涨幅（百分比），缠论 ML 特征之一。"""
    best_slope = 0.0
    for bi in reversed(kl.bi_list):
        if not bi.is_up():
            continue
        end_ts = _klu_to_ts(bi.get_end_klu())
        if end_ts > sig_date:
            continue
        start_ts = _klu_to_ts(bi.get_begin_klu())
        days = max((end_ts - start_ts).days, 1)
        sp = float(bi.get_begin_val())
        ep = float(bi.get_end_val())
        if sp <= 0:
            break
        best_slope = (ep - sp) / sp / days * 100.0
        break
    return best_slope


def zs_features_at_bi(kl, bi_idx: int, price: float) -> tuple[float, int, int]:
    """返回 (zs_height_ratio, zs_width_days, bi_in_zs)。"""
    zs = _latest_zs_before_bi(kl, bi_idx)
    if zs is None or price <= 0:
        return 0.0, 0, 0
    zg, zd = float(zs.high), float(zs.low)
    ratio = (zg - zd) / price
    t0 = _klu_to_ts(zs.begin_bi.get_begin_klu())
    t1 = _klu_to_ts(zs.end_bi.get_end_klu())
    width = max((t1 - t0).days, 0)
    bi_cnt = len(zs.bi_lst) if zs.bi_lst else max(1, zs.end_bi.idx - zs.begin_bi.idx + 1)
    return ratio, width, bi_cnt
