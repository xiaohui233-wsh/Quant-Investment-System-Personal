# -*- coding: utf-8 -*-
"""技术策略信号逻辑（无 Backtrader），与自研 broker 回测配合。"""
from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd
import talib as ta

from src.timing.adx import adx_atr


class TechniqueLogic(ABC):
    use_chandelier: bool = True

    def __init__(self, cfg: dict, settings: dict):
        self.cfg = cfg
        self.settings = settings
        self._feed: pd.DataFrame | None = None
        self._code = ""

    def bind(self, code: str, feed: pd.DataFrame) -> None:
        self._code = code
        self._feed = feed
        self.prepare(feed)

    @abstractmethod
    def prepare(self, feed: pd.DataFrame) -> None:
        pass

    @abstractmethod
    def decide(
        self,
        date: pd.Timestamp,
        row: pd.Series,
        prev: pd.Series,
        held: bool,
    ) -> tuple[str, str]:
        return "hold", ""

    def on_buy_signal(self, date: pd.Timestamp, row: pd.Series, close: float) -> None:
        pass

    def on_sell_signal(self, date: pd.Timestamp, row: pd.Series) -> None:
        pass

    def on_bar_held(self, date: pd.Timestamp, row: pd.Series, position) -> None:
        pass

    def position_stop(self, close: float, row: pd.Series) -> float | None:
        return None


def _cross_up(a: pd.Series, b: pd.Series, i: int) -> bool:
    if i < 1:
        return False
    return float(a.iloc[i]) > float(b.iloc[i]) and float(a.iloc[i - 1]) <= float(b.iloc[i - 1])


def _cross_down(a: pd.Series, b: pd.Series, i: int) -> bool:
    if i < 1:
        return False
    return float(a.iloc[i]) < float(b.iloc[i]) and float(a.iloc[i - 1]) >= float(b.iloc[i - 1])


def _idx(feed: pd.DataFrame, date: pd.Timestamp) -> int:
    return int(feed.index.get_loc(date))


class DoubleMaLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        f, s = int(self.cfg["fast"]), int(self.cfg["slow"])
        c = feed["close"].astype(float)
        self._fast = c.rolling(f).mean()
        self._slow = c.rolling(s).mean()

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        if _cross_up(self._fast, self._slow, i):
            return "buy", f"MA{self.cfg['fast']}上穿MA{self.cfg['slow']}"
        if _cross_down(self._fast, self._slow, i):
            return "sell", f"MA{self.cfg['fast']}下穿MA{self.cfg['slow']}"
        return "hold", ""


class MacdLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        s, lg, sig = int(self.cfg["short"]), int(self.cfg["long"]), int(self.cfg["signal"])
        dif, dea, _ = ta.MACD(c, fastperiod=s, slowperiod=lg, signalperiod=sig)
        self._dif = pd.Series(dif, index=feed.index)
        self._dea = pd.Series(dea, index=feed.index)

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        if _cross_up(self._dif, self._dea, i):
            return "buy", "MACD金叉"
        if _cross_down(self._dif, self._dea, i):
            return "sell", "MACD死叉"
        return "hold", ""


class RsiLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        p = int(self.cfg["period"])
        self._rsi = pd.Series(ta.RSI(c, timeperiod=p), index=feed.index)

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        v = float(self._rsi.iloc[i])
        if pd.isna(v):
            return "hold", ""
        if v < float(self.cfg["oversold"]):
            return "buy", f"RSI={v:.1f} 超卖"
        if v > float(self.cfg["overbought"]):
            return "sell", f"RSI={v:.1f} 超买"
        return "hold", ""


class BollingerLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float)
        p, dev = int(self.cfg["period"]), float(self.cfg["devfactor"])
        mid = c.rolling(p).mean()
        std = c.rolling(p).std()
        self._top = mid + dev * std
        self._bot = mid - dev * std

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        close = float(row["close"])
        bot, top = float(self._bot.iloc[i]), float(self._top.iloc[i])
        if pd.isna(bot) or pd.isna(top):
            return "hold", ""
        if close < bot:
            return "buy", f"收盘{close:.2f}跌破下轨{bot:.2f}"
        if close > top:
            return "sell", f"收盘{close:.2f}升破上轨{top:.2f}"
        return "hold", ""


class BiasLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float)
        p = int(self.cfg["period"])
        self._sma = c.rolling(p).mean()

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        close, ma = float(row["close"]), float(self._sma.iloc[i])
        if pd.isna(ma) or ma == 0:
            return "hold", ""
        bias = (close - ma) / ma * 100.0
        if bias < float(self.cfg["buy_threshold"]):
            return "buy", f"BIAS={bias:.2f}% 超跌"
        if bias > float(self.cfg["sell_threshold"]):
            return "sell", f"BIAS={bias:.2f}% 超涨"
        return "hold", ""


class MomentumLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        p = int(self.cfg["period"])
        self._roc = pd.Series(ta.ROC(c, timeperiod=p), index=feed.index)

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        v = float(self._roc.iloc[i])
        if pd.isna(v):
            return "hold", ""
        th = float(self.cfg["threshold"])
        if v > th:
            return "buy", f"ROC={v:.2f}% 动量向上"
        if v < -th:
            return "sell", f"ROC={v:.2f}% 动量向下"
        return "hold", ""


class MacdDivergenceLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        lb = int(self.cfg["lookback"])
        s, lg, sig = int(self.cfg["fast"]), int(self.cfg["slow"]), int(self.cfg["signal"])
        dif, dea, _ = ta.MACD(c, fastperiod=s, slowperiod=lg, signalperiod=sig)
        self._dif = pd.Series(dif, index=feed.index)
        self._dea = pd.Series(dea, index=feed.index)
        low = feed["low"].astype(float)
        self._price_low = low.rolling(lb).min()
        self._macd_low = self._dif.rolling(lb).min()

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        dif, dea = float(self._dif.iloc[i]), float(self._dea.iloc[i])
        if not held:
            at_low = float(row["low"]) <= float(self._price_low.iloc[i]) * 1.01
            macd_h = dif > float(self._macd_low.iloc[i]) * 0.8
            if at_low and macd_h and dif > dea:
                return "buy", "底背离：价创新低而MACD未创新低且DIF>DEA"
            return "hold", ""
        if _cross_down(self._dif, self._dea, i):
            return "sell", "MACD死叉"
        return "hold", ""


class TurtleSimpleLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        ep, xp = int(self.cfg["entry_period"]), int(self.cfg["exit_period"])
        h, l = feed["high"].astype(float), feed["low"].astype(float)
        self._entry = h.rolling(ep).max().shift(1)
        self._exit = l.rolling(xp).min().shift(1)

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        close = float(row["close"])
        er, xr = float(self._entry.iloc[i]), float(self._exit.iloc[i])
        if pd.isna(er) or pd.isna(xr):
            return "hold", ""
        if not held:
            if close > er:
                return "buy", f"突破{self.cfg['entry_period']}日高{er:.2f}"
            return "hold", ""
        if close < xr:
            return "sell", f"跌破{self.cfg['exit_period']}日低{xr:.2f}"
        return "hold", ""


class TurtleAdxLogic(TurtleSimpleLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        super().prepare(feed)
        p = int(self.cfg["adx_period"])
        adf = adx_atr(feed[["high", "low", "close"]].astype(float), p)
        self._adx = adf["adx"]

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        adx_val = float(self._adx.iloc[i]) if pd.notna(self._adx.iloc[i]) else 0.0
        side, reason = super().decide(date, row, prev, held)
        if not held and side == "buy" and adx_val < float(self.cfg["adx_min"]):
            return "hold", f"ADX={adx_val:.1f}<{self.cfg['adx_min']:.0f} 拒绝入场"
        if not held and side == "buy":
            return "buy", f"突破{self.cfg['entry_period']}日高 ADX={adx_val:.1f}"
        return side, reason


class TurtleMtfLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        de, dx, wp = int(self.cfg["daily_entry"]), int(self.cfg["daily_exit"]), int(self.cfg["weekly_period"])
        h, l = feed["high"].astype(float), feed["low"].astype(float)
        c = feed["close"].astype(float)
        self._d_ent = h.rolling(de).max().shift(1)
        self._d_exit = l.rolling(dx).min().shift(1)
        wk = feed.resample("W-FRI").agg({"high": "max", "low": "min", "close": "last"})
        wk["wh"] = wk["high"].rolling(wp).max().shift(1)
        wk["wl"] = wk["low"].rolling(wp).min().shift(1)
        wk = wk.reindex(feed.index, method="ffill")
        self._wk = wk

    def _weekly_trend(self, i: int) -> str:
        row = self._wk.iloc[i]
        wc, wh, wl = float(row["close"]), float(row["wh"]), float(row["wl"])
        if pd.isna(wh) or pd.isna(wl):
            return "neutral"
        if wc > wh:
            return "up"
        if wc < wl:
            return "down"
        return "neutral"

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        close = float(row["close"])
        er, xr = float(self._d_ent.iloc[i]), float(self._d_exit.iloc[i])
        wt = self._weekly_trend(i)
        if pd.isna(er) or pd.isna(xr):
            return "hold", ""
        if not held:
            if wt == "down":
                return "hold", "周线趋势向下，禁止新开仓"
            if close > er:
                return "buy", f"日线突破{self.cfg['daily_entry']}日高 周线={wt}"
            return "hold", ""
        if wt == "down":
            return "sell", "周线转跌，趋势保护平仓"
        if close < xr:
            return "sell", f"跌破{self.cfg['daily_exit']}日低{xr:.2f}"
        return "hold", ""


class TurtleMlLogic(TurtleSimpleLogic):
    def __init__(self, cfg, settings, predictions: dict | None = None):
        super().__init__(cfg, settings)
        self._pred = predictions or {}

    def decide(self, date, row, prev, held):
        side, reason = super().decide(date, row, prev, held)
        if not held and side == "buy":
            d = date.date() if hasattr(date, "date") else date
            prob = float(self._pred.get(d, 0.0))
            th = float(self.cfg["ml_threshold"])
            if prob < th:
                return "hold", f"突破但ML概率{prob:.2f}<{th:.2f}"
            return "buy", f"突破+ML通过 概率={prob:.2f}"
        return side, reason


class MacdVolLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        s, lg, sig = int(self.cfg["short"]), int(self.cfg["long"]), int(self.cfg["signal"])
        vp = int(self.cfg["vol_period"])
        dif, dea, _ = ta.MACD(c, fastperiod=s, slowperiod=lg, signalperiod=sig)
        self._dif = pd.Series(dif, index=feed.index)
        self._dea = pd.Series(dea, index=feed.index)
        vol = feed["volume"].astype(float) if "volume" in feed.columns else pd.Series(0.0, index=feed.index)
        self._vol_ma = vol.rolling(vp).mean()
        self._peak: float | None = None

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        vol_ok = float(row.get("volume", 0)) > float(self.cfg["vol_mult"]) * float(self._vol_ma.iloc[i])
        if not held:
            self._peak = None
            if _cross_up(self._dif, self._dea, i) and vol_ok:
                return "buy", f"MACD金叉且量能>{self.cfg['vol_mult']}倍{self.cfg['vol_period']}日均量"
            return "hold", ""
        high = float(row["high"])
        self._peak = high if self._peak is None else max(self._peak, high)
        entry = float(self.cfg.get("_entry_px", row["close"]))
        peak_profit = (self._peak - entry) / entry * 100.0
        pullback = (self._peak - float(row["close"])) / self._peak * 100.0
        if peak_profit >= float(self.cfg["profit_trigger"]) and pullback >= float(self.cfg["pullback_exit"]):
            return "sell", f"利润锁定：盈利{peak_profit:.1f}%后自高点回落{pullback:.1f}%"
        if _cross_down(self._dif, self._dea, i):
            if self.cfg.get("sell_vol_filter") and not vol_ok:
                return "hold", "缩量死叉暂不卖"
            return "sell", "MACD死叉"
        return "hold", ""

    def on_buy_signal(self, date, row, close):
        self.cfg["_entry_px"] = close

    def on_sell_signal(self, date, row):
        self._peak = None
        self.cfg.pop("_entry_px", None)


class BollingerMidLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float)
        p, dev = int(self.cfg["period"]), float(self.cfg["devfactor"])
        mid = c.rolling(p).mean()
        std = c.rolling(p).std()
        self._top = mid + dev * std
        self._mid = mid
        self._bot = mid - dev * std
        self._bounced = False

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        close = float(row["close"])
        mid, bot, top = float(self._mid.iloc[i]), float(self._bot.iloc[i]), float(self._top.iloc[i])
        if not held:
            self._bounced = False
            if close < bot:
                return "buy", f"收盘{close:.2f}跌破下轨{bot:.2f}"
            return "hold", ""
        if close > top:
            return "sell", f"收盘{close:.2f}升破上轨{top:.2f}止盈"
        if not self._bounced and close > mid:
            self._bounced = True
            return "hold", f"越过中轨{mid:.2f}确认"
        if self._bounced and close < mid:
            return "sell", f"反弹夭折：越过中轨后跌回{mid:.2f}止损"
        return "hold", ""

    def on_sell_signal(self, date, row):
        self._bounced = False


class AdaptiveLogic(TechniqueLogic):
    def prepare(self, feed: pd.DataFrame) -> None:
        c = feed["close"].astype(float).values
        ap = int(self.cfg["adx_period"])
        adf = adx_atr(feed[["high", "low", "close"]].astype(float), ap)
        self._adx = adf["adx"]
        s, lg, sig = int(self.cfg["short"]), int(self.cfg["long"]), int(self.cfg["signal"])
        dif, dea, _ = ta.MACD(c, fastperiod=s, slowperiod=lg, signalperiod=sig)
        self._dif = pd.Series(dif, index=feed.index)
        self._dea = pd.Series(dea, index=feed.index)
        rp = int(self.cfg["rsi_period"])
        self._rsi = pd.Series(ta.RSI(c, timeperiod=rp), index=feed.index)

    def decide(self, date, row, prev, held):
        i = _idx(self._feed, date)
        adx_val = float(self._adx.iloc[i]) if pd.notna(self._adx.iloc[i]) else 0.0
        if adx_val > float(self.cfg["trend_th"]):
            if _cross_up(self._dif, self._dea, i):
                return "buy", f"趋势市MACD金叉 ADX={adx_val:.1f}"
            if _cross_down(self._dif, self._dea, i):
                return "sell", f"趋势市MACD死叉 ADX={adx_val:.1f}"
            return "hold", f"趋势市持有/观望 ADX={adx_val:.1f}"
        if adx_val < float(self.cfg["range_th"]):
            rsi = float(self._rsi.iloc[i])
            if not held:
                if float(self._rsi.iloc[i - 1]) < float(self.cfg["rsi_low"]) <= rsi:
                    return "buy", f"震荡市RSI回穿{self.cfg['rsi_low']:.0f} ADX={adx_val:.1f}"
                return "hold", f"震荡市观望 RSI={rsi:.1f}"
            if rsi > float(self.cfg["rsi_high"]):
                return "sell", f"震荡市RSI超买{rsi:.1f}"
            return "hold", f"震荡市持有 RSI={rsi:.1f}"
        return "hold", f"过渡区观望 ADX={adx_val:.1f}"


class ChanThirdBuyLogic(TechniqueLogic):
    use_chandelier = False

    def __init__(self, cfg, settings):
        super().__init__(cfg, settings)
        self._entry_px: float | None = None
        self._fixed_stop: float | None = None

    def decide(self, date, row, prev, held):
        sig = int(row["chan_signal"]) if pd.notna(row.get("chan_signal")) else 0
        close = float(row["close"])
        if not held:
            if sig == 3:
                return "buy", "缠论三买"
            return "hold", ""
        if self._fixed_stop is not None and close < self._fixed_stop:
            return "sell", "跌破止损(ZG或比例)"
        if self._entry_px and (close / self._entry_px - 1.0) >= float(self.cfg["take_profit_pct"]):
            return "sell", f"止盈{self.cfg['take_profit_pct']:.0%}"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""

    def on_buy_signal(self, date, row, close):
        self._entry_px = close
        zg = float(row["chan_zg"]) if pd.notna(row.get("chan_zg")) else float("nan")
        if self.cfg.get("use_chan_stop") and not pd.isna(zg) and zg > 0:
            self._fixed_stop = zg
        else:
            self._fixed_stop = close * float(self.cfg["fallback_stop_pct"])

    def on_sell_signal(self, date, row):
        self._entry_px = None
        self._fixed_stop = None

    def position_stop(self, close, row):
        return self._fixed_stop


class ChanThirdBuyMtfLogic(ChanThirdBuyLogic):
    def decide(self, date, row, prev, held):
        sig = int(row["chan_signal"]) if pd.notna(row.get("chan_signal")) else 0
        wt = int(row["weekly_trend"]) if pd.notna(row.get("weekly_trend")) else 0
        if not held:
            if sig == 3 and wt == 1:
                return "buy", "缠论三买+周线上升"
            if sig == 3:
                return "hold", f"三买但周线未过滤 trend={wt}"
            return "hold", ""
        return super().decide(date, row, prev, held)


class ChanThirdBuyQjtLogic(ChanThirdBuyLogic):
    def decide(self, date, row, prev, held):
        qjt = int(row["chan_qjt"]) if pd.notna(row.get("chan_qjt")) else 0
        sig = int(row["chan_signal"]) if pd.notna(row.get("chan_signal")) else 0
        if not held:
            if qjt == 1:
                return "buy", "缠论三买区间套"
            if sig == 3:
                wt = int(row["weekly_trend"]) if pd.notna(row.get("weekly_trend")) else 0
                return "hold", f"三买未过区间套过滤 trend={wt}"
            return "hold", ""
        return super().decide(date, row, prev, held)


class ChanThirdBuyMlLogic(ChanThirdBuyLogic):
    def __init__(self, cfg, settings, predictions: dict | None = None):
        super().__init__(cfg, settings)
        self._pred = predictions or {}

    def decide(self, date, row, prev, held):
        sig = int(row["chan_signal"]) if pd.notna(row.get("chan_signal")) else 0
        if not held:
            if sig != 3:
                return "hold", ""
            d = date.date() if hasattr(date, "date") else date
            prob = float(self._pred.get(d, 0.0))
            th = float(self.cfg["ml_threshold"])
            if prob < th:
                return "hold", f"三买但ML概率{prob:.2f}<{th:.2f}"
            return "buy", f"缠论三买+ML通过 概率={prob:.2f}"
        return super().decide(date, row, prev, held)


class ChanThirdBuyTrailLogic(TechniqueLogic):
    use_chandelier = False

    def __init__(self, cfg, settings):
        super().__init__(cfg, settings)
        self._entry_px: float | None = None
        self._stop_px: float | None = None
        self._highest: float | None = None

    def decide(self, date, row, prev, held):
        sig = int(row["chan_signal"]) if pd.notna(row.get("chan_signal")) else 0
        close = float(row["close"])
        if not held:
            if sig == 3:
                return "buy", "缠论三买"
            return "hold", ""
        if self._entry_px is None:
            return "hold", ""
        if self._highest is None or close > self._highest:
            self._highest = close
        profit_pct = close / self._entry_px - 1.0
        stop = self._stop_px or 0.0
        if profit_pct >= float(self.cfg["lock_profit_pct"]):
            stop = max(stop, self._entry_px * (1.0 + float(self.cfg["lock_amount_pct"])))
        elif profit_pct >= float(self.cfg["breakeven_pct"]):
            stop = max(stop, self._entry_px)
        atr_val = float(row["atr"]) if pd.notna(row.get("atr")) else 0.0
        if atr_val > 0 and self._highest is not None:
            stop = max(stop, self._highest - atr_val * float(self.cfg["atr_exit_mult"]))
        self._stop_px = stop
        if stop > 0 and close < stop:
            return "sell", "跟踪/阶梯止损"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""

    def on_buy_signal(self, date, row, close):
        self._entry_px = close
        self._highest = close
        zg = float(row["chan_zg"]) if pd.notna(row.get("chan_zg")) else float("nan")
        if self.cfg.get("use_chan_stop") and not pd.isna(zg) and zg > 0:
            self._stop_px = zg
        else:
            self._stop_px = close * float(self.cfg["fallback_stop_pct"])

    def on_sell_signal(self, date, row):
        self._entry_px = None
        self._stop_px = None
        self._highest = None

    def position_stop(self, close, row):
        return self._stop_px


LOGIC_BY_KEY: dict[str, type[TechniqueLogic]] = {
    "double_ma": DoubleMaLogic,
    "macd": MacdLogic,
    "rsi": RsiLogic,
    "bollinger": BollingerLogic,
    "bias": BiasLogic,
    "momentum": MomentumLogic,
    "macd_divergence": MacdDivergenceLogic,
    "macd_vol": MacdVolLogic,
    "bollinger_mid": BollingerMidLogic,
    "adaptive": AdaptiveLogic,
    "turtle_simple": TurtleSimpleLogic,
    "turtle_adx": TurtleAdxLogic,
    "turtle_mtf": TurtleMtfLogic,
    "turtle_ml": TurtleMlLogic,
    "chan_third_buy": ChanThirdBuyLogic,
    "chan_third_buy_trail": ChanThirdBuyTrailLogic,
    "chan_third_buy_mtf": ChanThirdBuyMtfLogic,
    "chan_third_buy_qjt": ChanThirdBuyQjtLogic,
    "chan_third_buy_ml": ChanThirdBuyMlLogic,
}


def build_logic(
    strategy_key: str,
    cfg: dict,
    settings: dict,
    feed_df: pd.DataFrame,
    predictions: dict,
) -> TechniqueLogic:
    cls = LOGIC_BY_KEY.get(strategy_key)
    if cls is None:
        raise KeyError(f"策略 {strategy_key} 无自研逻辑实现")
    if strategy_key in ("turtle_ml", "chan_third_buy_ml"):
        return cls(cfg, settings, predictions)
    return cls(cfg, settings)
