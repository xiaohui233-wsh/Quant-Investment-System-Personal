# -*- coding: utf-8 -*-
"""查询本仓库 ledger（禁止 QMT）。从 Charles workspace 定位项目根目录。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config" / "settings.yaml").is_file() and (parent / "src").is_dir():
            return parent
    raise RuntimeError("未找到 quant_practice 项目根（需含 config/settings.yaml）")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--action", required=True, choices=["asset", "positions", "orders", "trades"])
    args = parser.parse_args()
    root = _project_root()
    cmd = [sys.executable, str(root / "src" / "ledger" / "query_cli.py"), "--action", args.action]
    env = {**dict(__import__("os").environ), "PYTHONPATH": str(root)}
    proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stderr or proc.stdout)
        sys.exit(proc.returncode)
    print(proc.stdout)


if __name__ == "__main__":
    main()
