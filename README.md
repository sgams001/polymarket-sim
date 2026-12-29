# polymarket-sim

纯 GitHub Actions 运行的 Polymarket 足球模拟盘，只保留四个模型：

| 模型 | 规则 | 结算 |
| --- | --- | --- |
| `4plus25` | TTG4 `4+` strict/core 信号，Polymarket 大 2.5，买价 `0.70–0.80`，开球前 `T-30..T-24` 锁价 | TTG4 单场页赛果 |
| `ruleliq` | 全场 O/U 2.5：`p2.5 0.70–0.90`、`p3.5≥0.50`、`p2.5-p3.5 0.05–0.35`、`spread≤0.03`、`depth≥10`、`liq≥2000`，不限联赛 | PM 市场结算优先，43.139 feed 兜底 |
| `fav` | 1X2 热门 YES，买价 `0.45–0.85`，全联赛参考板匹配 | PM 市场结算优先，43.139 feed 兜底 |
| `fav_dir` | 同 `fav` 信号，主队热门买价 `0.55–<0.65`，客队强热门买价 `≥0.65`（且 `≤0.85`） | PM 市场结算优先，43.139 feed 兜底 |

## 结构

- `trade/`：模拟核心逻辑（信号/市场匹配、锁单、结算、统计），无真实下单模块、无私钥配置。
- `state/trade.db`：四个模型共用的 SQLite 状态，已提交到仓库，作为唯一持久化状态。
- `site/`：GitHub Pages 静态前端，读取 `site/data/<model>.json`。
- `site/data/`：worker 导出的四份统计 JSON。
- `scripts/worker.py`：长驻 worker，内部每 120 秒 tick；状态变化才 commit/push，若提交包含 `site/data/` 则主动派发 `pages.yml` 部署（Actions 用 `GITHUB_TOKEN` 的推送不会触发其他 push workflow）；临近预算结束时通过 GitHub API 自派发下一个 worker。
- `scripts/sim_tick_github.py`：单次 tick（`4plus25` + `ruleliq` + `fav`/`fav_dir`）。
- `scripts/export_stats.py`：导出统计 JSON，内容未变不重写。
- `scripts/refresh_matches.py`：从赛程站仓库刷新 `data/matches.json`，失败保留旧文件。
- `.github/workflows/worker.yml`：`*/5 * * * *` 调度 + `workflow_dispatch`，workflow 级 `concurrency: pm-sim-worker`（不取消正在运行的 job），job `timeout-minutes: 350`，脚本预算 330 分钟。
- `.github/workflows/pages.yml`：仅部署 `site/`。

## 调度说明

GitHub schedule cron 不可靠且可能漂移数小时，因此 `worker.yml` 每次启动后长驻约 5.5 小时，内部每 2 分钟 tick，覆盖开球前 `T-30..T-24` 的 6 分钟锁价窗口。并发组保证同一时刻只有一个写状态 job；调度排队或结束时自派发都会作为下一次交接。

## 本地运行

无第三方依赖，Python 3.12 标准库即可：

```bash
# 单测
python -m unittest discover -s tests

# 手动跑一个 tick（不提交）
TRADE_DB=state/trade.db python scripts/worker.py --once --no-sync --verbose

# 仅刷新导出
TRADE_DB=state/trade.db python scripts/export_stats.py
```

## 页面

启用 GitHub Pages（Source 选择 GitHub Actions）后访问：

`https://sgams001.github.io/polymarket-sim/`

页面无登录保护，静态读取 `data/*.json`，每 60 秒自动刷新。
