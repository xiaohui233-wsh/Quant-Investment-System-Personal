// Plotly 蜡烛图与简易柱状图
window.ChartKit = (function () {
  'use strict';

  function yRangeOf(lows, highs, x0, x1) {
    const n = lows.length;
    const a = Math.max(0, Math.min(n - 1, Math.floor(x0)));
    const b = Math.max(a, Math.min(n - 1, Math.ceil(x1)));
    let lo = Infinity;
    let hi = -Infinity;
    for (let i = a; i <= b; i++) {
      if (lows[i] < lo) lo = lows[i];
      if (highs[i] > hi) hi = highs[i];
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [0, 1];
    const span = hi - lo;
    const pad = span > 0 ? span * 0.08 : Math.max(Math.abs(hi) * 0.01, 0.5);
    return [lo - pad, hi + pad];
  }

  function ticksOf(dates, x0, x1) {
    const n = dates.length;
    const a = Math.max(0, Math.min(n - 1, Math.floor(x0)));
    const b = Math.max(a, Math.min(n - 1, Math.ceil(x1)));
    const span = Math.max(1, b - a);
    const step = Math.max(1, Math.ceil(span / 7));
    const tickvals = [];
    const ticktext = [];
    for (let i = a; i <= b; i += step) {
      tickvals.push(i);
      ticktext.push(fmtTick(dates[i]));
    }
    if (tickvals[tickvals.length - 1] !== b) {
      tickvals.push(b);
      ticktext.push(fmtTick(dates[b]));
    }
    return { tickvals, ticktext };
  }

  function fmtTick(d) {
    if (!d) return '';
    return String(d).slice(5, 10);
  }

  function readXRange(ev, gd) {
    if (ev && ev['xaxis.range[0]'] != null) return [ev['xaxis.range[0]'], ev['xaxis.range[1]']];
    if (ev && ev['xaxis.range']) return ev['xaxis.range'];
    if (gd && gd.layout && gd.layout.xaxis && gd.layout.xaxis.range) return gd.layout.xaxis.range;
    return null;
  }

  // 把可见 K 线根数约束在 [minBars, maxBars] 密度带内，并限制在数据边界，
  // 让蜡烛像素宽度始终落在清晰区间，避免放缩时塌成点或撑成块。
  function clampRange(x0, x1, n, minBars, maxBars) {
    const lo = -0.5;
    const hi = n - 0.5;
    let a = x0;
    let b = x1;
    const maxB = Math.min(maxBars, n);
    const minB = Math.min(minBars, n);
    let count = b - a;
    if (count > maxB || count < minB) {
      const target = count > maxB ? maxB : minB;
      const c = (a + b) / 2;
      a = c - target / 2;
      b = c + target / 2;
      count = b - a;
    }
    if (count >= hi - lo) return [lo, hi];
    if (a < lo) { b += lo - a; a = lo; }
    if (b > hi) { a -= b - hi; b = hi; }
    if (a < lo) a = lo;
    return [a, b];
  }

  function bindView(el, dates, lows, highs, n, minBars, maxBars) {
    let mute = false;
    const apply = (ev, withTicks) => {
      if (mute) return;
      const xr = readXRange(ev, el);
      if (!xr) return;
      const clamped = clampRange(xr[0], xr[1], n, minBars, maxBars);
      const xChanged =
        Math.abs(clamped[0] - xr[0]) > 0.01 || Math.abs(clamped[1] - xr[1]) > 0.01;
      const yr = yRangeOf(lows, highs, clamped[0], clamped[1]);
      const payload = { 'yaxis.range': yr };
      if (xChanged) payload['xaxis.range'] = clamped;
      if (withTicks) {
        const tk = ticksOf(dates, clamped[0], clamped[1]);
        payload['xaxis.tickvals'] = tk.tickvals;
        payload['xaxis.ticktext'] = tk.ticktext;
      }
      mute = true;
      Plotly.relayout(el, payload).then(
        () => { mute = false; },
        () => { mute = false; }
      );
    };
    el.on('plotly_relayouting', (ev) => apply(ev, false));
    el.on('plotly_relayout', (ev) => apply(ev, true));
  }

  function renderCandlestick(elId, bars, title, opts) {
    const el = document.getElementById(elId);
    if (!el || !window.Plotly || !bars || !bars.length) return;
    opts = opts || {};
    const compact = !!opts.compact;
    const n = bars.length;
    const xs = bars.map((_, i) => i);
    const dates = bars.map((b) => b.date);
    const opens = bars.map((b) => b.open);
    const highs = bars.map((b) => b.high);
    const lows = bars.map((b) => b.low);
    const closes = bars.map((b) => b.close);
    const h = compact
      ? (opts.height || 300)
      : Math.max(480, Math.min(560, Math.floor((el.clientWidth || 900) * 0.42)));
    const win = Math.min(opts.window || (compact ? 80 : 100), n);
    const x0 = n > win ? n - win - 0.5 : -0.5;
    const x1 = n - 0.5;
    // 放缩密度上下限：太少会撑成大块，太多会挤成点。
    const minBars = opts.minBars || (compact ? 30 : 40);
    const maxBars = opts.maxBars || (compact ? 150 : 220);
    const yr = yRangeOf(lows, highs, x0, x1);
    const tk = ticksOf(dates, x0, x1);
    const trace = {
      type: 'candlestick',
      x: xs,
      open: opens,
      high: highs,
      low: lows,
      close: closes,
      whiskerwidth: 0.85,
      increasing: { line: { color: '#c43c3c', width: 1.4 }, fillcolor: '#c43c3c' },
      decreasing: { line: { color: '#2f8a4e', width: 1.4 }, fillcolor: '#2f8a4e' },
      customdata: dates,
      hovertemplate:
        '<b>%{customdata}</b><br>开 %{open}<br>高 %{high}<br>低 %{low}<br>收 %{close}<extra></extra>',
    };
    const layout = {
      title: { text: title || '', font: { size: compact ? 13 : 15 } },
      margin: compact ? { l: 8, r: 52, t: 28, b: 36 } : { l: 12, r: 56, t: 36, b: 44 },
      autosize: true,
      height: h,
      dragmode: 'pan',
      hovermode: 'x',
      xaxis: {
        rangeslider: { visible: false },
        type: 'linear',
        tickmode: 'array',
        tickvals: tk.tickvals,
        ticktext: tk.ticktext,
        range: [x0, x1],
        fixedrange: false,
        showgrid: true,
        gridcolor: '#d9d2c6',
        zeroline: false,
        showspikes: true,
        spikemode: 'across',
        spikesnap: 'cursor',
        spikethickness: 1,
        spikecolor: '#94a3b8',
        spikedash: 'dot',
      },
      yaxis: {
        automargin: true,
        side: 'right',
        fixedrange: true,
        range: yr,
        showgrid: true,
        gridcolor: '#d9d2c6',
        zeroline: false,
        showspikes: true,
        spikemode: 'across',
        spikethickness: 1,
        spikecolor: '#94a3b8',
        spikedash: 'dot',
      },
      paper_bgcolor: '#f3efe6',
      plot_bgcolor: '#f3efe6',
      legend: { visible: false },
    };
    if (el.data) Plotly.purge(el);
    Plotly.newPlot(el, [trace], layout, {
      responsive: true,
      scrollZoom: true,
      doubleClick: 'reset',
      displayModeBar: 'hover',
      displaylogo: false,
      modeBarButtonsToRemove: ['lasso2d', 'select2d', 'autoScale2d', 'zoom2d'],
    }).then(() => {
      Plotly.Plots.resize(el);
      bindView(el, dates, lows, highs, n, minBars, maxBars);
    });
  }

  function renderHBar(elId, labels, values, title) {
    const el = document.getElementById(elId);
    if (!el || !window.Plotly) return;
    const trace = {
      type: 'bar',
      orientation: 'h',
      y: labels,
      x: values,
      marker: { color: '#3f4a3c' },
    };
    Plotly.newPlot(
      el,
      [trace],
      {
        title: title || '',
        margin: { l: 120, r: 24, t: 36, b: 36 },
        height: Math.min(480, 80 + labels.length * 28),
      },
      { responsive: true, displayModeBar: false }
    );
  }

  function renderNavLine(elId, points, title, benchPoints, benchLabel) {
    const el = document.getElementById(elId);
    if (!el || !window.Plotly) return false;
    const traces = [
      {
        type: 'scatter',
        mode: 'lines',
        name: '策略净值',
        x: points.map((p) => p.date),
        y: points.map((p) => (p.nav_norm != null ? p.nav_norm : p.nav)),
        line: { color: '#3f4a3c', width: 2 },
      },
    ];
    if (benchPoints && benchPoints.length) {
      traces.push({
        type: 'scatter',
        mode: 'lines',
        name: benchLabel || '买入持有',
        x: benchPoints.map((p) => p.date),
        y: benchPoints.map((p) => p.nav_norm),
        line: { color: '#9ca3af', width: 2, dash: 'dash' },
      });
    }
    Plotly.newPlot(
      el,
      traces,
      {
        title: title || '净值曲线',
        margin: { l: 72, r: 20, t: 48, b: 56 },
        height: 400,
        yaxis: {
          title: { text: '归一化净值', standoff: 14 },
          automargin: true,
        },
        xaxis: { automargin: true, nticks: 8 },
        legend: { orientation: 'h', y: -0.18, x: 0 },
        showlegend: traces.length > 1,
        paper_bgcolor: '#f3efe6',
        plot_bgcolor: '#f3efe6',
      },
      { responsive: true, displayModeBar: false }
    );
    return true;
  }

  return { renderCandlestick, renderHBar, renderNavLine };
})();
