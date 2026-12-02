# -*- coding: utf-8 -*-
"""绩效 / SVD 评语：提示词在 prompts.yaml，客户端走现有 DeepSeek。"""
from __future__ import annotations

from src.llm.client import ask, get_client
from src.llm.prompts import get


def _fmt_metrics_text(metrics: dict, strategy_name: str) -> str:
    label_map = [
        ("total_return", "总收益率", True),
        ("cagr", "年化收益率(CAGR)", True),
        ("volatility", "年化波动率", True),
        ("max_drawdown", "最大回撤", True),
        ("sharpe", "夏普比率", False),
        ("sortino", "索提诺比率", False),
        ("calmar", "卡玛比率", False),
        ("win_rate", "日胜率", True),
        ("gain_to_pain", "盈亏比", False),
        ("var_95", "VaR(95%)", True),
        ("alpha", "Alpha(年化)", True),
        ("beta", "Beta", False),
        ("information_ratio", "信息比率", False),
    ]
    lines = [f"策略名称: {strategy_name}"]
    for key, label, pct in label_map:
        if key not in metrics or metrics[key] is None:
            continue
        val = float(metrics[key])
        lines.append(f"{label}: {val:.2%}" if pct else f"{label}: {val:.4f}")
    return "\n".join(lines)


def generate_metrics_comment(settings: dict, metrics: dict, strategy_name: str) -> str:
    """根据 QuantStats 指标生成评语。"""
    client = get_client(settings)
    prompt = get("review", "metrics").format(
        metrics_text=_fmt_metrics_text(metrics, strategy_name),
    )
    return ask(client, settings, prompt, system=get("review", "system"))


def generate_svd_comment(settings: dict, diagnosis: dict) -> str:
    """根据滚动 SVD 诊断生成评语。"""
    client = get_client(settings)
    svd_text = (
        f"分析维度: {diagnosis['stock_count']} 只股票, {diagnosis['data_days']} 个交易日\n"
        f"当前市场状态: {diagnosis['current_state']}\n"
        f"第一因子方差占比: {diagnosis['current_f1_ratio']:.1%}\n"
        f"建议原文: {diagnosis['advice']}"
    )
    prompt = get("review", "svd").format(svd_text=svd_text)
    return ask(client, settings, prompt, system=get("review", "system"))
