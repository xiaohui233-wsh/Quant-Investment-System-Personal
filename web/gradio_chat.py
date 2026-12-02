# -*- coding: utf-8 -*-
# 投研对话 Tab -- 跑 nanobot 版 Charles, qwen-agent 风格
"""
Tab 1: 投研对话 (Charles, nanobot 框架)

样式参考 qwen-agent 的实现:
    - 工具调用 + 工具结果配对显示, 按发生顺序紧挨着
    - 用原生 <details><summary> 折叠, CSS 美化 summary
    - 右侧用 gr.HTML 展示插件清单
    - 流式: 通过 nanobot AgentHook 把 token / 工具事件推到队列, generator 边收边渲染

工程要点:
    - nanobot 的 bot.run() 是一次性的, 真流式要走底层 loop.process_direct(on_stream=...)
    - nanobot 是 asyncio, 我们在后台线程跑一个独立 event loop, 用 queue.Queue 跨线程通信
    - Charles 第一次调 build_bot() 要加载 skills + provider, 较重 -> 全局缓存

环境变量:
    DASHSCOPE_API_KEY -- 通义千问 API (必填)
    TAVILY_API_KEY    -- Tavily 搜索 (可选)

Charles 加载路径固定为仓库根下 third_party/charles_bundle/charles-nanobot/agent.py，
同级需有 nanobot-main (与 agent.py 内 NANOBOT_ROOT 约定一致).
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import gradio as gr

ROOT = Path(__file__).resolve().parents[1]


def _new_thread_id() -> str:
    """每次重启或点「新对话」都开一条新会话，不回连磁盘上的旧记录。"""
    return f"ui:{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"


# 等待 / 工作中的 loader (三点跳动 CSS 动画) -- 替代静态 "..."
LOADER_THINKING = (
    '<span class="qa-loader">AI投研正在思考'
    '<span class="qa-loader-dots"><i></i><i></i><i></i></span>'
    '</span>'
)
LOADER_WORKING = (
    '<span class="qa-loader">AI投研正在工作'
    '<span class="qa-loader-dots"><i></i><i></i><i></i></span>'
    '</span>'
)


# ============================================================
# qwen-agent 风格的模板 (跟 qwen_agent/gui/utils.py 同款)
# ============================================================

THINK_TPL = """
<details open class="qa-think">
<summary>思考中</summary>

<div style="color: gray;">{thought}</div>
</details>
"""

TOOL_CALL_TPL = """
<details class="qa-toolcall">
<summary>正在调用工具「{tool_name}」</summary>

```
{tool_input}
```
</details>
"""

TOOL_OUTPUT_TPL = """
<details class="qa-tooloutput">
<summary>工具已返回</summary>

```
{tool_output}
```
</details>
"""


# ============================================================
# Charles cover
# ============================================================

CHARLES_COVER_HTML = """
<div style="padding:14px 16px;border-radius:4px;background:#f3efe6;border:1px solid #d9d2c6;">
  <div style="font-size:20px;font-weight:600;color:#2c2824;margin-bottom:6px;">AI投研</div>
  <div style="font-size:12.5px;color:#6f6860;line-height:1.7;">
    投研主管 · 国泰君安五步法<br/>
    擅长基本面分析 / 行业对比 / 估值
  </div>
</div>
"""


# nanobot 版 Charles 的内置工具清单 (参考 charles-nanobot/agent.py + skills)
CHARLES_TOOLS = [
    "联网搜索",
    "运行脚本",
    "读文件 / 写文件",
    "技能：五步法投研",
    "技能：检索",
    "技能：写研报",
]


PLUGINS_HTML = (
    '<div style="margin-top:14px;">'
    '<div style="font-size:12px;color:#6b7280;font-weight:600;margin-bottom:8px;">插件</div>'
    '<div style="font-size:12.5px;color:#4b5563;line-height:2;">'
    + "".join(
        f'<div><span style="color:#9ca3af;margin-right:6px;">&#9745;</span>{t}</div>'
        for t in CHARLES_TOOLS
    )
    + "</div></div>"
)


PROMPT_SUGGESTIONS = [
    ["帮我用国泰君安五步法分析贵州茅台 (600519)"],
    ["中芯国际 (688981) 最近的财务数据怎么样? 估值合理吗?"],
    ["比亚迪 vs 长城汽车横向对比, 谁更值得投资?"],
    ["最近两周新能源板块的核心利好和利空有哪些?"],
    ["分析下宁德时代 (300750) 的护城河和竞争对手"],
    ["写一份 600519 贵州茅台的多空辩论 (一段牛市观点 + 一段熊市观点)"],
]


# ============================================================
# nanobot Charles 加载 (延迟 + 缓存)
# ============================================================

# Charles 加载路径（与 third_party 内 nanobot-main 同级布局固定）
_CHARLES_AGENT_PY = ROOT / "third_party" / "charles_bundle" / "charles-nanobot" / "agent.py"
_CHARLES_WORKSPACE = _CHARLES_AGENT_PY.parent
_NANOBOT_ROOT = _CHARLES_WORKSPACE.parent / "nanobot-main"


def _resolve_charles_path() -> Path | None:
    """返回 agent.py 路径；文件不存在则为 None."""
    p = _CHARLES_AGENT_PY
    return p if p.is_file() else None


def _load_charles_module(agent_py_path: Path):
    """import nanobot 版 charles agent.py, 返回模块 (带 build_bot 函数)"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        f"charles_nanobot_agent_{agent_py_path.parent.name}", agent_py_path,
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "build_bot"):
        raise AttributeError(f"{agent_py_path} 缺少 build_bot() 函数")
    return mod


# 后台 event loop (跨线程跑 nanobot 异步流程)
class _BackgroundLoop:
    """单例: 在后台 daemon 线程里跑一个 asyncio event loop, 复用给所有请求"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="charles-asyncio")
        self._thread.start()
        self._ready.wait(timeout=5)

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()

    def submit(self, coro) -> asyncio.Future:
        """把协程丢到后台 loop 里跑, 返回 concurrent.futures.Future (线程安全)"""
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


_CHARLES_CACHE: dict = {"bot": None, "thread_id": _new_thread_id(), "load_err": None}


def _ensure_charles_bot():
    """加载 nanobot Charles, 失败抛 RuntimeError 带可读原因"""
    if _CHARLES_CACHE["bot"] is not None:
        return _CHARLES_CACHE["bot"]
    if _CHARLES_CACHE["load_err"]:
        raise RuntimeError(_CHARLES_CACHE["load_err"])

    if not os.environ.get("DEEPSEEK_API_KEY", "").strip():
        msg = ("环境变量 DEEPSEEK_API_KEY 未设置. "
               "请在 .env 中配置后再启动控制台。")
        _CHARLES_CACHE["load_err"] = msg
        raise RuntimeError(msg)

    p = _resolve_charles_path()
    if p is None:
        msg = ("找不到投研引擎: "
               f"{_CHARLES_AGENT_PY} （请确认 third_party/charles_bundle 目录已就位）")
        _CHARLES_CACHE["load_err"] = msg
        raise RuntimeError(msg)

    print(f"[chat] 加载 nanobot Charles: {p}", flush=True)
    try:
        mod = _load_charles_module(p)
        bot = mod.build_bot()
    except Exception as e:
        msg = f"加载投研引擎失败: {type(e).__name__}: {e}\n{traceback.format_exc()}"
        _CHARLES_CACHE["load_err"] = msg
        raise RuntimeError(msg) from e

    _CHARLES_CACHE["bot"] = bot
    print(f"[chat] Charles 已加载, model={bot._loop.model}", flush=True)
    return bot


# ============================================================
# 渲染 (跟旧版 qwen-agent 风格一致)
# ============================================================

def _format_tool_args(raw_args) -> str:
    try:
        if isinstance(raw_args, dict):
            return json.dumps(raw_args, ensure_ascii=False, indent=2)
        return str(raw_args)
    except Exception:
        return str(raw_args)


def _truncate(s, max_len: int = 800) -> str:
    s = str(s).strip()
    if len(s) > max_len:
        return s[:max_len] + "\n...(已截断, 共 " + str(len(s)) + " 字符)"
    return s


def _render_steps(steps: list, final_text: str = "") -> str:
    """按 qwen-agent 风格渲染思考过程 + 最终回复

    steps 元素:
        {"type": "tool", "name": "web_search", "args": "...", "output": "..." or None}
    """
    parts = []
    for step in steps:
        if step["type"] == "tool":
            parts.append(TOOL_CALL_TPL.format(
                tool_name=step["name"],
                tool_input=step["args"],
            ))
            if step.get("output") is not None:
                parts.append(TOOL_OUTPUT_TPL.format(
                    tool_output=_truncate(step["output"], 800),
                ))
    if final_text:
        parts.append("\n" + final_text)
    return "".join(parts)


# ============================================================
# AgentHook -- 收集工具事件 + 流式 token 推到队列
# ============================================================

class _StreamCollectorHook:
    """nanobot AgentHook: 把工具调用事件推到 thread-safe queue

    跟 nanobot AgentHook 接口签名对齐, 不强 import nanobot (留给 build_bot 时再加载).
    LLM token 流不走 hook, 走 process_direct(on_stream=...) 直接回调.
    """

    def __init__(self, q: queue.Queue):
        self._q = q
        self._tool_idx_by_id: dict[str, int] = {}
        self._tool_count = 0

    # nanobot AgentHook ABI -- token 流式 nanobot 已经直接回调 _on_stream, 这里 False 即可
    def wants_streaming(self) -> bool:
        return False

    async def before_iteration(self, context) -> None:
        pass

    async def on_stream(self, context, delta: str) -> None:
        pass

    async def on_stream_end(self, context, *, resuming: bool) -> None:
        pass

    async def before_execute_tools(self, context) -> None:
        # context.tool_calls: list[ToolCallRequest(id, name, arguments, ...)]
        for tc in context.tool_calls:
            self._tool_count += 1
            tc_id = getattr(tc, "id", f"_auto_{self._tool_count}")
            self._tool_idx_by_id[tc_id] = self._tool_count - 1
            self._q.put(("tool_call", {
                "id": tc_id,
                "name": getattr(tc, "name", "?"),
                "args": _format_tool_args(getattr(tc, "arguments", {})),
            }))

    async def after_iteration(self, context) -> None:
        # context.tool_results 是按 tool_calls 同序排列的工具返回
        # 注意: 一次 iteration 可能既有工具调用又有最终回复, 我们只关心工具结果在这里 flush
        results = getattr(context, "tool_results", None) or []
        calls = getattr(context, "tool_calls", None) or []
        for call, res in zip(calls, results):
            tc_id = getattr(call, "id", None)
            content = res
            # nanobot tool_results 元素结构因 provider 而异, 统一转字符串
            if hasattr(res, "content"):
                content = getattr(res, "content")
            elif isinstance(res, dict):
                content = res.get("content", res)
            self._q.put(("tool_output", {
                "id": tc_id,
                "output": str(content),
            }))

    def finalize_content(self, context, content):
        return content


# ============================================================
# 流式 chat -- generator
# ============================================================

def chat_with_charles_stream(message: str, history: list):
    """流式跟 Charles 对话, 按 qwen-agent 风格渲染"""
    if not message or not message.strip():
        yield history, "", gr.update()
        return

    history = history or []
    history.append({"role": "user", "content": message})
    history.append({"role": "assistant", "content": LOADER_THINKING})
    yield history, "", gr.update()

    # 1) 加载 Charles (失败直接把错误显示给用户)
    try:
        bot = _ensure_charles_bot()
    except Exception as e:
        history[-1]["content"] = f"[异常] {e}"
        yield history, "", gr.update()
        return

    # 2) 后台 event loop 跑 nanobot, hook 把事件推队列
    bg = _BackgroundLoop()
    q: queue.Queue = queue.Queue()
    hook = _StreamCollectorHook(q)

    async def _on_stream(delta: str) -> None:
        """LLM token 流式回调 -- 直接推到队列"""
        if delta:
            q.put(("token", delta))

    async def _runner():
        loop_obj = bot._loop
        # 临时把 hook 注入 loop._extra_hooks (process_direct 没有 extra_hooks 参数,
        # 但 _run_agent_loop 会读 self._extra_hooks 拼到 _LoopHookChain)
        prev_hooks = loop_obj._extra_hooks
        loop_obj._extra_hooks = [hook]
        try:
            response = await loop_obj.process_direct(
                message,
                session_key=_CHARLES_CACHE["thread_id"],
                on_stream=_on_stream,
            )
            content = (response.content if response else None) or ""
            q.put(("final", content))
        except Exception as e:
            q.put(("error", f"{type(e).__name__}: {e}\n{traceback.format_exc()}"))
        finally:
            loop_obj._extra_hooks = prev_hooks
            q.put(("done", None))

    fut = bg.submit(_runner())

    steps: list = []
    tool_idx_by_id: dict[str, int] = {}
    final_text = ""
    streaming_buf = ""   # 当前 iteration 的流式 token
    last_yield = time.time()
    started_at = time.time()

    def _compose() -> str:
        """把 steps + 当前流式缓冲 + 最终文本拼成 markdown"""
        body = _render_steps(steps)
        # 流式缓冲: 只在还没拿到 final 时显示 (final 来了会覆盖)
        if final_text:
            return body + "\n" + final_text
        if streaming_buf:
            return body + "\n" + streaming_buf
        return body + "\n\n" + LOADER_WORKING

    while True:
        try:
            kind, payload = q.get(timeout=0.3)
        except queue.Empty:
            # 心跳: 每 0.3 秒刷一次进度, 让用户看到"还在跑"
            now = time.time()
            if now - last_yield > 1.0:
                last_yield = now
                history[-1]["content"] = _compose() + (
                    f"\n\n<span style='color:#9ca3af;font-size:11px;'>(已用时 "
                    f"{int(now - started_at)}s)</span>"
                )
                yield history, "", gr.update()
            continue

        if kind == "done":
            break
        if kind == "error":
            history[-1]["content"] = (_compose()
                                       + f"\n\n[异常] {payload}")
            yield history, "", gr.update()
            # 等 done
            continue
        if kind == "token":
            streaming_buf += payload
        elif kind == "tool_call":
            # 一旦有工具调用, 当前流式缓冲提交 (作为「思考片段」并入 steps 之前)
            # 注意 nanobot 一般是 token 流先, 然后工具调用; 不强求合并, 直接追加 step
            steps.append({
                "type": "tool",
                "name": payload["name"],
                "args": payload["args"],
                "output": None,
                "_id": payload["id"],
            })
            tool_idx_by_id[payload["id"]] = len(steps) - 1
            streaming_buf = ""   # 工具调用后开新 iteration, 缓冲清空
        elif kind == "tool_output":
            tc_id = payload["id"]
            if tc_id in tool_idx_by_id:
                steps[tool_idx_by_id[tc_id]]["output"] = payload["output"]
            else:
                # 找最后一个 output 还是 None 的 step 兜底
                for s in reversed(steps):
                    if s["type"] == "tool" and s.get("output") is None:
                        s["output"] = payload["output"]
                        break
        elif kind == "final":
            final_text = payload or ""

        # 节流 yield
        now = time.time()
        if now - last_yield > 0.25:
            last_yield = now
            history[-1]["content"] = _compose()
            yield history, "", gr.update()

    # 收尾
    if final_text:
        history[-1]["content"] = _render_steps(steps, final_text)
    elif streaming_buf:
        history[-1]["content"] = _render_steps(steps, streaming_buf)
    else:
        history[-1]["content"] = (_render_steps(steps)
                                   + '\n\n<span style="color:#9ca3af;font-size:12px;font-style:italic;">'
                                   '（AI投研没有返回最终文本，请展开上方工具结果查看）</span>')
    yield history, "", _history_list_update()


def _session_manager():
    """读 charles-nanobot/sessions，沿用 nanobot SessionManager，不另存一份。"""
    if str(_NANOBOT_ROOT) not in sys.path:
        sys.path.insert(0, str(_NANOBOT_ROOT))
    from nanobot.session.manager import SessionManager
    return SessionManager(_CHARLES_WORKSPACE)


def _plain_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def _history_title(text: str) -> str:
    return " ".join((text or "").split())


def _fmt_turn_time(raw: str) -> str:
    if not raw:
        return ""
    raw = raw.replace("T", " ")
    try:
        dt = datetime.fromisoformat(raw)
        return dt.strftime("%m-%d %H:%M")
    except ValueError:
        return raw[:16]


def _iter_user_turns(path: Path) -> list[tuple[str, str]]:
    """扫描 jsonl 里每条用户提问 (时间, 正文)。工具行可能很大，先按 role 过滤再解析。"""
    turns: list[tuple[str, str]] = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if '"role": "user"' not in line:
                    continue
                data = json.loads(line)
                if data.get("role") != "user":
                    continue
                text = " ".join(_plain_text(data.get("content")).split())
                if not text:
                    continue
                turns.append((str(data.get("timestamp") or ""), text))
    except (OSError, json.JSONDecodeError):
        return []
    return turns


def _history_choice_pairs() -> list[tuple[str, str]]:
    """每条用户提问一行，新到旧。value 为 session_key#序号。"""
    items: list[tuple[str, str, str]] = []
    for info in _session_manager().list_sessions():
        key = str(info.get("key") or "")
        if not key.startswith("ui:"):
            continue
        turns = _iter_user_turns(Path(info["path"]))
        for idx, (ts, text) in enumerate(turns):
            clock = _fmt_turn_time(ts)
            title = _history_title(text)
            label = f"{title}\n{clock}" if clock else title
            items.append((ts, label, f"{key}#{idx}"))
    items.sort(key=lambda row: row[0], reverse=True)
    return [(label, value) for _, label, value in items]


def _history_list_update(selected: str | None = None, *, reset: bool = False):
    pairs = _history_choice_pairs()
    if reset:
        return gr.update(choices=pairs, value=None)
    if selected is None:
        return gr.update(choices=pairs)
    keys = {value for _, value in pairs}
    return gr.update(choices=pairs, value=selected if selected in keys else None)


def _messages_to_chatbot(messages: list) -> list:
    """把 jsonl 会话转成 Gradio messages：用户气泡 + 工具折叠 + 最终回复。"""
    history: list[dict] = []
    pending_tools: list[dict] = []
    for msg in messages:
        role = msg.get("role")
        if role == "user":
            if pending_tools:
                history.append({"role": "assistant", "content": _render_steps(pending_tools)})
                pending_tools = []
            history.append({"role": "user", "content": _plain_text(msg.get("content"))})
            continue
        if role == "assistant":
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function") if isinstance(tc, dict) else None
                    fn = fn if isinstance(fn, dict) else {}
                    pending_tools.append({
                        "type": "tool",
                        "name": fn.get("name") or "tool",
                        "args": _format_tool_args(fn.get("arguments", "")),
                        "output": None,
                    })
                continue
            content = _plain_text(msg.get("content"))
            history.append({
                "role": "assistant",
                "content": _render_steps(pending_tools, content) if pending_tools else content,
            })
            pending_tools = []
            continue
        if role == "tool":
            name = msg.get("name")
            output = _truncate(_plain_text(msg.get("content")), 800)
            for step in pending_tools:
                if step.get("output") is None and (not name or step["name"] == name):
                    step["output"] = output
                    break
    if pending_tools:
        history.append({"role": "assistant", "content": _render_steps(pending_tools)})
    return history


def load_history_session(choice: str):
    """点列表项即回放该会话；后续提问仍走同一个 session_key。"""
    if not choice:
        return gr.update()
    key = choice.split("#", 1)[0]
    _CHARLES_CACHE["thread_id"] = key
    bot = _CHARLES_CACHE.get("bot")
    if bot is not None:
        bot._loop.sessions.invalidate(key)
    session = _session_manager().get_or_create(key)
    return _messages_to_chatbot(session.messages)


def refresh_history_list():
    return _history_list_update()


def new_session():
    _CHARLES_CACHE["thread_id"] = _new_thread_id()
    return [], _history_list_update(reset=True)


# ============================================================
# Tab UI
# ============================================================

def build_tab():
    with gr.Row(equal_height=False):
        # ===== 左侧 (scale=4): 主对话区 =====
        with gr.Column(scale=4):
            chatbot = gr.Chatbot(
                label=None,
                height=600,
                show_copy_button=True,
                avatar_images=(None, None),
                type="messages",
                show_label=False,
                render_markdown=True,
                sanitize_html=False,
                elem_classes=["qa-chatbot"],
                placeholder="<div style='text-align:center;color:#aaa;padding:60px;'>"
                            "<div style='font-size:22px;margin-bottom:8px;'>跟 AI投研聊聊吧</div>"
                            "<div style='font-size:13px;'>右侧有推荐对话，点一下就能开聊</div>"
                            "</div>",
            )

            with gr.Row():
                msg_input = gr.Textbox(
                    placeholder="例: 帮我用国泰君安五步法分析 600519 ... (Enter 发送, Shift+Enter 换行)",
                    lines=1,
                    max_lines=6,
                    scale=8,
                    show_label=False,
                    container=False,
                )
                send_btn = gr.Button("发送", variant="primary", scale=1, min_width=80)

            with gr.Row():
                new_session_btn = gr.Button("新对话", variant="secondary", size="sm")
                gr.Markdown(
                    "<span style='color:#888;font-size:11px;'>同一会话内记住上下文；"
                    "点「新对话」或重启默认空白</span>",
                    container=False,
                )

        # ===== 右侧 (固定宽度): Cover + 历史 + 插件 + 推荐对话 =====
        # scale=0 才不跟着左边一起放大，否则聊天区被挤成窄条
        with gr.Column(scale=0, min_width=320):
            gr.HTML(CHARLES_COVER_HTML)

            history_list = gr.Radio(
                choices=_history_choice_pairs(),
                value=None,
                label="历史对话",
                show_label=True,
                elem_classes=["qa-history"],
            )
            refresh_history_btn = gr.Button("刷新列表", size="sm")

            gr.HTML(PLUGINS_HTML)

            with gr.Accordion("推荐对话", open=False):
                with gr.Column(elem_classes=["qa-no-label"]):
                    gr.Examples(
                        examples=PROMPT_SUGGESTIONS,
                        inputs=[msg_input],
                        label="",
                    )

            with gr.Accordion("使用提示", open=False):
                gr.Markdown("""
- **首次提问** 30-90 秒（加载引擎、技能与多轮模型调用）
- **思考过程** 实时显示在回复气泡内，工具调用/返回是配对折叠的，点开看详情
- **新对话** 或重启控制台默认空白，不自动接上次记录
- **历史对话** 右侧按提问列出，点一条即打开，可继续问
- **底层**：投研引擎 + 通义模型 + 五步法 / 估值 / 行业对比技能
""")

    msg_input.submit(chat_with_charles_stream,
                     inputs=[msg_input, chatbot],
                     outputs=[chatbot, msg_input, history_list])
    send_btn.click(chat_with_charles_stream,
                   inputs=[msg_input, chatbot],
                   outputs=[chatbot, msg_input, history_list])
    new_session_btn.click(new_session, outputs=[chatbot, history_list])
    history_list.change(load_history_session, inputs=history_list, outputs=chatbot)
    refresh_history_btn.click(refresh_history_list, outputs=history_list)


def build_chat_app() -> gr.Blocks:
    """供 FastAPI mount_gradio_app 使用。"""
    with gr.Blocks(
        title="投研对话",
        theme=gr.themes.Soft(
            primary_hue="stone",
            secondary_hue="stone",
            neutral_hue="stone",
            font=["Noto Sans SC", "Microsoft YaHei UI", "sans-serif"],
        ),
        analytics_enabled=False,
        css="""
@import url("https://cdn.jsdelivr.net/npm/@fontsource/noto-sans-sc@5.2.5/400.css");
@import url("https://cdn.jsdelivr.net/npm/@fontsource/noto-sans-sc@5.2.5/500.css");
@import url("https://cdn.jsdelivr.net/npm/@fontsource/noto-sans-sc@5.2.5/600.css");
:root {
  --bg: #e7e2d8 !important;
  --col: #2c2824 !important;
}
html, body {
  background: #e7e2d8 !important;
  color: #2c2824 !important;
  font-family: "Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei UI", sans-serif !important;
}
:root, .gradio-container {
  --body-background-fill: #e7e2d8 !important;
  --background-fill-primary: #f3efe6 !important;
  --background-fill-secondary: #e4dfd4 !important;
  --border-color-primary: #d9d2c6 !important;
  --color-accent: #3f4a3c !important;
  --color-accent-soft: #eceae4 !important;
  --link-text-color: #3f4a3c !important;
  --link-text-color-hover: #2c3329 !important;
  --link-text-color-active: #3f4a3c !important;
  --link-text-color-visited: #3f4a3c !important;
  --button-primary-background-fill: #3f4a3c !important;
  --button-primary-background-fill-hover: #2c3329 !important;
  --button-primary-border-color: #3f4a3c !important;
  --button-primary-border-color-hover: #2c3329 !important;
  --button-primary-text-color: #fff !important;
  --button-primary-text-color-hover: #fff !important;
  --button-secondary-background-fill: #f3efe6 !important;
  --button-secondary-background-fill-hover: #e4dfd4 !important;
  --button-secondary-text-color: #2c2824 !important;
  --button-secondary-border-color: #d9d2c6 !important;
  --block-label-text-color: #3f4a3c !important;
  --block-title-text-color: #3f4a3c !important;
  --loader-color: #3f4a3c !important;
  --slider-color: #3f4a3c !important;
  --checkbox-background-color-selected: #3f4a3c !important;
  --checkbox-border-color-selected: #3f4a3c !important;
  --checkbox-border-color-focus: #3f4a3c !important;
  --checkbox-label-background-fill-selected: #3f4a3c !important;
  --primary-50: #e4dfd4 !important;
  --primary-100: #d9d2c6 !important;
  --primary-200: #cfc7ba !important;
  --primary-300: #9a9288 !important;
  --primary-400: #524c46 !important;
  --primary-500: #3f4a3c !important;
  --primary-600: #3f4a3c !important;
  --primary-700: #2c3329 !important;
  --primary-800: #2c3329 !important;
  --primary-900: #2c2824 !important;
  --secondary-400: #9a9288 !important;
  --secondary-500: #3f4a3c !important;
  --secondary-600: #2c3329 !important;
  --secondary-700: #2c2824 !important;
}
.gradio-container,
.gradio-container * {
  font-family: "Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei UI", sans-serif !important;
}
.gradio-container {
  max-width: 100% !important;
  width: 100% !important;
  padding: 8px 12px !important;
  background: #e7e2d8 !important;
  color: #2c2824 !important;
}
.gradio-container main.fillable,
.gradio-container .contain,
.gradio-container .block,
.gradio-container .panel {
  max-width: 100% !important;
  background: #f3efe6 !important;
}
footer { display: none !important; }
button.primary {
  background: #3f4a3c !important;
  border-color: #3f4a3c !important;
  color: #fff !important;
}
.qa-history {
  width: 100% !important;
  max-width: 100% !important;
  max-height: 360px !important;
  overflow-x: hidden !important;
  overflow-y: auto !important;
  padding: 8px !important;
  min-width: 0 !important;
  box-sizing: border-box !important;
}
.qa-history .wrap:not(.hide),
.qa-history [role="radiogroup"] {
  display: flex !important;
  flex-direction: column !important;
  flex-wrap: nowrap !important;
  align-items: stretch !important;
  gap: 8px !important;
  width: 100% !important;
  max-width: 100% !important;
  max-height: none !important;
  overflow: visible !important;
  min-width: 0 !important;
  box-sizing: border-box !important;
}
.qa-history label {
  display: block !important;
  position: relative !important;
  width: 100% !important;
  max-width: 100% !important;
  box-sizing: border-box !important;
  align-self: stretch !important;
  flex: 0 0 auto !important;
  margin: 0 !important;
  padding: 10px 12px !important;
  font-size: 13px !important;
  line-height: 1.45 !important;
  color: #2c2824 !important;
  background: #f3efe6 !important;
  cursor: pointer;
}
.qa-history label input {
  position: absolute !important;
  opacity: 0 !important;
  width: 0 !important;
  height: 0 !important;
  margin: 0 !important;
  pointer-events: none;
}
.qa-history label span {
  display: block !important;
  width: 100% !important;
  max-width: 100% !important;
  min-width: 0 !important;
  white-space: pre-wrap !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  overflow: visible !important;
  text-overflow: unset !important;
}
.qa-history label:has(input:checked) {
  background: #eceae4 !important;
}
""",
    ) as chat_app:
        build_tab()
    return chat_app
