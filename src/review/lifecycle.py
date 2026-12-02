# -*- coding: utf-8 -*-
"""
策略五阶段生命周期注册中心。

参考实现中 evaluate_and_migrate 会自动改资金占比；本仓库只写提醒流，
不改 capital_allocated、不写 ledger。阶段可写回 JSON 作研究账本。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

import pandas as pd

from src.alerts.store import append_alert
from src.backtest.metrics import calculate_max_drawdown
from src.config import load_settings
from src.paths import OUTPUT_DIR, ROOT


class LifecycleStage(str, Enum):
    INCUBATING = "incubating"
    PAPER = "paper"
    PROBATION = "probation"
    PRODUCTION = "production"
    RETIRED = "retired"


@dataclass
class StrategyKPI:
    rolling_30d_sharpe: float = 0.0
    rolling_30d_return: float = 0.0
    rolling_30d_maxdd: float = 0.0
    days_since_promotion: int = 0
    consecutive_low_sharpe_days: int = 0
    total_trades: int = 0
    win_rate: float = 0.0
    walk_forward_is_oos_ratio: float = 0.0


@dataclass
class StrategyRecord:
    name: str
    description: str
    stage: LifecycleStage
    capital_allocated: float
    capital_pct: float
    kpi: StrategyKPI = field(default_factory=StrategyKPI)
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d"))
    last_updated: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d"))
    history: list = field(default_factory=list)


class StrategyRegistry:
    def __init__(self, registry_file: str | Path | None = None, total_capital: float = 1_000_000):
        self.registry_file = Path(registry_file) if registry_file else OUTPUT_DIR / "lifecycle" / "registry.json"
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        self.total_capital = total_capital
        self.strategies: dict[str, StrategyRecord] = {}
        self._load()

    def _load(self):
        if not self.registry_file.exists():
            return
        data = json.loads(self.registry_file.read_text(encoding="utf-8"))
        self.total_capital = float(data.get("total_capital", self.total_capital))
        for name, raw in data.get("strategies", {}).items():
            kpi_raw = raw.pop("kpi", {})
            rec = StrategyRecord(
                name=raw["name"],
                description=raw.get("description", ""),
                stage=LifecycleStage(raw["stage"]),
                capital_allocated=raw.get("capital_allocated", 0),
                capital_pct=raw.get("capital_pct", 0),
                kpi=StrategyKPI(**{k: v for k, v in kpi_raw.items() if k in StrategyKPI.__dataclass_fields__}),
                created_at=raw.get("created_at", ""),
                last_updated=raw.get("last_updated", ""),
                history=raw.get("history", []),
            )
            self.strategies[name] = rec

    def save(self):
        data = {
            "total_capital": self.total_capital,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "note": "阶段可迁移；资金占比只作建议，不改 ledger",
            "strategies": {
                name: {**asdict(rec), "stage": rec.stage.value, "kpi": asdict(rec.kpi)}
                for name, rec in self.strategies.items()
            },
        }
        self.registry_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def register(
        self,
        name: str,
        description: str = "",
        initial_stage: LifecycleStage = LifecycleStage.INCUBATING,
    ) -> StrategyRecord:
        if name in self.strategies:
            return self.strategies[name]
        rec = StrategyRecord(
            name=name,
            description=description,
            stage=initial_stage,
            capital_allocated=0,
            capital_pct=0,
            history=[{
                "ts": datetime.now().isoformat(timespec="seconds"),
                "from": None,
                "to": initial_stage.value,
                "reason": "新建",
            }],
        )
        self.strategies[name] = rec
        self.save()
        return rec

    def update_kpi(self, name: str, **kpi_kwargs):
        if name not in self.strategies:
            raise KeyError(f"策略 {name} 未注册")
        rec = self.strategies[name]
        for k, v in kpi_kwargs.items():
            if hasattr(rec.kpi, k):
                setattr(rec.kpi, k, v)
        rec.last_updated = datetime.now().strftime("%Y-%m-%d")
        self.save()

    def evaluate_and_migrate(self) -> list[dict]:
        """按 KPI 建议阶段迁移。写提醒，不改 capital。"""
        migrations = []
        for name, rec in self.strategies.items():
            new_stage = self._decide_next_stage(rec)
            if not new_stage or new_stage == rec.stage:
                continue
            old_stage = rec.stage
            reason = self._explain_migration(rec, old_stage, new_stage)
            suggest_pct = self._suggest_capital_pct(new_stage)
            rec.stage = new_stage
            rec.kpi.days_since_promotion = 0
            rec.history.append({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "from": old_stage.value,
                "to": new_stage.value,
                "reason": reason,
                "suggested_capital_pct": suggest_pct,
                "note": "仅提醒，不改资金、不写 ledger",
            })
            migrations.append({
                "name": name,
                "from": old_stage.value,
                "to": new_stage.value,
                "reason": reason,
                "suggested_capital_pct": suggest_pct,
            })
            level = "WARN" if new_stage == LifecycleStage.RETIRED else "INFO"
            append_alert(
                level,
                f"生命周期 {name}",
                f"{old_stage.value} -> {new_stage.value}：{reason}。"
                f"建议资金占比 {suggest_pct:.0%}，仅提醒，不改仓。",
                source="lifecycle",
            )
        if migrations:
            self.save()
        return migrations

    def _decide_next_stage(self, rec: StrategyRecord) -> LifecycleStage | None:
        kpi = rec.kpi
        st = rec.stage
        if kpi.rolling_30d_maxdd > 0.20:
            return LifecycleStage.RETIRED
        if st == LifecycleStage.INCUBATING:
            if kpi.walk_forward_is_oos_ratio >= 0.7:
                return LifecycleStage.PAPER
        elif st == LifecycleStage.PAPER:
            if (kpi.days_since_promotion >= 20
                    and kpi.rolling_30d_return > 0
                    and kpi.rolling_30d_maxdd < 0.05):
                return LifecycleStage.PROBATION
        elif st == LifecycleStage.PROBATION:
            if kpi.days_since_promotion >= 20 and kpi.rolling_30d_sharpe > 0.5:
                return LifecycleStage.PRODUCTION
        elif st == LifecycleStage.PRODUCTION:
            if kpi.consecutive_low_sharpe_days >= 14:
                return LifecycleStage.RETIRED
        return None

    def _explain_migration(self, rec: StrategyRecord, old: LifecycleStage, new: LifecycleStage) -> str:
        kpi = rec.kpi
        if new == LifecycleStage.RETIRED:
            if kpi.rolling_30d_maxdd > 0.20:
                return f"30日最大回撤 {kpi.rolling_30d_maxdd:.1%} 超过 20%，建议退役"
            return f"连续 {kpi.consecutive_low_sharpe_days} 天 Sharpe 低于阈值，建议退役"
        if new == LifecycleStage.PAPER:
            return f"Walk-Forward IS/OOS 比例 {kpi.walk_forward_is_oos_ratio:.2f} >= 0.70，通过孵化"
        if new == LifecycleStage.PROBATION:
            return (
                f"纸交易 {kpi.days_since_promotion} 天，"
                f"收益 {kpi.rolling_30d_return:+.2%}，回撤 {kpi.rolling_30d_maxdd:.2%}，通过试用门槛"
            )
        if new == LifecycleStage.PRODUCTION:
            return f"试用期 Sharpe {kpi.rolling_30d_sharpe:.2f} > 0.5，建议升为主力"
        return f"{old.value} -> {new.value}"

    @staticmethod
    def _suggest_capital_pct(stage: LifecycleStage) -> float:
        return {
            LifecycleStage.INCUBATING: 0.0,
            LifecycleStage.PAPER: 0.0,
            LifecycleStage.PROBATION: 0.05,
            LifecycleStage.PRODUCTION: 0.30,
            LifecycleStage.RETIRED: 0.0,
        }[stage]

    def to_rows(self) -> list[dict]:
        rows = []
        for rec in self.strategies.values():
            rows.append({
                "name": rec.name,
                "description": rec.description,
                "stage": rec.stage.value,
                "capital_pct": rec.capital_pct,
                "suggested_pct": self._suggest_capital_pct(rec.stage),
                "sharpe_30d": rec.kpi.rolling_30d_sharpe,
                "return_30d": rec.kpi.rolling_30d_return,
                "maxdd_30d": rec.kpi.rolling_30d_maxdd,
                "is_oos": rec.kpi.walk_forward_is_oos_ratio,
                "trades": rec.kpi.total_trades,
            })
        return rows


def _registry_path(settings: dict) -> Path:
    rel = ((settings.get("review") or {}).get("lifecycle") or {}).get(
        "registry_file", "outputs/lifecycle/registry.json"
    )
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def seed_defaults(reg: StrategyRegistry) -> None:
    if reg.strategies:
        return
    reg.register("hold_observe", "吃息持有观察", LifecycleStage.PRODUCTION)
    reg.register("trend_ma60", "MA60+ADX 趋势回测", LifecycleStage.INCUBATING)
    reg.register("technique_double_ma", "双均线（研究工具）", LifecycleStage.INCUBATING)
    reg.register("select_fundamental", "基本面选股月度（研究工具）", LifecycleStage.INCUBATING)


def apply_nav_kpi(reg: StrategyRegistry, name: str, nav: pd.Series, n_trades: int = 0) -> None:
    """用净值序列填 30 日 KPI。nav 为绝对净值或归一化均可。"""
    if name not in reg.strategies or nav is None or len(nav) < 6:
        return
    nav = nav.sort_index().astype(float)
    rets = nav.pct_change().dropna()
    last = rets.tail(30)
    if last.empty:
        return
    vol = float(last.std(ddof=1))
    sharpe = float(last.mean() / vol * (252 ** 0.5)) if vol > 0 else 0.0
    ret = float((1.0 + last).prod() - 1.0)
    dd = float(calculate_max_drawdown(nav.tail(min(len(nav), 31))))
    low = 1 if sharpe < 0.3 else 0
    prev = reg.strategies[name].kpi.consecutive_low_sharpe_days
    reg.update_kpi(
        name,
        rolling_30d_sharpe=sharpe,
        rolling_30d_return=ret,
        rolling_30d_maxdd=abs(dd),
        consecutive_low_sharpe_days=(prev + 1) if low else 0,
        total_trades=n_trades,
        days_since_promotion=reg.strategies[name].kpi.days_since_promotion + 1,
    )


def run_lifecycle(settings: dict | None = None, evaluate: bool = True) -> dict:
    settings = settings or load_settings()
    path = _registry_path(settings)
    init_cash = float(settings["account"]["init_cash"])
    reg = StrategyRegistry(path, total_capital=init_cash)
    seed_defaults(reg)
    from src.paths import LEDGER_DIR
    fills_path = LEDGER_DIR / "fills.csv"
    if fills_path.is_file():
        from src.data.hub import DataHub
        from src.review.ledger_nav import build_portfolio_nav, load_fills
        fills = load_fills(fills_path)
        codes = fills["ts_code"].unique().tolist()
        hub = DataHub(settings, codes=codes)
        nav, _ = build_portfolio_nav(hub, fills, init_cash)
        apply_nav_kpi(reg, "hold_observe", nav, n_trades=len(fills))
    migrations: list[dict] = []
    if evaluate:
        migrations = reg.evaluate_and_migrate()
    return {
        "ok": True,
        "file": str(path.relative_to(ROOT)).replace("\\", "/"),
        "strategies": reg.to_rows(),
        "migrations": migrations,
        "note": "阶段写入 JSON；建议资金占比只进提醒流，不改仓、不写 ledger。",
    }
