# 架构设计

## 1. 分层

```
┌───────────────────────────────────────────────────────────────┐
│  前端 SPA（React + TS + AntD + ECharts + Monaco）               │
│  总览 · 数据 · 策略 · 回测 · 实验 · 设置                        │
└────────────────────────────┬──────────────────────────────────┘
                             │ REST + 轮询（任务进度）
┌────────────────────────────┴──────────────────────────────────┐
│  装配层 app/main.py（只挂路由、CORS、静态资源）                  │
├───────────────────────────────────────────────────────────────┤
│  domains/                                                     │
│   market      providers → storage → service → router          │
│   strategy    repository(文件+git) → service → router          │
│   backtest    context+rules+engine+metrics → service → router  │
│   experiment  compare / sweep                                  │
│   system      dashboard / tasks / config                       │
├───────────────────────────────────────────────────────────────┤
│  infra/  db.py(SQLite)  tasks.py(任务执行器)                    │
│  core/   config.py(Settings)  日志                              │
├───────────────────────────────────────────────────────────────┤
│  存储  data/bars/*.parquet（行情）  data/meta/*.db（元数据）     │
└───────────────────────────────────────────────────────────────┘
```

## 2. 三条硬规则

**规则一：router 无业务。** router 只做 DTO 校验和调用 service，保证接口层可以整体替换成 GraphQL / gRPC 而不改业务。

**规则二：跨域只走 service。** `backtest` 需要标的池，调用 `market_service.resolve_universe()`，不直接 `SELECT symbols`。这样 market 拆成远程服务时只换调用方式。

**规则三：重轻数据分离。** 行情（GB 级、只追加）放 Parquet + DuckDB；元数据（任务、实验、回测索引）放 SQLite。前者换对象存储无痛，后者换 PostgreSQL 只改 `infra/db.py`。

## 3. 为什么这些选型

| 决策 | 选择 | 理由 |
|---|---|---|
| 行情存储 | Parquet + DuckDB | 全 A 股日线 20 年约 3–5 GB，笔记本可直接全表扫描；零运维、零成本；天然支持按标的增量更新 |
| 元数据库 | SQLite | 单文件、零部署；表结构已预留 `user_id`，切 PG 时不用改模型 |
| 回测引擎 | 自研组合引擎（日频） | A 股规则（T+1/涨跌停/整手/成交量）用第三方引擎反而更难控制；代码量 200 行，可控可测 |
| 任务执行 | 线程池 + SQLite 任务表 | 单人使用无需 Redis/Celery；接口 `submit/get/cancel` 已抽象成端口，替换成本极低 |
| 策略存储 | 文件 + Git | 代码需要 diff / review / 回滚，Git 天生就会；数据库存代码是最差方案 |
| 前端 | React + AntD | 量化平台 70% 界面是表格与表单，AntD 直接覆盖；深色主题适合长时间盯盘 |

## 4. 未来拆微服务的路径

当前是**模块化单体**，但每个 domain 已经是一个独立服务的雏形：

| 服务 | 边界 | 拆分触发条件 | 拆分动作 |
|---|---|---|---|
| `market-service` | `/api/market/*` | 数据量 > 单机磁盘，或需要多机共享 | 搬走 domain 目录，行情存储换对象存储 + ClickHouse |
| `backtest-service` | `/api/backtest/*` | 回测排队严重 | 任务执行器换 Celery + 独立 worker 机器 |
| `strategy-service` | `/api/strategy/*` | 需要多人协作 / 审批 | 策略仓库换 Git 服务器（Gitea），加权限 |
| `web` | 静态资源 | 需要公网访问 | 前端上 CDN，后端加网关 |

拆分时**唯一需要改的是 service 之间的调用方式**（函数调用 → HTTP/gRPC）和任务执行器实现，业务代码不动。这是当初把 domain 拆开写的目的。

## 5. 异步任务模型

```
POST /api/backtest/run ──► runner.submit() ──► 线程池执行
                                │
                                ├─ tasks 表写 status/progress
                                └─ 前端轮询 GET /api/tasks/{id}
```

`TaskContext.report(progress, message)` 是唯一进度上报入口，内部同时承担取消检查（抛 `TaskCancelled`）。
将来换 Celery 时，把 `report` 改成 `update_state` 即可，业务代码（`run_backtest_task`）不用动。

## 6. 可复现性

每次回测的 `run_id = sha1(策略版本 + 参数 + 标的池 + 区间 + 成本 + 数据快照)`：

- 相同配置重跑会**直接复用历史结果**（并标记 `reused: true`），避免重复计算
- 报告页展示数据快照 ID 与策略 commit，任何一条结论都能回溯到"当时的代码和数据"
- 结果落盘 `data/runs/<run_id>/result.json`，与数据库索引解耦
