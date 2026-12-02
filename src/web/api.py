# -*- coding: utf-8 -*-
"""控制台 REST API（接本仓库，不接 QMT/xtdata）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from src.config import load_settings
from src.live.state import run_live_update
from src.morning.brief import latest_morning_path, latest_morning_view
from src.paths import LEDGER_DIR, OUTPUT_DIR, ROOT
from src.suggestions.store import list_suggestions
from src.alerts.store import list_alerts
from src.web import jobs
from src.web.backtest_viz import load_nav_series
from src.web.consistency import live_consistency_check
from src.web.market_api import market_kline, market_overview
from src.web.research_api import data_summary, list_screen_outputs, symbol_snapshot
from src.plans.store import delete_plan, list_plans, read_plan, write_plan_fields
from src.watchlist.store import add_watchlist, list_watchlist, remove_watchlist, remove_watchlist_by_note
from src.web.discover_api import (
    clear_dragon_latest,
    clear_pattern_radar_latest,
    clear_rotation_latest,
    dragon_latest,
    pattern_radar_latest,
)
from src.web.perf_api import generate_ledger_perf_html
from src.web.risk_page import risk_snapshot
from src.web.settings_api import (
    course_screen_settings_get,
    patch_course_screen_settings,
    patch_risk_settings,
    patch_technique_code,
)
from src.web.response_cache import drop_after_data_change, drop_cached, get_cached
from src.web.tech_board import tech_board_rows, watchlist_quotes
from src.web.review_api import (
    ledger_perf_snapshot,
    run_brinson_api,
    run_factor_ic_api,
    run_lifecycle_api,
    run_walk_forward_api,
)
from src.web.screen_api import (
    csv_preview,
    run_course_screen_api,
    run_data_update_api,
    run_pattern_radar_api,
    run_regime_api,
)
from src.web.strategy_api import (
    backtest_code_picks,
    list_grid_backtest_codes,
    list_backtest_outputs,
    list_technique_outputs,
    run_classic_grid_for_api,
    run_trend_ma60_for_api,
    run_dragon_backtest_for_api,
    run_grid_compare_for_api,
    run_grid_for_api,
    run_grid_trend_link_for_api,
    run_pivot_grid_for_api,
    run_rl_signal_for_api,
    run_rl_train_for_api,
    run_rotation_backtest_for_api,
    run_select_for_api,
    run_technique_for_api,
    strategy_catalog,
)

router = APIRouter()


class TechniqueBacktestBody(BaseModel):
    strategy: str = Field(..., description="technique 策略键，如 double_ma")
    code: str | None = Field(None, description="标的，默认 settings technique.code")
    start: str | None = None
    end: str | None = None


class PatternRadarBody(BaseModel):
    lookback: int = Field(30, ge=5, le=120)
    top: int = Field(20, ge=5, le=50)
    scope: str = Field("fundamental", description="fundamental | full")
    pool: str = Field("auto", description="auto | threshold | industry | intersect | union")


class RiskSettingsBody(BaseModel):
    init_cash: float | None = Field(None, gt=0)
    max_stocks: int | None = Field(None, ge=1, le=50)
    max_stock_weight_pct: float | None = Field(None, gt=0, le=100)
    max_gross_weight_pct: float | None = Field(None, gt=0, le=100)
    risk_pct: float | None = Field(None, gt=0, le=20)
    atr_period: int | None = Field(None, ge=2, le=60)
    atr_stop_mult: float | None = Field(None, gt=0, le=10)
    max_daily_loss_pct: float | None = Field(None, gt=0, le=50)
    atr_stop_multiplier: float | None = Field(None, gt=0, le=10)
    max_order_amount: float | None = Field(None, gt=0)
    price_collar_pct: float | None = Field(None, gt=0, le=50)
    atr_risk_pct: float | None = Field(None, gt=0, le=20)
    atr_overshoot_ratio: float | None = Field(None, gt=0, le=10)


class CourseScreenSettingsBody(BaseModel):
    roe_min: float | None = None
    netprofit_yoy_min: float | None = None
    gross_margin_min: float | None = None
    debt_max: float | None = None
    ocf_to_profit_min: float | None = None
    score_min: float | None = None
    pool_mode: str | None = None
    min_list_days: int | None = Field(None, ge=0, le=2000)
    exclude_st: bool | None = None
    exclude_bse: bool | None = None


class RegimeBody(BaseModel):
    ts_code: str


class DataUpdateBody(BaseModel):
    mode: str = Field(..., description="account | hs300_bars | hs300_fina | etf | maotai | indices")


class LiveJobBody(BaseModel):
    update: bool = Field(True, description="是否更新行情")


class SelectBacktestBody(BaseModel):
    kind: str = Field("fundamental", description="fundamental | tech")
    start: str | None = None
    end: str | None = None


class PoolBacktestBody(BaseModel):
    start: str | None = None
    end: str | None = None


class GridBacktestBody(BaseModel):
    code: str | None = Field(None, description="单只网格 ETF，空则跑 settings 全部 grid 组合")
    start: str | None = None
    end: str | None = None


class TrendMa60Body(BaseModel):
    code: str | None = Field(None, description="趋势回测标的，默认 sleeves.etf_code")
    start: str | None = None
    end: str | None = None


class GridResearchBody(BaseModel):
    code: str | None = None
    start: str | None = None
    end: str | None = None


class RlTrainBody(BaseModel):
    episodes: int | None = Field(None, ge=10, le=2000)


class FiveStepBody(BaseModel):
    stock_name: str
    focus: str | None = None


class BrinsonBody(BaseModel):
    lookback: int | None = Field(None, ge=5, le=120)


class WalkForwardBody(BaseModel):
    ts_code: str | None = None
    strategy: str = "double_ma"
    train_window: int | None = Field(None, ge=20, le=500)
    test_window: int | None = Field(None, ge=5, le=120)


class MorningRunBody(BaseModel):
    refresh_intel: bool = False


class NewsCollectBody(BaseModel):
    ts_code: str


class WorkflowBody(BaseModel):
    ts_code: str
    side: str = "buy"
    amount: float | None = None
    price: float | None = None
    shares: int | None = None


class WatchlistBody(BaseModel):
    ts_code: str
    name: str = ""
    note: str = ""


class PlanBody(BaseModel):
    ts_code: str
    name: str = ""
    trigger: float | None = Field(None, gt=0)
    stop: float | None = Field(None, gt=0)
    target: float | None = Field(None, gt=0)
    size_pct: float | None = Field(None, gt=0, le=100)
    notes: str = ""
    add_watch: bool = False


class TechniqueCodeBody(BaseModel):
    ts_code: str


class PerfGenBody(BaseModel):
    with_llm: bool = False


class ScreenShortlistBody(BaseModel):
    codes: list[str] = Field(default_factory=list)
    note: str = ""


class WatchlistBulkBody(BaseModel):
    codes: list[str] = Field(default_factory=list)
    note: str = ""


@router.get("/health")
def health():
    rows = []
    rows.append({"item": "Python 版本", "value": sys.version.split()[0], "status": "OK"})

    if os.environ.get("DEEPSEEK_API_KEY"):
        rows.append({"item": "投研对话密钥", "value": "已配置", "status": "OK"})
    else:
        rows.append({"item": "投研对话密钥", "value": "未配置（投研对话不可用）", "status": "WARN"})

    charles = ROOT / "third_party" / "charles_bundle" / "charles-nanobot" / "agent.py"
    if charles.is_file():
        rows.append({"item": "投研对话引擎", "value": "已就位", "status": "OK"})
    else:
        rows.append({"item": "投研对话引擎", "value": "缺失", "status": "WARN"})

    if (LEDGER_DIR / "fills.csv").exists():
        rows.append({"item": "成交账本", "value": "已有记录", "status": "OK"})
    else:
        rows.append({"item": "成交账本", "value": "尚无成交", "status": "WARN"})

    try:
        settings = load_settings()
        from src.db.connector import DbClient
        with DbClient(settings) as db:
            db.query_one("SELECT 1 AS ok")
        rows.append({"item": "行情数据库", "value": "可连接", "status": "OK"})
    except Exception as e:
        rows.append({"item": "行情数据库", "value": str(e)[:80], "status": "ERROR"})

    mp = latest_morning_path()
    if mp:
        rows.append({"item": "晨会简报", "value": "已生成", "status": "OK"})
    else:
        rows.append({"item": "晨会简报", "value": "未生成", "status": "WARN"})

    n_sug = len(list(OUTPUT_DIR.glob("suggestions/suggest_*.json"))) if (OUTPUT_DIR / "suggestions").exists() else 0
    rows.append({"item": "建议单", "value": f"{n_sug} 份", "status": "OK" if n_sug else "WARN"})

    rows.append({
        "item": "柜台发单",
        "value": "本仓库禁用",
        "status": "OK",
    })
    try:
        import xtquant  # noqa: F401

        rows.append({"item": "柜台试算组件", "value": "已安装", "status": "OK"})
    except ImportError:
        rows.append({"item": "柜台试算组件", "value": "未安装（试算仍可用）", "status": "WARN"})
    return rows


@router.get("/morning/latest")
def morning_latest():
    path = latest_morning_path()
    view = latest_morning_view()
    if not path and not view:
        return {"ok": False, "message": "尚无晨会，请在本页点「生成晨会」"}
    return {
        "ok": True,
        "path": str(path) if path else "",
        "markdown": path.read_text(encoding="utf-8") if path else "",
        "view": view,
    }


def _morning_job(log_sink: list[str], *, refresh_intel: bool = False) -> dict:
    from src.morning.brief import build_morning_markdown

    log_sink.append("开始生成晨会简报…")
    if refresh_intel:
        log_sink.append("已勾选刷新情报（利率 / 日历 / VIX 等）")
    settings = load_settings()
    _, path = build_morning_markdown(
        settings, refresh_intel=refresh_intel, log_sink=log_sink
    )
    log_sink.append("晨会简报已生成")
    return {
        "ok": True,
        "path": str(path),
        "refresh_intel": refresh_intel,
        "view": latest_morning_view(),
    }


@router.post("/morning/run")
def morning_run(body: MorningRunBody | None = None):
    """同步生成（短调用）；日常页面请走 /api/jobs/morning 轮询。"""
    refresh = bool(body.refresh_intel) if body else False
    return _morning_job([], refresh_intel=refresh)


@router.post("/jobs/morning")
def api_job_morning_start(body: MorningRunBody | None = None):
    refresh = bool(body.refresh_intel) if body else False
    job_id = jobs.start(_morning_job, kind="morning", refresh_intel=refresh)
    return {"ok": True, "job_id": job_id}


@router.get("/suggestions")
def suggestions():
    return {"items": list_suggestions(15)}


@router.get("/alerts")
def alerts():
    return {"items": list_alerts(20)}


@router.get("/market/overview")
async def api_market_overview():
    return await run_in_threadpool(
        lambda: get_cached("market_overview", 45.0, market_overview)
    )


@router.get("/market/kline")
async def api_market_kline(ts_code: str, count: int = 120):
    key = f"kline:{ts_code.strip().upper()}:{count}"
    return await run_in_threadpool(
        lambda: get_cached(key, 60.0, lambda: market_kline(ts_code, count))
    )


@router.get("/tech/board")
async def api_tech_board(source: str = "auto"):
    src = (source or "auto").strip().lower()
    try:
        # 待诊断名单会当场移出，不能走短 TTL 缓存，否则删完刷新又回来
        return await run_in_threadpool(lambda: tech_board_rows(src))
    except Exception as e:
        return {"ok": False, "message": str(e)[:200]}


@router.get("/risk/snapshot")
async def api_risk_snapshot():
    return await run_in_threadpool(
        lambda: get_cached("risk_snapshot", 20.0, risk_snapshot)
    )


@router.post("/settings/risk")
def api_settings_risk_post(body: RiskSettingsBody):
    try:
        out = patch_risk_settings(body.model_dump(exclude_none=True))
    except (KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    drop_cached("risk_snapshot")
    return out


@router.get("/data/summary")
def api_data_summary():
    return data_summary()


@router.get("/data/symbol")
def api_data_symbol(ts_code: str):
    return symbol_snapshot(ts_code)


@router.get("/research/screen-files")
def api_screen_files():
    return {"items": list_screen_outputs(10)}


@router.get("/strategies/catalog")
def api_strategies_catalog():
    return strategy_catalog()


@router.post("/backtest/technique")
def api_backtest_technique(body: TechniqueBacktestBody):
    try:
        return run_technique_for_api(body.strategy, body.code, body.start, body.end)
    except (KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:200]) from e


@router.get("/backtest/recent")
def api_backtest_recent():
    return {"items": list_backtest_outputs(15)}


@router.get("/backtest/code-picks")
def api_backtest_code_picks():
    return backtest_code_picks()


@router.get("/backtest/nav")
def api_backtest_nav(rel: str):
    try:
        return load_nav_series(rel)
    except ValueError as e:
        return {"ok": False, "message": str(e)}
    except Exception as e:
        return {"ok": False, "message": str(e)[:200]}


@router.get("/live/consistency")
def api_live_consistency(signal_date: str = ""):
    return live_consistency_check(signal_date)


@router.get("/watchlist")
def api_watchlist_get():
    return {"ok": True, "items": watchlist_quotes()}


@router.post("/watchlist")
def api_watchlist_add(body: WatchlistBody):
    try:
        return add_watchlist(body.ts_code, body.name, body.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/watchlist/remove")
def api_watchlist_remove(body: WatchlistBody):
    out = remove_watchlist(body.ts_code)
    drop_cached("risk_snapshot")
    return out


@router.post("/watchlist/bulk")
def api_watchlist_bulk(body: WatchlistBulkBody):
    added = []
    for c in body.codes:
        c = (c or "").strip()
        if not c:
            continue
        add_watchlist(c, note=body.note)
        added.append(c.upper())
    return {"ok": True, "added": added, "count": len(added)}


class WatchlistClearNoteBody(BaseModel):
    note: str = Field(..., min_length=1)


@router.post("/watchlist/clear-note")
def api_watchlist_clear_note(body: WatchlistClearNoteBody):
    try:
        return remove_watchlist_by_note(body.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/settings/technique-code")
def api_settings_technique_code(body: TechniqueCodeBody):
    return patch_technique_code(body.ts_code)


@router.get("/settings/course-screen")
def api_settings_course_screen_get():
    return course_screen_settings_get()


@router.post("/settings/course-screen")
def api_settings_course_screen_post(body: CourseScreenSettingsBody):
    try:
        return patch_course_screen_settings(body.model_dump(exclude_none=True))
    except (KeyError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/screen/industry-margins")
def api_industry_margins():
    from src.factors.industry_margins import industry_margin_table

    try:
        return industry_margin_table()
    except Exception as e:
        return {"ok": False, "message": str(e)[:300], "rows": []}


@router.get("/screen/fundamental-pool")
def api_fundamental_pool(pool: str = "auto", detail: bool = False):
    from src.web.screen_api import load_fundamental_pool_table

    try:
        table = load_fundamental_pool_table(pool)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if detail:
        return table
    codes = [str(r.get("ts_code") or "").strip().upper() for r in table.get("rows") or []]
    codes = [c for c in codes if c]
    return {
        "ok": True,
        "pool": table.get("pool"),
        "pool_label": table.get("pool_label"),
        "count": len(codes),
        "codes": codes,
        "threshold_count": table.get("threshold_count"),
        "industry_count": table.get("industry_count"),
    }


@router.post("/screen/fundamental-pool/clear")
def api_fundamental_pool_clear():
    from src.web.screen_api import clear_fundamental_pool

    return clear_fundamental_pool()


@router.get("/screen/shortlist")
def api_screen_shortlist_get():
    from src.screen.shortlist_store import list_screen_shortlist

    items = list_screen_shortlist()
    return {"ok": True, "count": len(items), "items": items, "codes": [i["ts_code"] for i in items]}


@router.post("/screen/shortlist")
def api_screen_shortlist_set(body: ScreenShortlistBody):
    from src.screen.shortlist_store import set_screen_shortlist

    out = set_screen_shortlist(body.codes, body.note)
    return out


@router.post("/screen/shortlist/add")
def api_screen_shortlist_add(body: WatchlistBody):
    from src.screen.shortlist_store import add_screen_shortlist

    try:
        out = add_screen_shortlist(body.ts_code, body.name, body.note)
        return out
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/screen/shortlist")
def api_screen_shortlist_remove(ts_code: str):
    from src.screen.shortlist_store import remove_screen_shortlist

    out = remove_screen_shortlist(ts_code)
    return out


@router.get("/plans")
def api_plans_list():
    return {"ok": True, "items": list_plans()}


@router.get("/plans/board")
def api_plans_board():
    from src.web.plans_page import plan_board

    return plan_board()


@router.get("/plans/one")
def api_plan_read(ts_code: str):
    try:
        return read_plan(ts_code)
    except ValueError as e:
        return {"ok": False, "message": str(e)}


@router.post("/plans")
def api_plan_write(body: PlanBody):
    try:
        out = write_plan_fields(
            body.ts_code,
            name=body.name,
            trigger=body.trigger,
            stop=body.stop,
            target=body.target,
            size_pct=body.size_pct,
            notes=body.notes,
        )
        if body.add_watch:
            add_watchlist(body.ts_code, body.name, "交易计划")
        return out
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/plans")
def api_plan_delete(ts_code: str):
    try:
        return delete_plan(ts_code)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/backtest/grid-codes")
def api_grid_codes():
    return {"items": list_grid_backtest_codes()}


@router.post("/backtest/grid")
def api_backtest_grid(body: GridBacktestBody):
    try:
        return run_grid_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/trend-ma60")
def api_backtest_trend_ma60(body: TrendMa60Body):
    try:
        return run_trend_ma60_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/grid-classic")
def api_backtest_grid_classic(body: GridResearchBody | None = None):
    body = body or GridResearchBody()
    try:
        return run_classic_grid_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/grid-pivot")
def api_backtest_grid_pivot(body: GridResearchBody | None = None):
    body = body or GridResearchBody()
    try:
        return run_pivot_grid_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/grid-compare")
def api_backtest_grid_compare(body: GridResearchBody | None = None):
    body = body or GridResearchBody()
    try:
        return run_grid_compare_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/grid-trend-link")
def api_backtest_grid_trend_link(body: GridResearchBody | None = None):
    body = body or GridResearchBody()
    try:
        return run_grid_trend_link_for_api(body.code, body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/dragon")
def api_backtest_dragon(body: PoolBacktestBody | None = None):
    body = body or PoolBacktestBody()
    try:
        return run_dragon_backtest_for_api(body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/rotation")
def api_backtest_rotation(body: PoolBacktestBody | None = None):
    body = body or PoolBacktestBody()
    try:
        return run_rotation_backtest_for_api(body.start, body.end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/rl-train")
def api_backtest_rl_train(body: RlTrainBody | None = None):
    try:
        return run_rl_train_for_api(None if body is None else body.episodes)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/rl-signal")
def api_backtest_rl_signal():
    try:
        return run_rl_signal_for_api()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/review/ledger-perf")
def api_review_ledger_perf():
    return ledger_perf_snapshot()


@router.post("/review/generate-perf")
def api_review_generate_perf(body: PerfGenBody | None = None):
    try:
        return generate_ledger_perf_html(with_llm=bool(body and body.with_llm))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/review/perf-html")
def api_review_perf_html():
    path = OUTPUT_DIR / "chinese_report.html"
    if not path.is_file():
        raise HTTPException(
            status_code=404,
            detail="尚无绩效报告，请先在研究台生成",
        )
    return FileResponse(path, media_type="text/html")


@router.post("/review/brinson")
def api_review_brinson(body: BrinsonBody | None = None):
    try:
        return run_brinson_api(None if body is None else body.lookback)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/review/walk-forward")
def api_review_walk_forward(body: WalkForwardBody | None = None):
    body = body or WalkForwardBody()
    try:
        return run_walk_forward_api(body.ts_code, body.strategy, body.train_window, body.test_window)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/review/lifecycle")
def api_review_lifecycle():
    try:
        return run_lifecycle_api()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/research/factor-ic")
def api_factor_ic(start: str | None = None, end: str | None = None):
    try:
        return run_factor_ic_api(start, end)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/backtest/select")
def api_backtest_select(body: SelectBacktestBody):
    kind = (body.kind or "fundamental").strip().lower()
    if kind not in ("fundamental", "tech"):
        raise HTTPException(status_code=400, detail="kind 仅支持 fundamental 或 tech")
    try:
        return run_select_for_api(kind, body.start, body.end)  # type: ignore[arg-type]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/research/course-screen/latest")
def api_course_screen_latest():
    from src.web.screen_api import course_screen_latest

    return course_screen_latest()


@router.post("/research/course-screen")
async def api_course_screen():
    try:
        return await run_in_threadpool(run_course_screen_api)
    except Exception as e:
        return {"ok": False, "message": str(e)[:500]}


@router.get("/research/pattern-radar/latest")
def api_pattern_radar_latest(top: int = 20):
    return pattern_radar_latest(top)


@router.delete("/research/pattern-radar/latest")
def api_pattern_radar_clear():
    return clear_pattern_radar_latest()


@router.post("/research/pattern-radar")
async def api_pattern_radar(body: PatternRadarBody):
    try:
        return await run_in_threadpool(
            lambda: run_pattern_radar_api(
                body.lookback,
                body.top,
                scope=body.scope,
                pool=body.pool,
            )
        )
    except Exception as e:
        return {"ok": False, "message": str(e)[:300]}


@router.post("/research/regime")
def api_regime(body: RegimeBody):
    try:
        return run_regime_api(body.ts_code)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)[:200]) from e


@router.get("/research/csv-preview")
def api_csv_preview(path: str, limit: int = 25):
    try:
        return csv_preview(path, min(limit, 100))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/intel/fear")
def api_intel_fear():
    from src.morning.fear_index import run_fear_snapshot
    return run_fear_snapshot(load_settings())


@router.post("/intel/polymarket")
def api_intel_polymarket():
    from src.intel.polymarket import run_polymarket_snapshot
    try:
        return run_polymarket_snapshot(load_settings())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/intel/polymarket")
def api_intel_polymarket_latest():
    from src.intel.polymarket import load_polymarket_latest
    data = load_polymarket_latest()
    if not data:
        return {"ok": False, "message": "尚无快照，请先刷新 Polymarket"}
    return {"ok": True, **data}


@router.get("/intel/news")
def api_intel_news(ts_code: str | None = None, limit: int = 15):
    from src.intel.news_brief import latest_news
    try:
        return {"ok": True, "items": latest_news(ts_code, limit)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/intel/news")
def api_intel_news_collect(body: NewsCollectBody):
    from src.intel.news_brief import collect_news_and_alert
    try:
        return collect_news_and_alert(body.ts_code)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/intel/qvix")
def api_intel_qvix():
    from src.intel.qvix import run_qvix_snapshot
    payload = run_qvix_snapshot()
    if not payload.get("ok"):
        raise HTTPException(status_code=502, detail=str(payload.get("error") or "QVIX 刷新失败")[:300])
    return payload


@router.post("/workflow/run")
def api_workflow_run(body: WorkflowBody):
    from src.workflow.team import run_team_workflow
    try:
        return run_team_workflow(
            body.ts_code, side=body.side, amount=body.amount,
            price=body.price, shares=body.shares,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/research/rotation")
def api_rotation():
    from src.select.rotation import run_rotation_scan
    try:
        return run_rotation_scan(load_settings())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/research/dragon/latest")
def api_dragon_latest():
    return dragon_latest()


@router.delete("/research/dragon/latest")
def api_dragon_clear():
    return clear_dragon_latest()


@router.delete("/research/rotation/latest")
def api_rotation_clear():
    return clear_rotation_latest()


@router.post("/research/dragon")
def api_dragon():
    from src.select.dragon import run_dragon_scan
    try:
        return run_dragon_scan(load_settings())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/research/five-step")
def api_research_five_step(body: FiveStepBody):
    from src.research.five_step_web import run_five_step_web

    try:
        return run_five_step_web(body.stock_name, focus=body.focus)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/exec/qmt-dryrun")
def api_exec_qmt_dryrun():
    from src.exec.qmt_dryrun import qmt_dryrun

    try:
        return qmt_dryrun(load_settings())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.post("/research/microstructure")
def api_microstructure():
    from src.research.microstructure import run_microstructure_demo
    try:
        return run_microstructure_demo()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e


@router.get("/data/update/targets")
def api_data_update_targets():
    from src.web.screen_api import account_update_targets

    return account_update_targets()


@router.get("/data/update/hs300-preview")
def api_data_update_hs300_preview():
    from src.web.screen_api import hs300_update_preview

    return hs300_update_preview()


@router.post("/data/update")
def api_data_update(body: DataUpdateBody):
    try:
        out = run_data_update_api(body.mode)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)[:300]) from e
    drop_after_data_change()
    return out


def _live_update_job(log_sink: list[str], *, update: bool = True) -> dict:
    """后台更新本账户（持仓+观察）行情。"""
    if not update:
        log_sink.append("未勾选更新，跳过")
        return {"exit_code": 0, "data_ready": True, "stale_codes": [], "next_signal_day": ""}
    result = run_live_update(log_sink=log_sink)
    drop_after_data_change()
    return result


@router.post("/jobs/live")
def api_job_live_start(body: LiveJobBody):
    """账户日更交给后台线程，立刻返回任务号。"""
    job_id = jobs.start(
        _live_update_job,
        kind="live",
        update=body.update,
    )
    return {"ok": True, "job_id": job_id}


@router.get("/jobs/{job_id}")
def api_job_snapshot(job_id: str):
    return jobs.snapshot(job_id)
