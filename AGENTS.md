# AGENTS.md — trade-krono-cli 项目说明

> AI 编程助理会话开始时自动加载。所有生成/修改的代码必须遵守本文件。

## 项目概览
- **用途**：A 股投研 + 预测流水线，融合多源分析输出推荐报告
- **语言**：Python 3.10+
- **包管理**：`uv`（禁止 `pip` / `poetry` / `virtualenv`）
- **测试**：pytest（全绿门槛）
- **数据存储**：SQLite 缓存、JSON/HTML 报告、日志

## 常用命令
```bash
uv sync                                 # 安装全部依赖（含 dev）
uv add <pkg>                            # 添加运行时依赖
uv add --dev <pkg>                      # 添加开发依赖
uv run trade-krono-cli run --tickers "600519,000858" --date 2026-08-11  # 一键运行
uv run trade-krono-cli ta --tickers "600519"                            # 仅分析
uv run trade-krono-cli kronos --tickers "600519"                        # 仅预测
uv run trade-krono-cli sync-whitelist                          # 仅同步白名单股票
uv run python scripts/whitelist_alert.py                       # 白名单异常监控与告警（金融股跳过资产负债率）
uv run trade-krono-cli a-stock-screen --all                    # A股硬过滤（全部缓存股票）
uv run python scripts/launch_signal_scan.py                    # 大行情启动信号扫描
uv run python scripts/intraday_scan.py                         # 盘中技术信号扫描
uv run python -m scripts.six_dim_screen                        # 六维选股
uv run python scripts/combined_stock_analysis.py               # 多因子共振综合汇总
uv run python scripts/combined_stock_analysis.py --replay      # 基于已有汇总重放生成卡片（不跑共振/技术/AI/Kronos/回测/研究库）
uv run python scripts/combined_stock_markdown.py --date 2026-11-27  # 由汇总 JSON 生成 Markdown 报告
uv run python scripts/buffett_daily.py                         # 巴菲特筛选+推送
uv run python scripts/full_history_sync.py                     # 全量历史同步
uv run python scripts/etf_history_sync.py                      # ETF 数据同步
uv run python scripts/fetch_reference_data.py                  # 股票参数刷新
uv run python scripts/double_ma_golden_cross.py                # 双均线金叉筛选
uv run python scripts/check_data_integrity.py                  # 数据完整性检查
uv run python scripts/repair_kline_cache.py                    # K 线复权污染体检（dry-run）
uv run python scripts/repair_kline_cache.py --apply            # 修复并写回 K 线缓存
uv run python scripts/backup_cache.py                          # 数据库备份
uv run python scripts/review_monthly_screen.py                 # 近1月上榜次数 Top 10 回顾+涨幅统计+飞书推送
uv run ruff check .                    # 代码检查
uv run ruff check --fix .              # 代码检查 + 自动修复
uv run mypy .                          # 类型检查
uv run pytest                          # 运行全部测试
uv run pytest -x                       # 首个失败即停
```

提交前必须全绿：`uv run ruff check . && uv run mypy . && uv run pytest`

## 项目结构（简要）
```
trade_krono_cli/    # 核心代码：CLI、流水线、数据提供、领域模型、数据库等
scripts/            # 运维脚本：数据同步、选股扫描、推送通知、共享数据导出等
tests/              # 自动化测试
outputs/            # 运行结果：缓存、报告、日志（部分已 gitignore）
```

## 核心流程
0. **市场范围**：「执行今日流程」默认仅 A 股——`bash scripts/daily_flow.sh` 等价于
   `flow_runner.py run --all --market a`，自动过滤港股（sync_hk/metadata_hk/hk_screen）
   与 ETF（sync_etf）step；需全市场时显式 `MARKET=all bash scripts/daily_flow.sh`。
   数据与逻辑双层禁用：sync 走 `--markets a`（不拉港股/ETF/北交所数据）；
   选股脚本侧由 `scripts/_utils/ticker.py:market_scope()` 读取同一 `MARKET`
   变量收窄股票池（`get_all_tickers()` 等共用入口过滤，港股/ETF/北交所不进入
   选股逻辑），`MARKET=all`/未设置时不过滤（独立运行兼容）
1. **数据同步**：同步股票/ETF/港股行情与基本面元数据
2. **股票池过滤**：剔除 ST / 北交所 / 港股 / ETF / 停牌 / 低价 / 次新 / 低流动性 / 小市值
3. **多维选股**：巴菲特筛选、三线共振、多头排列、双均线金叉、启动信号、MACD+均线等
4. **交集汇总**：多选股结果取交集，输出推荐名单，支持 AI 核实与推送
5. **盘中扫描**：盘中分钟级技术信号检测（互补日级筛选）
6. **回顾分析**：近1月上榜次数 Top 10 回顾，加 Top 10 每只股票近1月涨幅统计及新上榜 Top 5，结果推送飞书（`review_monthly` step，依赖 `combined`）
7. **共享数据导出**：将缓存数据导出为多种格式，供下游项目直接使用

## 流水线 step 注册表（28 个）

`trade-krono-cli run --all` 按拓扑顺序执行默认启用的 step；单步可用 `--step <name>`，`--enable`/`--disable` 显式控制；`--resume` 读取 `flow_checkpoint_YYYYMMDD.json` 断点续跑，单步成功后会清除下游依赖的陈旧失败状态，允许重跑。

| step | 说明 | depends_on | 默认启用 | 超时(s) |
|------|------|------------|----------|---------|
| backup | 写入前数据备份（backup_cache.py；一轮流程只备一次，sync/sync_etf 自动追加 `--no-backup`） | — | 是 | 1800 |
| check | 数据现状检查 + 补拉计划生成（check_data_status.py，补拉计划仅纳入沪深 A 股，剔除 hk./bj./ETF） | — | 是 | 3600 |
| sync_tdx | 检查本地通达信数据并导入转 QFQ（若可用，sync_tdx_local.py） | check, backup | `NO_SYNC=0` | 3600 |
| sync | K 线增量补拉，仅 A 股沪深（fill_missing_and_today.py --markets a） | sync_tdx, backup | `NO_SYNC=0` | 7200 |
| sync_etf | ETF K 线增量同步（etf_history_sync.py） | sync, kline_repair | 否（需 `--enable sync_etf`） | 7200 |
| kline_repair | K 线复权污染修复（repair_kline_cache.py --apply --market a，仅沪深 A 股） | sync | `NO_SYNC=0` | 3600 |
| metadata | 参考数据 TTL 刷新（fetch_reference_data.py） | sync, kline_repair | `NO_SYNC=0` | 3600 |
| intraday_ref_financial | 盘中参考/财务数据预拉取（intraday_ref_financial.py：元数据 TTL 刷新 + 财务财报段预热） | metadata | 是 | 7200 |
| universe | 统一前置股票池过滤（ST/北交所/ETF/次新/停牌/低价/低流动性/市值） | metadata | 是 | 7200 |
| buffett | 巴菲特六闸门筛选（并行版，tests/buffett_screen_parallel.py，默认推送） | universe | 是 | 5400 |
| resonance | 三线共振扫描（multi_line_resonance.py，默认推送） | universe | 是 | 7200 |
| multi_head | 多头排列扫描（multi_scan.py，默认推送） | universe | 是 | 7200 |
| whitelist | 白名单分析 + AI 核实 + 飞书推送（scripts.daily_analysis，默认推送） | universe, buffett | 是 | 3600 |
| whitelist_alert | 白名单异常监控与告警（scripts.whitelist_alert，默认推送） | universe | 是 | 3600 |
| double_ma | 双均线金叉筛选（完整模式） | universe | 是 | 3600 |
| macd_ma | MACD+均线筛选（macd_ma_screener.py） | universe | 是 | 3600 |
| czsc | 缠论信号全市场扫描（DB 导出 parquet 后扫描并推送） | universe | 是 | 3600 |
| intraday | 盘中技术信号扫描（默认推送） | universe | 是 | 3600 |
| sixdim | 六维选股（逻辑/估值/位置/趋势/股东人数/量价） | universe | 是 | 7200 |
| fivemust | 五必筛选（a_stock_screen/cli.py --fivemust） | universe | 是 | 7200 |
| launch_signal | 大行情启动信号扫描（launch_signal_scan.py） | universe | 是 | 3600 |
| sync_hk | 港股 K 线增量同步（full_hk_history_sync.py） | check, backup | 否（需 `--enable sync_hk`） | 7200 |
| metadata_hk | 港股基本面元数据刷新（fetch_hk_metadata.py） | sync_hk | `SKIP_HK=0` | 7200 |
| hk_screen | 港股每日筛选（hk_daily_screen.py，JSON 落盘 + 飞书推送） | sync_hk, metadata_hk | `SKIP_HK=0` | 1800 |
| combined | 综合选股交集汇总（combined_stock_analysis.py，回测 + 飞书推送） | sync, buffett, resonance, multi_head, whitelist, double_ma, macd_ma, czsc, intraday, sixdim, fivemust, launch_signal | 是 | 10800 |
| export | 共享数据导出（post_sync_export.sh，CSV/Parquet/HDF5/qlib/vnpy） | sync | `EXPORT=1` | 3600 |
| export_obsidian | 每日结果导出到 Obsidian 知识库（export_obsidian_results.py） | combined | 是 | 600 |
| review_monthly | 近 1 月上榜次数 Top 10 回顾 + 飞书推送（review_monthly_screen.py） | combined | 是 | 600 |

步骤启用受环境变量控制：`NO_SYNC`（A 股/港股基础同步）、`SKIP_HK`（港股元数据与筛选）、`EXPORT`（共享导出）、`NO_PUSH`/`DRY_RUN`（飞书推送与干跑）、`MARKET`（市场范围：`a` 仅 A 股【「今日流程」默认】/ `hk` 仅港股 / `all` 全部）、`TRADE_KRONO_FORCE_DATE`（强制指定交易日 YYYY-MM-DD，补跑历史日期流程：所有 `--date`/checkpoint/快照路径随之切换；需配合 `RESUME=1` + 预置 `flow_checkpoint_<日期>.json` 跳过数据层，`FORCE=1` 绕过数据量门控）。每个 step 注册了 `market` 标签（all/a/hk/etf），`--market a` 保留 `market in {"all","a"}` 的 step。`czsc`/`hk_screen` 命令中通过 `expected_trading_day()` 传入 `--date`。所有选股步骤默认飞书推送结果，设置 `NO_PUSH=1` 可统一关闭。

## 关键规则
1. 所有命令使用 `uv run` 前缀，禁止裸 `python` / `pytest`
2. 依赖仅通过 `uv add` 添加，禁止手动编辑依赖文件，禁止创建 `requirements.txt`
3. 所有函数签名须有类型注解；模块顶部加 `from __future__ import annotations`
4. 使用现代类型语法：`X | None`、`list[str]`；禁止 `Any`（除非附注释说明）
5. 测试一律用 pytest，禁止 `unittest.TestCase`
6. 库代码禁止 `print()`，必须用 `loguru.logger`
7. 捕获具体异常，禁止 `except Exception: pass`；禁止可变默认参数
8. 禁止硬编码任何凭证、API Key、Token；禁止提交 `.env`
9. 日志不得输出密钥或个人敏感信息；统一使用 `setup_logger()` 初始化
10. 外部网络调用（LLM API、数据源 API）在测试中必须模拟
11. 测试/试跑中禁止触发真实飞书推送，必须带 `--no-push`（或 `--push 0`）

## 主要模块说明
- **启动信号扫描**（`scripts/launch_signal_scan.py`）：全市场扫描大行情启动特征股票，支持单轮 / 自动调参 / 参数网格搜索，结果汇总为一条推送消息
- **盘中扫描**（`scripts/intraday_scan.py`）：盘中分钟级技术信号检测（金叉 / 多头 / MACD / 三线共振）
- **六维选股**（`scripts/six_dim_screen.py`）：逻辑 / 估值 / 位置 / 趋势 / 股东人数 / 量价六维打分
- **综合交集汇总**（`scripts/combined_stock_analysis.py`）：多因子共振框架（4 大正交因子簇 + 市场状态自适应权重 + 风控评估 + 可选历史回测），输出 `combined_intersection_YYYYMMDD.json` 与 `.md` 报告，并推送飞书
- **Markdown 报告**（`scripts/combined_stock_markdown.py`）：把汇总 JSON 渲染为可读报告（市场状态解读、因子簇 ASCII 雷达图、候选明细、风控提示、回测汇总）
- **因子簇 / 市场状态 / 风控**（`trade_krono_cli/factor_clusters.py`、`market_state.py`、`risk_manager.py`）：4 簇正交共振评分、牛/熊/震荡三态识别与动态权重、信号级风控与 ATR 仓位
- **回测引擎**（`trade_krono_cli/backtest_engine.py`、`backtest_legacy.py`）：向量化回测 + Walk-Forward 优化；经典 EvalRecord 回测引擎（`BacktestEngine`，返回 `eval_data.BacktestResult`）保留供预测评估使用
- **巴菲特筛选**（`tests/buffett_screen_parallel.py`）：基本面六闸门选股
- **飞书推送**（`scripts/feishu_cli.py`）：统一通知入口，支持多种消息模板与多频道
- **白名单告警**（`scripts/whitelist_alert.py` / `scripts/whitelist_alert/orchestrator.py`）：白名单异常监控与告警，分析前按 `market_key(t) == "a"` 严格限定沪深 A 股，剔除港股/ETF/北交所；ST 剔除由 `universe` step 预置快照完成。按申万一级行业分流，金融股（证监会行业 J 类 J66/J67/J68/J69）整条移出「资产负债率 > 80%」规则，该条仅对非金融股生效。行业数据下沉到财务缓存阶段顺带写入 financial_cache，白名单分析时优先读缓存、缺失再调 baostock 并回写。
- **回顾分析**（`scripts/review_monthly_screen.py`）：近1月上榜次数 Top 10 回顾，加 Top 10 每只股票近1月涨幅统计及新上榜 Top 5，结果推送飞书；依赖 `combined` 产出的 `combined_intersection_YYYYMMDD.json`
- **共享数据导出**（`scripts/export_shared_data.py`）：将缓存数据导出为 CSV / Parquet / HDF5 / qlib / vnpy 等多种格式
- **共享工具层**（`scripts/_utils/`）：`kline_share` 进程内日线复用缓存（`get_kline_cached`/`preload_klines`，模块级 RLock 缓存，避免同一只股票日线在一轮流程中重复从 SQLite 读取）；`valuation_snapshot` 公共 PE/估值快照缓存（`fetch_pe_snapshot`，持久化 TTL 1 日，同花顺 Fuyao 回退），避免各选股脚本重复 curl 同花顺；`universe` 统一股票池过滤引擎，并新增 `consume_universe` 入口与 `TRADING_KRONO_UNIVERSE_FILE` 环境变量（P2-1，下游步骤消费 `universe` step 产出的股票池快照，不再各自重复调用 `apply_universe_filter`）。
- **财务缓存**（`trade_krono_cli/cache/financial.py`）：`FinancialCache` 提供 `get_financial`/`set_financial`，TTL 缺省 90 天，`universe_filter` 先查持久化财务缓存，仅对缓存缺失的股票现场调 akshare 并写回缓存（P1-1）。`Cache` 新增 `financial_core` 表（`get_financial_core`/`set_financial_core`），按 ticker 单键 + report_period 日期戳跨日复用财报段，避免每日盘中预热重拉。
- **差异备份**（`scripts/backup_cache.py`）：P2-2，基于 `<backup_dir>/.backup_state.json` 的指纹跳过（源文件自上次备份后未变化则跳过拷贝）；SQLite 走官方在线备份 API + 原子 `os.replace`；支持以上一次备份为基数的页级差异备份（页不一致时退化为全量），每个文件族（pipeline_cache / metadata）独立保留 `keep` 份（默认 10），仅清理本脚本生成的 `<stem>_YYYYMMDD_HHMMSS[_ffffff].<ext>` 命名格式，人工命名的历史快照永不被自动删除。
- **流程执行器与耗时汇总**（`scripts/_utils/flow_runner/execution.py`、`scripts/flow_runner.py`）：每个 step 用 `time.perf_counter()` 记录壁钟耗时，成功/失败/超时/启动失败均以 loguru 结构化日志（step / status / rc / duration_s）记录；`flow_runner.py cmd_run` 在每轮结束打印 `step | status | 耗时(s)` 汇总表与 `总耗时`，方便定位哪个步骤耗时最久。

## 提交要求
- 提交前必须运行：代码检查 + 类型检查 + 测试，全部通过
- Commit message 遵循 Conventional Commits（`feat:` / `fix:` / `chore:` 等）
- 一次逻辑变更一个 commit；跨模块任务拆分；新增依赖必须同 commit 更新锁文件
- 本文件是"活文档"：团队切换工具时须同 commit 更新
