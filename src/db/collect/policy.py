# -*- coding: utf-8 -*-
"""
中美财政/货币四格：每格固定检索 + 域名 + 主题词，不跑 LLM。

按 url upsert 留历史。cadence 未到期则跳过搜索。--policy 传 force 全采。
"""
from __future__ import annotations

import re
import time
from datetime import date, timedelta
from urllib.parse import urlparse

from src.db.collect._util import to_date, to_text
from src.db.collect.fetch_log import mark_source_ok, source_due
from src.db.config import llm_config, load_env
from src.db.connector import DbClient
from src.llm.search import web_search

_TITLE_TAIL = re.compile(r"\s*-\s*https?://\S*$", re.I)
_DATEISH = re.compile(r"^[\d\s:/\-年月日.]+$")
_STAMP = re.compile(r"(\d{4})\s+(\d{1,2})/(\d{1,2})\s+\d{1,2}:\d{2}:\d{2}")
_ISO_DATE = re.compile(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})")
_EN_DATE = re.compile(
    r"(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),?\s+(20\d{2})",
    re.I,
)
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_PBC_CHROME = re.compile(r"字号\s*大\s*中\s*小\s*\|?\s*|文章来源：[^|]*\|\s*")


def _cfg(settings: dict) -> dict:
    root = (settings.get("intel") or {}).get("policy")
    if not root:
        raise RuntimeError("settings.yaml 缺少 intel.policy")
    return root


def _searches(settings: dict) -> list[dict]:
    rows = _cfg(settings).get("searches") or []
    if not rows:
        raise RuntimeError("settings.yaml 缺少 intel.policy.searches")
    return rows


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _canonical_url(url: str) -> str:
    p = urlparse(url.strip())
    host = (p.hostname or "").lower()
    if not host:
        return url.split("#", 1)[0]
    path = p.path or "/"
    scheme = p.scheme or "https"
    return f"{scheme}://{host}{path}"


def _allowed(url: str, domains: list[str], *, allow_subdomain: bool) -> bool:
    host = _host(url)
    if not host:
        return False
    for d in domains:
        d = d.lower().lstrip(".")
        if host == d:
            return True
        if allow_subdomain and host.endswith("." + d):
            return True
    return False


def _clean_title(title: str) -> str:
    text = _TITLE_TAIL.sub("", title).strip()
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"\s*-\s*视窗$", "", text)
    text = " ".join(text.split())
    if " - " in text:
        left, right = text.rsplit(" - ", 1)
        if left.strip() == right.strip():
            text = left.strip()
    return text


def _date_from_text(text: str) -> date | None:
    raw = text or ""
    m = _STAMP.search(raw)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _EN_DATE.search(raw)
    if m:
        return date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
    m = _ISO_DATE.search(raw)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _topic_hit(title: str, summary: str, keys: list[str]) -> bool:
    blob = f"{title} {summary}".lower()
    return any(k and k.lower() in blob for k in keys)


def _clean_summary(summary: str, title: str) -> str:
    kept = []
    for raw in re.split(r"[\n\r]+", summary or ""):
        part = raw.strip().strip(".").strip()
        part = _PBC_CHROME.sub("", part)
        part = re.sub(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}", "", part)
        part = " ".join(part.split())
        if not part or part.startswith("#") or part.startswith("...") or _DATEISH.match(part):
            continue
        if title and part.replace(" ", "") == title.replace(" ", ""):
            continue
        kept.append(part)
    return " ".join(kept)[:240]


def _trim_summary(summary: str, title: str) -> str:
    text = summary or ""
    if "——" in text:
        text = text.split("——", 1)[1]
    elif "题：" in text:
        text = text.split("题：", 1)[1]
    return " ".join(text.split())[:90]


def collect_policy_items(db: DbClient, settings: dict, *, force: bool = False) -> dict:
    """按格子检索 upsert。force=True 忽略 cadence。"""
    load_env()
    cfg = _cfg(settings)
    searches = _searches(settings)
    lookback = int(cfg["lookback_days"])
    cutoff = date.today() - timedelta(days=lookback)
    scfg = llm_config(settings)["search"]
    sleep_s = float(scfg.get("sleep_seconds") or 0.3)
    count = int(cfg.get("search_count") or scfg.get("count") or 3)
    columns = ["url", "item_date", "title", "site", "summary", "query_tag"]
    total = 0
    did_search = False
    searched: list[str] = []
    skipped: list[str] = []
    for spec in searches:
        sid = str(spec.get("id") or "").strip()
        query = str(spec.get("query") or "").strip()
        domains = [str(d).strip() for d in (spec.get("domains") or []) if str(d).strip()]
        keys = [str(k).strip() for k in (spec.get("topic_keys") or []) if str(k).strip()]
        if not sid or not query or not domains or not keys:
            raise RuntimeError(f"intel.policy.searches 项不完整: {sid or query}")
        if not source_due(db, f"policy.{sid}", str(spec.get("cadence") or "weekly"), force=force):
            skipped.append(sid)
            print(f"政策格 {sid}: 跳过（cadence 未到期）")
            continue
        if did_search and sleep_s > 0:
            time.sleep(sleep_s)
        did_search = True
        allow_sub = bool(spec.get("allow_subdomain"))
        rows = []
        seen: set[str] = set()
        for r in web_search(query, settings, count=count):
            raw_url = to_text(r.get("url"))
            title = _clean_title(to_text(r.get("title")) or "")
            if not raw_url or not title:
                continue
            url = _canonical_url(raw_url)
            if url in seen or not _allowed(url, domains, allow_subdomain=allow_sub):
                continue
            raw_sum = to_text(r.get("summary") or r.get("snippet")) or ""
            if not _topic_hit(title, raw_sum, keys):
                continue
            item_date = (
                to_date(r.get("date"))
                or _date_from_text(to_text(r.get("date")) or "")
                or _date_from_text(raw_sum)
            )
            if item_date is None or item_date < cutoff:
                continue
            seen.add(url)
            rows.append((
                url,
                item_date,
                title[:512],
                to_text(r.get("site_name")) or _host(url),
                _clean_summary(raw_sum, title),
                sid,
            ))
        n = db.upsert_many("trade_policy_item", columns, rows) if rows else 0
        total += n
        searched.append(sid)
        mark_source_ok(db, f"policy.{sid}")
        print(f"政策格 {sid}: 检索写入 {n} 行")
    return {"rows": total, "searched": searched, "skipped": skipped}


def load_policy_brief(db: DbClient, settings: dict) -> list[dict]:
    """晨报用：按 yaml 格子分组，每格最近若干条。"""
    cfg = _cfg(settings)
    limit = int(cfg.get("max_per_grid") or 2)
    start = date.today() - timedelta(days=int(cfg["lookback_days"]))
    groups = []
    for spec in _searches(settings):
        sid = str(spec.get("id") or "")
        rows = db.query(
            "SELECT item_date, title, site, summary, url, query_tag "
            "FROM trade_policy_item "
            "WHERE query_tag = %s AND item_date >= %s "
            "ORDER BY item_date DESC, collected_at DESC "
            "LIMIT %s",
            (sid, start, limit),
        )
        items = []
        for r in rows or []:
            d = r.get("item_date")
            title = _clean_title(r.get("title") or "")
            items.append({
                "item_date": d.isoformat() if hasattr(d, "isoformat") else str(d or "")[:10],
                "title": title,
                "site": r.get("site") or "",
                "summary": _trim_summary(_clean_summary(r.get("summary") or "", title), title),
                "url": r.get("url") or "",
            })
        groups.append({
            "id": sid,
            "label": spec.get("label") or sid,
            "items": items,
        })
    return groups
