# 接口说明

所有接口由 FastAPI 自动生成文档：启动后访问 `/docs` 或 `/openapi.json`。
本文件只记录**契约约定**和前端依赖的关键行为。

## 1. 通用约定

- 前缀统一 `/api`，每个域一个子前缀
- 请求/响应 JSON，字段使用 snake_case
- 错误统一 `{"detail": "..."}`，HTTP 状态码：
  - `400` 参数非法 / `404` 资源不存在 / `409` 冲突 / `422` 校验失败 / `500` 服务异常
- 异步接口一律返回 `{"task_id": "...", "status": "queued"}`

## 2. 任务模型（所有耗时操作共用）

```
POST /api/market/update   → { task_id }
GET  /api/system/tasks/{task_id}
```

任务对象：

```json
{
  "id": "8c812f128f76", "type": "market.update",
  "status": "queued|running|success|failed|cancelled",
  "progress": 42.5, "message": "更新 600519 贵州茅台（3/30）",
  "result": {...}, "error": "...", "created_at": "..."
}
```

前端策略：每 900ms 轮询一次，遇到终态停止；`progress` 单调递增，`message` 用于展示当前在做什么。

## 3. 端点清单

### 系统 `/api/system`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| GET | `/config` | 系统配置 + 默认成本模型 + 已注册任务类型 |
| GET | `/dashboard` | 首页概览（覆盖统计、策略数、回测数、最近回测） |
| GET | `/tasks` | 任务列表 |
| GET | `/tasks/{id}` | 任务详情（轮询用） |
| POST | `/tasks/{id}/cancel` | 取消任务（仅运行中有效） |

### 行情 `/api/market`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/providers` | 各数据源可用性与说明 |
| GET | `/overview` | 数据覆盖 + 已落地数据集列表 |
| GET | `/symbols?universe=` | 标的池解析结果 |
| GET | `/bars?symbol=&start=&end=` | 单标的 OHLCV |
| POST | `/update` | 触发更新，body：`{universe, provider, start, end, sample_size}` |

### 策略 `/api/strategy`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/templates` | 内置模板（含代码与 schema） |
| GET | `/` | 策略列表（含当前版本号） |
| POST | `/` | 新建，body：`{id, name, template, description}` |
| GET | `/{id}` | 详情（meta + code + history） |
| PUT | `/{id}/code` | 保存代码（**自动 git commit**），语法错误返回 422 |
| PUT | `/{id}/schema` | 更新参数 schema |
| PUT | `/{id}/info` | 更新名称/描述 |
| GET | `/{id}/versions` | 版本历史（commit/date/message） |
| GET | `/{id}/diff` | 与 HEAD 的差异 |
| GET | `/{id}/file?commit=` | 读取某版本代码（用于查看/回滚） |

### 回测 `/api/backtest`

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/run` | 提交回测，body：`{strategy_id, params, universe, start, end, cost}` |
| POST | `/sweep` | 参数扫描，body 增加 `param_grid: {参数名: [取值...]}`，上限 60 组 |
| GET | `/runs?limit=&strategy_id=` | 回测列表 |
| GET | `/runs/{id}` | 详情，附带完整 `result` |
| DELETE | `/runs/{id}` | 删除回测与结果文件 |

### 实验 `/api/experiment`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/compare?run_ids=a,b,c` | 多回测指标对照 + 净值曲线 |
| GET | `/saved` | 已保存的实验记录 |
| POST | `/saved` | 保存一次对比 |

## 4. 关键 DTO

**提交回测**

```json
{
  "strategy_id": "mom_20d",
  "params": {"lookback": 20, "top_n": 8, "rebalance": "weekly"},
  "universe": "demo",
  "start": "2019-01-01",
  "end": "2026-11-30",
  "cost": {"initial_cash": 1000000, "commission_rate": 0.00025, "slippage_bps": 5}
}
```

`cost` 中未提供的字段取系统默认值。

**回测结果 `metrics`**

```json
{"total_return":0.99,"annual_return":0.091,"sharpe":0.365,"max_drawdown":-0.41,
 "calmar":0.222,"excess_cagr":-0.021,"annual_turnover":51.9,"trade_count":6753,
 "benchmark_cagr":0.113,"final_equity":1994921.6}
```

## 4.1 因子与方法论验证接口（v0.2 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/factors` | 因子清单（名称/标签/分类/参数/说明） |
| POST | `/api/factors/analyze` | IC 时序 + IC 衰减 + 分层净值 + 单调性 |
| POST | `/api/backtest/walkforward` | 提交样本外验证（walk-forward / 70-30 切分），异步 |
| GET | `/api/backtest/runs/{id}/cost-sensitivity` | 1×/2×/3× 成本重跑 |
| GET | `/api/backtest/runs/{id}/capacity` | 资金规模 1M→50M 重跑，看冲击成本侵蚀 |
| GET | `/api/market/fingerprint` | 行情内容指纹（快照可复现性） |
| GET | `/api/market/calendar` | 交易日历状态（来源/区间/天数） |

**因子分析请求**

```json
{"factor": "mom_120", "factors": null, "universe": "demo",
 "start": "2019-01-01", "end": "2026-11-30",
 "horizon": 5, "groups": 5, "params": {}}
```

`factors` 非空时走多因子等权合成（各因子横截面 z-score 后平均），`factor` 被忽略。

**walk-forward 请求**

```json
{"strategy_id": "mom_20d", "params": {}, "param_grid": {"top_n": [5, 8, 12]},
 "start": "2019-01-01", "end": "2026-11-30",
 "mode": "walkforward", "n_splits": 4, "train_months": 24, "test_months": 6,
 "objective": "sharpe", "benchmark": "ew_bh"}
```

返回 `windows[]`（每窗口选中的参数、训练得分、测试表现）、`oos_curve[]`（拼接的样本外净值）
与 `summary.retention`（测试段夏普 / 训练段夏普，<0.5 视为过拟合）。

## 4.2 metrics 口径变更（P0 起）

- `benchmark_cagr` 默认口径为**等权买入持有**（`ew_bh`），不再是日度再平衡
- `metrics.benchmark_mode` 会标注本次使用的口径
- 引擎版本进入 `run_id`，引擎升级后旧结果不会被错误复用
- 净值估值改用**前复权收盘价的最后有效值**，停牌股不再从净值中消失

## 4.3 报告与访问控制（v0.2 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/report/{run_id}` | 自包含 HTML 报告（内联 SVG 净值图），浏览器直接打印成 PDF |
| GET | `/api/paper/accounts` | 纸面账户列表 |
| POST | `/api/paper/accounts` | 创建纸面账户 |
| GET | `/api/paper/accounts/{id}` | 账户详情（含持仓、订单、实时权益） |
| POST | `/api/paper/accounts/{id}/rebalance` | 走一步：生成信号并按最新开盘价撮合 |
| GET | `/api/universe/{name}/asof?date=` | 时点成分股（PIT），无数据时 `pit=false` 并说明降级原因 |
| POST | `/api/universe/import` | 导入历史成分区间 |
| POST | `/api/universe/delisted` | 登记退市股票 |
| GET | `/api/market/markets` | 市场注册表（cn 已接通，hk/us 标注未接入原因） |
| GET | `/api/market/pit/coverage` | PIT 财务数据覆盖度 |

**认证**：在 `backend/.env` 设置 `AUTH_PASSWORD` 后，除 `/api/system/health` 外
所有路径（含 `/docs`、`/report/...`）都要求 HTTP Basic。留空则不校验。

## 5. 前端约定

- 所有请求走 `/api`；开发态由 Vite 代理到 `127.0.0.1:8000`
- 生产态后端直接托管 `frontend/dist`，SPA 路由回落到 `index.html`
- 任务进度**不依赖 WebSocket**，纯轮询，断网重连无状态问题
