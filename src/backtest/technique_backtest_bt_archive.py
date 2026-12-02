# -*- coding: utf-8 -*-
"""
技术策略回测（Backtrader 引擎，归档路径，主路径见 technique_backtest.py）。
内置单票技术策略迁移整合（7 个基础 + 3 个 MACD 量价增强），规则按项目统一：
  - 数据：DataHub MySQL 前复权行情，ATR 用 src.timing.adx.atr 预计算为附加 line，日线量 vol 同步入 feed
  - 仓位：src.risk.atr_sizer.size_shares（ProjectSizer），替代全仓 PercentSizer
  - 止损：吊灯棘轮 ATR 止损（收盘价-k*ATR，只升不降），买入成交后挂 bt.Order.Stop 卖单并逐日上移
    （下一根 bar 生效，天然 T+1；Backtrader 内策略用 bt.indicators）
  - 费用：src.market_rules 佣金/过户费/印花税（AShareCommInfo）
  - 自定义策略：technique.custom_dir 下放 .py（STRATEGY_META + Strategy 类）自动加载；
    继承 TechniqueBaseStrategy 并实现 decide() 可获得信号记录与 ATR 止损，
    直接继承 bt.Strategy 的旧式插件策略也可运行（引擎层 TradeRecorder 记录净值与成交）
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import backtrader as bt
import matplotlib.pyplot as plt
import pandas as pd

from src.backtest.metrics import summarize
from src.backtest.timing_backtest import _plot_nav
from src.data.hub import DataHub
from src.market_rules import commission_fee, is_etf, stamp_rate, transfer_fee
from src.paths import OUTPUT_DIR
from src.risk.atr_sizer import size_shares
from src.timing.adx import atr as atr_series

plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
plt.rcParams["axes.unicode_minus"] = False

ROOT = Path(__file__).resolve().parents[2]


# ============================================================
# 数据馈送：日线 + 预计算 ATR 附加 line
# ============================================================

class BarsFeed(bt.feeds.PandasData):
    """qfq 日线 + 项目 atr() 预计算列，供 Sizer 定仓与 ATR 止损使用。"""

    lines = ("atr", "chan_signal", "chan_zg", "chan_zd", "weekly_trend", "chan_qjt")
    params = (
        ("atr", -1),
        ("chan_signal", -1),
        ("chan_zg", -1),
        ("chan_zd", -1),
        ("weekly_trend", -1),
        ("chan_qjt", -1),
    )


# ============================================================
# 项目规则接入：费用与仓位
# ============================================================

class AShareCommInfo(bt.CommInfoBase):
    """A股费用：佣金(含最低5元)+股票过户费，卖出加印花税；ETF 免印花/过户。

    印花税率按 date_holder 中的信号日判断（订单实际成交在次日开盘，
    跨 2023-08-28 降税日时可能与成交日差一天，影响可忽略）。
    """

    params = (
        ("settings", None),
        ("ts_code", ""),
        ("date_holder", None),
    )

    def _getcommission(self, size, price, pseudoexec):
        settings = self.p.settings
        amount = abs(size) * price
        etf = is_etf(self.p.ts_code)
        comm = commission_fee(
            amount, settings["costs"]["commission_rate"], settings["costs"]["min_commission"]
        )
        xfer = 0.0 if etf else transfer_fee(amount, settings)
        if size > 0:
            return comm + xfer
        date = (self.p.date_holder or {}).get("trade_date")
        if date is None:
            date = pd.Timestamp(settings["backtest"].get("end_date") or "2026-12-31")
        stamp = 0.0 if etf else amount * stamp_rate(pd.Timestamp(date), settings)
        return comm + xfer + stamp


class ProjectSizer(bt.Sizer):
    """项目 ATR 风险仓位：size_shares 统一约束 risk_pct/单票权重/总仓位/整手。"""

    params = (
        ("settings", None),
        ("ts_code", ""),
    )

    def _getsizing(self, comminfo, cash, data, isbuy):
        if not isbuy:
            return 0
        nav = self.broker.getvalue()
        px = float(data.close[0])
        atr_val = float(data.atr[0])
        if pd.isna(atr_val) or atr_val <= 0 or px <= 0:
            return 0
        try:
            return size_shares(nav, px, atr_val, self.p.ts_code, self.p.settings, 0.0, 0)
        except ValueError:
            return 0


# ============================================================
# 引擎级记录器：对任意策略类生效（含内置旧式自定义策略）
# ============================================================

class TradeRecorder(bt.Analyzer):
    """逐日记录净值/现金/持仓；成交明细按 market_rules 拆分费用，
    列口径与 src.backtest.broker 输出一致（fee 拆分用于报表，现金扣减由 CommInfo 完成）。"""

    params = (
        ("settings", None),
        ("ts_code", ""),
    )

    def __init__(self):
        self.nav_rows: list[dict] = []
        self.trade_rows: list[dict] = []

    def next(self):
        dt = self.strategy.data.datetime.date(0)
        self.nav_rows.append({
            "date": dt,
            "nav": float(self.strategy.broker.getvalue()),
            "cash": float(self.strategy.broker.getcash()),
            "shares": int(self.strategy.position.size),
        })

    def notify_order(self, order):
        if order.status != order.Completed:
            return
        settings = self.p.settings
        dt = self.strategy.data.datetime.date(0)
        px = float(order.executed.price)
        shares = abs(int(order.executed.size))
        amount = shares * px
        etf = is_etf(self.p.ts_code)
        comm = commission_fee(
            amount, settings["costs"]["commission_rate"], settings["costs"]["min_commission"]
        )
        xfer = 0.0 if etf else transfer_fee(amount, settings)
        # 印花税仅卖出收取；报告按成交日费率拆分，与 CommInfo 按信号日扣现金跨降税日最多差一天
        stamp = 0.0 if (etf or order.isbuy()) else amount * stamp_rate(pd.Timestamp(dt), settings)
        reason_map = getattr(self.strategy, "_reason_by_ref", {})
        reason = (
            reason_map.get(order.ref)
            or getattr(self.strategy, "_order_reason", "")
            or ("buy" if order.isbuy() else "sell")
        )
        self.trade_rows.append({
            "date": dt,
            "ts_code": self.p.ts_code,
            "side": "buy" if order.isbuy() else "sell",
            "price": px,
            "shares": shares,
            "amount": amount,
            "commission": comm,
            "transfer_fee": xfer,
            "stamp_tax": stamp,
            "reason": reason,
            "leg": "technique",
        })


# ============================================================
# 策略基类：信号驱动开平仓 + 项目 ATR 止损
# ============================================================

class TechniqueBaseStrategy(bt.Strategy):
    """内置策略公共基类。子类只实现 decide() -> (side, reason)，side in buy/sell/hold。"""

    params = (
        ("settings", None),
        ("ts_code", ""),
        ("cfg", {}),
        ("date_holder", None),
        ("eval_start", None),  # 早于该日只跑指标、不下单（ML 样本外测 2025 用）
        ("use_chandelier_stop", True),  #  False：由子类自管平仓与止损（如缠论 ZG 止损）
    )

    def __init__(self):
        self._picks_log: list[dict] = []
        self._reason_by_ref: dict = {}   # 订单 ref -> 信号原因，避免止损挂单覆盖买入原因
        self._stop_order = None
        self._stop_price: float | None = None   # 当前吊灯止损价，棘轮只升不降
        self._closing = False                   # 清仓单在途标记，抑制棘轮补挂止损

    def next(self):
        dt = self.data.datetime.date(0)
        if self.p.date_holder is not None:
            self.p.date_holder["trade_date"] = dt
        if self.p.eval_start:
            if dt < pd.Timestamp(self.p.eval_start).date():
                return
        side, reason = self.decide()
        self._picks_log.append({
            "date": dt,
            "ts_code": self.p.ts_code,
            "side": side,
            "reason": reason,
            "close": float(self.data.close[0]),
        })
        if not self.position:
            self._closing = False
            self._stop_price = None
            if side == "buy":
                self._buy(reason)
        else:
            if side == "sell":
                self._close_position(reason)
            if self.p.use_chandelier_stop:
                self._track_stop()

    def decide(self):
        return "hold", ""

    def _buy(self, reason: str) -> None:
        if self.p.use_chandelier_stop:
            atr_val = float(self.data.atr[0])
            if pd.isna(atr_val) or atr_val <= 0:
                return  # ATR 未就绪，无法定仓与吊灯止损
        size = self.getsizing()
        if size <= 0:
            return
        order = self.buy(size=size)
        self._reason_by_ref[order.ref] = reason

    def _close_position(self, reason: str) -> None:
        self._closing = True  # 清仓单在途时棘轮不再补挂止损，防止清仓成交后止损单开出空头
        if self._stop_order is not None:
            self.cancel(self._stop_order)
            self._stop_order = None
        order = self.close()
        self._reason_by_ref[order.ref] = reason

    def _chandelier_stop(self) -> float | None:
        """吊灯止损位：收盘价 - k*ATR；ATR 未就绪返回 None。"""
        atr_val = float(self.data.atr[0])
        if pd.isna(atr_val) or atr_val <= 0:
            return None
        mult = float(self.p.settings["account"]["atr_stop_mult"])
        return float(self.data.close[0]) - mult * atr_val

    def _place_stop(self) -> None:
        """买入成交回调：挂初始吊灯止损；ATR 未就绪时由 _track_stop 逐日补挂。"""
        stop = self._chandelier_stop()
        if stop is None:
            return
        self._place_stop_at(stop)

    def _track_stop(self) -> None:
        """棘轮：新止损位高于当前止损价则撤旧挂新，只升不降；未挂上的在此补挂。"""
        if self._closing:
            return
        stop = self._chandelier_stop()
        if stop is None:
            return
        if self._stop_order is None:
            # 首挂，或止损单异常终止后补挂；沿用已记录止损价保持棘轮不降
            base = self._stop_price if self._stop_price is not None else stop
            self._place_stop_at(max(base, stop))
            return
        if stop > self._stop_price:
            self.cancel(self._stop_order)
            self._stop_order = None
            self._place_stop_at(stop)

    def _place_stop_at(self, stop: float) -> None:
        if self.position.size <= 0:
            return
        order = self.sell(
            size=self.position.size, exectype=bt.Order.Stop, price=stop
        )
        self._reason_by_ref[order.ref] = "ATR止损"
        self._stop_order = order
        self._stop_price = stop

    def notify_order(self, order):
        if order.status not in (
            order.Completed, order.Canceled, order.Margin, order.Rejected, order.Expired
        ):
            return
        if self.p.use_chandelier_stop and order.isbuy() and order.status == order.Completed:
            self._place_stop()
        if self._stop_order is not None and order.ref == self._stop_order.ref:
            self._stop_order = None


# ============================================================
# 7 个基础内置策略
# ============================================================

class DoubleMAStrategy(TechniqueBaseStrategy):
    """双均线：快线上穿慢线买入，下穿卖出。"""
    params = (("fast", 10), ("slow", 30))

    def __init__(self):
        super().__init__()
        self.ma_fast = bt.indicators.SMA(self.data.close, period=self.p.fast)
        self.ma_slow = bt.indicators.SMA(self.data.close, period=self.p.slow)
        self.cross = bt.indicators.CrossOver(self.ma_fast, self.ma_slow)

    def decide(self):
        if self.cross[0] > 0:
            return "buy", f"MA{self.p.fast}上穿MA{self.p.slow}"
        if self.cross[0] < 0:
            return "sell", f"MA{self.p.fast}下穿MA{self.p.slow}"
        return "hold", ""


class MACDStrategy(TechniqueBaseStrategy):
    """MACD：DIF 上穿 DEA 买入，下穿卖出。"""
    params = (("short", 12), ("long", 26), ("signal", 9))

    def __init__(self):
        super().__init__()
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.short,
            period_me2=self.p.long,
            period_signal=self.p.signal,
        )
        self.cross = bt.indicators.CrossOver(self.macd.macd, self.macd.signal)

    def decide(self):
        if self.cross[0] > 0:
            return "buy", "MACD金叉"
        if self.cross[0] < 0:
            return "sell", "MACD死叉"
        return "hold", ""


class RSIStrategy(TechniqueBaseStrategy):
    """RSI 超买超卖：低于超卖线买入，高于超买线卖出。"""
    params = (("period", 14), ("oversold", 30.0), ("overbought", 70.0))

    def __init__(self):
        super().__init__()
        self.rsi = bt.indicators.RSI(self.data.close, period=self.p.period)

    def decide(self):
        if self.rsi[0] < self.p.oversold:
            return "buy", f"RSI={self.rsi[0]:.1f} 超卖"
        if self.rsi[0] > self.p.overbought:
            return "sell", f"RSI={self.rsi[0]:.1f} 超买"
        return "hold", ""


class BollingerBandStrategy(TechniqueBaseStrategy):
    """布林带：收盘跌破下轨买入，升破上轨卖出。"""
    params = (("period", 20), ("devfactor", 2.0))

    def __init__(self):
        super().__init__()
        self.boll = bt.indicators.BollingerBands(
            self.data.close, period=self.p.period, devfactor=self.p.devfactor
        )

    def decide(self):
        close = float(self.data.close[0])
        if close < float(self.boll.bot[0]):
            return "buy", f"收盘{close:.2f}跌破下轨{float(self.boll.bot[0]):.2f}"
        if close > float(self.boll.top[0]):
            return "sell", f"收盘{close:.2f}升破上轨{float(self.boll.top[0]):.2f}"
        return "hold", ""


class BIASStrategy(TechniqueBaseStrategy):
    """乖离率：偏离均线超跌买入，超涨卖出。"""
    params = (("period", 20), ("buy_threshold", -6.0), ("sell_threshold", 3.0))

    def __init__(self):
        super().__init__()
        self.sma = bt.indicators.SMA(self.data.close, period=self.p.period)

    def decide(self):
        bias = (float(self.data.close[0]) - float(self.sma[0])) / float(self.sma[0]) * 100.0
        if bias < self.p.buy_threshold:
            return "buy", f"BIAS={bias:.2f}% 超跌"
        if bias > self.p.sell_threshold:
            return "sell", f"BIAS={bias:.2f}% 超涨"
        return "hold", ""


class MomentumStrategy(TechniqueBaseStrategy):
    """动量：N日涨幅超阈值买入，跌幅超阈值卖出。"""
    params = (("period", 20), ("threshold", 5.0))

    def __init__(self):
        super().__init__()
        self.roc = bt.indicators.ROC100(self.data.close, period=self.p.period)

    def decide(self):
        if self.roc[0] > self.p.threshold:
            return "buy", f"ROC={self.roc[0]:.2f}% 动量向上"
        if self.roc[0] < -self.p.threshold:
            return "sell", f"ROC={self.roc[0]:.2f}% 动量向下"
        return "hold", ""


class MACDDivergenceStrategy(TechniqueBaseStrategy):
    """MACD底背离：价格创N日新低而MACD未创新低且DIF>DEA买入，死叉卖出。"""
    params = (("lookback", 30), ("fast", 12), ("slow", 26), ("signal", 9))

    def __init__(self):
        super().__init__()
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.fast,
            period_me2=self.p.slow,
            period_signal=self.p.signal,
        )
        self.price_lowest = bt.indicators.Lowest(self.data.low, period=self.p.lookback)
        self.macd_lowest = bt.indicators.Lowest(self.macd.macd, period=self.p.lookback)

    def decide(self):
        dif = self.macd.macd
        dea = self.macd.signal
        if not self.position:
            at_price_low = float(self.data.low[0]) <= float(self.price_lowest[0]) * 1.01
            macd_higher = float(dif[0]) > float(self.macd_lowest[0]) * 0.8
            golden = float(dif[0]) > float(dea[0])
            if at_price_low and macd_higher and golden:
                return "buy", "底背离：价创新低而MACD未创新低且DIF>DEA"
            return "hold", ""
        if float(dif[0]) < float(dea[0]) and float(dif[-1]) >= float(dea[-1]):
            return "sell", "MACD死叉"
        return "hold", ""


# ============================================================
# 第四周海龟：唐奇安突破（仓位走 ProjectSizer + 基类吊灯止损）
# ============================================================

class TurtleSimpleStrategy(TechniqueBaseStrategy):
    """经典海龟信号：突破 entry 日高买入，跌破 exit 日低卖出（不含金字塔）。"""

    params = (("entry_period", 20), ("exit_period", 10))

    def __init__(self):
        super().__init__()
        self.entry_high = bt.indicators.Highest(self.data.high, period=self.p.entry_period)
        self.exit_low = bt.indicators.Lowest(self.data.low, period=self.p.exit_period)

    def decide(self):
        close = float(self.data.close[0])
        entry_ref = float(self.entry_high[-1])
        exit_ref = float(self.exit_low[-1])
        if not self.position:
            if close > entry_ref:
                return "buy", f"突破{self.p.entry_period}日高{entry_ref:.2f}"
            return "hold", ""
        if close < exit_ref:
            return "sell", f"跌破{self.p.exit_period}日低{exit_ref:.2f}"
        return "hold", ""


class TurtleAdxStrategy(TechniqueBaseStrategy):
    """ADX 过滤海龟：入场时 ADX>阈值才允许突破开仓，出场规则同 turtle_simple。"""

    params = (
        ("entry_period", 20), ("exit_period", 10),
        ("adx_period", 14), ("adx_min", 15.0),
    )

    def __init__(self):
        super().__init__()
        self.entry_high = bt.indicators.Highest(self.data.high, period=self.p.entry_period)
        self.exit_low = bt.indicators.Lowest(self.data.low, period=self.p.exit_period)
        self.adx = bt.indicators.ADX(self.data, period=self.p.adx_period)

    def decide(self):
        close = float(self.data.close[0])
        entry_ref = float(self.entry_high[-1])
        exit_ref = float(self.exit_low[-1])
        adx_val = float(self.adx[0])
        if not self.position:
            if adx_val < self.p.adx_min:
                return "hold", f"ADX={adx_val:.1f}<{self.p.adx_min:.0f} 拒绝入场"
            if close > entry_ref:
                return "buy", f"突破{self.p.entry_period}日高 ADX={adx_val:.1f}"
            return "hold", ""
        if close < exit_ref:
            return "sell", f"跌破{self.p.exit_period}日低{exit_ref:.2f}"
        return "hold", ""


class TurtleMultiTfStrategy(TechniqueBaseStrategy):
    """多周期海龟：周线唐奇安定方向，日线唐奇安执行（data0 日线 + data1 周线 resample）。"""

    params = (
        ("daily_entry", 20),
        ("daily_exit", 10),
        ("weekly_period", 8),
    )

    def __init__(self):
        super().__init__()
        if len(self.datas) < 2:
            raise RuntimeError("turtle_mtf 需要日线+周线双数据源，请用 resample_weekly 引擎模式运行")
        d0 = self.data
        d1 = self.datas[1]
        self.daily_entry_high = bt.indicators.Highest(d0.high, period=self.p.daily_entry)
        self.daily_exit_low = bt.indicators.Lowest(d0.low, period=self.p.daily_exit)
        self.weekly_high = bt.indicators.Highest(d1.high, period=self.p.weekly_period)
        self.weekly_low = bt.indicators.Lowest(d1.low, period=self.p.weekly_period)

    def _weekly_trend(self) -> str:
        """up / down / neutral，对齐 MultiTFTurtle 多周期海龟。"""
        try:
            wc = float(self.datas[1].close[0])
            wh = float(self.weekly_high[-1])
            wl = float(self.weekly_low[-1])
            if pd.isna(wh) or pd.isna(wl):
                return "neutral"
            if wc > wh:
                return "up"
            if wc < wl:
                return "down"
            return "neutral"
        except Exception:
            return "neutral"

    def decide(self):
        close = float(self.data.close[0])
        entry_ref = float(self.daily_entry_high[-1])
        exit_ref = float(self.daily_exit_low[-1])
        weekly = self._weekly_trend()
        if not self.position:
            if weekly == "down":
                return "hold", "周线趋势向下，禁止新开仓"
            if close > entry_ref:
                return "buy", f"日线突破{self.p.daily_entry}日高 周线={weekly}"
            return "hold", ""
        if weekly == "down":
            return "sell", "周线转跌，趋势保护平仓"
        if close < exit_ref:
            return "sell", f"跌破{self.p.daily_exit}日低{exit_ref:.2f}"
        return "hold", ""


class TurtleMlStrategy(TechniqueBaseStrategy):
    """ML 过滤海龟：唐奇安突破且模型概率>=阈值才买入；predictions 由引擎预计算注入。"""

    params = (
        ("entry_period", 20),
        ("exit_period", 10),
        ("ml_threshold", 0.5),
        ("predictions", {}),
    )

    def __init__(self):
        super().__init__()
        self.entry_high = bt.indicators.Highest(self.data.high, period=self.p.entry_period)
        self.exit_low = bt.indicators.Lowest(self.data.low, period=self.p.exit_period)

    def decide(self):
        close = float(self.data.close[0])
        entry_ref = float(self.entry_high[-1])
        exit_ref = float(self.exit_low[-1])
        current_date = self.data.datetime.date(0)
        if not self.position:
            if close <= entry_ref:
                return "hold", ""
            prob = float(self.p.predictions.get(current_date, 0.0))
            if prob < self.p.ml_threshold:
                return "hold", f"突破但ML概率{prob:.2f}<{self.p.ml_threshold:.2f}"
            return "buy", f"突破+ML通过 概率={prob:.2f}"
        if close < exit_ref:
            return "sell", f"跌破{self.p.exit_period}日低{exit_ref:.2f}"
        return "hold", ""


# ============================================================
# 第 8 课增强策略：MACD 量能过滤与利润锁定 / 布林带中轨止损 / ADX 自适应
# ============================================================

class MACDOptimizedStrategy(TechniqueBaseStrategy):
    """MACD 量能增强：放量金叉才买，过滤无量空涨；盈利达触发点后自高点回落平仓锁定利润。"""

    params = (
        ("short", 12), ("long", 26), ("signal", 9),
        ("vol_mult", 0.9), ("vol_period", 20),
        ("sell_vol_filter", False),   # True 时缩量死叉视为洗盘暂不卖
        ("profit_trigger", 5.0), ("pullback_exit", 3.0),
    )

    def __init__(self):
        super().__init__()
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.short,
            period_me2=self.p.long,
            period_signal=self.p.signal,
        )
        self.cross = bt.indicators.CrossOver(self.macd.macd, self.macd.signal)
        self.vol_ma = bt.indicators.SMA(self.data.volume, period=self.p.vol_period)
        self._peak: float | None = None   # 持仓期间最高价

    def decide(self):
        vol_ok = float(self.data.volume[0]) > self.p.vol_mult * float(self.vol_ma[0])
        if not self.position:
            self._peak = None
            if self.cross[0] > 0 and vol_ok:
                return "buy", f"MACD金叉且量能>{self.p.vol_mult}倍{self.p.vol_period}日均量"
            return "hold", ""
        high = float(self.data.high[0])
        self._peak = high if self._peak is None else max(self._peak, high)
        entry = float(self.position.price)
        peak_profit = (self._peak - entry) / entry * 100.0
        pullback = (self._peak - float(self.data.close[0])) / self._peak * 100.0
        if peak_profit >= self.p.profit_trigger and pullback >= self.p.pullback_exit:
            return "sell", f"利润锁定：盈利{peak_profit:.1f}%后自高点回落{pullback:.1f}%"
        if self.cross[0] < 0:
            if self.p.sell_vol_filter and not vol_ok:
                return "hold", "缩量死叉暂不卖"
            return "sell", "MACD死叉"
        return "hold", ""


class BollingerMidStrategy(TechniqueBaseStrategy):
    """布林带中轨止损：下轨买入，越过中轨确认后若再度跌破中轨立即止损，触及上轨止盈。

    针对内置点名的"反弹夭折陷阱"：价格越过中轨后未能持续上攻又跌回中轨，
    _bounced 状态标记区分成功反弹与失败反弹，失败情形及时止损避免二次下跌。
    """

    params = (("period", 20), ("devfactor", 2.0))

    def __init__(self):
        super().__init__()
        self.boll = bt.indicators.BollingerBands(
            self.data.close, period=self.p.period, devfactor=self.p.devfactor
        )
        self._bounced = False   # 是否已成功越过中轨

    def decide(self):
        close = float(self.data.close[0])
        mid = float(self.boll.mid[0])
        bot = float(self.boll.bot[0])
        top = float(self.boll.top[0])
        if not self.position:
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


class AdaptiveStrategy(TechniqueBaseStrategy):
    """ADX 自适应：趋势市（ADX>阈值）用 MACD 金叉死叉，震荡市（ADX<低阈值）用 RSI 回穿确认，过渡区观望。

    RSI 回穿机制防钝化：不直接抄底超卖区，等 RSI 从超卖线下方回升穿回超卖线才入场。
    """

    params = (
        ("adx_period", 14), ("trend_th", 25.0), ("range_th", 20.0),
        ("short", 12), ("long", 26), ("signal", 9),
        ("rsi_period", 14), ("rsi_low", 30.0), ("rsi_high", 70.0),
    )

    def __init__(self):
        super().__init__()
        self.adx = bt.indicators.ADX(self.data, period=self.p.adx_period)
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.short,
            period_me2=self.p.long,
            period_signal=self.p.signal,
        )
        self.cross = bt.indicators.CrossOver(self.macd.macd, self.macd.signal)
        self.rsi = bt.indicators.RSI(self.data.close, period=self.p.rsi_period)

    def decide(self):
        adx_val = float(self.adx[0])
        if adx_val > self.p.trend_th:
            if self.cross[0] > 0:
                return "buy", f"趋势市MACD金叉 ADX={adx_val:.1f}"
            if self.cross[0] < 0:
                return "sell", f"趋势市MACD死叉 ADX={adx_val:.1f}"
            return "hold", f"趋势市持有/观望 ADX={adx_val:.1f}"
        if adx_val < self.p.range_th:
            rsi = float(self.rsi[0])
            if not self.position:
                if float(self.rsi[-1]) < self.p.rsi_low <= rsi:
                    return "buy", f"震荡市RSI回穿{self.p.rsi_low:.0f} ADX={adx_val:.1f}"
                return "hold", f"震荡市观望 RSI={rsi:.1f}"
            if rsi > self.p.rsi_high:
                return "sell", f"震荡市RSI超买{rsi:.1f}"
            return "hold", f"震荡市持有 RSI={rsi:.1f}"
        return "hold", f"过渡区观望 ADX={adx_val:.1f}"


class ChanThirdBuyStrategy(TechniqueBaseStrategy):
    """缠论第三类买点（chan.py 形态学 bsp）：ZG 止损、固定止盈、三卖离场。

    不使用基类吊灯 ATR 止损，由 decide 与成交回调维护止损价。
    """

    params = (
        ("take_profit_pct", 0.15),
        ("use_chan_stop", True),
        ("fallback_stop_pct", 0.93),  # 不使用中枢止损时的收盘价比例
        ("use_chandelier_stop", False),
    )

    def __init__(self):
        super().__init__()
        self._entry_px: float | None = None
        self._fixed_stop: float | None = None

    def notify_order(self, order):
        super().notify_order(order)
        if order.status != order.Completed:
            return
        if order.isbuy():
            self._entry_px = float(order.executed.price)
            zg = float(self.data.chan_zg[0])
            if self.p.use_chan_stop and not pd.isna(zg) and zg > 0:
                self._fixed_stop = zg
            else:
                self._fixed_stop = float(self.data.close[0]) * float(self.p.fallback_stop_pct)
        else:
            self._entry_px = None
            self._fixed_stop = None

    def decide(self):
        sig = int(self.data.chan_signal[0]) if not pd.isna(self.data.chan_signal[0]) else 0
        close = float(self.data.close[0])

        if not self.position:
            if sig == 3:
                return "buy", "缠论三买"
            return "hold", ""

        if self._fixed_stop is not None and close < self._fixed_stop:
            return "sell", "跌破止损(ZG或比例)"
        if self._entry_px is not None and (close / self._entry_px - 1.0) >= float(self.p.take_profit_pct):
            return "sell", f"止盈{self.p.take_profit_pct:.0%}"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""


class ChanThirdBuyMtfStrategy(ChanThirdBuyStrategy):
    """多周期三买：日线三买且周线趋势向上（weekly_trend==1）才入场。"""

    params = (
        ("take_profit_pct", 0.15),
        ("use_chan_stop", True),
        ("fallback_stop_pct", 0.93),
        ("use_chandelier_stop", False),
        ("mtf_engine", "resample"),
    )

    def decide(self):
        sig = int(self.data.chan_signal[0]) if not pd.isna(self.data.chan_signal[0]) else 0
        wt = int(self.data.weekly_trend[0]) if not pd.isna(self.data.weekly_trend[0]) else 0
        close = float(self.data.close[0])

        if not self.position:
            if sig == 3 and wt == 1:
                return "buy", "缠论三买+周线上升"
            if sig == 3 and wt != 1:
                return "hold", f"三买但周线未过滤 trend={wt}"
            return "hold", ""

        if self._fixed_stop is not None and close < self._fixed_stop:
            return "sell", "跌破止损(ZG或比例)"
        if self._entry_px is not None and (close / self._entry_px - 1.0) >= float(self.p.take_profit_pct):
            return "sell", f"止盈{self.p.take_profit_pct:.0%}"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""


class ChanThirdBuyQjtStrategy(ChanThirdBuyStrategy):
    """区间套多周期：须 prepare_chan_feed(mtf_engine=qjt)，入场 chan_qjt==1（三买+联立周线上升）。"""

    def decide(self):
        qjt = int(self.data.chan_qjt[0]) if not pd.isna(self.data.chan_qjt[0]) else 0
        sig = int(self.data.chan_signal[0]) if not pd.isna(self.data.chan_signal[0]) else 0
        close = float(self.data.close[0])

        if not self.position:
            if qjt == 1:
                return "buy", "缠论三买区间套"
            if sig == 3 and qjt != 1:
                wt = int(self.data.weekly_trend[0]) if not pd.isna(self.data.weekly_trend[0]) else 0
                return "hold", f"三买未过区间套过滤 trend={wt}"
            return "hold", ""

        if self._fixed_stop is not None and close < self._fixed_stop:
            return "sell", "跌破止损(ZG或比例)"
        if self._entry_px is not None and (close / self._entry_px - 1.0) >= float(self.p.take_profit_pct):
            return "sell", f"止盈{self.p.take_profit_pct:.0%}"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""


class ChanThirdBuyTrailStrategy(TechniqueBaseStrategy):
    """缠论三买 + 阶梯保本/锁盈 + ATR 跟踪止损，无固定比例止盈。"""

    params = (
        ("atr_exit_mult", 2.5),
        ("breakeven_pct", 0.05),
        ("lock_profit_pct", 0.10),
        ("lock_amount_pct", 0.05),
        ("use_chan_stop", True),
        ("fallback_stop_pct", 0.93),
        ("use_chandelier_stop", False),
    )

    def __init__(self):
        super().__init__()
        self._entry_px: float | None = None
        self._stop_px: float | None = None
        self._highest: float | None = None

    def notify_order(self, order):
        super().notify_order(order)
        if order.status != order.Completed:
            return
        if order.isbuy():
            self._entry_px = float(order.executed.price)
            self._highest = self._entry_px
            zg = float(self.data.chan_zg[0])
            if self.p.use_chan_stop and not pd.isna(zg) and zg > 0:
                self._stop_px = zg
            else:
                self._stop_px = float(self.data.close[0]) * float(self.p.fallback_stop_pct)
        else:
            self._entry_px = None
            self._stop_px = None
            self._highest = None

    def decide(self):
        sig = int(self.data.chan_signal[0]) if not pd.isna(self.data.chan_signal[0]) else 0
        close = float(self.data.close[0])

        if not self.position:
            if sig == 3:
                return "buy", "缠论三买"
            return "hold", ""

        if self._entry_px is None:
            return "hold", ""

        if self._highest is None or close > self._highest:
            self._highest = close

        profit_pct = close / self._entry_px - 1.0
        stop = self._stop_px or 0.0

        if profit_pct >= float(self.p.lock_profit_pct):
            stop = max(stop, self._entry_px * (1.0 + float(self.p.lock_amount_pct)))
        elif profit_pct >= float(self.p.breakeven_pct):
            stop = max(stop, self._entry_px)

        atr_val = float(self.data.atr[0]) if not pd.isna(self.data.atr[0]) else 0.0
        if atr_val > 0 and self._highest is not None:
            atr_stop = self._highest - atr_val * float(self.p.atr_exit_mult)
            stop = max(stop, atr_stop)
        self._stop_px = stop

        if stop > 0 and close < stop:
            return "sell", "跟踪/阶梯止损"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""


class ChanThirdBuyMlStrategy(ChanThirdBuyStrategy):
    """ML 过滤三买：形态三买且模型概率>=阈值才开仓。"""

    params = (
        ("take_profit_pct", 0.15),
        ("use_chan_stop", True),
        ("fallback_stop_pct", 0.93),
        ("use_chandelier_stop", False),
        ("ml_threshold", 0.5),
        ("predictions", {}),
    )

    def decide(self):
        sig = int(self.data.chan_signal[0]) if not pd.isna(self.data.chan_signal[0]) else 0
        close = float(self.data.close[0])
        current_date = self.data.datetime.date(0)

        if not self.position:
            if sig != 3:
                return "hold", ""
            prob = float(self.p.predictions.get(current_date, 0.0))
            if prob < float(self.p.ml_threshold):
                return "hold", f"三买但ML概率{prob:.2f}<{self.p.ml_threshold:.2f}"
            return "buy", f"缠论三买+ML通过 概率={prob:.2f}"

        if self._fixed_stop is not None and close < self._fixed_stop:
            return "sell", "跌破止损(ZG或比例)"
        if self._entry_px is not None and (close / self._entry_px - 1.0) >= float(self.p.take_profit_pct):
            return "sell", f"止盈{self.p.take_profit_pct:.0%}"
        if sig == -3:
            return "sell", "缠论三卖"
        return "hold", ""


# ============================================================
# 策略注册表：内置策略元信息（同类合并，参数统一走 settings）
# ============================================================

STRATEGIES = {
    "double_ma": {
        "name": "双均线", "category": "趋势跟踪",
        "desc": "快线上穿慢线买入，下穿卖出",
        "params": {"fast": 10, "slow": 30},
        "class": DoubleMAStrategy,
    },
    "macd": {
        "name": "MACD", "category": "趋势跟踪",
        "desc": "DIF上穿DEA买入，下穿卖出",
        "params": {"short": 12, "long": 26, "signal": 9},
        "class": MACDStrategy,
    },
    "rsi": {
        "name": "RSI", "category": "超买超卖",
        "desc": "RSI低于超卖线买入，高于超买线卖出",
        "params": {"period": 14, "oversold": 30.0, "overbought": 70.0},
        "class": RSIStrategy,
    },
    "bollinger": {
        "name": "布林带", "category": "波动率",
        "desc": "收盘跌破下轨买入，升破上轨卖出",
        "params": {"period": 20, "devfactor": 2.0},
        "class": BollingerBandStrategy,
    },
    "bias": {
        "name": "乖离率", "category": "均值回归",
        "desc": "BIAS低于买入阈值买入，高于卖出阈值卖出",
        "params": {"period": 20, "buy_threshold": -6.0, "sell_threshold": 3.0},
        "class": BIASStrategy,
    },
    "momentum": {
        "name": "动量", "category": "动量因子",
        "desc": "N日涨幅超阈值买入，跌幅超阈值卖出",
        "params": {"period": 20, "threshold": 5.0},
        "class": MomentumStrategy,
    },
    "macd_divergence": {
        "name": "MACD底背离", "category": "custom",
        "desc": "价格创N日新低而MACD未创新低且DIF>DEA买入，死叉卖出",
        "params": {"lookback": 30, "fast": 12, "slow": 26, "signal": 9},
        "class": MACDDivergenceStrategy,
    },
    "macd_vol": {
        "name": "MACD量能增强", "category": "趋势跟踪",
        "desc": "放量金叉买入，盈利达阈值后自高点回落锁定利润，可选缩量死叉过滤",
        "params": {
            "short": 12, "long": 26, "signal": 9,
            "vol_mult": 0.9, "vol_period": 20, "sell_vol_filter": False,
            "profit_trigger": 5.0, "pullback_exit": 3.0,
        },
        "class": MACDOptimizedStrategy,
    },
    "bollinger_mid": {
        "name": "布林带中轨止损", "category": "波动率",
        "desc": "下轨买入，越过中轨确认后跌回中轨立即止损，触及上轨止盈",
        "params": {"period": 20, "devfactor": 2.0},
        "class": BollingerMidStrategy,
    },
    "adaptive": {
        "name": "ADX自适应", "category": "自适应",
        "desc": "ADX>25趋势市用MACD金叉死叉，ADX<20震荡市用RSI回穿确认，过渡区观望",
        "params": {
            "adx_period": 14, "trend_th": 25.0, "range_th": 20.0,
            "short": 12, "long": 26, "signal": 9,
            "rsi_period": 14, "rsi_low": 30.0, "rsi_high": 70.0,
        },
        "class": AdaptiveStrategy,
    },
    "turtle_simple": {
        "name": "海龟-唐奇安", "category": "突破",
        "desc": "突破N日高买入、跌破M日低卖出，仓位由ATR风险定仓",
        "params": {"entry_period": 20, "exit_period": 10},
        "class": TurtleSimpleStrategy,
    },
    "turtle_adx": {
        "name": "ADX过滤海龟", "category": "突破",
        "desc": "唐奇安突破且ADX>阈值才新开仓，过滤震荡假突破",
        "params": {"entry_period": 20, "exit_period": 10, "adx_period": 14, "adx_min": 15.0},
        "class": TurtleAdxStrategy,
    },
    "turtle_mtf": {
        "name": "多周期海龟", "category": "突破",
        "desc": "周线8周通道定方向，日线20/10突破；周线明确下跌时不做多",
        "params": {"daily_entry": 20, "daily_exit": 10, "weekly_period": 8},
        "class": TurtleMultiTfStrategy,
        "resample_weekly": True,
    },
    "turtle_ml": {
        "name": "ML过滤海龟", "category": "突破",
        "desc": "唐奇安突破+LightGBM/XGB/sklearn 概率过滤假突破（多票训练）",
        "params": {
            "entry_period": 20,
            "exit_period": 10,
            "atr_period": 20,
            "ml_threshold": 0.5,
            "feature_start": "2024-01-01",
            "train_split": "2025-01-01",
            "exclude_target_from_train": True,
            "min_total_events": 10,
            "min_train_events": 5,
            "min_test_events": 3,
            "train_codes": [
                "600519.SH",
                "300750.SZ",
                "510300.SH",
                "688981.SH",
                "601318.SH",
                "159941.SZ",
            ],
        },
        "class": TurtleMlStrategy,
        "requires_ml_prep": True,
    },
    "chan_third_buy": {
        "name": "缠论三买",
        "category": "缠论",
        "desc": "chan.py 笔级别形态买卖点：三买入场，中枢 ZG 止损或比例兜底，固定止盈或三卖离场",
        "params": {
            "take_profit_pct": 0.15,
            "use_chan_stop": True,
            "fallback_stop_pct": 0.93,
            "use_chandelier_stop": False,
        },
        "class": ChanThirdBuyStrategy,
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_trail": {
        "name": "缠论三买-跟踪止损",
        "category": "缠论",
        "desc": "三买入场，ZG 初始止损，阶梯保本锁盈 + ATR 跟踪止损，三卖离场",
        "params": {
            "atr_exit_mult": 2.5,
            "breakeven_pct": 0.05,
            "lock_profit_pct": 0.10,
            "lock_amount_pct": 0.05,
            "use_chan_stop": True,
            "fallback_stop_pct": 0.93,
            "use_chandelier_stop": False,
        },
        "class": ChanThirdBuyTrailStrategy,
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_mtf": {
        "name": "缠论三买-多周期",
        "category": "缠论",
        "desc": "周线趋势向上时采纳日线三买；mtf_engine=resample（默认）或 qjt（双级联立）",
        "params": {
            "take_profit_pct": 0.15,
            "use_chan_stop": True,
            "fallback_stop_pct": 0.93,
            "use_chandelier_stop": False,
            "mtf_engine": "resample",
        },
        "class": ChanThirdBuyMtfStrategy,
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_qjt": {
        "name": "缠论三买-区间套",
        "category": "缠论",
        "desc": "vendor lv_list=[周线,日线] 联立；入场 chan_qjt（三买且联立周线上升趋势）",
        "params": {
            "take_profit_pct": 0.15,
            "use_chan_stop": True,
            "fallback_stop_pct": 0.93,
            "use_chandelier_stop": False,
            "mtf_engine": "qjt",
        },
        "class": ChanThirdBuyQjtStrategy,
        "requires_chan_prep": True,
        "exclude_from_all": True,
    },
    "chan_third_buy_ml": {
        "name": "缠论三买-ML过滤",
        "category": "缠论",
        "desc": "三买 + 多票训练分类器过滤；标签为未来20日涨幅>5%",
        "params": {
            "take_profit_pct": 0.15,
            "use_chan_stop": True,
            "fallback_stop_pct": 0.93,
            "use_chandelier_stop": False,
            "ml_threshold": 0.5,
            "feature_start": "2015-01-01",
            "train_split": "2022-01-01",
            "exclude_target_from_train": True,
            "min_total_events": 10,
            "min_train_events": 5,
            "min_test_events": 3,
            "train_codes": [
                "600519.SH",
                "300750.SZ",
                "510300.SH",
                "688981.SH",
                "601318.SH",
                "159941.SZ",
            ],
        },
        "class": ChanThirdBuyMlStrategy,
        "requires_chan_prep": True,
        "requires_ml_prep": True,
        "exclude_from_all": True,
    },
}


# ============================================================
# 自定义策略插件：custom_dir 目录扫描动态加载
# ============================================================

def load_custom_strategies(settings: dict) -> dict:
    """扫描 technique.custom_dir 下的 .py（STRATEGY_META + Strategy 类）自动注册。

    继承 TechniqueBaseStrategy 并实现 decide() 可获得信号记录与 ATR 止损；
    直接继承 bt.Strategy 的内置旧式策略也可运行（引擎层 TradeRecorder 兜底记录）。
    """
    customs = {}
    rel = (settings.get("technique") or {}).get("custom_dir", "strategies")
    custom_dir = ROOT / rel
    if not custom_dir.exists():
        return customs
    for py in sorted(custom_dir.glob("*.py")):
        if py.name.startswith("_"):
            continue
        mod_name = f"technique_custom_{py.stem}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, py)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception as exc:
            print(f"跳过 {py.name}: 加载失败 {exc}")
            continue
        meta = getattr(mod, "STRATEGY_META", None)
        cls = getattr(mod, "Strategy", None)
        if not isinstance(meta, dict) or not (
            isinstance(cls, type) and issubclass(cls, bt.Strategy)
        ):
            print(f"跳过 {py.name}: 缺少 STRATEGY_META 或 Strategy 类")
            continue
        customs[py.stem] = {
            "name": meta.get("name", py.stem),
            "category": meta.get("category", "custom"),
            "desc": meta.get("desc", meta.get("logic", "")),
            "params": meta.get("params", {}) or {},
            "class": cls,
        }
        print(f"加载自定义策略: {py.stem} ({customs[py.stem]['name']})")
    return customs


def available_strategies(settings: dict, batch: bool = True) -> list[str]:
    """内置 + 自定义的全部可用策略键。batch=True 时排除缠论等重度预处理策略（勿随 --strategy all 跑）。"""
    reg = dict(STRATEGIES)
    reg.update(load_custom_strategies(settings))
    keys = list(STRATEGIES) + sorted(load_custom_strategies(settings))
    if not batch:
        return keys
    out: list[str] = []
    for k in keys:
        info = reg.get(k) or {}
        if info.get("exclude_from_all"):
            continue
        if info.get("requires_chan_prep") or info.get("requires_ml_prep"):
            continue
        out.append(k)
    return out


def resolve_strategy(settings: dict, key: str) -> tuple[dict, dict]:
    """返回 (策略元信息, 合并 settings 后的参数)。settings 中同名参数覆盖默认。"""
    reg = dict(STRATEGIES)
    reg.update(load_custom_strategies(settings))
    if key not in reg:
        raise KeyError(f"未知策略: {key}，可用: {', '.join(reg)}")
    info = reg[key]
    cfg = dict(info.get("params", {}))
    cfg.update(((settings.get("technique") or {}).get("strategies") or {}).get(key, {}) or {})
    return info, cfg


def _declared_params(cls) -> set:
    """声明参数名集合；向内置旧式自定义策略传参时按声明过滤。"""
    names: set[str] = set()
    for base in getattr(cls, "__mro__", (cls,)):
        p = getattr(base, "params", ())
        if isinstance(p, dict):
            names |= set(p.keys())
            continue
        try:
            names |= {tuple(item)[0] for item in p}
        except Exception:
            pass
    return names


# ============================================================
# 回测引擎
# ============================================================

def _build_feed(hub: DataHub, code: str, start_s: str, end_s: str | None, settings: dict) -> pd.DataFrame:
    bars = hub.bars(code)
    days = hub.trading_days(start_s, end_s)
    if len(days) == 0:
        raise ValueError(f"{code} 在 {start_s}~{end_s or '最新'} 区间无交易日")
    qfq = pd.DataFrame(index=bars.index)
    qfq["open"] = bars["open_qfq"]
    qfq["high"] = bars["high_qfq"]
    qfq["low"] = bars["low_qfq"]
    qfq["close"] = bars["close_qfq"]
    if "vol" in bars.columns:
        qfq["volume"] = bars["vol"]  # 量能过滤类策略需要；日线表量列名为 vol
    n_atr = int(settings["account"]["atr_period"])
    qfq["atr"] = atr_series(bars["high_qfq"], bars["low_qfq"], bars["close_qfq"], n_atr)
    # 与 BarsFeed 列对齐；非缠论策略行恒为 0/NaN，Backtrader 仍可读
    qfq["chan_signal"] = 0
    qfq["chan_zg"] = float("nan")
    qfq["chan_zd"] = float("nan")
    qfq["weekly_trend"] = 0
    qfq["chan_qjt"] = 0
    return qfq.loc[days[0]:days[-1]]


def run_technique_backtest(
    settings: dict,
    strategy: str,
    code: str | None = None,
    hub: DataHub | None = None,
    init_cash: float | None = None,
    start: str | None = None,
    end: str | None = None,
    write: bool = True,
    out_dir: Path | None = None,
) -> dict:
    """运行单个内置技术策略回测，输出沿用 outputs 现有结构。"""
    info, cfg = resolve_strategy(settings, strategy)
    tech = settings.get("technique") or {}
    code = code or tech.get("code", "600519.SH")
    bt_cfg = settings["backtest"]
    start_s = start or bt_cfg["start_date"]
    end_s = end or (bt_cfg.get("end_date") or None)

    if info.get("requires_ml_prep"):
        hub_codes = sorted(set([code] + list(cfg.get("train_codes") or [])))
        hub = DataHub(settings, codes=hub_codes)
    elif hub is None:
        hub = DataHub(settings, codes=[code])
    if not hub.has_bars(code):
        raise ValueError(f"本地无日线数据: {code}，请先运行数据更新")
    feed_start = start_s
    if info.get("requires_ml_prep") and cfg.get("feature_start"):
        feed_start = str(cfg["feature_start"])
    feed_df = _build_feed(hub, code, feed_start, end_s, settings)
    if info.get("requires_chan_prep"):
        from src.chart.chan_adapter import prepare_chan_feed
        chan_user_cfg = cfg.get("chan_config")
        mtf_engine = str(cfg.get("mtf_engine", "resample"))
        feed_df = prepare_chan_feed(
            feed_df, code, cchan_config=chan_user_cfg, mtf_engine=mtf_engine,
        )

    cash0 = float(settings["account"]["init_cash"] if init_cash is None else init_cash)
    date_holder: dict = {"trade_date": None}

    cerebro = bt.Cerebro()
    # 关闭提交预检：通知回调里挂的 ATR 止损单直接进入 pending，
    # 否则滞留在 submitted 暂存区的单无法被 cancel，会延迟触发甚至开出空头
    cerebro.broker.set_checksubmit(False)
    # 传参按策略声明过滤：内置策略走基类参数，内置旧式自定义策略只收自己声明的参数
    declared = _declared_params(info["class"])
    kwargs = {k: v for k, v in cfg.items() if k in declared}
    if issubclass(info["class"], TechniqueBaseStrategy):
        kwargs.update({
            "settings": settings,
            "ts_code": code,
            "cfg": cfg,
            "date_holder": date_holder,
        })
        if feed_start < start_s:
            kwargs["eval_start"] = start_s
    if info.get("requires_ml_prep"):
        ml_keys = {
            "entry_period", "atr_period", "train_split", "train_codes",
            "feature_start", "exclude_target_from_train",
            "min_total_events", "min_train_events", "min_test_events",
            "ml_threshold", "chan_config",
        }
        ml_cfg = {k: cfg[k] for k in ml_keys if k in cfg}
        if info.get("requires_chan_prep"):
            from src.backtest.chan_ml import prepare_chan_ml_predictions
            kwargs["predictions"] = prepare_chan_ml_predictions(
                settings, hub, code, start_s, end_s, ml_cfg
            )
        else:
            from src.backtest.turtle_ml import prepare_turtle_ml_predictions
            kwargs["predictions"] = prepare_turtle_ml_predictions(
                settings, hub, code, start_s, end_s, ml_cfg
            )
    cerebro.addstrategy(info["class"], **kwargs)
    cerebro.adddata(BarsFeed(dataname=feed_df))
    if info.get("resample_weekly"):
        cerebro.resampledata(
            bt.feeds.PandasData(dataname=feed_df),
            timeframe=bt.TimeFrame.Weeks,
        )
    cerebro.broker.setcash(cash0)
    cerebro.broker.addcommissioninfo(
        AShareCommInfo(settings=settings, ts_code=code, date_holder=date_holder)
    )
    cerebro.addsizer(ProjectSizer, settings=settings, ts_code=code)
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.02)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(TradeRecorder, _name="recorder", settings=settings, ts_code=code)

    results = cerebro.run()
    strat = results[0]
    rec = strat.analyzers.recorder

    nav_df = pd.DataFrame(rec.nav_rows)
    trades = pd.DataFrame(rec.trade_rows)
    picks = pd.DataFrame(getattr(strat, "_picks_log", []))
    if picks.empty and not trades.empty:
        picks = trades[["date", "ts_code", "side"]].assign(reason="成交回报")

    nav_s = pd.Series(nav_df["nav"].values, index=pd.DatetimeIndex(nav_df["date"]))
    stats = summarize(nav_s, trades, cash0)

    ta = strat.analyzers.trades.get_analysis()
    closed = int(ta.get("total", {}).get("total", 0) or 0)
    won = int(ta.get("won", {}).get("total", 0) or 0)
    avg_win = float(ta.get("won", {}).get("pnl", {}).get("average", 0) or 0)
    avg_loss = float(ta.get("lost", {}).get("pnl", {}).get("average", 0) or 0)
    gross_profit = float(ta.get("won", {}).get("pnl", {}).get("total", 0) or 0)
    gross_loss = float(ta.get("lost", {}).get("pnl", {}).get("total", 0) or 0)

    bench = feed_df["close"]
    bench_ret = float(bench.iloc[-1] / bench.iloc[0] - 1.0)
    stats.update({
        "strategy": strategy,
        "name": info["name"],
        "category": info["category"],
        "ts_code": code,
        "sharpe": float(strat.analyzers.sharpe.get_analysis().get("sharperatio", 0) or 0),
        "win_rate": won / closed if closed else 0.0,
        "profit_loss_ratio": abs(avg_win / avg_loss) if avg_loss else 0.0,
        "profit_factor": abs(gross_profit / gross_loss) if gross_loss else 0.0,
        "closed_trades": closed,
        "benchmark_return": bench_ret,
        "excess_return": float(stats["total_return"] - bench_ret),
    })

    if write:
        out = out_dir or (OUTPUT_DIR / "technique" / strategy)
        out.mkdir(parents=True, exist_ok=True)
        nav_df.to_csv(out / "nav.csv", index=False, encoding="utf-8-sig")
        picks.to_csv(out / "picks.csv", index=False, encoding="utf-8-sig")
        if not trades.empty:
            trades.to_csv(out / "trades.csv", index=False, encoding="utf-8-sig")
        _write_summary(out / "summary.txt", stats, settings)
        bench_aligned = bench.reindex(pd.DatetimeIndex(nav_df["date"])).dropna()
        _plot_nav(nav_s, bench_aligned, f"{code} 买入持有", out / "nav_chart.png")
    return stats


def _write_summary(path: Path, stats: dict, settings: dict) -> None:
    lines = [
        "技术策略回测（Backtrader 归档）",
        "=" * 50,
        f"策略：{stats['name']}（{stats['category']}）",
        f"标的：{stats['ts_code']}",
        f"回测区间：{settings['backtest']['start_date']} 至 {settings['backtest']['end_date'] or '最新'}",
        f"初始资金：{stats['init_cash']:,.2f}",
        f"期末净值：{stats['final_nav']:,.2f}",
        f"总收益率：{stats['total_return']:.4%}",
        f"年化收益：{stats['annual_return']:.4%}",
        f"最大回撤：{stats['max_drawdown']:.4%}",
        f"基准收益：{stats['benchmark_return']:.4%}",
        f"超额收益：{stats['excess_return']:.4%}",
        f"夏普比率：{stats['sharpe']:.4f}",
        f"交易次数：{stats['n_trades']}（完成回合 {stats['closed_trades']}）",
        f"胜率：{stats['win_rate']:.2%}",
        f"盈亏比：{stats['profit_loss_ratio']:.2f}",
        f"利润因子：{stats['profit_factor']:.2f}",
        f"年化换手：{stats['annual_turnover']:.2f}",
        "口径：前复权价 + ATR 风险仓位 + ATR 止损 + 佣金/过户费/印花税（market_rules）",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
