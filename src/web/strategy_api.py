# -*- coding: utf-8 -*-
"""策略目录与网页触发的回测（研究工具，不改 ledger）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import pandas as pd

from src.backtest.classic_grid_backtest import run_classic_grid_backtest
from src.backtest.trend_ma60_backtest import run_trend_ma60_backtest
from src.backtest.dragon_backtest import run_dragon_backtest
from src.backtest.grid_backtest import grid_codes, run_grid_backtest
from src.backtest.grid_compare import run_grid_compare
from src.backtest.grid_trend_link import run_grid_trend_link_backtest
from src.backtest.pivot_grid_backtest import run_pivot_grid_backtest
from src.backtest.rotation_backtest import run_rotation_backtest
from src.backtest.select_backtest import run_select_backtest
from src.backtest.technique_backtest import STRATEGIES, available_strategies, load_custom_strategies, run_technique_backtest
from src.config import load_settings
from src.data.hub import DataHub
from src.factors.tech_ic import score_tech_universe
from src.paths import OUTPUT_DIR, artifact_dir
from src.web.display_names import (
    label_from_artifact,
    label_from_run,
    portfolio_mode_label,
    portfolio_status_hint,
    technique_display_name,
)


def _patch_backtest_range(settings: dict, start: str | None, end: str | None) -> None:
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None


BACKTEST_SUITE: list[dict[str, str]] = [
    {"name_zh": "基本面月度调仓", "where": "回测·高级", "desc": "沪深300 池等权 Top N"},
    {"name_zh": "技术因子月度调仓", "where": "回测·高级", "desc": "需先跑 IC 汇总"},
    {"name_zh": "MA60+ADX 趋势回测", "where": "回测·高级", "desc": "与实盘趋势规则一致"},
    {"name_zh": "ATR 网格交易回测", "where": "回测·高级", "desc": "与实盘网格规则一致"},
    {"name_zh": "经典等距网格", "where": "回测·高级", "desc": "研究用，非实盘 ATR 网格"},
    {"name_zh": "中枢网格（箱体）", "where": "回测·高级", "desc": "研究用"},
    {"name_zh": "网格三策略对照", "where": "回测·高级", "desc": "等距 / 箱体 / ATR 同区间对比"},
    {"name_zh": "网格×趋势联动研究", "where": "回测·高级", "desc": "经典网格与 MA60+ADX 分项统计"},
    {"name_zh": "龙头战法回测", "where": "回测·高级", "desc": "全市场日频 T+1，耗时较长"},
    {"name_zh": "板块轮动回测", "where": "回测·高级", "desc": "按月选行业，耗时较长"},
    {"name_zh": "DQN 训练 / 日信号", "where": "回测·高级", "desc": "训练区间见 settings.rl；与上面区间独立"},
]


def _json_num(v: Any) -> Any:
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if hasattr(v, "item"):
        return v.item()
    return str(v)


def strategy_catalog() -> dict:
    settings = load_settings()
    reg = dict(STRATEGIES)
    reg.update(load_custom_strategies(settings))
    technique_keys = available_strategies(settings, batch=True)
    items = []
    technique_web: list[dict] = []
    technique_prep: list[dict] = []
    for key, info in reg.items():
        needs = bool(
            info.get("exclude_from_all")
            or info.get("requires_chan_prep")
            or info.get("requires_ml_prep")
        )
        if not needs:
            continue
        reason = []
        if info.get("requires_chan_prep"):
            reason.append("需缠论数据预处理")
        if info.get("requires_ml_prep"):
            reason.append("需 ML 特征/训练")
        if info.get("exclude_from_all") and not reason:
            reason.append("默认不批量跑")
        technique_prep.append(
            {
                "key": key,
                "name": info.get("name", key),
                "name_zh": info.get("name", key),
                "category": info.get("category", ""),
                "desc": info.get("desc", ""),
                "prep_note": "；".join(reason) or "见脚本说明",
                "slow": True,
            }
        )
    seen: set[str] = set()
    for key in technique_keys:
        info = reg.get(key) or {}
        row = {
            "key": key,
            "name": info.get("name", key),
            "name_zh": info.get("name", key),
            "category": info.get("category", ""),
            "desc": info.get("desc", ""),
            "status": "研究工具",
            "slow": False,
        }
        items.append(row)
        technique_web.append(row)
        seen.add(key)
    for extra in technique_prep:
        if extra["key"] in seen:
            continue
        technique_web.append(
            {
                "key": extra["key"],
                "name": extra["name_zh"],
                "name_zh": extra["name_zh"],
                "category": extra["category"],
                "desc": extra["desc"],
                "status": extra["prep_note"],
                "slow": True,
            }
        )
    return {
        "ok": True,
        "technique_for_web": technique_keys,
        "technique_web": technique_web,
        "technique_all": items,
        "technique_prep": sorted(technique_prep, key=lambda x: x["name_zh"]),
        "backtest_suite": BACKTEST_SUITE,
        "default_code": (settings.get("technique") or {}).get("code", "600519.SH"),
        "backtest_start": settings.get("backtest", {}).get("start_date", ""),
        "backtest_end": settings.get("backtest", {}).get("end_date") or "",
        "note": "研究回测与日常闭环均在控制台操作。",
    }


def run_technique_for_api(
    strategy: str,
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    settings = load_settings()
    _patch_backtest_range(settings, start, end)
    stats = run_technique_backtest(
        settings,
        strategy,
        code=code,
        start=start,
        end=end,
        write=True,
    )
    out_dir = Path(stats["_out_dir"])
    payload = {k: _json_num(v) for k, v in stats.items() if not str(k).startswith("_")}
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
    disp = technique_display_name(strategy)
    return {
        "ok": True,
        "stats": payload,
        "output_dir": str(out_dir),
        "output_rel": rel,
        "summary_file": f"{rel}/summary.txt",
        "nav_chart": f"{rel}/nav_chart.png",
        "label": label_from_run(disp, str(payload.get("ts_code") or ""), settings),
        "product_name": disp,
    }


def list_technique_outputs(limit: int = 12) -> list[dict]:
    base = OUTPUT_DIR / "technique"
    if not base.is_dir():
        return []
    rows = []
    for summary in base.rglob("summary.txt"):
        try:
            mtime = summary.stat().st_mtime
            rel = summary.parent.relative_to(OUTPUT_DIR).as_posix()
            rows.append({
                "path": rel,
                "label": label_from_artifact(summary, rel),
                "summary": f"{rel}/summary.txt",
                "mtime": mtime,
            })
        except ValueError:
            continue
    rows.sort(key=lambda x: x["mtime"], reverse=True)
    return rows[:limit]


def run_select_for_api(
    kind: Literal["fundamental", "tech"] = "fundamental",
    start: str | None = None,
    end: str | None = None,
) -> dict:
    settings = load_settings()
    _patch_backtest_range(settings, start, end)
    hub = DataHub(settings)
    uni = str(settings["universe"]["index_code"])
    bt = settings["backtest"]
    if kind == "tech":
        ic_path = OUTPUT_DIR / "factors" / "ic_summary.csv"
        ic_summary = pd.read_csv(ic_path) if ic_path.exists() else None

        def scorer(h, d, s):
            return score_tech_universe(h, d, s, ic_summary=ic_summary)

        out_dir = artifact_dir("select_tech", uni, start=bt["start_date"], end=bt.get("end_date"))
        title = "技术因子月度调仓"
        stats = run_select_backtest(
            settings,
            hub=hub,
            score_fn=scorer,
            out_dir=out_dir,
            summary_title=title,
        )
    else:
        out_dir = artifact_dir("select", uni, start=bt["start_date"], end=bt.get("end_date"))
        title = "基本面月度调仓"
        stats = run_select_backtest(settings, hub=hub, out_dir=out_dir, summary_title=title)
    payload = {k: _json_num(v) for k, v in stats.items() if not str(k).startswith("_")}
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
    return {
        "ok": True,
        "kind": kind,
        "stats": payload,
        "output_rel": rel,
        "summary_file": f"{rel}/summary.txt",
        "nav_chart": f"{rel}/nav_chart.png",
        "label": label_from_run(title, uni, settings),
    }


def run_grid_for_api(
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    settings = load_settings()
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None
    bt = settings["backtest"]
    codes = [code.strip()] if code else grid_codes(settings)
    if not codes:
        raise RuntimeError("未指定网格回测标的，请传代码或配置 technique.code")
    hub = DataHub(settings, codes=codes)
    runs: list[dict] = []
    for c in codes:
        out_dir = artifact_dir("grid", c, start=bt["start_date"], end=bt.get("end_date"))
        stats = run_grid_backtest(settings, hub=hub, code=c, write=True, out_dir=out_dir)
        payload = {k: _json_num(v) for k, v in stats.items() if not str(k).startswith("_")}
        rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
        runs.append(
            {
                "ts_code": c,
                "stats": payload,
                "output_rel": rel,
                "summary_file": f"{rel}/summary.txt",
                "label": label_from_run("ATR 网格交易", c, settings),
            }
        )
    return {
        "ok": True,
        "runs": runs,
        "label": runs[0]["label"] if len(runs) == 1 else label_from_run("ATR 网格交易", "", settings),
    }


def run_trend_ma60_for_api(
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    settings = load_settings()
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None
    code = (code or "").strip() or str(settings["sleeves"]["etf_code"])
    bt = settings["backtest"]
    out_dir = artifact_dir("trend_ma60", code, start=bt["start_date"], end=bt.get("end_date"))
    stats = run_trend_ma60_backtest(settings, code=code, write=True, out_dir=out_dir)
    payload = {k: _json_num(v) for k, v in stats.items() if not str(k).startswith("_")}
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
    return {
        "ok": True,
        "stats": payload,
        "output_rel": rel,
        "summary_file": f"{rel}/summary.txt",
        "label": label_from_run("MA60+ADX 趋势", code, settings),
        "product_name": "MA60+ADX 趋势回测",
    }


def backtest_code_picks() -> dict:
    """回测页标的：输入框默认观察列表第一只；下拉仍列出观察 / 短名单 / 过关池。"""
    from src.screen.shortlist_store import shortlist_codes
    from src.watchlist.store import list_watchlist
    from src.web.screen_api import load_fundamental_pool

    settings = load_settings()
    seen: set[str] = set()
    items: list[dict] = []

    def add(code: str, group: str) -> None:
        c = (code or "").strip().upper()
        if not c or c in seen:
            return
        seen.add(c)
        items.append({"ts_code": c, "group": group})

    for w in list_watchlist():
        add(str(w.get("ts_code") or ""), "watch")
    preferred = items[0]["ts_code"] if items else ""
    for c in shortlist_codes():
        add(c, "shortlist")
    pool, _ = load_fundamental_pool("auto")
    for c in pool:
        add(c, "pool")
    for item in ((settings.get("data") or {}).get("spot") or {}).get("symbols") or []:
        add(str(item.get("ts_code") or ""), "spot")
    default = str((settings.get("technique") or {}).get("code") or "")
    if default:
        add(default, "default")
    return {"ok": True, "items": items, "default_code": preferred, "preferred_code": preferred}


def list_grid_backtest_codes() -> list[str]:
    """网格回测可选标的（grid_research / sleeves / technique）。"""
    from src.backtest.grid_backtest import grid_codes

    settings = load_settings()
    seen: set[str] = set()
    out: list[str] = []

    def add(raw: str | None) -> None:
        c = (raw or "").strip().upper()
        if c and c not in seen:
            seen.add(c)
            out.append(c)

    for c in grid_codes(settings):
        add(c)
    gr = settings.get("grid_research") or {}
    add(gr.get("compare_code"))
    for key in ("classic", "pivot"):
        add((gr.get(key) or {}).get("code"))
    add((settings.get("rl") or {}).get("code"))
    add((settings.get("sleeves") or {}).get("etf_code"))
    return out


def _nav_rel_for(parent: Path, rel: str) -> str:
    """净值文件所在目录。联动对照写在 meta 目录，曲线在同区间的经典网格产物里。"""
    if (parent / "nav.csv").is_file():
        return rel
    parts = rel.replace("\\", "/").split("/")
    if parts and parts[0] in ("grid_trend_link", "grid_compare") and len(parts) >= 3:
        alt = "/".join(["grid_classic", *parts[1:]])
        if (OUTPUT_DIR / alt / "nav.csv").is_file():
            return alt
    return ""


_BACKTEST_ROOTS = frozenset({
    "technique",
    "select",
    "select_tech",
    "grid",
    "trend_ma60",
    "desk_trend",
    "grid_classic",
    "grid_pivot",
    "grid_trend_link",
    "grid_compare",
    "research",
    "sleeves",
})


def list_backtest_outputs(limit: int = 15) -> list[dict]:
    if not OUTPUT_DIR.is_dir():
        return []
    rows: list[dict] = []
    for summary in OUTPUT_DIR.rglob("summary.txt"):
        parent = summary.parent
        try:
            rel = parent.relative_to(OUTPUT_DIR).as_posix()
        except ValueError:
            continue
        root = rel.split("/")[0]
        if root not in _BACKTEST_ROOTS and not root.startswith("technique_"):
            continue
        nav_rel = _nav_rel_for(parent, rel)
        rows.append(
            {
                "path": rel,
                "nav_rel": nav_rel or rel,
                "label": label_from_artifact(summary, rel),
                "summary": f"{rel}/summary.txt",
                "mtime": summary.stat().st_mtime,
                "has_nav": bool(nav_rel),
            }
        )
    rows.sort(key=lambda x: x["mtime"], reverse=True)
    return rows[:limit]


def _stat_payload(stats: dict) -> dict:
    return {k: _json_num(v) for k, v in stats.items() if not str(k).startswith("_")}


def run_classic_grid_for_api(code: str | None = None, start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None
    gr = (settings.get("grid_research") or {}).get("classic") or {}
    code = (code or "").strip() or str(gr.get("code", settings["technique"]["code"]))
    bt = settings["backtest"]
    out_dir = artifact_dir("grid_classic", code, start=bt["start_date"], end=bt.get("end_date"))
    stats = run_classic_grid_backtest(settings, code=code, write=True, out_dir=out_dir)
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
    return {
        "ok": True,
        "stats": _stat_payload(stats),
        "output_rel": rel,
        "summary_file": f"{rel}/summary.txt",
        "product_name": "经典等距网格",
        "label": label_from_run("经典等距网格", code, settings),
    }


def run_pivot_grid_for_api(code: str | None = None, start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None
    gr = (settings.get("grid_research") or {}).get("pivot") or {}
    code = (code or "").strip() or str(gr.get("code", settings["technique"]["code"]))
    bt = settings["backtest"]
    out_dir = artifact_dir("grid_pivot", code, start=bt["start_date"], end=bt.get("end_date"))
    stats = run_pivot_grid_backtest(settings, code=code, write=True, out_dir=out_dir)
    rel = out_dir.relative_to(OUTPUT_DIR).as_posix()
    return {
        "ok": True,
        "stats": _stat_payload(stats),
        "output_rel": rel,
        "summary_file": f"{rel}/summary.txt",
        "product_name": "中枢网格（箱体）",
        "label": label_from_run("中枢网格（箱体）", code, settings),
    }


_COMPARE_KIND_ZH = {
    "classic": "经典等距网格",
    "pivot": "中枢网格（箱体）",
    "atr_grid": "ATR 网格交易",
    "desk_atr": "ATR 网格交易",
}


def run_grid_compare_for_api(
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    settings = load_settings()
    _patch_backtest_range(settings, start, end)
    code = (code or "").strip() or None
    out = run_grid_compare(settings, code=code, write=True)
    for row in out.get("rows") or []:
        kind = str(row.get("kind") or "")
        row["name"] = _COMPARE_KIND_ZH.get(kind, kind)
        for k, v in list(row.items()):
            row[k] = _json_num(v)
    gr = settings.get("grid_research") or {}
    pick = (code or gr.get("compare_code") or settings["technique"]["code"]).strip()
    bt = settings["backtest"]
    classic_dir = artifact_dir("grid_classic", pick, start=bt["start_date"], end=bt.get("end_date"))
    run_classic_grid_backtest(settings, code=pick, write=True, out_dir=classic_dir)
    out["chart_output_rel"] = classic_dir.relative_to(OUTPUT_DIR).as_posix()
    out["label"] = label_from_run("三件套网格对照", pick, settings)
    return out


def run_grid_trend_link_for_api(code: str | None = None, start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    if start:
        settings["backtest"]["start_date"] = start
    if end is not None:
        settings["backtest"]["end_date"] = end or None
    code = (code or "").strip() or settings["technique"]["code"]
    out = run_grid_trend_link_backtest(settings, code=code, write=True)
    for k in ("classic_total_return", "trend_total_return"):
        if k in out:
            out[k] = _json_num(out[k])
    out["label"] = label_from_run("网格×趋势联动研究", code, settings)
    return out


def run_dragon_backtest_for_api(start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    _patch_backtest_range(settings, start, end)
    stats = run_dragon_backtest(settings, write=True)
    return {
        "ok": True,
        "stats": _stat_payload(stats),
        "label": label_from_run("龙头战法", "全市场", settings),
    }


def run_rotation_backtest_for_api(start: str | None = None, end: str | None = None) -> dict:
    settings = load_settings()
    _patch_backtest_range(settings, start, end)
    stats = run_rotation_backtest(settings, write=True)
    return {
        "ok": True,
        "stats": _stat_payload(stats),
        "label": label_from_run("板块轮动", "行业", settings),
    }


def run_rl_train_for_api(episodes: int | None = None) -> dict:
    from src.backtest.rl_runner import train_rl_dqn

    try:
        out = train_rl_dqn(episodes=episodes, write=True)
    except ImportError as e:
        return {"ok": False, "message": f"缺少 RL 依赖: {e}"}
    for k in ("last_reward", "epsilon"):
        if k in out:
            out[k] = _json_num(out[k])
    return out


def run_rl_signal_for_api() -> dict:
    from src.backtest.rl_runner import emit_rl_dqn_signal

    try:
        return emit_rl_dqn_signal(write=True)
    except ImportError as e:
        return {"ok": False, "message": f"缺少 RL 依赖: {e}"}
