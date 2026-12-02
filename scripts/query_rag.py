# -*- coding: utf-8 -*-
"""本仓库 RAG 查询入口：委托 Charles `read-pdf` 的 FAISS 索引（需 DASHSCOPE_API_KEY）。"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHARLES = ROOT / "third_party" / "charles_bundle" / "charles-nanobot"
DEFAULT_INDEX = CHARLES / "data" / "vector_store"
QUERY_SCRIPT = CHARLES / "skills" / "read-pdf" / "scripts" / "query_report.py"


def main() -> None:
    parser = argparse.ArgumentParser(description="财报/研报 RAG 查询（Charles 统一索引）")
    parser.add_argument("--query", required=True, help="自然语言问题")
    parser.add_argument("--stock", default="", help="按股票代码过滤，如 688981")
    parser.add_argument("--top_k", type=int, default=6)
    parser.add_argument(
        "--index_dir",
        default=str(DEFAULT_INDEX),
        help="索引目录，默认 charles-nanobot/data/vector_store",
    )
    args = parser.parse_args()

    if not QUERY_SCRIPT.is_file():
        raise SystemExit(f"缺少查询脚本: {QUERY_SCRIPT}")

    cmd = [
        sys.executable,
        str(QUERY_SCRIPT),
        "--index_dir",
        args.index_dir,
        "--query",
        args.query,
        "--top_k",
        str(args.top_k),
    ]
    if args.stock:
        cmd.extend(["--stock", args.stock])

    sys.path.insert(0, str(ROOT))
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    r = subprocess.run(cmd, cwd=str(CHARLES), env=os.environ.copy())
    raise SystemExit(r.returncode)


if __name__ == "__main__":
    main()
