# 个人量化投研控制台

![License](https://img.shields.io/badge/License-MIT-green.svg)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)

面向 A 股 / ETF / 黄金日频的个人量化工作台：MySQL 数据仓 + 因子与策略研究 + FastAPI 控制台 + 可选的大模型投研助手。

全部为研究工具，**不接券商接口、不自动下单**，仓位与账本都在本地 CSV 里手工维护。

## 功能概览

| 层次 | 内容 |
| --- | --- |
| 数据 | TuShare / AkShare 增量采集入 MySQL（镜像层 + 采集层 DDL），含行情、财务、指数成分、ETF、现货黄金、政策与舆情 |
| 选股 | 四因子月度调仓、基本面绝对阈值筛选 + 行业内打分、形态雷达（MACD 背离 + K 线形态）、龙头与板块轮动扫描 |
| 因子 | 技术因子截面 IC/IR、SVD 隐因子与市场状态、因子合成打分回测 |
| 策略 | 双均线 / MACD / RSI / 布林 / BIAS / 海龟族 / 自适应等十余个技术策略；缠论三买（第三方 chan.py）；ATR 网格、经典网格、箱体网格；ADX 择时；MA60 趋势；RL(DQN) |
| 研究 | Walk-Forward 过拟合检测、Brinson 归因、QuantStats 绩效报告、策略生命周期评估、微观结构 demo |
| 控制台 | `/morning` 晨会、`/live` 实盘与记账、`/discover` 选股、`/tech` 技术看板、`/backtest` 回测、`/strategies` 选策略、`/risk` 风控、`/plans` 交易计划、`/review` 复盘、`/system` 系统状态、`/chat` 投研对话 |
| 提醒 | VIX / QVIX / Polymarket / 恐惧指数 / 黄金监控快照，只进提醒流，不改仓位 |

## 界面截图

截图取自本机运行环境，行情与报告期为当时截面。

| 晨会 | 选股 |
| --- | --- |
| ![晨会](assets/screenshots/01-morning.png) | ![选股](assets/screenshots/02-discover.png) |
| 利率 / 波动率 / PMI 环境卡片与政策资金要点 | 过关口径、形态雷达、龙头扫描与板块轮动 |

| 实盘 | 回测验证 |
| --- | --- |
| ![实盘](assets/screenshots/03-live.png) | ![回测验证](assets/screenshots/04-backtest.png) |
| 观察列表与手工记账，写入本地 ledger CSV | 净值曲线与总收益 / 年化 / 回撤 / 夏普摘要 |

![投研对话](assets/screenshots/05-chat.png)

*投研对话为可选模块，需配置 LLM key 与本地知识库索引。*

## 目录结构

```
config/settings.yaml     资金、股票池、因子、择时、费用、风控阈值等全部参数
scripts/                 命令行入口（建库、拉数据、回测、筛选、报告）
src/
  data/                  数据源客户端与 DataHub（统一读写 MySQL）
  db/                    连接器 + schema（mirror.sql 镜像层 / collect.sql 采集层）
  backtest/              各类回测引擎与撮合
  factors/ select/ screen/ timing/   因子、选股、筛选、择时
  signal/ risk/ plans/ ledger/ watchlist/   信号、风控、计划、账本、观察池
  intel/ morning/ alerts/   外部情报、晨报、提醒流
  review/ research/      复盘与研究工具
  llm/ charles/          LLM 客户端与投研助手桥接
  web/ live/             REST API 与实盘状态
web/                     Jinja2 模板与前端静态资源
third_party/
  chan.py                缠论实现（MIT，vendored）
  charles_bundle/        AI 投研助手（nanobot 上游源码 + 本地技能），可选
strategies/              自定义技术策略目录
data/ outputs/ ledger/   运行时数据与产物（不入库）
```

## 环境要求

- Python 3.11+（开发环境为 3.13）
- MySQL 8.0（建议 utf8mb4）
- TA-Lib（Windows 建议先装预编译 wheel，再 `pip install TA-Lib`）
- TuShare 账号（2000 积分以上，日更频率才够）；AkShare 作为备份数据源

## 快速开始

```bash
# 0. 获取代码
git clone https://github.com/xiaohui233-wsh/Quant-Investment-System-Personal.git
cd Quant-Investment-System-Personal

# 1. 安装依赖
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 配置密钥
copy .env.example .env         # Windows；macOS/Linux 用 cp
#    填写 MYSQL_* / TUSHARE_TOKEN / DEEPSEEK_API_KEY
#    config/settings.yaml 里改资金、股票池、费用等非敏感参数

# 3. 建库建表
python scripts/init_db.py

# 4. 拉数据（先用单票核对链路，再全量）
python scripts/update_data.py --maotai
python scripts/update_data.py

# 5. 启动控制台
python scripts/app.py          # http://127.0.0.1:8765
```

## 常用命令

```bash
python scripts/db_status.py                        # 数据库体检：连接、逐表行数、跨源抽样
python scripts/update_data_akshare.py              # AkShare 备份增量
python scripts/screen_etf.py                       # ETF 网格/趋势闸门筛选
python scripts/screen_etf_alloc.py                 # 配置仓粗筛（权益/债券/黄金分桶）
python scripts/course_screen.py                    # 基本面筛选：阈值漏斗 + 行业内打分
python scripts/pattern_radar.py                    # 形态雷达：次日关注池
python scripts/run_select_backtest.py              # 四因子月度调仓回测
python scripts/run_timing_backtest.py              # 选股 + ADX 择时回测
python scripts/run_technique_backtest.py --strategy turtle_simple --code 600519.SH
python scripts/run_grid_backtest.py                # ATR 网格回测
python scripts/run_factor_ic.py                    # 技术因子 IC/IR
python scripts/run_walk_forward.py                 # Walk-Forward 过拟合检测
python scripts/run_brinson.py                      # 账本 vs 沪深300 归因
python scripts/run_perf_report.py                  # QuantStats 中文绩效报告
python scripts/plot_chan.py --code 600519.SH       # 缠论结构图
python scripts/run_morning_brief.py                # 生成晨会 Markdown
```

`config/settings.yaml` 是唯一的参数入口：`account`（本金/仓位）、`costs`（佣金/印花税）、`risk`（盘前与熔断阈值）、`factors`、`technique`（各策略参数）、`etf_screen` / `etf_alloc`、`backtest` 区间等。密钥只在 `.env` 与环境变量里，配置文件不存密钥。

## AI 投研助手（可选）

`third_party/charles_bundle/` 内置 nanobot 上游源码与本地技能（读研报、财务分析、情绪打分、写报告等），用于控制台 `/chat` 与五步研究流：

```bash
copy third_party\charles_bundle\charles-nanobot\config.example.json third_party\charles_bundle\charles-nanobot\config.json
# 填入 provider 的 api_key；RAG 需 DASHSCOPE_API_KEY 并自行构建 FAISS 索引
```

不启用该模块时，除 `/chat` 与 `query_rag.py` 外的功能均可正常使用。

## 数据与隐私

本仓库只包含源码与配置模板，不包含以下内容（均已在 `.gitignore` 中）：

- `.env` 等本地密钥文件
- `data/`、`outputs/`、`ledger/*.csv` 等运行时数据与回测产物
- AI 助手的会话、记忆、向量库与研报缓存
- 本地课程笔记与开发计划文档

## 第三方组件

- [chan.py](https://github.com/Vespa314/chan.py) — 缠论实现，MIT，位于 `third_party/chan.py`，按原样 vendored
- [nanobot](https://github.com/HKUDS/nanobot) — AI agent 框架源码，位于 `third_party/charles_bundle/nanobot-main`
- 数据源：TuShare、AkShare；行情接口条款请自行确认

## 免责声明

本项目仅用于个人学习与量化研究，不构成任何投资建议。回测结果不代表未来收益，实盘交易与数据使用风险由使用者自行承担。

## License

[MIT](LICENSE)
