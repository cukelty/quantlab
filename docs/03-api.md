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

## 5. 前端约定

- 所有请求走 `/api`；开发态由 Vite 代理到 `127.0.0.1:8000`
- 生产态后端直接托管 `frontend/dist`，SPA 路由回落到 `index.html`
- 任务进度**不依赖 WebSocket**，纯轮询，断网重连无状态问题
