# -*- coding: utf-8 -*-
"""账本只读查询，供 Charles trade-order 技能调用。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.config import load_settings
from src.paths import LEDGER_DIR, ROOT


def _positions_df() -> pd.DataFrame:
    path = LEDGER_DIR / "positions.csv"
    if not path.exists():
        return pd.DataFrame(columns=["ts_code", "shares", "cost_price", "leg"])
    return pd.read_csv(path, dtype={"ts_code": str})


def query_asset() -> dict:
    settings = load_settings()
    cash_note = float((settings.get("account") or {}).get("init_cash", 0) or 0)
    pos = _positions_df()
    held = pos[pos["shares"].astype(float) > 0] if not pos.empty else pos
    return {
        "status": "ok",
        "source": "ledger",
        "note": "可用资金为 account.init_cash 记账参考，非券商实时资金",
        "cash_reference": cash_note,
        "position_count": int(len(held)),
        "ledger_root": str(LEDGER_DIR),
    }


def query_positions() -> dict:
    pos = _positions_df()
    rows = []
    for _, r in pos.iterrows():
        sh = int(float(r.get("shares") or 0))
        if sh <= 0:
            continue
        rows.append({
            "ts_code": str(r["ts_code"]),
            "shares": sh,
            "cost_price": float(r.get("cost_price") or 0),
            "leg": str(r.get("leg") or ""),
        })
    return {"status": "ok", "source": "ledger", "positions": rows}


def query_fills_recent(n: int = 20) -> dict:
    path = LEDGER_DIR / "fills.csv"
    if not path.exists():
        return {"status": "ok", "source": "ledger", "trades": []}
    df = pd.read_csv(path, dtype={"ts_code": str})
    tail = df.tail(n)
    trades = tail.to_dict(orient="records")
    return {"status": "ok", "source": "ledger", "trades": trades}


def main_json(action: str) -> str:
    action = (action or "").strip().lower()
    if action == "asset":
        return json.dumps(query_asset(), ensure_ascii=False, indent=2)
    if action == "positions":
        return json.dumps(query_positions(), ensure_ascii=False, indent=2)
    if action in ("trades", "orders"):
        return json.dumps(query_fills_recent(), ensure_ascii=False, indent=2)
    return json.dumps({"status": "error", "message": f"未知 action: {action}"}, ensure_ascii=False)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--action", required=True, choices=["asset", "positions", "orders", "trades"])
    args = p.parse_args()
    print(main_json(args.action))
