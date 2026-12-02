# -*- coding: utf-8 -*-
"""
财经日历 + 关键催化剂采集。

collect_calendar: AKShare news_economic_baidu(按日) -> trade_calendar_event，已排期事实。
collect_catalyst: 模型按固定日程提候选 -> 逐事件 Search 取证 -> 模型据证据判定日期与来源
-> trade_catalyst_event。拿到可追溯来源的行 status=verified，否则 status=upcoming。
催化剂仍不进入回测信号，只作盘后研究提示；整窗先删后插，避免日期校正后同一事件留双行。
"""
from __future__ import annotations

import time

from src.db.collect._util import to_date, to_text
from src.db.config import llm_config
from src.llm import prompts
from src.llm.client import ask_json
from src.llm.search import evidence_items, web_search


def _num_text(value):
    """公布/预期/前值多为 float，NaN 转 None，其余保留字符串原样。"""
    text = to_text(value)
    if text is None or text in ("nan", "None"):
        return None
    return text


def collect_calendar(client, date_str: str) -> int:
    """采集指定交易日财经日历，date_str 形如 '20261104'。"""
    import akshare as ak

    df = ak.news_economic_baidu(date=date_str)
    if df is None or df.empty:
        return 0
    columns = [
        "event_date", "event_time", "country", "title", "importance",
        "previous_value", "forecast_value", "actual_value", "source", "status",
    ]
    rows = []
    for _, r in df.iterrows():
        ed = to_date(r.get("日期"))
        title = to_text(r.get("事件"))
        if ed is None or not title:
            continue
        status = "released" if _num_text(r.get("公布")) is not None else "upcoming"
        rows.append((
            ed, to_text(r.get("时间")), to_text(r.get("地区")) or "中国", title,
            int(r.get("重要性") or 2), _num_text(r.get("前值")),
            _num_text(r.get("预期")), _num_text(r.get("公布")), "baidu", status,
        ))
    return client.upsert_many("trade_calendar_event", columns, rows)


def collect_calendar_range(client, start_date, end_date, *, sleep_seconds: float = 0.4) -> int:
    """按日采集 [start_date, end_date] 财经日历，返回累计写入行数。"""
    from datetime import timedelta

    start = to_date(start_date)
    end = to_date(end_date)
    if start is None or end is None or start > end:
        return 0
    total = 0
    cur = start
    while cur <= end:
        try:
            total += collect_calendar(client, cur.strftime("%Y%m%d"))
        except Exception:
            pass
        cur = cur + timedelta(days=1)
        if cur <= end and sleep_seconds > 0:
            time.sleep(float(sleep_seconds))
    return total


def collect_catalyst(client, llm_client, settings, start_date: str, end_date: str) -> int:
    """候选事件 -> 逐条检索取证 -> 模型据证据判定 -> 生成当日提问，整窗覆盖写库。"""
    system = prompts.get("calendar", "system")
    events = ask_json(
        llm_client, settings,
        prompts.get("calendar", "search_catalysts").format(start_date=start_date, end_date=end_date),
        system=system,
    ).get("events", [])
    events = [ev for ev in events if to_text(ev.get("title")) and to_date(ev.get("date"))]
    if not events:
        return 0

    evidence = _gather_evidence(settings, events)
    verdicts = _verify(llm_client, settings, system, start_date, end_date, events, evidence)
    prompt_map = _gen_prompts(llm_client, settings, system, events)

    cfg = llm_config(settings)
    columns = [
        "event_date", "title", "country", "category", "importance", "rationale",
        "affected_sectors", "ai_prompt", "ai_model", "source",
        "source_url", "source_site", "authority", "evidence_date", "status",
    ]
    rows = []
    verified_n = 0
    for ev in events:
        title = to_text(ev.get("title"))
        v = verdicts.get(title) or {}
        hit = _pick_source(evidence.get(title, []), v.get("source_index"))
        # 只有给出可追溯来源的判定才算取证成功，不写没有出处的 verified 行
        verified = bool(v.get("confirmed")) and hit is not None
        ed = (to_date(v.get("event_date")) if verified else None) or to_date(ev.get("date"))
        verified_n += 1 if verified else 0
        info = prompt_map.get(title) or {}
        rows.append((
            ed, title, to_text(ev.get("country")) or "中国", to_text(ev.get("category")),
            int(ev.get("importance") or 2),
            to_text(v.get("rationale")) or "按固定日程推演，本窗口未取得可采信的网页证据",
            info.get("affected_sectors"), info.get("prompt"),
            cfg["model"], cfg["provider"],
            hit["url"] if verified else None,
            hit["site"] if verified else None,
            hit["authority"] if verified else None,
            hit["evidence_date"] if verified else None,
            "verified" if verified else "upcoming",
        ))
    # 先清窗口：证据校正过日期后，旧行若仅按唯一键 upsert 会与新日期行并存成双行
    deleted = client.execute(
        "DELETE FROM trade_catalyst_event WHERE event_date BETWEEN %s AND %s",
        (start_date, end_date),
    )
    n = client.upsert_many("trade_catalyst_event", columns, rows)
    print(f"催化剂取证 {start_date}~{end_date}: 已取证 {verified_n}/{len(rows)}，"
          f"覆盖删除 {deleted} 行，写入 {n} 行")
    return n


def _gather_evidence(settings, events) -> dict[str, list[dict]]:
    """逐候选事件检索网页证据，返回 标题 -> 证据条目列表（无命中为空列表）。"""
    sleep_s = float(llm_config(settings)["search"].get("sleep_seconds", 0.3))
    out: dict[str, list[dict]] = {}
    for i, ev in enumerate(events, 1):
        title = to_text(ev.get("title"))
        year = to_date(ev.get("date")).year
        items = evidence_items(web_search(f"{title} {year} 公告", settings), settings)
        out[title] = items
        print(f"  检索 {i}/{len(events)} {title} -> {len(items)} 条可用证据")
        time.sleep(sleep_s)
    return out


def _verify(llm_client, settings, system, start_date: str, end_date: str,
            events, evidence: dict[str, list[dict]]) -> dict[str, dict]:
    """把候选事件与证据一并交回模型判定，返回 标题 -> 判定条目。"""
    brief = [
        {"date": to_text(ev.get("date")), "title": to_text(ev.get("title")),
         "country": to_text(ev.get("country")), "category": to_text(ev.get("category"))}
        for ev in events
    ]
    text = prompts.get("calendar", "verify_catalysts").format(
        start_date=start_date, end_date=end_date,
        events_json=prompts.dump(brief), evidence_json=prompts.dump(evidence),
    )
    data = ask_json(llm_client, settings, text, system=system)
    return {
        to_text(item.get("title")): item
        for item in data.get("events", []) if to_text(item.get("title"))
    }


def _pick_source(items: list[dict], source_index) -> dict | None:
    """按模型给出的下标取出它采信的那条证据；下标缺失或越界返回 None。"""
    if not items:
        return None
    try:
        idx = int(source_index)
    except (TypeError, ValueError):
        return None
    if not 0 <= idx < len(items):
        return None
    hit = items[idx]
    return {
        "url": hit.get("url") or None,
        "site": hit.get("site") or None,
        "authority": hit.get("authority"),
        "evidence_date": to_date(hit.get("date")),
    }


def _gen_prompts(llm_client, settings, system, events) -> dict[str, dict]:
    prompt = prompts.get("calendar", "generate_prompts").format(
        events_json=prompts.dump(events)
    )
    data = ask_json(llm_client, settings, prompt, system=system)
    result = {}
    for item in data.get("prompts", []):
        title = to_text(item.get("title"))
        if title:
            result[title] = {"prompt": item.get("prompt"),
                             "affected_sectors": item.get("affected_sectors")}
    return result
