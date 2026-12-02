# -*- coding: utf-8 -*-
"""
写入建议单到 outputs/suggestions/。不向券商发单。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config" / "settings.yaml").is_file():
            return parent
    raise RuntimeError("未找到项目根")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="生成交易建议单（不执行下单）")
    parser.add_argument("--action", required=True, choices=["buy", "sell", "cancel"])
    parser.add_argument("--code", default="", help="标的代码")
    parser.add_argument("--volume", type=int, default=0)
    parser.add_argument("--price", type=float, default=0.0)
    parser.add_argument("--reason", default="", help="策略或风控依据")
    parser.add_argument("--order_id", type=int, default=0, help="撤单建议时填写")
    args = parser.parse_args()

    if args.action in ("buy", "sell"):
        if not args.code:
            print(json.dumps({"status": "error", "message": "缺少 --code"}, ensure_ascii=False))
            return
        if args.volume <= 0 or args.volume % 100 != 0:
            print(json.dumps({
                "status": "error",
                "message": "数量须为 100 的整数倍",
            }, ensure_ascii=False))
            return

    payload = {
        "action": args.action,
        "ts_code": args.code,
        "shares": args.volume,
        "price": args.price,
        "reason": args.reason or "Agent 建议",
        "order_id": args.order_id,
        "broker": "none",
        "message": "已生成建议单，请在控制台「实盘」人工挂单后写入账本",
    }

    root = _project_root()
    code = (
        "import json,sys\n"
        "from src.suggestions.store import write_suggestion\n"
        "p=write_suggestion(json.loads(sys.argv[1]))\n"
        "print(json.dumps({'status':'ok','path':str(p)}, ensure_ascii=False))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, json.dumps(payload, ensure_ascii=False)],
        cwd=str(root),
        capture_output=True,
        text=True,
        env={**dict(__import__("os").environ), "PYTHONPATH": str(root)},
    )
    print(proc.stdout or proc.stderr)
    if proc.returncode != 0:
        sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
