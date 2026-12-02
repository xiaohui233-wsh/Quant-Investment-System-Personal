# -*- coding: utf-8 -*-
"""日频 DQN 择时：训练 + 输出到 outputs/signals/（研究工具，不写 ledger）。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from src.backtest.rl_data import load_rl_bars
from src.backtest.rl_dqn_course import DQNAgent, train_dqn
from src.backtest.rl_env import StockTradingEnv
from src.config import load_settings
from src.data.hub import DataHub
from src.paths import OUTPUT_DIR, ROOT


def _commission_stamp(settings: dict) -> tuple[float, float]:
    costs = settings.get("costs") or {}
    return float(costs.get("commission", 0.00025)), float(costs.get("stamp_tax", 0.0005))


def _model_path(settings: dict) -> Path:
    rel = str((settings.get("rl") or {}).get("model_file", "outputs/rl/models/dqn_latest.pth"))
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def train_rl_dqn(settings: dict | None = None, episodes: int | None = None, write: bool = True) -> dict:
    settings = settings or load_settings()
    cfg = settings.get("rl") or {}
    code = str(cfg.get("code", settings["technique"]["code"])).strip()
    episodes = int(episodes or cfg.get("train_episodes", 80))
    hub = DataHub(settings, codes=[code])
    df = load_rl_bars(
        hub, code,
        start=str(cfg.get("train_start") or None) or None,
        end=str(cfg.get("train_end") or None) or None,
    )
    comm, stamp = _commission_stamp(settings)
    init_cash = float(settings["account"]["init_cash"])
    env = StockTradingEnv(
        df.reset_index(drop=True),
        lookback=int(cfg.get("lookback", 5)),
        norm_window=int(cfg.get("norm_window", 252)),
        commission=comm,
        stamp_tax=stamp,
        initial_cash=init_cash,
    )
    agent = DQNAgent(state_dim=env.observation_space.shape[0], action_dim=env.action_space.n)
    rewards, _ = train_dqn(env, agent, num_episodes=episodes, print_every=max(10, episodes // 5))
    model_path = _model_path(settings)
    if write:
        model_path.parent.mkdir(parents=True, exist_ok=True)
        agent.save(str(model_path))
    return {
        "ok": True,
        "ts_code": code,
        "episodes": episodes,
        "last_reward": float(rewards[-1]) if rewards else 0.0,
        "model_file": model_path.relative_to(ROOT).as_posix(),
        "epsilon": float(agent.epsilon),
        "note": "研究信号，不改仓位",
    }


def emit_rl_dqn_signal(settings: dict | None = None, write: bool = True) -> dict:
    settings = settings or load_settings()
    cfg = settings.get("rl") or {}
    code = str(cfg.get("code", settings["technique"]["code"])).strip()
    model_path = _model_path(settings)
    if not model_path.is_file():
        return {
            "ok": False,
            "message": f"尚无模型 {model_path.name}，请先 python scripts/run_rl_dqn_train.py",
        }
    hub = DataHub(settings, codes=[code])
    df = load_rl_bars(hub, code, start=str(cfg.get("train_start") or "2018-01-01"), end=None)
    comm, stamp = _commission_stamp(settings)
    init_cash = float(settings["account"]["init_cash"])
    env = StockTradingEnv(
        df.reset_index(drop=True),
        lookback=int(cfg.get("lookback", 5)),
        norm_window=int(cfg.get("norm_window", 252)),
        commission=comm,
        stamp_tax=stamp,
        initial_cash=init_cash,
    )
    agent = DQNAgent(state_dim=env.observation_space.shape[0], action_dim=env.action_space.n)
    agent.load(str(model_path))
    obs, _ = env.reset()
    # 滚到末日并取观测
    while env.current_step < env.end_idx:
        obs, _, term, trunc, _ = env.step(0)
        if term or trunc:
            break
    action = agent.select_action(obs, training=False)
    action_map = (cfg.get("signal_actions") or {0: "hold", 1: "buy", 2: "sell"})
    label = str(action_map.get(action, action_map.get(str(action), "hold")))
    asof = str(df.index[-1].date())
    payload = {
        "ok": True,
        "ts_code": code,
        "asof": asof,
        "action_id": int(action),
        "action": label,
        "model_file": model_path.relative_to(ROOT).as_posix(),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "研究工具",
        "note": "DQN 日频择时提醒，不写 ledger",
    }
    if write:
        out_dir = OUTPUT_DIR / "signals"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"rl_dqn_{code.replace('.', '_')}_{asof.replace('-', '')}.json"
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        payload["file"] = out_path.relative_to(OUTPUT_DIR).as_posix()
    return payload
