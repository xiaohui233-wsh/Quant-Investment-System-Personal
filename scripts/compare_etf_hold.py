# -*- coding: utf-8 -*-
"""
长期持有候选 ETF 对比：本地日线 + 已有筛子/回测引擎 + 费率与现金分红。

默认四只：563020 / 512890 / 520550 / 510300。
不改账本仓位。管理费已从净值扣除，不再从收益里减一遍。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from src.config import load_settings
from src.data.hub import DataHub
from src.data.tushare_client import TushareClient
from src.etf import metrics
from src.etf.screen import screen_one
from src.paths import OUTPUT_DIR
from src.tools.regime import regime_snapshot

DEFAULT_CODES = ["563020.SH", "512890.SH", "520550.SH", "510300.SH"]


def _fund_map(hub: DataHub) -> dict[str, pd.Series]:
    if hub.fund_basic is None or hub.fund_basic.empty:
        return {}
    return {str(r["ts_code"]): r for _, r in hub.fund_basic.iterrows()}


def _price_stats(close: pd.Series, qfq: pd.Series) -> dict:
    """价格收益不含现金分红；前复权收益含分红再投资（取决于 fund_adj）。"""
    qfq = qfq.astype(float).dropna()
    close = close.astype(float).reindex(qfq.index).dropna()
    qfq = qfq.reindex(close.index)
    years = len(qfq) / metrics.TRADING_DAYS
    ret_qfq = float(qfq.iloc[-1] / qfq.iloc[0] - 1.0)
    ret_px = float(close.iloc[-1] / close.iloc[0] - 1.0)
    daily = qfq.pct_change().dropna()
    vol = float(daily.std() * (metrics.TRADING_DAYS ** 0.5)) if len(daily) else float("nan")
    peak = qfq.cummax()
    max_dd = float((qfq / peak - 1.0).min())
    annual = (1.0 + ret_qfq) ** (1.0 / years) - 1.0 if years > 0 and ret_qfq > -1 else ret_qfq
    return {
        "start": qfq.index[0].strftime("%Y-%m-%d"),
        "end": qfq.index[-1].strftime("%Y-%m-%d"),
        "n_days": int(len(qfq)),
        "years": round(years, 2),
        "price_return": ret_px,
        "qfq_return": ret_qfq,
        "annual_qfq": annual,
        "vol": vol,
        "max_dd": max_dd,
        "sharpe": annual / vol if vol and vol == vol and vol > 0 else float("nan"),
    }


def _window_stats(bars: pd.DataFrame, start, end) -> dict | None:
    sub = bars.loc[start:end]
    if len(sub) < 20:
        return None
    return _price_stats(sub["close"], sub["close_qfq"])


def _load_div(codes: list[str], sleep: float) -> pd.DataFrame:
    client = TushareClient(sleep_seconds=sleep)
    frames = []
    for code in codes:
        df = client.call("fund_div", ts_code=code)
        if df is None or df.empty:
            continue
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    div = pd.concat(frames, ignore_index=True)
    div["ex_date"] = pd.to_datetime(div["ex_date"], format="%Y%m%d", errors="coerce")
    div["div_cash"] = pd.to_numeric(div["div_cash"], errors="coerce")
    div = div.dropna(subset=["ex_date", "div_cash"])
    return div.drop_duplicates(["ts_code", "ex_date", "div_cash"])


def _div_summary(div: pd.DataFrame, code: str, last_close: float, asof: pd.Timestamp) -> dict:
    sub = div[div["ts_code"] == code] if not div.empty else pd.DataFrame()
    if sub.empty:
        return {"div_n": 0, "div_ttm": 0.0, "div_yield_ttm": 0.0, "div_last": ""}
    ttm = sub[sub["ex_date"] > asof - pd.DateOffset(years=1)]
    cash = float(ttm["div_cash"].sum()) if not ttm.empty else 0.0
    last = sub.sort_values("ex_date").iloc[-1]
    return {
        "div_n": int(len(sub)),
        "div_ttm": cash,
        "div_yield_ttm": cash / last_close if last_close > 0 else 0.0,
        "div_last": last["ex_date"].strftime("%Y-%m-%d") + f" {float(last['div_cash']):.4f}",
    }


def _nav_stats(nav: pd.Series) -> dict:
    nav = nav.dropna()
    if len(nav) < 20:
        return {"annual": float("nan"), "max_dd": float("nan"), "sharpe": float("nan")}
    years = len(nav) / metrics.TRADING_DAYS
    total = float(nav.iloc[-1] / nav.iloc[0] - 1.0)
    annual = (1.0 + total) ** (1.0 / years) - 1.0 if years > 0 and total > -1 else total
    max_dd = float((nav / nav.cummax() - 1.0).min())
    vol = float(nav.pct_change().dropna().std() * (metrics.TRADING_DAYS ** 0.5))
    return {
        "annual": annual,
        "max_dd": max_dd,
        "sharpe": annual / vol if vol and vol == vol and vol > 0 else float("nan"),
    }


def _ma60_qfq(bars: pd.DataFrame, start, end, ma_n: int) -> dict | None:
    """
    用前复权收盘套 MA 趋势规则：收盘在 MA 上则持有。
    仓位滞后一日，对齐 T+1。拆分和现金分红已在 fund_adj 里，现价引擎会算错。
    """
    sub = bars.loc[start:end]
    qfq = sub["close_qfq"].astype(float).dropna()
    if len(qfq) < ma_n + 5:
        return None
    ma = qfq.rolling(int(ma_n)).mean()
    pos = qfq.gt(ma).astype(float).shift(1).fillna(0.0)
    ret = qfq.pct_change().fillna(0.0)
    nav = (1.0 + pos * ret).cumprod()
    flips = int((pos.diff().abs() > 0).sum())
    hold = _nav_stats(qfq / qfq.iloc[0])
    timed = _nav_stats(nav)
    return {
        "hold_ann": hold["annual"],
        "hold_dd": hold["max_dd"],
        "ma60_ann": timed["annual"],
        "ma60_dd": timed["max_dd"],
        "ma60_flips": flips,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--codes", nargs="+", default=DEFAULT_CODES)
    args = parser.parse_args()
    codes = list(dict.fromkeys(args.codes))

    settings = load_settings()
    hub = DataHub(settings, codes=codes)
    funds = _fund_map(hub)
    missing = [c for c in codes if not hub.has_bars(c)]
    if missing:
        raise RuntimeError(
            "本地无日线: " + " ".join(missing)
            + "。先运行 python scripts/update_data.py --etf --etf-codes " + " ".join(missing)
        )

    print("拉取基金分红记录")
    div = _load_div(codes, float(settings["data"]["sleep_seconds"]))

    rows = []
    first_dates = {}
    for code in codes:
        bars = hub.bars(code)
        fund = funds.get(code)
        name = hub.name_of(code)
        if fund is not None and str(fund.get("name") or ""):
            name = str(fund["name"])
        scr = screen_one(code, bars, name, settings, fund=fund)
        snap = regime_snapshot(settings, code)
        full = _price_stats(bars["close"], bars["close_qfq"])
        first_dates[code] = bars.index[0]
        m_fee = float(fund["m_fee"]) / 100.0 if fund is not None and pd.notna(fund.get("m_fee")) else float("nan")
        c_fee = float(fund["c_fee"]) / 100.0 if fund is not None and pd.notna(fund.get("c_fee")) else float("nan")
        ter = m_fee + c_fee if m_fee == m_fee and c_fee == c_fee else float("nan")
        asof = bars.index[-1]
        dsum = _div_summary(div, code, float(bars["close"].iloc[-1]), asof)
        rows.append({
            "ts_code": code,
            "name": name,
            "m_fee": m_fee,
            "c_fee": c_fee,
            "ter": ter,
            "screen_strategy": scr.get("strategy"),
            "gate_pass": scr.get("gate_pass"),
            "gate_reason": scr.get("gate_reason") or "",
            "hurst": scr.get("hurst"),
            "atr_pct": scr.get("atr_pct"),
            "er60": scr.get("er60"),
            "swing_per_year": scr.get("swing_per_year"),
            "amount_yi": scr.get("amount_yi"),
            "adx_now": scr.get("adx_now"),
            "regime": snap.get("regime"),
            "regime_hint": snap.get("hint", snap.get("error", "")),
            **{f"full_{k}": v for k, v in full.items()},
            **dsum,
        })

    common_start = max(first_dates.values())
    common_end = min(hub.bars(c).index[-1] for c in codes)
    for row in rows:
        code = row["ts_code"]
        win = _window_stats(hub.bars(code), common_start, common_end)
        if win is None:
            continue
        row.update({f"ovl_{k}": v for k, v in win.items()})

    ma_n = int(settings["sleeves"]["etf_ma_period"])
    print(f"前复权买入持有 vs MA{ma_n}（仓位滞后一日）")
    for row in rows:
        code = row["ts_code"]
        bars = hub.bars(code)
        own = _ma60_qfq(bars, first_dates[code], bars.index[-1], ma_n)
        ovl = _ma60_qfq(bars, common_start, common_end, ma_n)
        if own:
            row["own_hold_ann"] = own["hold_ann"]
            row["own_hold_dd"] = own["hold_dd"]
            row["own_ma60_ann"] = own["ma60_ann"]
            row["own_ma60_dd"] = own["ma60_dd"]
            row["own_ma60_flips"] = own["ma60_flips"]
        if ovl:
            row["ovl_hold_ann"] = ovl["hold_ann"]
            row["ovl_hold_dd"] = ovl["hold_dd"]
            row["ovl_ma60_ann"] = ovl["ma60_ann"]
            row["ovl_ma60_dd"] = ovl["ma60_dd"]
            row["ovl_ma60_flips"] = ovl["ma60_flips"]

    df = pd.DataFrame(rows)
    out_dir = OUTPUT_DIR / "screen"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = out_dir / "etf_hold_compare.csv"
    df.to_csv(csv, index=False, encoding="utf-8-sig")
    if not div.empty:
        div_csv = out_dir / "etf_hold_div.csv"
        div.to_csv(div_csv, index=False, encoding="utf-8-sig")
        print(f"分红明细：{div_csv}")

    pd.set_option("display.width", 220, "display.max_columns", 40, "display.unicode.east_asian_width", True)

    def pct(s):
        return (s * 100).map(lambda x: f"{x:.2f}%" if pd.notna(x) else "")

    print("\n【产品与波动】筛子闸门为网格/趋势样本门槛，不等于不能长期持有")
    view1 = df[[
        "ts_code", "name", "ter", "amount_yi", "screen_strategy", "gate_reason",
        "hurst", "atr_pct", "er60", "swing_per_year", "adx_now", "regime",
    ]].copy()
    view1["ter"] = pct(view1["ter"])
    print(view1.to_string(index=False))

    print("\n【全样本前复权】管理费已在净值里；价格收益不含现金分红")
    view2 = df[[
        "ts_code", "full_start", "full_end", "full_years",
        "full_price_return", "full_qfq_return", "full_annual_qfq",
        "full_vol", "full_max_dd", "full_sharpe",
        "div_yield_ttm", "div_n", "div_last",
    ]].copy()
    for c in ("full_price_return", "full_qfq_return", "full_annual_qfq", "full_vol", "full_max_dd", "div_yield_ttm"):
        view2[c] = pct(view2[c])
    print(view2.to_string(index=False))

    print(f"\n【重叠区间】{common_start.date()} 至 {common_end.date()}，四只都能买到的最长窗口")
    view3 = df[[
        "ts_code", "ovl_qfq_return", "ovl_annual_qfq", "ovl_vol", "ovl_max_dd", "ovl_sharpe",
        "ovl_hold_ann", "ovl_hold_dd", "ovl_ma60_ann", "ovl_ma60_dd", "ovl_ma60_flips",
    ]].copy()
    for c in ("ovl_qfq_return", "ovl_annual_qfq", "ovl_vol", "ovl_max_dd", "ovl_hold_ann", "ovl_hold_dd", "ovl_ma60_ann", "ovl_ma60_dd"):
        if c in view3.columns:
            view3[c] = pct(view3[c])
    print(view3.to_string(index=False))

    print(f"\n【各自完整区间】前复权买入持有 vs MA{ma_n}（仓位滞后一日，不含佣金）")
    view4 = df[[
        "ts_code", "own_hold_ann", "own_hold_dd", "own_ma60_ann", "own_ma60_dd", "own_ma60_flips",
    ]].copy()
    for c in ("own_hold_ann", "own_hold_dd", "own_ma60_ann", "own_ma60_dd"):
        view4[c] = pct(view4[c])
    print(view4.to_string(index=False))

    print(f"\n全量明细：{csv}")
    print("综合费率 TER = 管理费 + 托管费，已从基金资产逐日计提，不要再从 qfq 收益里减一遍。")


if __name__ == "__main__":
    main()
