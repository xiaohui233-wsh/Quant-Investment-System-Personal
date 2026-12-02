// AI 量化交易系统 -- 通用前端工具
// =============================================================
// 提供:  请求封装 / 数字格式化 / 时间格式化 / 通知

window.App = (function () {
  'use strict';

  const DEFAULT_TIMEOUT_MS = 28000;

  /** REST 请求 (GET/POST)，超时后中断并给出可读错误 */
  async function request(url, opts = {}) {
    opts.headers = Object.assign(
      { 'Content-Type': 'application/json' },
      opts.headers || {}
    );
    if (opts.body && typeof opts.body !== 'string') {
      opts.body = JSON.stringify(opts.body);
    }
    const timeoutMs = opts.timeoutMs !== undefined ? opts.timeoutMs : DEFAULT_TIMEOUT_MS;
    delete opts.timeoutMs;
    const ctrl = new AbortController();
    const tid = setTimeout(() => ctrl.abort(), timeoutMs);
    opts.signal = ctrl.signal;
    let r;
    try {
      r = await fetch(url, opts);
    } catch (e) {
      if (e && e.name === 'AbortError') {
        throw new Error('请求超时（约 ' + Math.round(timeoutMs / 1000) + ' 秒）。可稍后重试或减少同时运行的回测/日更任务。');
      }
      throw e;
    } finally {
      clearTimeout(tid);
    }
    const ct = r.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      return await r.json();
    }
    return await r.text();
  }

  const get = (url, opts = {}) => request(url, Object.assign({ method: 'GET' }, opts));
  const del = (url, opts = {}) => request(url, Object.assign({ method: 'DELETE' }, opts));

  /**
   * POST：HTTP 非 2xx 时统一成 { ok: false, message }，避免业务里 typeof r === 'object' && r.ok 误判
   */
  async function post(url, body, extra = {}) {
    const timeoutMs = extra.timeoutMs !== undefined ? extra.timeoutMs : DEFAULT_TIMEOUT_MS;
    const ctrl = new AbortController();
    const tid = setTimeout(() => ctrl.abort(), timeoutMs);
    const opts = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: typeof body === 'string' ? body : JSON.stringify(body),
      signal: ctrl.signal,
    };
    let r;
    try {
      r = await fetch(url, opts);
    } catch (e) {
      clearTimeout(tid);
      if (e && e.name === 'AbortError') {
        return {
          ok: false,
          message: '请求超时（约 ' + Math.round(timeoutMs / 1000) + ' 秒）。可稍后重试或减少同时运行的回测/日更任务。',
        };
      }
      throw e;
    }
    clearTimeout(tid);
    const ct = r.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      const data = await r.json();
      if (!r.ok) {
        let msg = 'HTTP ' + r.status;
        if (data && data.detail !== undefined) {
          msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
        } else if (data && data.message) {
          msg = data.message;
        }
        return { ok: false, message: msg };
      }
      return data;
    }
    const text = await r.text();
    if (!r.ok) {
      return {
        ok: false,
        message: 'HTTP ' + r.status + (text ? ': ' + text.slice(0, 160) : ''),
      };
    }
    return text;
  }

  /** 数字格式化 */
  function fmtNum(v, digits = 2) {
    if (v === null || v === undefined || isNaN(v)) return '-';
    return Number(v).toLocaleString('zh-CN', {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }
  function fmtPct(v, digits = 2) {
    if (v === null || v === undefined || isNaN(v)) return '-';
    return (Number(v) * 100).toFixed(digits) + '%';
  }
  function fmtSign(v, digits = 2, suffix = '') {
    if (v === null || v === undefined || isNaN(v)) return '-';
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return sign + n.toFixed(digits) + suffix;
  }
  function pnlClass(v) {
    if (v === null || v === undefined || isNaN(v)) return '';
    return Number(v) > 0 ? 'pos' : (Number(v) < 0 ? 'neg' : '');
  }

  /** 信号 / 订单时间戳格式化:
   *  ISO 输入 (YYYY-MM-DDTHH:MM:SS) -> 短显示
   *  - 同一年: '04-15 15:00'
   *  - 缺失: '-'
   */
  /** 展示用：只取存档文件名，不暴露目录 */
  function fileLabel(path) {
    if (!path || typeof path !== 'string') return '';
    const p = path.replace(/\\/g, '/');
    const i = p.lastIndexOf('/');
    return i >= 0 ? p.slice(i + 1) : p;
  }

  function fmtSignalTs(ts) {
    if (!ts || typeof ts !== 'string') return '-';
    // 兼容 ISO 与 'YYYY-MM-DD HH:MM:SS'
    const m = ts.match(/^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})(?::\d{2})?/);
    if (!m) return ts;
    return `${m[2]}-${m[3]} ${m[4]}:${m[5]}`;
  }

  /** 简单 toast */
  function toast(msg, kind = 'info') {
    const el = document.createElement('div');
    const colors = {
      info:    '#3f4a3c',
      success: '#2f8a4e',
      warn:    '#b7791f',
      danger:  '#c43c3c',
    };
    el.className =
      'fixed top-4 right-4 z-[200] max-w-md px-4 py-3 text-white text-sm font-medium leading-snug';
    el.style.background = colors[kind] || colors.info;
    el.style.borderRadius = '3px';
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3000);
  }

  // 事件流 / 告警 -- 把 events 数组里的元素映射成 {level, time, msg, badge_class}
  // 兼容两种来源:
  //   1) 主循环 loop_cycle 事件: {ts, type:"loop_cycle", signal_count, duration_ms}
  //   2) 控制/告警事件: {ts, level: "INFO|WARN|CRITICAL|FATAL", title, message?, source?}
  // 友好化: 事件流面向用户, 不显示原始 type/字段名, 翻译成中文
  const _LEVEL_TEXT = {
    INFO:     '提示',
    WARN:     '警告',
    ERROR:    '异常',
    OK:       '正常',
    CRITICAL: '严重',
    FATAL:    '致命',
    TICK:     '心跳',
  };
  const _HEALTH_TEXT = {
    OK: '正常',
    WARN: '警告',
    ERROR: '异常',
    INFO: '提示',
  };
  const _KRIS_TEXT = {
    approve: '通过',
    warn: '警告',
    reject: '拒绝',
    halt: '熔断提醒',
  };
  const _SUGGEST_STATUS_TEXT = {
    pending_human: '待人工确认',
    rejected_reminder: '已拒绝（仅提醒）',
  };
  const _SOURCE_TEXT = {
    fear_index: '波动率快照',
    polymarket: '预测市场',
    workflow: '工作流',
    qvix: '波动率',
    news: '舆情',
  };
  function healthStatusText(s) {
    const k = String(s || '').toUpperCase();
    return _HEALTH_TEXT[k] || s || '';
  }
  function krisDecisionText(s) {
    const k = String(s || '').toLowerCase();
    return _KRIS_TEXT[k] || s || '';
  }
  function suggestionStatusText(s) {
    return _SUGGEST_STATUS_TEXT[s] || s || '';
  }
  function alertLevelText(e) {
    if (!e) return '';
    const lv = (e.level || (e.type === 'loop_cycle' ? 'TICK' : 'INFO')).toUpperCase();
    return _LEVEL_TEXT[lv] || lv;
  }
  function alertBadgeClass(e) {
    if (!e) return 'badge-gray';
    const lv = (e.level || (e.type === 'loop_cycle' ? 'TICK' : 'INFO')).toUpperCase();
    const map = {
      INFO:     'badge-info',
      WARN:     'badge-warning',
      CRITICAL: 'badge-danger',
      FATAL:    'badge-danger',
      TICK:     'badge-gray',
    };
    return map[lv] || 'badge-gray';
  }
  function alertTimeText(e) {
    if (!e || !e.ts) return '';
    const m = String(e.ts).match(/(\d{2}):(\d{2}):(\d{2})/);
    return m ? `${m[1]}:${m[2]}:${m[3]}` : String(e.ts).slice(-8);
  }
  function alertMsgText(e) {
    if (!e) return '';
    if (e.type === 'loop_cycle') {
      const sc = e.signal_count != null ? e.signal_count : 0;
      const ms = e.duration_ms != null ? e.duration_ms : 0;
      const tail = sc === 0 ? '本轮无新信号' : `本轮触发 ${sc} 个信号`;
      return `策略巡检 · ${tail} · 耗时 ${ms}ms`;
    }
    const head = e.title || e.message || '';
    if (!e.source) return head;
    const srcName = _SOURCE_TEXT[e.source] || e.source;
    return head + `（来自${srcName}）`;
  }

  async function loadCodePicks() {
    const r = await get('/api/backtest/code-picks');
    return { items: r.items || [], preferred: r.preferred_code || '' };
  }

  /**
   * 后台任务：提交 -> 轮询进度 -> 结束返回。
   *
   * 单次请求只给 8 秒：日更这类活几十秒，不该拿一个 HTTP 连接的超时预算去死等。
   * onLog(snap) 每轮调一次，页面就能实时看到进度行。
   */
  async function startJob(url, body, onLog, opts = {}) {
    const pollMs = opts.pollMs === undefined ? 2000 : opts.pollMs;
    const maxMs = opts.maxMs === undefined ? 600000 : opts.maxMs;
    const started = await post(url, body, { timeoutMs: 8000 });
    if (!started || started.ok === false || !started.job_id) {
      return { ok: false, message: (started && started.message) || '任务没起来', snapshot: null };
    }
    const jobId = started.job_id;
    const until = Date.now() + maxMs;
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, pollMs));
      let snap;
      try {
        snap = await get('/api/jobs/' + jobId, { timeoutMs: 8000 });
      } catch (e) {
        // 单次轮询失手不算任务失败，下一轮接着看
        if (Date.now() > until) {
          return { ok: false, message: '取不到任务进度，请稍后刷新页面看结果', snapshot: null };
        }
        continue;
      }
      if (onLog) onLog(snap);
      if (snap.status === 'done') return { ok: true, message: '', snapshot: snap };
      if (snap.status === 'running') {
        if (Date.now() > until) {
          return { ok: false, message: '任务跑得比预期久，可稍后刷新页面看结果', snapshot: snap };
        }
        continue;
      }
      if (snap.status === 'unknown') {
        return { ok: false, message: '后台已没有这个任务记录（服务可能重启过）', snapshot: snap };
      }
      return { ok: false, message: snap.error || '任务异常结束', snapshot: snap };
    }
  }

  function codePickLabel(c) {
    const g = {
      plan: '已有计划', watch: '观察', shortlist: '短名单',
      pool: '过关池', spot: '现货', default: '默认',
    }[(c && c.group) || ''] || '';
    const ts = (c && c.ts_code) || '';
    return g ? g + ' ' + ts : ts;
  }

  return {
    get, post, del, request, startJob,
    fmtNum, fmtPct, fmtSign, pnlClass, fmtSignalTs, fileLabel, toast,
    alertLevelText, alertBadgeClass, alertTimeText, alertMsgText,
    healthStatusText, krisDecisionText, suggestionStatusText,
    loadCodePicks, codePickLabel,
  };
})();
