# daily_flow.sh — 每日投研流程（薄壳入口）

## 作用

一键执行每日投研流程。**本脚本已重构为薄壳**——内部不再内联各步骤命令，而是透传 env flag 并调用 `scripts/flow_runner.py run --all --market a`，由统一 step 注册表（`flow_runner.py` / `flow_steps.py`）实际调度步骤。

**默认仅 A 股**（`--market a`）：港股（`sync_hk`/`metadata_hk`/`hk_screen`）与 ETF（`sync_etf`）step 自动过滤；需全市场时 `MARKET=all bash scripts/daily_flow.sh`。

完整 step 说明、CLI 参数、典型场景见 `docs/flow_runner_guide.md`。

## 用法

```bash
# 今日流程（默认仅 A 股 step；export 默认禁用）
bash scripts/daily_flow.sh

# 全市场（含港股/ETF step）
MARKET=all bash scripts/daily_flow.sh

# 仅港股（含通用 step）
MARKET=hk bash scripts/daily_flow.sh

# 只打印不执行（dry-run）
DRY_RUN=1 bash scripts/daily_flow.sh

# 跳过飞书推送
NO_PUSH=1 bash scripts/daily_flow.sh

# 跳过数据同步类 step（check/sync/sync_etf/metadata）
NO_SYNC=1 bash scripts/daily_flow.sh

# 跳过 ETF 同步
SKIP_ETF=1 bash scripts/daily_flow.sh

# 额外执行共享数据导出
EXPORT=1 bash scripts/daily_flow.sh

# 组合
NO_SYNC=1 SKIP_ETF=1 DRY_RUN=1 bash scripts/daily_flow.sh

# 断点续传
RESUME=1 bash scripts/daily_flow.sh

# 强制执行所有步骤
FORCE=1 bash scripts/daily_flow.sh
```

## 环境 flag（透传给 flow_runner.py）

| 环境变量 | 默认 | 效果 | 等效 CLI |
|----------|------|------|----------|
| `DRY_RUN` | 0 | =1 时只打印命令不执行 | `--dry-run` |
| `NO_PUSH` | 0 | =1 时关闭飞书推送（`PUSH_FLAG=0`） | — |
| `NO_SYNC` | 0 | =1 时跳过 `sync_tdx`/`sync`/`sync_etf`/`kline_repair`/`metadata` | `--disable sync_tdx,sync,sync_etf,kline_repair,metadata` |
| `SKIP_ETF` | 0 | =1 时跳过 `sync_etf` | `--disable sync_etf` |
| `SKIP_HK` | 0 | =1 时跳过 `metadata_hk`/`hk_screen` | `--disable metadata_hk,hk_screen` |
| `EXPORT` | 0 | =1 时启用 `export` step | `--enable export` |
| `MARKET` | a | 市场范围：`a` 仅 A 股（过滤港股/ETF step）/ `hk` 仅港股 / `all` 全部 | `--market a/hk/all` |
| `RESUME` | 0 | =1 时断点续传，跳过已成功 step | `--resume` |
| `FORCE` | 0 | =1 时强制执行所有步骤（绕过数据量门控） | `--force` |

> 这些 flag 在 `flow_runner.py` 模块加载时读取，由 `daily_flow.sh` 的 `export` 行透传，无需在命令行额外指定。

## 执行顺序

```
backup → check → sync_tdx → sync → kline_repair → metadata
→ intraday_ref_financial → universe
→ buffett / resonance / multi_head / whitelist_alert / double_ma / macd_ma
→ czsc / intraday / sixdim / fivemust / launch_signal（同层并行）
→ whitelist → combined → export_obsidian / review_monthly
                                      [→ export（需开启）]
                                      [港股链路：sync_hk → metadata_hk → hk_screen（仅 MARKET=all）]
```

`flow_runner.py` 按 `depends_on` 拓扑序执行，单步失败默认「记录但继续」，`--strict` 时首错即停。

## 等价直接调用

`daily_flow.sh` 本质上就是下面这行的简写：

```bash
uv run python scripts/flow_runner.py run --all --market a
# 加 --dry-run（DRY_RUN=1 时）/ --enable export（EXPORT=1 时）/ --market all（全市场）等
```

需要单独跑某一步、或临时增删 step 时，直接用 `flow_runner.py` 更灵活：

```bash
uv run python scripts/flow_runner.py list                       # 查看所有 step
uv run python scripts/flow_runner.py run --step check           # 单步
uv run python scripts/flow_runner.py run --all --disable intraday
```

## 退出码

- `0`：全部默认 step 成功
- `1`：有 step 失败（非 strict 模式会跑完所有 step 后返回 1）
- `2`：参数错误（无 step 可执行等）

## 历史说明

本脚本原先内联 10 个步骤命令（~120 行）。2026-10-30 重构为薄壳（~30 行），把步骤注册、依赖管理、enable/disable 逻辑统一收敛到 `scripts/flow_runner.py` / `flow_steps.py`，新增/删除 step 只需改注册表，本文件无需再动。
