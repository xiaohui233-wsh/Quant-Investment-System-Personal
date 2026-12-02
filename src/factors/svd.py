# -*- coding: utf-8 -*-
"""
第七周 SVD 隐因子与市场状态。

SVD 因子挖掘与市场状态诊断算法：
收益矩阵走 DataHub 前复权，行业走 hub.industry_of，因子压缩训练走 ml_engine.train_xgboost。
只诊断，不调仓。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, roc_auc_score

from src.data.hub import DataHub
from src.factors.ml_engine import train_xgboost
from src.factors.tech_features import FACTOR_TAXONOMY, features_for_code, get_all_feature_cols
from src.review.report import configure_matplotlib_chinese

# 课件默认跨行业样本（食品饮料 / 银行 / 新能源 / 科技 / 医药），不含 ETF
DEFAULT_POOL = [
    "600519.SH", "000858.SZ", "002304.SZ",
    "000001.SZ", "601398.SH", "600036.SH",
    "300750.SZ", "601012.SH", "002459.SZ",
    "688981.SH", "002371.SZ", "688012.SH",
    "600276.SH", "300760.SZ", "000538.SZ",
]


def classify_regime(f1_ratio: float) -> tuple[str, str]:
    """第一因子方差占比 -> 齐涨齐跌 / 板块分化 / 个股行情。阈值沿用课件。"""
    if f1_ratio > 0.50:
        return (
            "齐涨齐跌",
            "当前市场齐涨齐跌特征明显, beta因子主导。"
            "指数增强更有效, 个股选择的alpha空间有限。",
        )
    if f1_ratio > 0.35:
        return (
            "板块分化",
            "当前市场处于板块分化阶段, 行业轮动特征显著。"
            "行业配置是关键, 选对板块比选对个股更重要。",
        )
    return (
        "个股行情",
        "当前市场个股分化明显, alpha机会丰富。"
        "选股策略更有效, 可降低对大盘方向的依赖。",
    )


def build_return_matrix(
    hub: DataHub,
    codes: list[str],
    start: str,
    end: str | None,
) -> tuple[pd.DataFrame, dict]:
    """多票前复权日收益矩阵，列=代码，索引=交易日。"""
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else None
    missing = [c for c in codes if not hub.has_bars(c)]
    if missing:
        raise KeyError(f"本地无日线: {missing}")

    series = {}
    last_dates = []
    for code in codes:
        bars = hub.bars(code)
        close = bars["close_qfq"]
        close = close[close.index >= start_ts]
        if end_ts is not None:
            close = close[close.index <= end_ts]
        if close.empty:
            raise RuntimeError(f"{code} 在 {start} ~ {end or '最新'} 无行情")
        series[code] = close.pct_change()
        last_dates.append(close.index.max())
    asof = end_ts if end_ts is not None else max(last_dates)
    info = {}
    for code in codes:
        industry = hub.industry_of(code, asof)
        info[code] = (hub.name_of(code), industry or "其他")

    returns_df = pd.DataFrame(series).dropna()
    if returns_df.shape[1] < 3:
        raise RuntimeError(f"有效股票不足 3 只，当前 {returns_df.shape[1]} 只")
    if len(returns_df) < 20:
        raise RuntimeError(f"对齐后交易日不足 20，当前 {len(returns_df)}")
    return returns_df, info


def decompose(returns_df: pd.DataFrame):
    """对中心化收益矩阵做 SVD，返回 U/sigma/Vt 与方差占比。"""
    r = returns_df.values.T
    r_centered = r - r.mean(axis=1, keepdims=True)
    u, sigma, vt = np.linalg.svd(r_centered, full_matrices=False)
    total_var = np.sum(sigma ** 2)
    explained = sigma ** 2 / total_var
    cumulative = np.cumsum(explained)
    return u, sigma, vt, r_centered, explained, cumulative


def loadings_table(
    u, sigma, returns_df: pd.DataFrame, stock_info: dict, n_factors: int = 5,
) -> pd.DataFrame:
    """隐因子上的股票暴露。"""
    n_factors = min(n_factors, u.shape[1])
    stocks = list(returns_df.columns)
    total = np.sum(sigma ** 2)
    rows = []
    for k in range(n_factors):
        loadings = u[:, k]
        var_pct = float(sigma[k] ** 2 / total)
        for i, code in enumerate(stocks):
            name, industry = stock_info.get(code, (code, "其他"))
            rows.append({
                "factor": k + 1,
                "var_pct": var_pct,
                "ts_code": code,
                "name": name,
                "industry": industry,
                "loading": float(loadings[i]),
            })
    return pd.DataFrame(rows)


def rolling_concentration(
    returns_df: pd.DataFrame, window: int = 120, step: int = 20,
) -> pd.DataFrame:
    """滚动窗口第一因子 / 前三因子方差占比。"""
    t = returns_df.shape[0]
    if t < window + step:
        raise RuntimeError(f"滚动 SVD 需要至少 {window + step} 天，当前 {t} 天")
    rows = []
    for start in range(0, t - window, step):
        window_data = returns_df.iloc[start:start + window]
        r_w = window_data.values.T
        r_w = r_w - r_w.mean(axis=1, keepdims=True)
        _, sigma_w, _ = np.linalg.svd(r_w, full_matrices=False)
        total_var = np.sum(sigma_w ** 2)
        if total_var == 0:
            raise RuntimeError("滚动窗口方差为 0，无法分解")
        top1 = float(sigma_w[0] ** 2 / total_var)
        top3 = float(np.sum(sigma_w[:min(3, len(sigma_w))] ** 2) / total_var)
        state, _ = classify_regime(top1)
        mid = window_data.index[window // 2]
        rows.append({
            "date": mid,
            "top1_var": top1,
            "top3_var": top3,
            "state": state,
        })
    return pd.DataFrame(rows).set_index("date")


def diagnose_regime(roll_df: pd.DataFrame, stock_count: int, data_days: int) -> dict:
    """取最近 3 个窗口均值判定当前市场状态。"""
    recent = roll_df["top1_var"].iloc[-min(3, len(roll_df)):].mean()
    state, advice = classify_regime(float(recent))
    return {
        "current_state": state,
        "current_f1_ratio": float(recent),
        "advice": advice,
        "stock_count": stock_count,
        "data_days": data_days,
    }


def residual_table(
    u, sigma, vt, r_centered, returns_df: pd.DataFrame, stock_info: dict,
    n_factors: int = 5,
) -> pd.DataFrame:
    """前 K 个隐因子重构后的残差占比。"""
    k = min(n_factors, len(sigma))
    approx = u[:, :k] @ np.diag(sigma[:k]) @ vt[:k, :]
    residual = r_centered - approx
    rows = []
    for i, code in enumerate(returns_df.columns):
        name, industry = stock_info.get(code, (code, "其他"))
        res_total = float(np.sum(residual[i, :] ** 2))
        total_var = float(np.sum(r_centered[i, :] ** 2))
        unexplained = res_total / total_var if total_var > 0 else 0.0
        if unexplained > 0.5:
            tag = "独立行情强"
        elif unexplained > 0.3:
            tag = "有alpha信号"
        else:
            tag = "跟随大盘"
        rows.append({
            "ts_code": code,
            "name": name,
            "industry": industry,
            "unexplained_ratio": unexplained,
            "residual_std": float(np.std(residual[i, :])),
            "tag": tag,
        })
    return pd.DataFrame(rows).sort_values("unexplained_ratio", ascending=False).reset_index(drop=True)


def compress_features(
    hub: DataHub, ts_code: str, start: str, end: str | None,
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, list[str]]:
    """
    52 技术因子 vs SVD 主成分，XGBoost 预测次日涨跌。

    标准化与 SVD 只在训练集上拟合，测试集投影，避免课件全样本 SVD 的泄漏。
    """
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else None
    feat = features_for_code(hub, ts_code, start=start_ts, end=end_ts)
    cols = [c for c in get_all_feature_cols() if c in feat.columns]
    label = (feat["close"].shift(-1) > feat["close"]).astype(int)
    panel = feat[cols].copy()
    panel["label"] = label
    panel = panel.dropna()
    if len(panel) < 100:
        raise RuntimeError(f"{ts_code} 有效样本 {len(panel)} < 100，无法做压缩对照")

    y = panel["label"].values.astype(int)
    x = panel[cols].values.astype(float)
    n = len(panel)
    split = int(n * 0.7)
    x_train, x_test = x[:split], x[split:]
    y_train, y_test = y[:split], y[split:]

    mean = x_train.mean(axis=0)
    std = x_train.std(axis=0)
    std[std == 0] = 1.0
    z_train = (x_train - mean) / std
    z_test = (x_test - mean) / std

    _, s_full, vt_full = np.linalg.svd(z_train, full_matrices=False)
    cum_var = np.cumsum(s_full ** 2) / np.sum(s_full ** 2)

    xgb_params = {"n_estimators": 100, "max_depth": 4, "learning_rate": 0.05}
    rows = []

    model_full = train_xgboost(z_train, y_train, params=xgb_params)
    prob_full = model_full.predict_proba(z_test)[:, 1]
    rows.append({
        "method": "全部因子",
        "dim": len(cols),
        "var_pct": 1.0,
        "auc": float(roc_auc_score(y_test, prob_full)),
        "accuracy": float(accuracy_score(y_test, (prob_full > 0.5).astype(int))),
    })

    for k in (3, 5, 8, 10, 15):
        if k >= len(s_full):
            continue
        proj = vt_full[:k].T
        x_tr_k = z_train @ proj
        x_te_k = z_test @ proj
        model_k = train_xgboost(x_tr_k, y_train, params=xgb_params)
        prob_k = model_k.predict_proba(x_te_k)[:, 1]
        rows.append({
            "method": f"SVD K={k}",
            "dim": k,
            "var_pct": float(cum_var[k - 1]),
            "auc": float(roc_auc_score(y_test, prob_k)),
            "accuracy": float(accuracy_score(y_test, (prob_k > 0.5).astype(int))),
        })

    return pd.DataFrame(rows), vt_full, s_full, cols


def trace_components(vt_full, s_full, feature_cols: list[str], n_show: int = 5) -> pd.DataFrame:
    """把主成分权重映射回 52 个原始因子。"""
    category_map = {}
    for cat_info in FACTOR_TAXONOMY.values():
        for feat in cat_info["features"]:
            category_map[feat] = cat_info["name"]
    n_show = min(n_show, vt_full.shape[0])
    total = np.sum(s_full ** 2)
    rows = []
    for k in range(n_show):
        loadings = vt_full[k, :]
        var_pct = float(s_full[k] ** 2 / total)
        order = np.argsort(np.abs(loadings))[::-1]
        for rank, idx in enumerate(order[:8], start=1):
            feat = feature_cols[idx]
            rows.append({
                "pc": k + 1,
                "var_pct": var_pct,
                "rank": rank,
                "feature": feat,
                "weight": float(loadings[idx]),
                "category": category_map.get(feat, "其他"),
            })
    return pd.DataFrame(rows)


def plot_scree(explained, cumulative, out_path: Path) -> Path:
    """奇异值衰减图。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()
    show_n = min(10, len(explained))
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))
    axes[0].bar(range(1, show_n + 1), explained[:show_n] * 100, color="steelblue")
    axes[0].set_xlabel("主成分")
    axes[0].set_ylabel("方差解释比 (%)")
    axes[0].set_title("SVD 碎石图")
    axes[0].set_xticks(range(1, show_n + 1))

    axes[1].plot(range(1, show_n + 1), cumulative[:show_n] * 100, "o-", color="darkorange")
    axes[1].axhline(y=80, color="red", linestyle="--", alpha=0.7, label="80%")
    axes[1].axhline(y=90, color="green", linestyle="--", alpha=0.7, label="90%")
    axes[1].set_xlabel("主成分个数")
    axes[1].set_ylabel("累积方差 (%)")
    axes[1].set_title("累积方差解释")
    axes[1].set_xticks(range(1, show_n + 1))
    axes[1].legend()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out_path


def plot_rolling(roll_df: pd.DataFrame, out_path: Path) -> Path:
    """滚动第一因子集中度。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()
    fig, ax = plt.subplots(figsize=(14, 5))
    ax.fill_between(roll_df.index, roll_df["top1_var"] * 100, alpha=0.3, color="steelblue", label="Factor 1")
    ax.fill_between(roll_df.index, roll_df["top3_var"] * 100, alpha=0.15, color="darkorange", label="Top 3")
    ax.plot(roll_df.index, roll_df["top1_var"] * 100, color="steelblue", linewidth=2)
    ax.axhline(y=50, color="red", linestyle="--", alpha=0.5, label="50% 齐涨齐跌")
    ax.axhline(y=35, color="green", linestyle="--", alpha=0.5, label="35% 个股行情")
    ax.set_xlabel("日期")
    ax.set_ylabel("方差解释比 (%)")
    ax.set_title("滚动 SVD：市场因子集中度")
    ax.legend(loc="upper right")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out_path


def plot_factor_timeseries(vt, sigma, returns_df: pd.DataFrame, out_path: Path, n_show: int = 3) -> Path:
    """前几个隐因子累计收益。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    configure_matplotlib_chinese()
    n_show = min(n_show, vt.shape[0])
    dates = returns_df.index
    fig, axes = plt.subplots(n_show, 1, figsize=(14, 4 * n_show), sharex=True)
    if n_show == 1:
        axes = [axes]
    colors = ["steelblue", "darkorange", "seagreen"]
    for k in range(n_show):
        fk = pd.Series(vt[k, :] * sigma[k], index=dates).cumsum()
        axes[k].plot(dates, fk.values, color=colors[k % len(colors)], linewidth=1.5)
        axes[k].axhline(y=0, color="gray", linestyle="--", alpha=0.5)
        axes[k].set_ylabel(f"因子{k + 1}累计")
        axes[k].grid(True, alpha=0.3)
    axes[-1].set_xlabel("日期")
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out_path
