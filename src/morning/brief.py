# -*- coding: utf-8 -*-
"""晨会简报：读本库宏观/利率/股东/政策，输出页面视图与 Markdown。"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from src.db.connector import DbClient
from src.intel.polymarket import load_polymarket_latest
from src.morning.macro_view import (
    load_calendar_events,
    load_macro_snapshot,
    load_rate_snapshot,
    refresh_macro_inputs,
)
from src.paths import OUTPUT_DIR

_VIEW_PATH = OUTPUT_DIR / "morning" / "morning_latest.json"
_MD_LATEST = OUTPUT_DIR / "morning" / "morning_latest.md"


def _finite(value) -> float | None:
    if value is None:
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n != n:
        return None
    return n


def _fmt_num(value: float, digits: int = 2) -> str:
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _chg_text(chg: float | None, unit: str = "bp", digits: int = 1) -> str:
    if chg is None:
        return ""
    if chg == 0:
        return "持平"
    sign = "+" if chg > 0 else ""
    return f"{sign}{_fmt_num(chg, digits)}{unit}"


def _with_chg(sub: str, chg: float | None, unit: str = "", digits: int = 1) -> str:
    extra = _chg_text(chg, unit, digits=digits)
    if not extra:
        return sub
    return f"{sub} {extra}".strip() if sub else extra


def _parse_asof(raw) -> date | None:
    text = str(raw or "").strip()[:10]
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _prev_weekday(day: date) -> date:
    d = day - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _month_end_before(day: date) -> date:
    return date(day.year, day.month, 1) - timedelta(days=1)


def _daily_stale(asof: date | None, today: date) -> bool:
    if asof is None:
        return False
    return asof < _prev_weekday(today)


def _monthly_stale(asof: date | None, today: date, *, release_day: int = 15) -> bool:
    """过了典型公布日后仍不到上一自然月，视为源未跟上。"""
    if asof is None:
        return False
    if today.day >= release_day:
        expected = _month_end_before(today)
    else:
        expected = _month_end_before(_month_end_before(today))
    return asof < expected


def _stamp_stale(item: dict, asof_raw, *, freq: str, today: date) -> dict:
    asof = _parse_asof(asof_raw)
    stale = _daily_stale(asof, today) if freq == "d" else _monthly_stale(asof, today)
    item["asof"] = asof.isoformat() if asof else (str(asof_raw or "")[:10])
    item["stale"] = stale
    if stale:
        sub = (item.get("sub") or "").strip()
        item["sub"] = f"{sub} · 源未更新" if sub else "源未更新"
    return item


def _rate_kpi(label: str, pack: dict, *, digits: int = 4, unit: str = "%") -> dict | None:
    value = _finite(pack.get("value"))
    if value is None:
        return None
    chg = _finite(pack.get("chg_bp"))
    asof = pack.get("asof") or pack.get("cn_asof") or ""
    sub = asof
    extra = _chg_text(chg)
    if extra:
        sub = f"{asof} {extra}".strip()
    return {
        "label": label,
        "value": f"{_fmt_num(value, digits)}{unit}",
        "sub": sub,
        "chg": chg,
        "asof": asof,
    }


_SPREAD_HIGHER = {"us": "美高", "cn": "中高", "flat": "持平"}


def _spread_kpi(pack: dict) -> dict | None:
    value = _finite(pack.get("value"))
    if value is None:
        return None
    chg = _finite(pack.get("chg_bp"))
    asof = pack.get("cn_asof") or pack.get("us_asof") or ""
    hint = _SPREAD_HIGHER.get(pack.get("higher") or "", "")
    extra = _chg_text(chg)
    sub = " ".join(x for x in (hint, asof, extra) if x)
    return {
        "label": "中美10Y利差",
        "value": f"{_fmt_num(value, 2)}pct",
        "sub": sub,
        "chg": chg,
        "asof": asof,
    }


def _fear_snapshot() -> dict | None:
    path = OUTPUT_DIR / "alerts" / "fear_latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _qvix_snapshot() -> dict | None:
    path = OUTPUT_DIR / "alerts" / "qvix_latest.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _cal_note(ev: dict) -> str:
    if ev.get("actual"):
        bits = [f"公布 {ev['actual']}"]
        if ev.get("forecast"):
            bits.append(f"预期 {ev['forecast']}")
        return "，".join(bits)
    if ev.get("forecast"):
        return f"预期 {ev['forecast']}"
    if ev.get("previous"):
        return f"前值 {ev['previous']}"
    return ""


def _build_points(
    *,
    policy_grids: list[dict],
    tape: dict,
    kpis: list[dict],
    calendar: list[dict],
    qvix: dict | None,
    today: str,
) -> list[dict]:
    """只写能改变开盘判断的事实，不重复 KPI 数字。"""
    points: list[dict] = []
    n_pol = 0
    for g in policy_grids:
        for it in g.get("items") or []:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            label = g.get("label") or ""
            points.append({"kind": "policy", "text": f"{label}：{title}" if label else title})
            n_pol += 1
            break
        if n_pol >= 2:
            break
    nat = (tape or {}).get("national") or {}
    if nat.get("count") and nat.get("net_vol"):
        points.append({"kind": "tape", "text": f"国家队{(nat.get('line') or '').strip()}"})
    repo = (tape or {}).get("repurchase") or {}
    if (repo.get("count") or 0) >= 3:
        points.append({"kind": "tape", "text": f"回购 {repo.get('line') or ''}".strip()})
    inc = (tape or {}).get("increase") or {}
    if (inc.get("count") or 0) >= 3:
        points.append({"kind": "tape", "text": f"股东增持 {inc.get('line') or ''}".strip()})
    issue = (tape or {}).get("issue") or {}
    if (issue.get("count") or 0) >= 2:
        points.append({"kind": "tape", "text": f"增发 {issue.get('line') or ''}".strip()})
    pmi = next((k for k in kpis if k.get("key") == "pmi"), None)
    if pmi and pmi.get("num") is not None and pmi["num"] < 50:
        points.append({"kind": "macro", "text": f"中国 PMI {pmi['value']}，荣枯线下方"})
    for ev in calendar:
        if ev.get("event_date") != today or ev.get("country") != "中国":
            continue
        title = ev.get("title") or ""
        if "LPR" in title:
            continue
        note = ev.get("note") or ""
        points.append({"kind": "cal", "text": f"{title}" + (f"（{note}）" if note else "")})
        if sum(1 for x in points if x["kind"] == "cal") >= 2:
            break
    qrow = (qvix or {}).get("qvix") or {}
    qv = _finite(qrow.get("value"))
    level = str(qrow.get("risk_level") or "")
    if qv is not None and level and level != "正常":
        points.append({"kind": "vol", "text": f"QVIX { _fmt_num(qv, 1) }（{level}）"})
    out = []
    seen: set[str] = set()
    for p in points:
        text = (p.get("text") or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append({"kind": p["kind"], "text": text})
        if len(out) >= 5:
            break
    return out


def _assemble_view(settings: dict) -> dict:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    today = datetime.now().strftime("%Y-%m-%d")
    macro, rates, calendar = {"items": []}, {}, []
    tape: dict = {}
    policy_grids: list[dict] = []
    db_ok = True
    try:
        with DbClient(settings) as db:
            macro = load_macro_snapshot(db)
            rates = load_rate_snapshot(db)
            calendar = load_calendar_events(db, limit=8)
            from src.db.collect.holder import load_tape_brief
            from src.db.collect.policy import load_policy_brief
            tape = load_tape_brief(db, settings)
            policy_grids = load_policy_brief(db, settings)
    except Exception:
        db_ok = False

    cal_view = []
    for ev in calendar:
        title = ev.get("title") or ""
        cal_view.append({
            "event_date": ev.get("event_date") or "",
            "country": ev.get("country") or "",
            "title": title,
            "note": _cal_note(ev),
            "today": (ev.get("event_date") or "") == today,
        })

    kpis: list[dict] = []
    for item in [
        _rate_kpi("中国10Y", rates.get("cn_10y") or {}),
        _rate_kpi("美国10Y", rates.get("us_10y") or {}),
        _spread_kpi(rates.get("cn_us_10y") or {}),
    ]:
        if item:
            kpis.append(item)

    fear = _fear_snapshot()
    vix = (fear or {}).get("vix") or {}
    vix_val = _finite(vix.get("value"))
    vix_chg = _finite(vix.get("chg"))
    kpis.append({
        "label": "美国 VIX",
        "value": _fmt_num(vix_val, 2) if vix_val is not None else "—",
        "sub": _with_chg(
            " ".join(x for x in (vix.get("risk_level"), vix.get("asof")) if x),
            vix_chg, "", digits=2,
        ),
        "chg": vix_chg,
        "asof": vix.get("asof") or "",
    })
    qvix = _qvix_snapshot()
    qrow = (qvix or {}).get("qvix") or {}
    qv_val = _finite(qrow.get("value"))
    qv_chg = _finite(qrow.get("chg"))
    kpis.append({
        "label": "中国 QVIX",
        "value": _fmt_num(qv_val, 2) if qv_val is not None else "—",
        "sub": _with_chg(
            " ".join(
                x for x in (
                    (qrow.get("risk_level") if qv_val is not None else ""),
                    qrow.get("asof"),
                ) if x
            ),
            qv_chg, "", digits=2,
        ),
        "chg": qv_chg,
        "asof": qrow.get("asof") or "",
    })

    extras = []
    by_key = {it.get("key"): it for it in (macro.get("items") or []) if it.get("key")}
    for key in ("pmi", "cpi_yoy", "ppi_yoy"):
        it = by_key.get(key) or {}
        val = _finite(it.get("value"))
        if val is None:
            continue
        suffix = it.get("suffix") or ""
        chg = _finite(it.get("chg"))
        unit = "" if key == "pmi" else "pct"
        kpis.append({
            "key": key,
            "label": it.get("label") or key,
            "value": f"{_fmt_num(val, 2)}{suffix}",
            "sub": _with_chg(it.get("asof") or "", chg, unit, digits=1),
            "chg": chg,
            "num": val,
            "asof": it.get("asof") or "",
        })
    for it in macro.get("items") or []:
        key = it.get("key") or ""
        if key in ("pmi", "cpi_yoy", "ppi_yoy"):
            continue
        val = _finite(it.get("value"))
        if val is None:
            continue
        suffix = it.get("suffix") or ""
        extras.append(f"{it.get('label')}: {_fmt_num(val, 2)}{suffix}")

    today_d = date.today()
    monthly_keys = {"pmi", "cpi_yoy", "ppi_yoy"}
    for item in kpis:
        freq = "m" if item.get("key") in monthly_keys else "d"
        _stamp_stale(item, item.get("asof"), freq=freq, today=today_d)

    policy_view = []
    for g in policy_grids:
        items = []
        for p in g.get("items") or []:
            items.append({
                "item_date": p.get("item_date") or "",
                "site": p.get("site") or "",
                "title": p.get("title") or "",
                "summary": p.get("summary") or "",
                "url": p.get("url") or "",
            })
        policy_view.append({
            "id": g.get("id") or "",
            "label": g.get("label") or "",
            "items": items,
        })

    pm = load_polymarket_latest()
    reminders = []
    if pm and (pm.get("total_markets") or 0) > 0:
        for r in (pm.get("reminders") or [])[:3]:
            body = (r.get("body") or "").split("。", 1)[0]
            trigger = (r.get("trigger") or "")[:72]
            reminders.append({"trigger": trigger, "body": body})

    news = []
    try:
        from src.intel.news_brief import latest_news, sentiment_zh
        for r in latest_news(limit=8):
            if int(r.get("is_important") or 0) != 1:
                continue
            news.append({
                "ts_code": r.get("ts_code") or "",
                "title": (r.get("title") or "")[:60],
                "sentiment": sentiment_zh(r.get("sentiment")),
            })
            if len(news) >= 3:
                break
    except Exception:
        news = []

    points = _build_points(
        policy_grids=policy_view,
        tape=tape,
        kpis=kpis,
        calendar=cal_view,
        qvix=qvix,
        today=today,
    )
    return {
        "generated_at": generated_at,
        "db_ok": db_ok,
        "points": points,
        "kpis": [{k: v for k, v in x.items() if k != "num"} for x in kpis],
        "extras": extras,
        "policy_grids": policy_view,
        "tape": tape,
        "calendar": cal_view,
        "reminders": reminders,
        "news": news,
    }


def _render_markdown(view: dict) -> str:
    lines = [
        f"# 晨会简报 {view.get('generated_at')}",
        "",
        "> 情报只进提醒，不改仓。",
        "",
        "## 今日要点",
    ]
    if not view.get("db_ok"):
        lines.append("- 行情数据库连接失败")
    elif view.get("points"):
        for p in view["points"]:
            lines.append(f"- {p['text']}")
    else:
        lines.append("- 今日无额外要点，见下方快照")
    lines.append("")
    lines.append("## 市场快照")
    if view.get("kpis"):
        for k in view["kpis"]:
            sub = f"（{k['sub']}）" if k.get("sub") else ""
            lines.append(f"- {k['label']}: {k['value']}{sub}")
    else:
        lines.append("- 无有效读数")
    if view.get("extras"):
        lines.append("- " + "；".join(view["extras"]))
    lines.append("")
    lines.append("## 中美财政 / 货币")
    grids = view.get("policy_grids") or []
    if grids:
        for g in grids:
            lines.append(f"### {g.get('label') or g.get('id')}")
            items = g.get("items") or []
            if not items:
                lines.append("- 近窗口无命中官方稿")
            for p in items:
                extra = f"：{p['summary']}" if p.get("summary") else ""
                lines.append(f"- {p.get('item_date')} {p.get('title')}{extra}")
    else:
        lines.append("- 四格均未入库")
    lines.append("")
    lines.append("## 顶底辅助")
    lines.append("近七日公告看市场松紧，不是盯某一只。")
    tape = view.get("tape") or {}
    nat = tape.get("national") or {}
    repo = tape.get("repurchase") or {}
    inc = tape.get("increase") or {}
    red = tape.get("reduce") or {}
    lines.append(f"- 国家队（汇金/证金/社保披露）：{nat.get('line') or '—'}")
    for h in nat.get("items") or []:
        lines.append(
            f"  - {h.get('ann_date')} {h.get('stock_name')} {h.get('holder_name')} "
            f"{h.get('side')}{h.get('vol_txt') or ''}"
        )
    issue = tape.get("issue") or {}
    lines.append("- 上市公司回购与增发")
    lines.append(f"  - 回购（公司掏现金）：{repo.get('line') or '—'}")
    for h in repo.get("items") or []:
        extra = f" {h.get('amount_txt')}" if h.get("amount_txt") else ""
        proc = f" {h.get('proc')}" if h.get("proc") else ""
        lines.append(f"    - {h.get('ann_date')} {h.get('stock_name')}{proc}{extra}")
    lines.append(f"  - 增发（发新股）：{issue.get('line') or '—'}")
    for h in issue.get("items") or []:
        extra = f" {h.get('amount_txt')}" if h.get("amount_txt") else ""
        proc = f" {h.get('proc')}" if h.get("proc") else ""
        lines.append(f"    - {h.get('ann_date')} {h.get('stock_name')}{proc}{extra}")
    lines.append("- 股东增减持（非国家队，增持与减持分开）")
    lines.append(f"  - 增持：{inc.get('line') or '—'}")
    for h in inc.get("items") or []:
        lines.append(
            f"    - {h.get('ann_date')} {h.get('stock_name')} {h.get('holder_name')} "
            f"{h.get('side')}{h.get('vol_txt') or ''}"
        )
    lines.append(f"  - 减持：{red.get('line') or '—'}")
    for h in red.get("items") or []:
        lines.append(
            f"    - {h.get('ann_date')} {h.get('stock_name')} {h.get('holder_name')} "
            f"{h.get('side')}{h.get('vol_txt') or ''}"
        )
    lines.append("")
    lines.append("## 日历")
    if view.get("calendar"):
        for ev in view["calendar"]:
            mark = "今日 " if ev.get("today") else ""
            note = f"（{ev['note']}）" if ev.get("note") else ""
            lines.append(f"- {mark}{ev.get('event_date')} {ev.get('country')} {ev.get('title')}{note}")
    else:
        lines.append("- 近七日无利率/通胀/就业事件")
    lines.append("")
    if view.get("reminders"):
        lines.append("## 预测市场提醒")
        for r in view["reminders"]:
            lines.append(f"- {r.get('trigger')} → {r.get('body')}")
        lines.append("")
    if view.get("news"):
        lines.append("## 重大舆情")
        for n in view["news"]:
            lines.append(f"- {n.get('ts_code')} {n.get('title')}（{n.get('sentiment')}）")
        lines.append("")
    lines.append("---\n由控制台晨会页生成。情报只进提醒，不改仓。\n")
    return "\n".join(lines)


def build_morning_markdown(
    settings: dict,
    *,
    refresh_intel: bool = False,
    log_sink: list[str] | None = None,
) -> tuple[str, Path]:
    log = log_sink if log_sink is not None else []
    if refresh_intel:
        from src.morning.fear_index import run_fear_snapshot
        from src.intel.polymarket import run_polymarket_snapshot
        from src.intel.qvix import run_qvix_snapshot
        refresh_macro_inputs(settings)
        from src.db.collect import collect_holder_trades, collect_policy_items, collect_repurchase, collect_share_issue
        with DbClient(settings) as db:
            collect_holder_trades(db, settings)
            collect_repurchase(db, settings)
            collect_share_issue(db, settings)
            collect_policy_items(db, settings, force=False)
        run_fear_snapshot(settings)
        qvix_pack = run_qvix_snapshot(settings)
        if qvix_pack.get("error"):
            log.append(f"QVIX 未刷新：{qvix_pack['error']}")
        run_polymarket_snapshot(settings)

    view = _assemble_view(settings)
    for k in view.get("kpis") or []:
        if k.get("stale"):
            log.append(f"{k.get('label')} 源未更新（{k.get('asof') or '无日期'}）")
    text = _render_markdown(view)
    out_dir = OUTPUT_DIR / "morning"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"morning_brief_{stamp}.md"
    path.write_text(text, encoding="utf-8")
    _MD_LATEST.write_text(text, encoding="utf-8")
    _VIEW_PATH.write_text(json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8")
    return text, path


def latest_morning_path() -> Path | None:
    return _MD_LATEST if _MD_LATEST.exists() else None


def latest_morning_view() -> dict | None:
    if not _VIEW_PATH.exists():
        return None
    try:
        return json.loads(_VIEW_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
