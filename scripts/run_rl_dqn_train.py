# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.backtest.rl_runner import train_rl_dqn
from src.config import load_settings


def main() -> None:
    p = argparse.ArgumentParser(description="DQN 择时训练（研究工具）")
    p.add_argument("--episodes", type=int, default=None)
    args = p.parse_args()
    out = train_rl_dqn(load_settings(), episodes=args.episodes, write=True)
    print(out)


if __name__ == "__main__":
    main()
