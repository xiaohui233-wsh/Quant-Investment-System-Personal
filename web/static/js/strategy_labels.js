/**
 * 策略键 → 中文展示（与 src/web/display_names.py、technique 注册表一致）。
 */
(function (global) {
  const REGIME_PICK = {
    trend: {
      title: '趋势阶段',
      tips: '优先：MA60+ADX 趋势、双均线金叉死叉、MACD 金叉死叉、唐奇安通道突破',
      backtest: ['double_ma', 'macd', 'turtle_simple', 'adaptive'],
    },
    range: {
      title: '震荡阶段',
      tips: '优先：ATR 网格、布林带上下轨、乖离率、RSI；勿用纯突破追涨',
      backtest: ['bollinger', 'bias', 'rsi'],
    },
    gray: {
      title: '过渡阶段',
      tips: '优先：ADX 切换 MACD/RSI，或缩小仓位等待阶段明朗',
      backtest: ['adaptive'],
    },
  };

  const LEG_ZH = {
    trend: 'MA60+ADX 趋势',
    grid: 'ATR 网格交易',
    hold: '持有观望',
    ma_trend: 'MA60 均线跟踪',
    ma60_adx: 'MA60+ADX 趋势',
    trend_ma60: 'MA60+ADX 趋势',
    classic_grid: '经典等距网格（研究）',
  };

  const BINDING_STRATEGY_ZH = {
    hold: '配置仓·吃息持有',
    grid: 'ATR 网格（实盘）',
    trend: 'MA60+ADX 趋势',
    ma_trend: 'MA60+ADX 趋势',
    ma60_adx: 'MA60+ADX 趋势',
    trend_ma60: 'MA60+ADX 趋势',
    classic_grid: '经典等距网格',
  };

  const BACKTEST_KIND_ZH = {
    classic: '经典等距网格',
    pivot: '中枢网格（箱体）',
    atr_grid: 'ATR 网格交易',
    fundamental: '基本面月度调仓',
    tech: '技术因子月度调仓',
    dragon: '龙头战法',
    rotation: '板块轮动',
  };

  function legLabel(leg) {
    const k = leg || '';
    if (k.startsWith('alloc_')) return BINDING_STRATEGY_ZH.hold;
    return LEG_ZH[k] || BINDING_STRATEGY_ZH[k] || k || '—';
  }

  function portfolioModeLabel(row) {
    if (!row) return '—';
    if (row.mode_zh) return row.mode_zh;
    const st = row.strategy;
    if (st && BINDING_STRATEGY_ZH[st]) return BINDING_STRATEGY_ZH[st];
    if (st) return st;
    return legLabel(row.leg);
  }

  function bindingStrategyLabel(key) {
    return BINDING_STRATEGY_ZH[key] || key || '—';
  }

  function regimePick(regime) {
    return REGIME_PICK[regime] || {
      title: '未知',
      tips: '请先在「单票诊断」查看 ADX 阶段',
      backtest: [],
    };
  }

  function optionLabel(item, withCategory) {
    if (!item) return '';
    const zh = item.name_zh || item.name || item.key;
    if (withCategory === false || !item.category) return zh;
    return `${zh} · ${item.category}`;
  }

  function backtestKindLabel(kind) {
    return BACKTEST_KIND_ZH[kind] || kind || '—';
  }

  global.StrategyLabels = {
    regimePick,
    deskLegLabel: legLabel,
    portfolioLegLabel: legLabel,
    bindingStrategyLabel,
    portfolioModeLabel,
    optionLabel,
    backtestKindLabel,
  };
})(typeof window !== 'undefined' ? window : globalThis);
