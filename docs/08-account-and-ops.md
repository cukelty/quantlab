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

---

# 09 · 真实指数基准、成交质量与定时任务补跑

这一轮解决的是「数字到底能不能对外说」的问题：基准是不是真指数、成交假设站不站得住、任务漏跑会不会悄悄缺数据。

## 1. 基准从"自建等权"换成真指数

以前跑 `hs300` 池，基准是「池内 30 只票的等权组合」。问题是：这个组合不是沪深300，它的收益取决于你的选股口径，
拿它算 `excess_cagr` 再写成"超额收益"，等于自己给自己出题。

现在的口径：

| 口径 | 含义 | exp_cagr 能不能当"跑赢大盘" |
|---|---|---|
| `index:000300` | 沪深300 指数（东财/新浪日线） | 能 |
| `index:000905` | 中证500 指数 | 能 |
| `ew_bh` | 池内等权买入持有（自建） | 不能，只能当风格对照 |
| `ew_daily` | 池内等权每日再平衡（自建） | 不能 |
| `none` | 不对比 | — |

前端默认值已改为 `index:000300`；详情页图例、基准标注都按 `benchmark_is_index` 分别显示"000300 指数"或"池内等权（自建，非指数）"。

**同一策略换基准，结论翻面**（mom_20d / hs300 池 / 2019-01-01~2026-11-30 / 逐日引擎）：

| 基准 | 基准年化 | 超额年化 |
|---|---|---|
| 池内等权 `ew_bh`（旧） | 16.4% | **-5.1%** |
| 沪深300 指数 `index:000300`（新） | 4.2% | **+7.1%** |

旧的 `-5.1%` 说明策略跑输了自己那篮子票的等权；新的 `+7.1%` 说明它确实跑赢了指数 —— 两者都对，
但只有后者能写成"跑赢沪深300"。**这也是为什么基准必须是真的。**

指数日线存在 `data/bars/market=index/freq=1d/<code>.parquet`，`adj_factor=1.0`。同步方式三选一：

```bash
python -m app.cli index 000300          # 不给代码则同步内置 KNOWN 全套
python -m app.cli index 000905
curl -X POST 'http://127.0.0.1:8000/api/market/index/sync?code=000905'
```

数据源：东财 `stock_zh_index_daily_em`（带成交额）失败后退到新浪 `stock_zh_index_daily`，各 3 次重试、1.2s 递增退避。
`ak.index_zh_a_hist` 与 `index_zh_a_hist_min_em` 在东财侧长期 RemoteDisconnected，已不可用。

**没同步就报错，不偷偷退回等权**：`resolve_benchmark` 发现指数没数据会直接抛错并给出同步命令。
这是故意的 —— 静默降级会让"跑赢沪深300"变成假话。

## 2. 成交质量统计（回测到底能不能成交）

回测最容易被质疑的一句是"这些单子当时根本成交不了"。现在每次逐日回测都会统计并挂在 `metrics.fill_quality`：

```
sell_attempts / buy_attempts        尝试卖出/买入的次数
sell_blocked_pct / buy_blocked_pct  被"市场不给成交"挡掉的占比（停牌 + 涨跌停）
sell_suspended / sell_limit_down    卖不出去的原因拆解
buy_suspended / buy_limit_up        买不进来的原因拆解
capped_by_volume                    被成交量参与率上限砍单的次数
capped_by_cash                      现金不足、买不满的次数
skipped_small_adjust                差额小于最小交易金额、引擎主动跳过（不是被挡）
stale_valuation_cells / pct         当天没收盘价、用最近价估市值的格子数与占比
```

沪深300 实测（mom_20d，2019-01~2026-11，逐日引擎）：

| 指标 | 值 |
|---|---|
| 卖出/买入尝试 | 56532 / 56850 |
| 卖出被阻断（停牌+跌停） | 0.34%（停牌 112、跌停 81） |
| 买入被阻断（停牌+涨停） | 0.34%（停牌 57、涨停 134） |
| 成交量受限 | 0 |
| 停牌日估值占比 | 0.18%（1014 格） |

读法：被阻断 0.34% 意味着策略的成交假设在 hs300 这种大票池里基本成立；停牌日估值 0.18% 说明净值几乎没有"虚"的成分。
小票池、极端行情下这两个数会明显上升 —— 那才是要警惕的时候。

向量引擎不做逐单撮合，`fill_quality` 里只有一句说明，页面上不显示该卡片。
`skipped_small_adjust` 单独列出、不算进"被阻断"：它是引擎主动省钱，不是市场不给。

## 3. 定时任务补跑

笔记本常在 17:30 关机/睡眠，日终任务就漏了。`scheduler.needs_catch_up()` 的判断：

- 周末 → 不需要
- 今天还没到收盘时间点 → 不需要
- 今天的 `job_runs` 已有 success → 不需要
- 其余（没跑过、跑了但 partial/failed）→ 需要

`loop()` 启动时若判定需要补跑，先打 warning 再同步执行一次 `run_daily`，失败只记日志不影响后续。
手动触发仍是 `POST /api/system/jobs/run`。

## 4. 日终任务新增「2.5 指数日线」

四步变五步：行情 → 指数日线 → 因子/信号 → 纸面账户 → 快照。指数同步对 `000300`/`000905` 逐个做，
失败写进 `errors` 不阻断后面的步骤 —— 指数挂了不该让整个日终失败，但也不能不吭声。

## 5. 池子没数据时的报错

以前是干巴巴的 "本地无行情数据"。现在一次说清四件事：池子名、成分总数、本地有几只有行情、缺多少只要拉多久：

```
池「zz500」共 500 只成分，本地 0 只有 2019-01-01~2026-11-30 的行情。
先在【数据中心 → 更新行情数据】选这个池拉一次，或
`python -m app.cli fetch --universe zz500 --provider akshare --start ... --end ...`（约 17 分钟）。
```

缺失比例超过 20% 时还会在日志里列出前 5 只代码，方便判断是不是某类标的整体缺（比如退市股、北交所）。

## 6. 登录限流

同一 IP + 用户名 60 秒内失败 5 次即返回 `429`，并告知还需等待多少秒；成功登录清零。
内存实现、无外部依赖，重启即清空 —— 单人本机场景够用，多用户上线要换 Redis。

## 7. PIT 财务因子的现状（明确说"没有"）

因子实验室页面已写明：当前因子全部来自行情（动量/波动/量价），**PIT 财务因子尚未接入** ——
`fundamentals` 表结构在，但没有任何数据源，也没有策略读它，所以这里不会出现 ROE、估值这类基本面因子。
与其让人以为有、点开全是空，不如直接写明。

## 本轮测试

`backend/tests/test_p5_benchmark_fills.py`（6 例）：指数基准曲线、指数缺数据报错、成交质量埋点、
向量引擎不适用说明、补跑判定、登录限流。

—— 全量 57 passed。
