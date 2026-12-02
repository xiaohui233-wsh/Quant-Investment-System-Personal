# -*- coding: utf-8 -*-
"""袖套对照信号（研究用）。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.backtest.etf_backtest import _etf_shares, etf_trend_long
from src.data.calendar import month_ends
from src.data.hub import DataHub
from src.market_rules import auction_limit_price
from src.paths import LEDGER_DIR, OUTPUT_DIR
from src.signal.plot import plot_signal_chart

AUCTION_SESSION = "09:15-09:25 集合竞价"


POSITION_COLS = ["ts_code", "shares", "cost_price", "buy_date", "stop_price", "leg", "grid_level"]
FILL_COLS = ["fill_date", "ts_code", "side", "price", "shares", "amount", "commission", "transfer_fee", "stamp_tax", "note"]


def ensure_ledger() -> None:
    LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    pos = LEDGER_DIR / "positions.csv"
    fills = LEDGER_DIR / "fills.csv"
    if not pos.exists():
        pd.DataFrame(columns=POSITION_COLS).to_csv(pos, index=False, encoding="utf-8-sig")
    if not fills.exists():
        pd.DataFrame(columns=FILL_COLS).to_csv(fills, index=False, encoding="utf-8-sig")


def load_positions() -> pd.DataFrame:
    ensure_ledger()
    df = pd.read_csv(LEDGER_DIR / "positions.csv", encoding="utf-8-sig")
    if df.empty:
        return pd.DataFrame(columns=POSITION_COLS)
    return df


def _target_row(
    asof_ts: pd.Timestamp,
    sleeve: str,
    code: str,
    name: str,
    close_px: float,
    reason: str,
    action: str = "持有目标",
    shares: int = 0,
    leg: str = "select",
) -> dict:
    session, limit_price = _auction_fields(action, close_px, code)
    est_amount = round(shares * float(close_px), 2) if shares else 0.0
    freeze_amount = 0.0
    if shares and limit_price:
        freeze_amount = round(shares * float(limit_price), 2)
    return {
        "date": asof_ts.strftime("%Y-%m-%d"),
        "sleeve": sleeve,
        "ts_code": code,
        "name": name,
        "action": action,
        "shares": shares,
        "ref_price": round(close_px, 3),
        "session": session,
        "limit_price": limit_price,
        "est_amount": est_amount,
        "freeze_amount": freeze_amount,
        "stop_price": "",
        "leg": leg,
        "reason": reason,
    }


def _auction_fields(action: str, close_px: float, ts_code: str) -> tuple[str, str]:
    if action == "买":
        return AUCTION_SESSION, f"{auction_limit_price(close_px, '买', ts_code):.3f}"
    if action == "卖":
        return AUCTION_SESSION, f"{auction_limit_price(close_px, '卖', ts_code):.3f}"
    return "", ""


def _pos_by_leg(pos_df: pd.DataFrame, leg: str) -> pd.Series | None:
    if pos_df.empty or "leg" not in pos_df.columns:
        return None
    hit = pos_df[pos_df["leg"] == leg]
    if hit.empty:
        return None
    return hit.iloc[0]


def generate_signals(settings: dict, asof: str | None = None) -> Path:
    hub = DataHub(settings)
    days = hub.trading_days(settings["data"]["start_date"], None)
    if asof is None:
        asof_ts = days[-1]
    else:
        asof_ts = pd.Timestamp(asof)
        days = days[days <= asof_ts]
        asof_ts = days[-1]
    slv = settings["sleeves"]
    pos_df = load_positions()
    init = float(settings["account"]["init_cash"])
    rows = []
    sleeve_w = (
        float(slv["etf_core_weight"])
        + float(slv["etf_trend_weight"])
        + float(slv["leader_weight"])
        + float(slv["quality_weight"])
    )
    if sleeve_w <= 0:
        print("袖套权重均为 0，无袖套信号。")

    etf_code = slv["etf_code"]
    etf_name = slv.get("etf_name", etf_code)
    core_w = float(slv["etf_core_weight"])
    trend_w = float(slv["etf_trend_weight"])
    if (core_w > 0 or trend_w > 0) and hub.has_bars(etf_code) and asof_ts in hub.bars(etf_code).index:
        bars = hub.bars(etf_code)
        close_px = float(bars.loc[asof_ts, "close"])
        if core_w > 0:
            held = _pos_by_leg(pos_df, "etf_core")
            if held is None:
                shares = _etf_shares(init * core_w, close_px, etf_code, settings)
                rows.append(_target_row(
                    asof_ts, "指数底仓", etf_code, etf_name, close_px,
                    "指数底仓建仓", "买", shares, "etf_core",
                ))
            else:
                rows.append(_target_row(
                    asof_ts, "指数底仓", etf_code, etf_name, close_px,
                    "指数底仓持有", "持有", int(held["shares"]), "etf_core",
                ))
        if trend_w > 0:
            ma_n = int(slv["etf_ma_period"])
            want = etf_trend_long(bars, asof_ts, ma_n)
            held = _pos_by_leg(pos_df, "etf_trend")
            if want and held is None:
                shares = _etf_shares(init * trend_w, close_px, etf_code, settings)
                rows.append(_target_row(
                    asof_ts, "指数风控", etf_code, etf_name, close_px,
                    f"收盘站上MA{ma_n}", "买", shares, "etf_trend",
                ))
            elif (not want) and held is not None:
                rows.append(_target_row(
                    asof_ts, "指数风控", etf_code, etf_name, close_px,
                    f"收盘跌破MA{ma_n}", "卖", int(held["shares"]), "etf_trend",
                ))
            elif want and held is not None:
                rows.append(_target_row(
                    asof_ts, "指数风控", etf_code, etf_name, close_px,
                    f"收盘仍在MA{ma_n}上方", "持有", int(held["shares"]), "etf_trend",
                ))
            else:
                rows.append(_target_row(
                    asof_ts, "指数风控", etf_code, etf_name, close_px,
                    f"收盘在MA{ma_n}下方，空仓", "观望", 0, "etf_trend",
                ))

    leader_w = float(slv["leader_weight"])
    quality_w = float(slv["quality_weight"])
    if leader_w > 0 or quality_w > 0:
        from src.factors.compute import score_universe
        from src.select.score import pick_leaders, pick_quality
        rebs = month_ends(days)
        reb = rebs[rebs <= asof_ts][-1]
        scores = score_universe(hub, reb, settings)
        finance = set(settings["factors"]["skip_debt_industries"])
        if leader_w > 0:
            leader_picks = pick_leaders(scores, int(slv["leader_n"]), finance)
            leader_reason = "主力仓调仓日目标" if asof_ts == reb else "主力仓月度持有目标"
            for _, row in leader_picks.iterrows():
                code = row["ts_code"]
                if not hub.has_bars(code) or asof_ts not in hub.bars(code).index:
                    continue
                close_px = float(hub.bars(code).loc[asof_ts, "close"])
                rows.append(_target_row(asof_ts, "主力仓", code, row["name"], close_px, leader_reason))
        if quality_w > 0:
            quality_picks = pick_quality(scores, int(settings["account"]["top_n"]), finance)
            quality_reason = "质量仓调仓日目标" if asof_ts == reb else "质量仓月度持有目标"
            for _, row in quality_picks.iterrows():
                code = row["ts_code"]
                if not hub.has_bars(code) or asof_ts not in hub.bars(code).index:
                    continue
                close_px = float(hub.bars(code).loc[asof_ts, "close"])
                rows.append(_target_row(asof_ts, "质量仓", code, row["name"], close_px, quality_reason))

    out_dir = OUTPUT_DIR / "signals"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = asof_ts.strftime("%Y%m%d")
    out = out_dir / f"signals_{tag}.csv"
    pd.DataFrame(rows).to_csv(out, index=False, encoding="utf-8-sig")
    plot_signal_chart(hub, settings, asof_ts, rows, out_dir / f"signals_{tag}.png")
    return out
