# -*- coding: utf-8 -*-
"""
第七周 QuantStats 报告引擎。

绩效报告引擎：已删掉英文 HTML、翻译补丁和 IC 片段。
主路径：净值 -> 日收益 -> qs.stats 指标 -> 自绘中文 HTML。
"""
from __future__ import annotations

import html as html_lib
import os

import numpy as np
import pandas as pd
import quantstats as qs


def load_nav_csv(path) -> pd.Series:
    """读回测 nav.csv，要求含 date、nav 列。"""
    df = pd.read_csv(path)
    missing = [c for c in ("date", "nav") if c not in df.columns]
    if missing:
        raise ValueError(f"{path} 缺少列 {missing}，需要 date 与 nav")
    df["date"] = pd.to_datetime(df["date"])
    nav = df.set_index("date")["nav"].astype(float).sort_index()
    if nav.empty:
        raise ValueError(f"{path} 净值序列为空")
    return nav


def close_to_returns(close: pd.Series) -> pd.Series:
    """收盘价序列转日收益率，供基准对齐。"""
    close = close.copy()
    close.index = pd.to_datetime(close.index)
    close = close.sort_index().astype(float)
    return close.pct_change().dropna()


def nav_to_returns(nav_series):
    """
    净值序列 -> 日收益率序列

    参数:
        nav_series: Series, 索引为日期, 值为净值

    返回:
        Series, 日收益率
    """
    if isinstance(nav_series, list):
        nav_series = pd.Series(nav_series)
    returns = nav_series.pct_change().dropna()
    returns.index = pd.to_datetime(returns.index)
    return returns


def calc_quantstats_metrics(returns, benchmark=None):
    """
    计算 QuantStats 全量绩效指标

    参数:
        returns: Series, 日收益率序列
        benchmark: Series, 基准日收益率(可选)

    返回:
        dict, 所有绩效指标
    """
    returns = returns.copy()
    returns.index = pd.to_datetime(returns.index)
    if returns.empty:
        raise ValueError("收益率序列为空，至少需要两个净值点才能计算绩效")

    metrics = {}

    # -- 收益指标 --
    metrics['total_return'] = qs.stats.comp(returns)
    metrics['cagr'] = qs.stats.cagr(returns)
    metrics['best_day'] = returns.max()
    metrics['worst_day'] = returns.min()

    # -- 风险指标 --
    metrics['volatility'] = qs.stats.volatility(returns)
    metrics['max_drawdown'] = qs.stats.max_drawdown(returns)

    # -- 风险调整收益 --
    def _safe(func, *args, default=0.0, **kwargs):
        try:
            val = func(*args, **kwargs)
            if val is None or (isinstance(val, float) and (np.isinf(val) or np.isnan(val))):
                return default
            return val
        except Exception:
            return default

    metrics['var_95'] = _safe(qs.stats.value_at_risk, returns)
    metrics['cvar_95'] = _safe(qs.stats.cvar, returns)
    metrics['sharpe'] = _safe(qs.stats.sharpe, returns)
    metrics['sortino'] = _safe(qs.stats.sortino, returns)
    metrics['calmar'] = _safe(qs.stats.calmar, returns)
    metrics['omega'] = _safe(qs.stats.omega, returns, default=1.0)
    metrics['gain_to_pain'] = _safe(qs.stats.gain_to_pain_ratio, returns)

    # -- 分布特征 --
    metrics['skew'] = _safe(qs.stats.skew, returns)
    metrics['kurtosis'] = _safe(qs.stats.kurtosis, returns)

    # -- 胜率统计 --
    metrics['win_rate'] = _safe(qs.stats.win_rate, returns, default=0.5)
    metrics['avg_win'] = _safe(qs.stats.avg_win, returns)
    metrics['avg_loss'] = _safe(qs.stats.avg_loss, returns)
    metrics['profit_factor'] = _safe(qs.stats.profit_factor, returns, default=1.0)
    metrics['payoff_ratio'] = _safe(qs.stats.payoff_ratio, returns, default=1.0)

    # -- 连续统计 --
    metrics['consecutive_wins'] = _safe(qs.stats.consecutive_wins, returns, default=0)
    metrics['consecutive_losses'] = _safe(qs.stats.consecutive_losses, returns, default=0)

    # -- 基准相关(如果提供) --
    if benchmark is not None:
        bench = benchmark.copy()
        bench.index = pd.to_datetime(bench.index)
        common_idx = returns.index.intersection(bench.index)
        if len(common_idx) >= 2:
            r = returns.loc[common_idx]
            b = bench.loc[common_idx]
            metrics['information_ratio'] = _safe(qs.stats.information_ratio, r, b)
            metrics['alpha'] = r.mean() * 252 - b.mean() * 252
            cov = np.cov(r.values, b.values)
            if cov[1, 1] > 0:
                metrics['beta'] = cov[0, 1] / cov[1, 1]
            else:
                metrics['beta'] = 0.0
            metrics['tracking_error'] = (r - b).std() * np.sqrt(252)

    return metrics


def print_metrics_table(metrics, title='QuantStats 绩效指标'):
    """格式化打印指标表"""
    print(f'\n{"=" * 60}')
    print(f'  {title}')
    print(f'{"=" * 60}')

    label_map = {
        'total_return': ('总收益率', '{:.2%}'),
        'cagr': ('年化收益率(CAGR)', '{:.2%}'),
        'volatility': ('年化波动率', '{:.2%}'),
        'max_drawdown': ('最大回撤', '{:.2%}'),
        'sharpe': ('夏普比率', '{:.4f}'),
        'sortino': ('索提诺比率', '{:.4f}'),
        'calmar': ('卡玛比率', '{:.4f}'),
        'omega': ('Omega比率', '{:.4f}'),
        'gain_to_pain': ('盈亏比(Gain/Pain)', '{:.4f}'),
        'var_95': ('VaR(95%)', '{:.2%}'),
        'cvar_95': ('CVaR(95%)', '{:.2%}'),
        'skew': ('偏度(Skew)', '{:.4f}'),
        'kurtosis': ('峰度(Kurtosis)', '{:.4f}'),
        'win_rate': ('日胜率', '{:.2%}'),
        'avg_win': ('平均盈利日', '{:.4%}'),
        'avg_loss': ('平均亏损日', '{:.4%}'),
        'profit_factor': ('利润因子', '{:.4f}'),
        'payoff_ratio': ('赔付比率', '{:.4f}'),
        'best_day': ('最佳单日', '{:.2%}'),
        'worst_day': ('最差单日', '{:.2%}'),
        'consecutive_wins': ('最大连胜', '{:.0f}'),
        'consecutive_losses': ('最大连亏', '{:.0f}'),
        'alpha': ('Alpha(年化)', '{:.2%}'),
        'beta': ('Beta', '{:.4f}'),
        'information_ratio': ('信息比率', '{:.4f}'),
        'tracking_error': ('跟踪误差', '{:.2%}'),
    }

    for key, (label, fmt) in label_map.items():
        if key in metrics and metrics[key] is not None:
            try:
                val_str = fmt.format(float(metrics[key]))
            except (ValueError, TypeError):
                val_str = str(metrics[key])
            print(f'  {label:<22s}  {val_str:>12s}')

    print(f'{"=" * 60}')


_matplotlib_chinese_configured = False


def configure_matplotlib_chinese():
    """
    注册本机中文字体文件并写入 rcParams，避免仅写字体名时匹配失败（方框/乱码）。
    Windows 下优先 Microsoft YaHei (msyh.ttc)，其次黑体、宋体。
    """
    global _matplotlib_chinese_configured
    if _matplotlib_chinese_configured:
        return

    import platform
    import matplotlib
    from matplotlib import font_manager as fm

    font_paths = []
    if platform.system() == 'Windows':
        font_dir = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
        for fname in ('msyh.ttc', 'msyhbd.ttc', 'simhei.ttf', 'simsun.ttc',
                      'STSONG.TTF', 'STHEITI.TTF'):
            fp = os.path.join(font_dir, fname)
            if os.path.isfile(fp):
                font_paths.append(fp)

    registered_name = None
    for fp in font_paths:
        try:
            fm.fontManager.addfont(fp)
            registered_name = fm.FontProperties(fname=fp).get_name()
            break
        except Exception:
            continue

    fallback = ['Microsoft YaHei', 'SimHei', 'SimSun', 'PingFang SC',
                'Arial Unicode MS', 'DejaVu Sans']
    if registered_name:
        matplotlib.rcParams['font.sans-serif'] = [registered_name] + fallback
    else:
        matplotlib.rcParams['font.sans-serif'] = fallback
    matplotlib.rcParams['axes.unicode_minus'] = False
    _matplotlib_chinese_configured = True


# ============================================================
# 可视化
# ============================================================

def plot_returns_chart(returns, benchmark=None, title='策略绩效分析',
                       save_dir='outputs'):
    """
    绘制综合绩效图: 累计收益 + 回撤 + 月度热力图

    参数:
        returns: Series, 日收益率
        benchmark: Series, 基准收益率(可选)
        title: 图表标题
        save_dir: 输出目录
    """
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()

    os.makedirs(save_dir, exist_ok=True)

    fig, axes = plt.subplots(3, 1, figsize=(16, 14),
                              gridspec_kw={'height_ratios': [3, 2, 3]})

    # -- 累计收益曲线 --
    cum_returns = (1 + returns).cumprod()
    axes[0].plot(cum_returns.index, cum_returns.values, '#2980b9',
                 linewidth=1.5, label='策略')
    if benchmark is not None:
        cum_bench = (1 + benchmark).cumprod()
        common = cum_returns.index.intersection(cum_bench.index)
        if len(common) > 0:
            axes[0].plot(common, cum_bench.loc[common].values, 'gray',
                         linewidth=1, alpha=0.7, label='基准')
    axes[0].axhline(y=1.0, color='red', linestyle='--', alpha=0.3)
    axes[0].set_ylabel('累计净值')
    axes[0].set_title(title, fontsize=14, fontweight='bold')
    axes[0].legend(loc='upper left')
    axes[0].grid(True, alpha=0.3)

    # -- 回撤水下图 --
    cum = (1 + returns).cumprod()
    peak = cum.cummax()
    drawdown = (cum - peak) / peak
    axes[1].fill_between(drawdown.index, drawdown.values, 0,
                          color='#e74c3c', alpha=0.4)
    axes[1].plot(drawdown.index, drawdown.values, '#c0392b', linewidth=0.8)
    axes[1].set_ylabel('回撤')
    axes[1].grid(True, alpha=0.3)

    # -- 月度收益热力图 --
    monthly = returns.resample('ME').apply(lambda x: (1 + x).prod() - 1)
    monthly_df = pd.DataFrame({
        'year': monthly.index.year,
        'month': monthly.index.month,
        'return': monthly.values
    })
    if not monthly_df.empty:
        pivot = monthly_df.pivot_table(values='return', index='year',
                                        columns='month', aggfunc='first')
        pivot.columns = [f'{m}月' for m in pivot.columns]
        im = axes[2].imshow(pivot.values, cmap='RdYlGn', aspect='auto',
                            vmin=-0.1, vmax=0.1)
        axes[2].set_xticks(range(len(pivot.columns)))
        axes[2].set_xticklabels(pivot.columns, fontsize=9)
        axes[2].set_yticks(range(len(pivot.index)))
        axes[2].set_yticklabels(pivot.index, fontsize=9)
        for i in range(len(pivot.index)):
            for j in range(len(pivot.columns)):
                val = pivot.values[i, j]
                if not np.isnan(val):
                    axes[2].text(j, i, f'{val:.1%}', ha='center', va='center',
                                fontsize=8, color='black')
        axes[2].set_title('月度收益热力图', fontsize=12)
        plt.colorbar(im, ax=axes[2], shrink=0.6)

    plt.tight_layout()
    safe_title = title.replace(' ', '_').replace('/', '_')
    path = os.path.join(save_dir, f'{safe_title}.png')
    plt.savefig(path, dpi=150, bbox_inches='tight')
    plt.close()
    print(f'  图表已保存: {path}')
    return path


def plot_strategy_comparison(nav_dict, benchmark=None, title='多策略对比',
                              save_dir='outputs'):
    """
    多策略净值曲线对比图

    参数:
        nav_dict: dict {策略名: 净值Series}
        benchmark: Series, 基准净值(可选)
        title: 标题
        save_dir: 输出目录
    """
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()

    os.makedirs(save_dir, exist_ok=True)

    colors = ['#2980b9', '#e74c3c', '#27ae60', '#f39c12', '#8e44ad', '#1abc9c']
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 10),
                                     gridspec_kw={'height_ratios': [3, 1]})

    for idx, (name, nav) in enumerate(nav_dict.items()):
        color = colors[idx % len(colors)]
        ax1.plot(nav.index, nav.values, color=color, linewidth=1.5, label=name)

        # 计算回撤
        peak = nav.cummax()
        dd = (nav - peak) / peak
        ax2.plot(dd.index, dd.values, color=color, linewidth=0.8, label=name)

    if benchmark is not None:
        ax1.plot(benchmark.index, benchmark.values, 'gray', linewidth=1,
                 alpha=0.6, linestyle='--', label='基准')

    ax1.axhline(y=1.0, color='red', linestyle='--', alpha=0.3)
    ax1.set_ylabel('累计净值')
    ax1.set_title(title, fontsize=14, fontweight='bold')
    ax1.legend(loc='upper left')
    ax1.grid(True, alpha=0.3)

    ax2.set_ylabel('回撤')
    ax2.set_xlabel('日期')
    ax2.legend(loc='lower left', fontsize=8)
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    safe_title = title.replace(' ', '_').replace('/', '_')
    path = os.path.join(save_dir, f'{safe_title}.png')
    plt.savefig(path, dpi=150, bbox_inches='tight')
    plt.close()
    print(f'  图表已保存: {path}')
    return path


def generate_chinese_report(returns, benchmark=None, title='策略绩效报告',
                            output_path='outputs/chinese_report.html',
                            commentary=None):
    """
    生成完全中文化的策略绩效分析报告 (自主渲染, 全中文)

    使用 QuantStats 函数计算指标数据,
    所有图表使用 matplotlib 自主渲染(中文字体),
    所有表格和标签均为中文, 不依赖 QuantStats HTML 模板。

    参数:
        returns: Series, 日收益率序列
        benchmark: Series, 基准日收益率(可选)
        title: str, 报告标题
        output_path: str, 输出文件路径

    返回:
        str, 输出文件路径
    """
    import base64
    from io import BytesIO
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()

    os.makedirs(os.path.dirname(output_path) or '.', exist_ok=True)
    returns = returns.copy()
    returns.index = pd.to_datetime(returns.index)

    bench = None
    if benchmark is not None and isinstance(benchmark, pd.Series):
        bench = benchmark.copy()
        bench.index = pd.to_datetime(bench.index)
        common = returns.index.intersection(bench.index)
        if len(common) > 0:
            bench = bench.loc[common]
        else:
            bench = None

    metrics = calc_quantstats_metrics(returns, benchmark=bench)

    def _fig_to_b64(fig):
        buf = BytesIO()
        fig.savefig(buf, format='png', dpi=130, bbox_inches='tight',
                    facecolor='white', edgecolor='none')
        plt.close(fig)
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('ascii')

    charts = {}

    # ---- 图1: 累计收益曲线 ----
    fig, ax = plt.subplots(figsize=(14, 5))
    cum = (1 + returns).cumprod()
    ax.plot(cum.index, cum.values, '#2980b9', linewidth=1.5, label='策略')
    if bench is not None:
        cum_b = (1 + bench).cumprod()
        ci = cum.index.intersection(cum_b.index)
        if len(ci) > 0:
            ax.plot(ci, cum_b.loc[ci].values, '#95a5a6', linewidth=1,
                    label='基准', alpha=0.7)
    ax.axhline(y=1.0, color='red', linestyle='--', alpha=0.3)
    ax.set_title('累计收益曲线', fontsize=14, fontweight='bold')
    ax.set_ylabel('累计净值')
    ax.set_xlabel('日期')
    ax.legend(loc='upper left')
    ax.grid(True, alpha=0.3)
    charts['cumulative'] = _fig_to_b64(fig)

    # ---- 图2: 回撤水下图 ----
    fig, ax = plt.subplots(figsize=(14, 4))
    peak = cum.cummax()
    dd = (cum - peak) / peak
    ax.fill_between(dd.index, dd.values, 0, color='#e74c3c', alpha=0.4)
    ax.plot(dd.index, dd.values, '#c0392b', linewidth=0.8)
    ax.set_title('水下图(回撤)', fontsize=14, fontweight='bold')
    ax.set_ylabel('回撤幅度')
    ax.set_xlabel('日期')
    ax.grid(True, alpha=0.3)
    charts['drawdown'] = _fig_to_b64(fig)

    # ---- 图3: 月度收益热力图 ----
    monthly = returns.resample('ME').apply(lambda x: (1 + x).prod() - 1)
    m_df = pd.DataFrame({
        'year': monthly.index.year,
        'month': monthly.index.month,
        'ret': monthly.values,
    })
    if not m_df.empty and len(m_df) > 1:
        pivot = m_df.pivot_table(values='ret', index='year',
                                  columns='month', aggfunc='first')
        mn = {1: '1月', 2: '2月', 3: '3月', 4: '4月', 5: '5月', 6: '6月',
              7: '7月', 8: '8月', 9: '9月', 10: '10月', 11: '11月', 12: '12月'}
        pivot.columns = [mn.get(c, c) for c in pivot.columns]
        fig, ax = plt.subplots(figsize=(14, max(3, len(pivot) * 0.8 + 1)))
        im = ax.imshow(pivot.values, cmap='RdYlGn', aspect='auto',
                       vmin=-0.1, vmax=0.1)
        ax.set_xticks(range(len(pivot.columns)))
        ax.set_xticklabels(pivot.columns, fontsize=10)
        ax.set_yticks(range(len(pivot.index)))
        ax.set_yticklabels(pivot.index, fontsize=10)
        for i in range(len(pivot.index)):
            for j in range(len(pivot.columns)):
                val = pivot.values[i, j]
                if not np.isnan(val):
                    ax.text(j, i, f'{val:.1%}', ha='center', va='center',
                            fontsize=9, color='black')
        ax.set_title('月度收益热力图', fontsize=14, fontweight='bold')
        fig.colorbar(im, ax=ax, shrink=0.6)
        charts['monthly_heatmap'] = _fig_to_b64(fig)

    # ---- 图4: 日收益分布 ----
    fig, ax = plt.subplots(figsize=(12, 4))
    ax.hist(returns.dropna().values, bins=50, color='#3498db', alpha=0.7,
            edgecolor='white')
    ax.axvline(x=0, color='red', linestyle='--', alpha=0.5)
    ax.axvline(x=returns.mean(), color='green', linestyle='--', alpha=0.7,
               label=f'均值: {returns.mean():.4%}')
    ax.set_title('日收益分布', fontsize=14, fontweight='bold')
    ax.set_xlabel('日收益率')
    ax.set_ylabel('频次')
    ax.legend()
    ax.grid(True, alpha=0.3)
    charts['distribution'] = _fig_to_b64(fig)

    # ---- 图5: 滚动夏普 + 滚动波动率 ----
    if len(returns) > 60:
        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14, 7))
        rs = returns.rolling(60).apply(
            lambda x: x.mean() / x.std() * np.sqrt(252) if x.std() > 0 else 0
        )
        ax1.plot(rs.index, rs.values, '#2980b9', linewidth=1)
        ax1.axhline(y=0, color='red', linestyle='--', alpha=0.3)
        ax1.set_title('滚动夏普比率(60日)', fontsize=13, fontweight='bold')
        ax1.set_ylabel('夏普比率')
        ax1.grid(True, alpha=0.3)
        rv = returns.rolling(20).std() * np.sqrt(252)
        ax2.plot(rv.index, rv.values, '#e74c3c', linewidth=1)
        ax2.set_title('滚动波动率(20日)', fontsize=13, fontweight='bold')
        ax2.set_ylabel('年化波动率')
        ax2.set_xlabel('日期')
        ax2.grid(True, alpha=0.3)
        plt.tight_layout()
        charts['rolling'] = _fig_to_b64(fig)

    # ---- 图6: 年度收益柱状图 ----
    yearly = returns.resample('YE').apply(lambda x: (1 + x).prod() - 1)
    if len(yearly) > 0:
        fig, ax = plt.subplots(figsize=(10, 4))
        colors_bar = ['#27ae60' if v >= 0 else '#e74c3c' for v in yearly.values]
        bars = ax.bar(yearly.index.year, yearly.values * 100,
                      color=colors_bar, width=0.6)
        for bar, val in zip(bars, yearly.values):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height(),
                    f'{val:.1%}', ha='center',
                    va='bottom' if val >= 0 else 'top', fontsize=10)
        ax.set_title('年度收益', fontsize=14, fontweight='bold')
        ax.set_ylabel('收益率 (%)')
        ax.axhline(y=0, color='gray', linestyle='-', alpha=0.3)
        ax.grid(True, alpha=0.3, axis='y')
        charts['yearly'] = _fig_to_b64(fig)

    # ---- 计算 Top 5 回撤区间 ----
    dd_periods = []
    in_dd = False
    start_d = None
    for date, val in dd.items():
        if val < 0 and not in_dd:
            start_d = date
            in_dd = True
        elif val >= 0 and in_dd:
            valley_idx = dd[start_d:date].idxmin()
            valley_val = dd[start_d:date].min()
            dd_periods.append({
                'start': start_d, 'valley': valley_idx, 'end': date,
                'drawdown': valley_val, 'days': (date - start_d).days,
            })
            in_dd = False
    if in_dd and start_d is not None:
        valley_idx = dd[start_d:].idxmin()
        valley_val = dd[start_d:].min()
        dd_periods.append({
            'start': start_d, 'valley': valley_idx, 'end': dd.index[-1],
            'drawdown': valley_val, 'days': (dd.index[-1] - start_d).days,
            'ongoing': True,
        })
    dd_periods.sort(key=lambda x: x['drawdown'])
    top_dd = dd_periods[:5]

    # ---- 月度收益表格 ----
    monthly_table_html = ''
    if not m_df.empty:
        pivot_raw = m_df.pivot_table(values='ret', index='year',
                                      columns='month', aggfunc='first')
        eoy = returns.resample('YE').apply(lambda x: (1 + x).prod() - 1)
        eoy_dict = {y.year: v for y, v in eoy.items()}
        monthly_table_html = '<table class="data-table"><tr><th>年份</th>'
        for m in range(1, 13):
            monthly_table_html += f'<th>{m}月</th>'
        monthly_table_html += '<th>全年</th></tr>'
        for year in sorted(pivot_raw.index):
            monthly_table_html += f'<tr><td style="font-weight:bold">{year}</td>'
            for m in range(1, 13):
                cell_val = None
                if m in pivot_raw.columns:
                    raw_val = pivot_raw.loc[year, m]
                    if not pd.isna(raw_val):
                        cell_val = raw_val
                if cell_val is not None:
                    c = '#27ae60' if cell_val >= 0 else '#e74c3c'
                    monthly_table_html += f'<td style="color:{c}">{cell_val:.1%}</td>'
                else:
                    monthly_table_html += '<td>-</td>'
            eoy_val = eoy_dict.get(year, None)
            if eoy_val is not None:
                ec = '#27ae60' if eoy_val >= 0 else '#e74c3c'
                monthly_table_html += (
                    f'<td style="font-weight:bold;color:{ec}">{eoy_val:.1%}</td>')
            else:
                monthly_table_html += '<td>-</td>'
            monthly_table_html += '</tr>'
        monthly_table_html += '</table>'

    # ---- 绩效指标表格 ----
    start_date = returns.index[0].strftime('%Y-%m-%d')
    end_date = returns.index[-1].strftime('%Y-%m-%d')
    trading_days = len(returns)

    metric_rows = [
        ('开始日期', start_date),
        ('结束日期', end_date),
        ('---', ''),
        ('累计收益', f'{metrics.get("total_return", 0):.2%}'),
        ('年化收益(CAGR)', f'{metrics.get("cagr", 0):.2%}'),
        ('年化波动率', f'{metrics.get("volatility", 0):.2%}'),
        ('---', ''),
        ('夏普比率', f'{metrics.get("sharpe", 0):.4f}'),
        ('索提诺比率', f'{metrics.get("sortino", 0):.4f}'),
        ('卡玛比率', f'{metrics.get("calmar", 0):.4f}'),
        ('欧米伽比率', f'{metrics.get("omega", 1):.4f}'),
        ('盈亏比(Gain/Pain)', f'{metrics.get("gain_to_pain", 0):.4f}'),
        ('---', ''),
        ('最大回撤', f'{metrics.get("max_drawdown", 0):.2%}'),
        ('VaR(95%)', f'{metrics.get("var_95", 0):.2%}'),
        ('CVaR(95%)', f'{metrics.get("cvar_95", 0):.2%}'),
        ('---', ''),
        ('最佳单日', f'{metrics.get("best_day", 0):.2%}'),
        ('最差单日', f'{metrics.get("worst_day", 0):.2%}'),
        ('日胜率', f'{metrics.get("win_rate", 0):.2%}'),
        ('平均盈利', f'{metrics.get("avg_win", 0):.4%}'),
        ('平均亏损', f'{metrics.get("avg_loss", 0):.4%}'),
        ('利润因子', f'{metrics.get("profit_factor", 0):.4f}'),
        ('赔付比率', f'{metrics.get("payoff_ratio", 0):.4f}'),
        ('最大连胜', f'{metrics.get("consecutive_wins", 0):.0f}'),
        ('最大连亏', f'{metrics.get("consecutive_losses", 0):.0f}'),
        ('---', ''),
        ('偏度(Skew)', f'{metrics.get("skew", 0):.4f}'),
        ('峰度(Kurtosis)', f'{metrics.get("kurtosis", 0):.4f}'),
    ]
    if bench is not None:
        metric_rows.append(('---', ''))
        if 'alpha' in metrics:
            metric_rows.append(('Alpha(年化超额)', f'{metrics["alpha"]:.2%}'))
        if 'beta' in metrics:
            metric_rows.append(('Beta(贝塔)', f'{metrics["beta"]:.4f}'))
        if 'information_ratio' in metrics:
            metric_rows.append(('信息比率', f'{metrics["information_ratio"]:.4f}'))
        if 'tracking_error' in metrics:
            metric_rows.append(('跟踪误差', f'{metrics["tracking_error"]:.2%}'))

    metrics_html = '<table class="metrics-table">'
    metrics_html += '<tr><th style="width:45%">指标</th><th style="width:55%">数值</th></tr>'
    for label, value in metric_rows:
        if label == '---':
            metrics_html += ('<tr><td colspan="2" style="border-bottom:2px solid '
                             '#eee;padding:2px;"></td></tr>')
        else:
            metrics_html += f'<tr><td>{label}</td><td>{value}</td></tr>'
    metrics_html += '</table>'

    # ---- 回撤区间表格 ----
    dd_table_html = ''
    if top_dd:
        dd_table_html = ('<table class="data-table"><tr><th>序号</th>'
                         '<th>开始日期</th><th>谷底日期</th><th>恢复日期</th>'
                         '<th>回撤幅度</th><th>持续天数</th></tr>')
        for i, d in enumerate(top_dd, 1):
            ongoing = d.get('ongoing', False)
            end_str = '未恢复' if ongoing else d['end'].strftime('%Y-%m-%d')
            dd_table_html += (
                f'<tr><td>{i}</td>'
                f'<td>{d["start"].strftime("%Y-%m-%d")}</td>'
                f'<td>{d["valley"].strftime("%Y-%m-%d")}</td>'
                f'<td>{end_str}</td>'
                f'<td style="color:#e74c3c;font-weight:bold">{d["drawdown"]:.2%}</td>'
                f'<td>{d["days"]}</td></tr>')
        dd_table_html += '</table>'

    # ---- 组装 HTML ----
    total_return = metrics.get('total_return', 0)
    cagr = metrics.get('cagr', 0)
    max_dd = metrics.get('max_drawdown', 0)
    sharpe = metrics.get('sharpe', 0)
    sortino = metrics.get('sortino', 0)
    calmar = metrics.get('calmar', 0)
    win_rate = metrics.get('win_rate', 0)
    volatility = metrics.get('volatility', 0)

    def _vc(v, reverse=False):
        if reverse:
            return '#27ae60' if v <= 0 else '#e74c3c'
        return '#27ae60' if v >= 0 else '#e74c3c'

    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Type" content="text/html; charset=UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: "Microsoft YaHei","SimHei","PingFang SC",sans-serif;
         background: #f0f2f5; color: #2c3e50; }}
  .container {{ max-width: 1100px; margin: 0 auto; background: white;
               box-shadow: 0 4px 20px rgba(0,0,0,0.08); }}
  .header {{ background: linear-gradient(135deg, #1a2a3a 0%, #2980b9 100%);
            color: white; padding: 40px 50px; }}
  .header h1 {{ font-size: 28px; margin-bottom: 8px; }}
  .header .sub {{ font-size: 14px; color: rgba(255,255,255,0.7); }}
  .metric-cards {{ display: flex; flex-wrap: wrap; gap: 12px;
                   padding: 24px 40px; background: #fafbfc;
                   border-bottom: 1px solid #eee; }}
  .card {{ flex: 1; min-width: 120px; max-width: 200px; background: white;
          border-radius: 8px; padding: 16px; text-align: center;
          box-shadow: 0 1px 4px rgba(0,0,0,0.06);
          border-top: 3px solid #3498db; }}
  .card .val {{ font-size: 22px; font-weight: bold; margin: 4px 0; }}
  .card .lbl {{ font-size: 11px; color: #7f8c8d; }}
  .section {{ padding: 30px 40px; border-bottom: 1px solid #f0f0f0; }}
  .section h2 {{ font-size: 18px; color: #2c3e50; margin-bottom: 16px;
                padding-bottom: 8px; border-bottom: 2px solid #3498db; }}
  .chart-box {{ text-align: center; margin: 16px 0; }}
  .chart-box img {{ max-width: 100%; border-radius: 6px;
                    border: 1px solid #e8e8e8; }}
  .metrics-table {{ width: 100%; border-collapse: collapse; }}
  .metrics-table th {{ background: #34495e; color: white; padding: 10px 16px;
                       text-align: left; font-size: 13px; }}
  .metrics-table td {{ padding: 8px 16px; border-bottom: 1px solid #f0f0f0;
                       font-size: 13px; }}
  .metrics-table tr:hover {{ background: #f8f9fa; }}
  .data-table {{ width: 100%; border-collapse: collapse; margin: 12px 0; }}
  .data-table th {{ background: #34495e; color: white; padding: 10px 12px;
                    text-align: center; font-size: 12px; }}
  .data-table td {{ padding: 8px 12px; border-bottom: 1px solid #f0f0f0;
                    text-align: center; font-size: 12px; }}
  .data-table tr:hover {{ background: #f8f9fa; }}
  .footer {{ text-align: center; padding: 20px; color: #95a5a6;
            font-size: 11px; background: #fafbfc; }}
  @media (max-width: 768px) {{
    .metric-cards {{ flex-direction: column; }}
    .section {{ padding: 20px; }}
    .header {{ padding: 24px; }}
  }}
</style>
</head>
<body>
<div class="container">

<div class="header">
  <h1>{title}</h1>
  <div class="sub">{start_date} ~ {end_date} | 共 {trading_days} 个交易日 | 报告生成: {pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")}</div>
</div>

<div class="metric-cards">
  <div class="card">
    <div class="lbl">累计收益</div>
    <div class="val" style="color:{_vc(total_return)}">{total_return:.2%}</div>
  </div>
  <div class="card">
    <div class="lbl">年化收益(CAGR)</div>
    <div class="val" style="color:{_vc(cagr)}">{cagr:.2%}</div>
  </div>
  <div class="card">
    <div class="lbl">最大回撤</div>
    <div class="val" style="color:#e74c3c">{max_dd:.2%}</div>
  </div>
  <div class="card">
    <div class="lbl">夏普比率</div>
    <div class="val" style="color:{_vc(sharpe)}">{sharpe:.2f}</div>
  </div>
  <div class="card">
    <div class="lbl">索提诺比率</div>
    <div class="val" style="color:{_vc(sortino)}">{sortino:.2f}</div>
  </div>
  <div class="card">
    <div class="lbl">年化波动率</div>
    <div class="val">{volatility:.2%}</div>
  </div>
  <div class="card">
    <div class="lbl">日胜率</div>
    <div class="val">{win_rate:.1%}</div>
  </div>
  <div class="card">
    <div class="lbl">卡玛比率</div>
    <div class="val" style="color:{_vc(calmar)}">{calmar:.2f}</div>
  </div>
</div>

<div class="section">
  <h2>累计收益曲线</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['cumulative']}" alt="累计收益">
  </div>
</div>

<div class="section">
  <h2>水下图(回撤)</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['drawdown']}" alt="回撤">
  </div>
</div>
'''

    if 'yearly' in charts:
        html += f'''
<div class="section">
  <h2>年度收益</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['yearly']}" alt="年度收益">
  </div>
</div>
'''

    if 'monthly_heatmap' in charts:
        html += f'''
<div class="section">
  <h2>月度收益热力图</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['monthly_heatmap']}" alt="月度热力图">
  </div>
</div>
'''

    html += f'''
<div class="section">
  <h2>日收益分布</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['distribution']}" alt="日收益分布">
  </div>
</div>
'''

    if 'rolling' in charts:
        html += f'''
<div class="section">
  <h2>滚动风险指标</h2>
  <div class="chart-box">
    <img src="data:image/png;base64,{charts['rolling']}" alt="滚动指标">
  </div>
</div>
'''

    html += f'''
<div class="section">
  <h2>绩效指标明细</h2>
  {metrics_html}
</div>
'''

    if monthly_table_html:
        html += f'''
<div class="section">
  <h2>月度收益明细</h2>
  {monthly_table_html}
</div>
'''

    if dd_table_html:
        html += f'''
<div class="section">
  <h2>Top {len(top_dd)} 回撤区间</h2>
  {dd_table_html}
</div>
'''

    if commentary:
        html += (
            '<div class="section"><h2>分析结论</h2>'
            '<div style="font-size:14px;line-height:1.8;white-space:pre-wrap;">'
            + html_lib.escape(str(commentary))
            + '</div></div>\n'
        )

    html += '''
<div class="footer">
  <p>本报告基于 QuantStats 计算引擎自主渲染生成 | 仅供参考, 不构成投资建议</p>
</div>

</div>
</body>
</html>'''

    with open(output_path, 'w', encoding='utf-8-sig') as f:
        f.write(html)

    print(f'  中文报告已生成: {output_path}')
    return output_path
