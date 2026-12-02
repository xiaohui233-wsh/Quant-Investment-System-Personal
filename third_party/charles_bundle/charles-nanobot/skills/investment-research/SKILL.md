---
name: investment-research
description: "投研分析技能索引 -- 根据用户需求选择合适的技能组合。当不确定使用哪个技能时先读取此文件。"
---

# 投研分析技能索引

## 按场景选择技能

| 用户需求 | 主要技能 | 辅助技能 |
|---------|---------|---------|
| 写研报/深度分析/五步法 | write-report | web-search, read-pdf, financial-analysis |
| 查最新股价/行情/走势 | stock-price | - |
| 搜最新新闻/政策/评级 | web-search | - |
| 读财报PDF/查报告数据 | read-pdf | - |
| 分析财务指标/ROE/负债率 | financial-analysis | read-pdf(获取数据) |
| 跨期对比/同行对比 | compare-reports | read-pdf(需要索引) |
| 舆情监控/事件驱动 | sentiment-analysis | web-search, write-report |
| 查持仓/成交、生成买卖建议单 | trade-order | stock-price, write-report |
| 策略回测验证（对话内） | 无独立 skill | 在项目根执行 `python scripts/run_technique_backtest.py`（自研 broker，不接 QMT） |

## 技能协同规则

1. **写研报优先用 write-report**: 它包含完整的五步法框架和五种场景指南
2. **数据获取优先用 web-search**: 默认 DeepSeek 检索+归纳；百炼可用 `search_market.py --backend dashscope`；对话里也可用 Tavily `web_search`
3. **本地收盘与日线用 stock-price**: 读 `xiaohui_trade` 日 K；**盘中价**用 web-search，勿用 QMT
4. **本地数据用 read-pdf**: 检查 `data/vector_store/` 是否存在统一索引；`query_report.py` 需环境变量 `DASHSCOPE_API_KEY`（嵌入与生成）
5. **定量分析用 financial-analysis**: 先确认 `data/financial_data/` 有对应 CSV 数据
6. **建议单用 trade-order**: 只写 `outputs/suggestions/`，用户到 `/live` 手工入账；禁止券商发单

## 通用执行提示

- 所有脚本通过 exec 工具执行，路径格式: `python skills/<技能名>/scripts/<脚本>.py <参数>`（工作目录为 `charles-nanobot`）
- 数据目录: `data/vector_store/`(向量索引), `data/financial_data/`(财务CSV), `data/reports/`(PDF)
- 项目根另有: `python scripts/query_rag.py`（同 read-pdf 索引）、`python scripts/run_technique_backtest.py`（回测）
- 多轮搜索是核心: 不要一次搜完就停，根据发现追加搜索
