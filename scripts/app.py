# -*- coding: utf-8 -*-
"""
个人量化控制台：FastAPI + Jinja2。

日常唯一入口：python scripts/app.py（默认 http://127.0.0.1:8765）
/live：持仓、观察、入账。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("MPLBACKEND", "Agg")

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
import uvicorn

from src.ledger.book import book_manual_fills
from src.live.state import get_live_page_state
from src.web.api import router as api_router
from src.web.response_cache import drop_after_data_change

WEB_DIR = ROOT / "web"
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

app = FastAPI(title="个人量化控制台")
app.include_router(api_router, prefix="/api", tags=["api"])
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

try:
    import gradio as gr
    from web.gradio_chat import build_chat_app
    app = gr.mount_gradio_app(app, build_chat_app(), path="/gradio-chat")
except Exception as _chat_mount_err:
    print(f"[注意] 投研对话未挂载: {_chat_mount_err}")

_FAVICON = WEB_DIR / "static" / "favicon.png"


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(_FAVICON, media_type="image/png")


def _render_live(
    request: Request,
    state: dict,
    *,
    result=None,
    book_flash: dict | None = None,
):
    return templates.TemplateResponse(
        "live.html",
        {
            "request": request,
            "active": "live",
            "workflow_step": "live",
            "state": state,
            "result": result,
            "book_flash": book_flash,
        },
    )


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/morning", status_code=302)


@app.get("/guide", include_in_schema=False)
async def guide_page():
    return RedirectResponse(url="/morning", status_code=302)


@app.get("/live", response_class=HTMLResponse)
async def live_page(request: Request):
    state = await run_in_threadpool(get_live_page_state)
    return _render_live(request, state)


@app.post("/book", response_class=HTMLResponse)
async def live_manual_book(request: Request):
    form = await request.form()
    trade = {
        "fill_date": (form.get("fill_date") or "").strip(),
        "ts_code": (form.get("ts_code") or "").strip(),
        "side": (form.get("side") or "").strip(),
        "price": (form.get("price") or "").strip(),
        "shares": (form.get("shares") or "").strip(),
        "note": (form.get("note") or "").strip(),
    }
    try:
        ok_msgs, err_msgs = await run_in_threadpool(lambda: book_manual_fills([trade]))
    except (ValueError, TypeError) as e:
        ok_msgs, err_msgs = [], [str(e)]
    drop_after_data_change()
    state = await run_in_threadpool(get_live_page_state)
    return _render_live(
        request,
        state,
        book_flash={"ok": ok_msgs, "err": err_msgs},
    )


def _page(name: str, *, workflow_step: str | None = None):
    async def handler(request: Request):
        ctx = {"request": request, "active": name}
        if workflow_step:
            ctx["workflow_step"] = workflow_step
        return templates.TemplateResponse(f"{name}.html", ctx)

    return handler


app.get("/backtest", response_class=HTMLResponse)(_page("backtest"))
app.get("/strategies", response_class=HTMLResponse)(_page("strategies"))
app.get("/discover", response_class=HTMLResponse)(_page("discover", workflow_step="discover"))
app.get("/tech", response_class=HTMLResponse)(_page("tech"))
app.get("/risk", response_class=HTMLResponse)(_page("risk"))
app.get("/plans", response_class=HTMLResponse)(_page("plans"))
app.get("/review", response_class=HTMLResponse)(_page("review"))
app.get("/chat", response_class=HTMLResponse)(_page("chat"))
app.get("/morning", response_class=HTMLResponse)(_page("morning", workflow_step="morning"))
app.get("/system", response_class=HTMLResponse)(_page("system"))


def main() -> None:
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")


if __name__ == "__main__":
    main()
