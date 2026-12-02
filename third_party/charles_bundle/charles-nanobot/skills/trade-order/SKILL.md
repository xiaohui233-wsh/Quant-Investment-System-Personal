---
name: trade-order
description: "查询账本持仓、生成买卖建议单（不向券商发单）。用户要下单、查持仓、查成交记录时使用。"
keywords: 买入, 卖出, 建议单, 持仓, 成交, 交易, 账户, 资产
---

# trade-order（本仓库版）

## 硬边界

- **禁止**调用 miniQMT / xttrader 发单；`place_order.py` 已移除。
- **只读**账本：`ledger/positions.csv`、`ledger/fills.csv`。
- **建议单**写入 `outputs/suggestions/`，用户在网页 `/live` 人工入账。

## 脚本

| 脚本 | 功能 |
|------|------|
| `scripts/query_ledger.py` | `--action asset\|positions\|trades` |
| `scripts/suggest_order.py` | `--action buy\|sell --code --volume [--price] [--reason]` |

## 流程

1. 用 `query_ledger.py` 查持仓与资金参考。
2. 结合策略/研报向用户说明完整方案。
3. 用户明确同意后执行 `suggest_order.py`，将 JSON 建议单落盘。
4. 提醒用户到 **控制台 → 实盘** 手工挂单并记入账本。

## 示例

```bash
python skills/trade-order/scripts/query_ledger.py --action positions
python skills/trade-order/scripts/suggest_order.py --action buy --code 563020.SH --volume 100 --reason "MACD金叉+用户授权"
```
