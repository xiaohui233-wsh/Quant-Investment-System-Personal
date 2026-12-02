# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.rl_runner import emit_rl_dqn_signal
from src.config import load_settings


def main() -> None:
    out = emit_rl_dqn_signal(load_settings(), write=True)
    print(out)


if __name__ == "__main__":
    main()
