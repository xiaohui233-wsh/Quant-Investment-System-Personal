// 控制台壳层：指数条、Launchpad
function shellApp() {
  return {
    launchpadOpen: false,
    indexLoading: true,
    indices: [],
    indexAsof: '',
    stockAsof: '',
    indexErr: '',
    async initShell() {
      this.indexLoading = true;
      this.indexErr = '';
      try {
        const d = await App.get('/api/market/overview', { timeoutMs: 15000 });
        if (d.ok) {
          this.indices = d.items || [];
          this.indexAsof = d.index_asof || '';
          this.stockAsof = d.stock_daily_asof || '';
          if (!this.indices.filter((x) => x.status === 'OK').length) {
            this.indexErr = '指数暂无有效行情，可在系统页更新宽基指数。';
          }
        } else {
          this.indexErr = d.message || '指数加载失败';
        }
      } catch (e) {
        this.indexErr = String(e);
      } finally {
        this.indexLoading = false;
      }
    },
    toggleLaunchpad() {
      this.launchpadOpen = !this.launchpadOpen;
    },
    closeLaunchpad() {
      this.launchpadOpen = false;
    },
    fmtPct(v) {
      if (v === null || v === undefined) return '—';
      const n = Number(v);
      const s = (n >= 0 ? '+' : '') + n.toFixed(2) + '%';
      return s;
    },
    pctClass(v) {
      if (v === null || v === undefined) return '';
      return Number(v) >= 0 ? 'idx-up' : 'idx-down';
    },
  };
}

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    const el = document.querySelector('[x-data*="shellApp"]');
    if (el && el._x_dataStack) {
      el._x_dataStack[0].toggleLaunchpad();
    }
  }
});
