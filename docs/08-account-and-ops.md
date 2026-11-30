# 08 · 全市场数据、定时任务、分享与账户

本轮把平台从"能回测"推进到"能日常用、能给别人看、能给几个人一起用"。四件事：

## 1. 全市场标的清单与成分快照（PIT 的地基）

| 能力 | 实现 | 现状 |
|---|---|---|
| 全市场代码/名称 | `stock_info_a_code_name` | 5581 只在市 |
| 退市名单 | `stock_info_sh_delist` / `stock_info_sz_delist` | 368 只，写 `symbols.delisted_date`、`is_active=0` |
| 指数成分 | `index_stock_cons_csindex` | 沪深300 = 300，中证500 = 500 |

**关键限制（必须说清楚）**：免费源只给"当前成分"，没有历史成分表。
所以历史成分只能靠**每天拍一张快照累积**——`snapshot_index()` 每次运行把
"新进的"写 `start_date=今天`、"消失的"写 `end_date=今天`，多跑几天自然长成 PIT 区间。
今天第一次拍，历史上仍然只有"当前成分"，回测跨越调仓日时会存在幸存者偏差。
`resolve_universe('hs300')` 在无快照时会直接抛错并提示先拍快照，而不是悄悄用当前成分。

标的池语义（`resolve_universe`）：

- `demo` → 固定 30 只演示池（**不随 symbols 表膨胀**，这是之前的一个隐患）
- `all` → `is_active=1` 全部在市
- `index:000300` / `index:000905` → 按时点区间取成员
- `hs300` / `zz500` / `zz1000` → 别名
- `custom:600519,000001` → 临时指定

前端：数据中心 →「标的域」卡片可同步清单、拍成分快照、看覆盖度。

## 2. 每日定时任务

`app/infra/scheduler.py`，不引 APScheduler，asyncio 睡到点即可（单机、单进程、一天一次）。

日终四步：增量行情（近 7 天 upsert）→ 拍沪深300/中证500 成分快照 → 所有纸面账户走一步 → 记 `job_runs`。

- 幂等：同一天已 success 且非强制时跳过；`POST /api/system/jobs/run` 用于补跑排错
- 周末跳过；异常后 60s 重试；关闭时正常 cancel
- 配置：`SCHEDULER_ENABLED` / `DAILY_JOB_TIME`(17:30) / `DAILY_UNIVERSE`(hs300)
- 页面：设置 →「每日定时任务」，可看上次结果并立刻补跑

实测（demo 池，30 只）：一次约 65s，其中大部分是行情请求节流。

## 3. 只读分享链接

`app/domains/backtest/share.py` + `share_links` 表。

- `POST /api/backtest/runs/{id}/share?ttl_days=7` → `token`，链接形如 `/report/{run_id}?t=xxx`
- 校验三件事：token 存在、**绑定的就是这份 run**、未过期；每次访问计数 +1
- 可撤销；报告页右上角带"只读分享"角标
- 放行范围只有报告页：代码、数据、任务列表一律不可见

验证结果（开启鉴权后）：带正确 token → 200；无 token → 401；错 token → 401；撤销后 → 401。
未开鉴权（本机默认）时报告本来就公开，分享链接的价值在于"把服务暴露到局域网之后"。

## 4. 账户系统（B 档：多用户 + 数据隔离）

`app/domains/auth/service.py`。设计取舍写在文件头，核心几条：

- 密码：标准库 `pbkdf2_hmac(sha256, 20 万轮)` + 随机盐，不引第三方依赖
- 会话：服务端表存 token（不是 JWT），可撤销、可踢人、能看谁在线
- 角色：`admin` / `member` 两种，不做细粒度权限
- **没人的时候不锁门**：`users` 表为空时系统完全开放（等同单机模式）；
  建了第一个用户立刻进入需要登录的模式。升级不打断使用
- 兼容老配置：没建账号但设了 `AUTH_PASSWORD` 时退化为 HTTP Basic

隔离范围：

| 对象 | 隔离方式 |
|---|---|
| 回测 `runs` | `user_id` 归属；成员只看自己，管理员看全部；老数据归 `local` |
| 纸面账户 | `paper_accounts.owner_id` |
| 策略 | `strategies/u_<uid>/<sid>` 每人一个目录、一个 git 历史 |
| 内置策略 | 对成员只读；点「复制到我的」fork 成自己的副本再改 |

身份传递：中间件解析 Bearer/cookie → 写入 `ContextVar` → 业务层 `auth.current_user_id()`，
路由签名不用加参数。

实测（临时实例）：建管理员 → API 立即要求登录（401）→ 成员看不到别人的回测 →
成员改内置策略 403 → fork 后可改 → 自己那份可改、内置那份未被污染 → 登出后 token 失效。

## 顺手修掉的两个真问题

**1. 子进程隔离在真实数据量下会卡死。** 原来是 `multiprocessing spawn + mp.Queue`：
spawn 会重新执行父进程的 `__main__`（uvicorn 启动脚本），在 uvicorn 线程池里拉起时
实测卡在 import 阶段（CPU 0%、无 traceback、无超时），而且 panel 序列化后远超 64KB
管道缓冲，双方互等。改为 `python -m app.domains.backtest.worker` + 临时文件交换：

- 300 只 × 8 年的 panel，子进程 0.5s 出权重（原来分钟级不可用）
- 出错有完整 traceback；超时由父进程 kill；内存上限仍在子进程里设 RLIMIT_AS

**2. 引擎没留痕。** 回测结果里现在记录 `engine`，详情页显示"逐日引擎（精确）/ 向量化引擎（快，近似）"。
同一策略同一区间两条引擎的差异（沪深300，mom_20d，2019-01~2026-11）：

| 引擎 | 年化 | 夏普 | 最大回撤 | 年换手 |
|---|---|---|---|---|
| 逐日 loop | 11.26% | 0.380 | -43.0% | 71.8 |
| 向量 vector | 12.05% | 0.397 | -45.7% | 46.2 |

差异主要来自换手口径（向量引擎按权重直接换仓，逐日引擎有整手/最小交易金额约束）。
**结论：最终对外报的数字用逐日引擎；向量引擎只用于大池子快速探索。**
这个差别以前藏着，现在写在这里、也写在页面上。

## 数据库新增

```
users(id, username UNIQUE, display_name, password_hash, role, created_at)
sessions(token PK, user_id, created_at, expires_at)
share_links(token PK, run_id, created_at, expires_at, created_by, views)
job_runs(job, run_date, status, detail, created_at, PK(job, run_date))
runs.user_id / paper_accounts.owner_id   # 轻量迁移，不删库
```

## 测试

`backend/tests/test_p4_ops.py`（标的池解析、任务幂等、分享 token 绑定/过期/撤销/计数）
`backend/tests/test_p4_auth.py`（密码盐化、首个用户即管理员、会话生命周期、隔离、fork）
—— 共 51 passed。账户测试全部跑在临时库 + 临时策略目录，**不碰真实数据**。
