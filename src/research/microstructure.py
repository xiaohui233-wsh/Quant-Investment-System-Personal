# -*- coding: utf-8 -*-
"""
主力行为识别（研究工具）。

主力行为识别（微观结构）：只用模拟 tick，不接 QMT/逐笔实盘；
结果 JSON 给 /review。不进运行信号、不改 ledger。
"""
import json

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report


# ============================================================
# 模拟 tick 数据生成器
# ============================================================

class TickDataGenerator:
    """
    模拟不同交易行为的 tick 级别数据

    生成的每条 tick 包含:
        timestamp, price, volume, direction(1=买,-1=卖),
        order_type(limit/market), cancel_flag
    """

    def __init__(self, base_price=100.0, seed=None):
        self.base_price = base_price
        self.rng = np.random.RandomState(seed)

    def generate_retail(self, n_ticks=500):
        """
        模拟散户交易行为:
        - 交易间隔不规律 (指数分布)
        - 成交量小 (100-300股)
        - 买卖方向随机
        - 偶尔有大单 (追涨杀跌)
        - 撤单率低 (~5%)
        """
        price = self.base_price
        ticks = []

        for i in range(n_ticks):
            dt = self.rng.exponential(2.0)
            direction = self.rng.choice([1, -1])

            # 散户偶尔追涨杀跌
            if abs(price - self.base_price) / self.base_price > 0.01:
                if price > self.base_price:
                    direction = self.rng.choice([1, -1], p=[0.7, 0.3])
                else:
                    direction = self.rng.choice([1, -1], p=[0.3, 0.7])

            volume = self.rng.choice([100, 200, 300])
            # 5% 概率大单
            if self.rng.random() < 0.05:
                volume = self.rng.randint(1000, 3000)

            price += direction * self.rng.uniform(0.01, 0.05)
            cancel = 1 if self.rng.random() < 0.05 else 0

            ticks.append({
                'timestamp': i * dt,
                'price': round(price, 4),
                'volume': volume,
                'direction': direction,
                'order_type': 'market' if self.rng.random() < 0.6 else 'limit',
                'cancel': cancel,
            })

        return pd.DataFrame(ticks)

    def generate_mm_rl(self, n_ticks=500):
        """
        模拟 RL 做市商行为:
        - 交易间隔极短且规律 (近似等间隔)
        - 买卖成对出现 (对称报价)
        - 成交量稳定 (100股为主)
        - 库存回归行为 (大量后自动反向)
        - 撤单率高 (~30%, 频繁调整报价)
        - 价差异常稳定
        """
        price = self.base_price
        ticks = []
        inventory = 0

        for i in range(n_ticks):
            dt = self.rng.uniform(0.1, 0.3)

            # 对称报价: 买卖几乎同时
            if self.rng.random() < 0.7:
                # 库存管理: 库存过大时倾向反向
                if inventory > 200:
                    direction = -1
                elif inventory < -200:
                    direction = 1
                else:
                    direction = self.rng.choice([1, -1])
            else:
                direction = self.rng.choice([1, -1])

            volume = 100  # 做市商固定小单
            price += direction * self.rng.uniform(0.005, 0.02)
            inventory += direction * volume

            # 高撤单率
            cancel = 1 if self.rng.random() < 0.30 else 0

            ticks.append({
                'timestamp': i * dt,
                'price': round(price, 4),
                'volume': volume,
                'direction': direction,
                'order_type': 'limit',
                'cancel': cancel,
            })

        return pd.DataFrame(ticks)

    def generate_execution_rl(self, n_ticks=500):
        """
        模拟 RL 拆单执行行为:
        - 只有一个方向 (如持续买入)
        - 成交量有节奏 (类TWAP但有自适应)
        - U型分布 (开头和结尾执行量大)
        - 遇到大幅价格不利时暂停
        - 撤单率中等 (~15%)
        """
        price = self.base_price
        ticks = []
        total_target = 50000
        executed = 0

        for i in range(n_ticks):
            dt = self.rng.uniform(0.3, 0.8)

            # 主方向: 买入
            direction = 1

            # U型执行: 开头和结尾量大
            progress = i / n_ticks
            u_weight = 1.5 * (progress - 0.5) ** 2 + 0.3
            base_vol = int(total_target / n_ticks * u_weight * 2)
            volume = max(100, min(base_vol, 1000))
            volume = (volume // 100) * 100

            # 价格冲击: 持续买入推高价格
            impact = 0.001 * (executed / total_target)
            price += direction * self.rng.uniform(0.005, 0.03) + impact

            # 价格不利时减量
            if price > self.base_price * 1.01:
                volume = max(100, volume // 2)

            executed += volume
            cancel = 1 if self.rng.random() < 0.15 else 0

            ticks.append({
                'timestamp': i * dt,
                'price': round(price, 4),
                'volume': volume,
                'direction': direction,
                'order_type': 'limit' if self.rng.random() < 0.7 else 'market',
                'cancel': cancel,
            })

        return pd.DataFrame(ticks)


# ============================================================
# 高频特征提取
# ============================================================

def extract_features(tick_df, window=50):
    """
    从 tick 数据中提取行为特征

    参数:
        tick_df: tick 级 DataFrame
        window: 滚动窗口大小

    返回:
        dict: 特征名 -> 特征值
    """
    prices = tick_df['price'].values
    volumes = tick_df['volume'].values
    directions = tick_df['direction'].values
    timestamps = tick_df['timestamp'].values
    cancels = tick_df['cancel'].values
    n = len(tick_df)

    # 1. 订单流不平衡 (OFI)
    buy_vol = np.sum(volumes[directions == 1])
    sell_vol = np.sum(volumes[directions == -1])
    total_vol = buy_vol + sell_vol
    ofi = (buy_vol - sell_vol) / total_vol if total_vol > 0 else 0
    ofi_abs = abs(ofi)

    # 2. 大单比例 (成交额超过均值3倍)
    amounts = prices * volumes
    large_threshold = amounts.mean() * 3
    large_ratio = np.sum(amounts > large_threshold) / n

    # 3. 撤单率
    cancel_rate = cancels.mean()

    # 4. 成交间隔规律性 (间隔的变异系数, 越小越规律)
    if len(timestamps) > 1:
        intervals = np.diff(timestamps)
        interval_cv = np.std(intervals) / (np.mean(intervals) + 1e-8)
    else:
        interval_cv = 1.0

    # 5. 价格冲击恢复速度
    # 找到大单后的价格恢复
    recovery_speeds = []
    for i in range(n - window):
        if amounts[i] > large_threshold:
            pre_price = prices[max(0, i - 5):i].mean() if i > 5 else prices[i]
            post_prices = prices[i + 1:i + 11]
            if len(post_prices) > 5:
                recovery = abs(post_prices[-1] - prices[i]) / (abs(prices[i] - pre_price) + 1e-8)
                recovery_speeds.append(recovery)
    avg_recovery = np.mean(recovery_speeds) if recovery_speeds else 0.5

    # 6. 方向持续性 (连续同方向交易的平均长度)
    run_lengths = []
    current_run = 1
    for i in range(1, n):
        if directions[i] == directions[i - 1]:
            current_run += 1
        else:
            run_lengths.append(current_run)
            current_run = 1
    run_lengths.append(current_run)
    avg_run_length = np.mean(run_lengths) if run_lengths else 1

    # 7. 成交量变异系数
    vol_cv = np.std(volumes) / (np.mean(volumes) + 1e-8)

    # 8. 对称性 (买卖笔数差异)
    buy_count = np.sum(directions == 1)
    sell_count = np.sum(directions == -1)
    direction_symmetry = min(buy_count, sell_count) / (max(buy_count, sell_count) + 1e-8)

    # 9. 限价单比例
    limit_ratio = np.sum(tick_df['order_type'] == 'limit') / n

    # 10. 价格波动率 (归一化)
    price_vol = np.std(np.diff(prices)) / np.mean(prices) if len(prices) > 1 else 0

    return {
        'ofi_abs': ofi_abs,
        'large_ratio': large_ratio,
        'cancel_rate': cancel_rate,
        'interval_cv': interval_cv,
        'recovery_speed': avg_recovery,
        'run_length': avg_run_length,
        'vol_cv': vol_cv,
        'direction_symmetry': direction_symmetry,
        'limit_ratio': limit_ratio,
        'price_volatility': price_vol,
    }


# ============================================================
# 构建训练数据
# ============================================================

def build_dataset(n_samples_per_class=200, seed=42):
    """
    生成模拟数据集

    参数:
        n_samples_per_class: 每类样本数

    返回:
        X: 特征矩阵
        y: 标签 (0=散户, 1=RL做市, 2=RL拆单)
        feature_names: 特征名列表
    """
    gen = TickDataGenerator(seed=seed)
    features_list = []
    labels = []
    label_names = {0: '散户交易', 1: 'RL做市', 2: 'RL拆单'}

    for cls, (gen_fn, label) in enumerate([
        (gen.generate_retail, 0),
        (gen.generate_mm_rl, 1),
        (gen.generate_execution_rl, 2),
    ]):
        for i in range(n_samples_per_class):
            gen.rng = np.random.RandomState(seed + cls * 1000 + i)
            ticks = gen_fn(n_ticks=300)
            feats = extract_features(ticks)
            features_list.append(feats)
            labels.append(label)

    feature_names = list(features_list[0].keys())
    X = np.array([[f[fn] for fn in feature_names] for f in features_list])
    y = np.array(labels)

    return X, y, feature_names, label_names


FEATURE_CN = {
    "ofi_abs": "OFI绝对值",
    "large_ratio": "大单比例",
    "cancel_rate": "撤单率",
    "interval_cv": "间隔规律性",
    "recovery_speed": "冲击恢复",
    "run_length": "方向持续",
    "vol_cv": "量变异系数",
    "direction_symmetry": "方向对称性",
    "limit_ratio": "限价单比例",
    "price_volatility": "价格波动",
}


def run_microstructure_demo(
    n_samples_per_class: int = 40,
    seed: int = 42,
) -> dict:
    """训练随机森林并返回可 JSON 化的摘要。默认较小样本规模，便于网页秒级完成。"""
    from src.paths import OUTPUT_DIR

    X, y, feature_names, label_names = build_dataset(
        n_samples_per_class=n_samples_per_class, seed=seed
    )
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.3, random_state=seed, stratify=y
    )
    clf = RandomForestClassifier(
        n_estimators=80,
        max_depth=8,
        random_state=seed,
        n_jobs=-1,
    )
    clf.fit(X_train, y_train)
    y_pred = clf.predict(X_test)
    report = classification_report(
        y_test, y_pred,
        target_names=[label_names[i] for i in range(3)],
        output_dict=True,
        zero_division=0,
    )
    class_means = []
    for cls in range(3):
        mask = y == cls
        means = X[mask].mean(axis=0)
        class_means.append({
            "label": label_names[cls],
            "features": {
                FEATURE_CN.get(fn, fn): round(float(means[i]), 4)
                for i, fn in enumerate(feature_names)
            },
        })
    importance = sorted(
        (
            {"name": FEATURE_CN.get(fn, fn), "score": round(float(s), 4)}
            for fn, s in zip(feature_names, clf.feature_importances_)
        ),
        key=lambda x: x["score"],
        reverse=True,
    )
    payload = {
        "ok": True,
        "note": "模拟 tick，不采集真实行情，不进次日信号。",
        "n_samples": int(len(X)),
        "n_per_class": n_samples_per_class,
        "train_acc": round(float(clf.score(X_train, y_train)), 4),
        "test_acc": round(float(clf.score(X_test, y_test)), 4),
        "class_means": class_means,
        "importance": importance[:8],
        "hints": {
            "rl_mm": "撤单率高、间隔规律、买卖对称 → 疑似做市痕迹",
            "rl_twap": "方向持续、OFI 偏大、限价单多 → 疑似拆单痕迹",
            "retail": "撤单低、间隔不规则、偶发大单 → 散户形态",
        },
        "report": {
            k: {kk: round(float(vv), 4) for kk, vv in v.items()}
            if isinstance(v, dict) else v
            for k, v in report.items()
            if k in label_names.values() or k in ("accuracy",)
        },
    }
    out_dir = OUTPUT_DIR / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "microstructure_latest.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["file"] = "research/microstructure_latest.json"
    return payload


