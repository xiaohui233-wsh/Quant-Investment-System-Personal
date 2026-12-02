---
name: stock-price
description: "获取 A 股/ETF 日 K 与最新收盘价（xiaohui_trade 本地库）。在用户询问股价、走势、K 线、涨跌时使用；盘中价请用 web-search。"
keywords: 股价, 行情, 走势, K线, 涨跌, 价格, 成交量, 收盘, 多少钱
---

# stock-price 技能指南（本仓库版）

## 适用场景

- 查询最新**收盘价**、近 N 日日线与成交量
- 简述近期走势（需配合返回 JSON）

## 硬边界

- **不接 MiniQMT / xtquant**；仅 **日 K（1d）**。
- 盘中实时价：用 **web-search** 或 Tavily，勿假装本地库有分时。

## 前置条件

- MySQL `xiaohui_trade` 已更新日线：`python scripts/update_data.py`

## 可用脚本

| 脚本 | 功能 | 参数 |
|------|------|------|
| `scripts/get_kline.py` | 日 K JSON | `<股票代码>` `[1d]` `[条数]` |

## 股票代码格式

- 沪市：`600519.SH`、`688981.SH`、`563020.SH`（ETF）
- 深市：`000858.SZ`、`002594.SZ`、`300750.SZ`

## 执行流程

1. 名称转为带后缀代码
2. `python skills/stock-price/scripts/get_kline.py <代码> 1d 20`
3. 读 `latest_close`、`latest_date` 与 `data` 数组解读走势

## 示例

用户: 「茅台现在什么价？」

1. `python skills/stock-price/scripts/get_kline.py 600519.SH 1d 5`
2. 说明：本地为最近交易日收盘；若需盘中价再调 web-search
