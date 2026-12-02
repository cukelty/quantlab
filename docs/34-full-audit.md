# 34 · 全面审计（后端 / 前端 / 策略）

这轮不是"再修几个 bug"，而是把平台从头到尾过一遍：**哪些东西看起来对、其实是错的；哪些边界看起来有、其实没设防。**
每条都尽量做到"能复现、能验证、修完有测试"；修不动的写清楚为什么，不装作没看见。

结论先说：**研究结论层是干净的**（引擎因果性、策略契约、前后端接口都对得上），
问题集中在**多用户边界**和**运维副作用**——单机自用碰不到，一旦开账号或频繁重启就会露出来。

---

## 1. 范围与方法

| 层 | 看什么 | 方法 |
|---|---|---|
| 后端 | 鉴权、越权、输入校验、并发/调度、错误处理 | 读代码 + curl 实测 + SQLite 查询计划 |
| 策略 | 前视、参数契约、财务字段声明 | 前缀不变性回测（15 个策略 × 2 个截止日）+ 静态扫描 |
| 前端 | 接口契约、路由兜底、错误/空态、XSS、类型 | 路由表与调用点双向比对 + 构建 |
| 数据 | 索引、孤儿文件、表规模 | `PRAGMA index_list` + 文件与记录对账 |

基线：后端 73 个 py / 11,260 行，测试 24 个文件 / 2,781 行，前端 27 个 ts/tsx / 5,555 行，**94 个 API 路由**，16 个策略。

复现入口（都在仓库根目录）：

```bash
backend/.venv/bin/python scripts/audit/contract_check.py     # 契约体检（秒级）
backend/.venv/bin/python scripts/audit/prefix_invariance.py  # 前视体检（约 3 分钟）
cd backend && .venv/bin/python -m pytest -q -p no:cacheprovider
```

---

## 2. 后端：一个高危，四个越权

### #14【高】静态托管可读任意文件（已修）

`main.py` 的 SPA 兜底直接 `target = DIST / full_path` 然后 `FileResponse`，没有校验解析后的路径是否还在 `dist` 里：

```bash
curl --path-as-is "http://127.0.0.1:8000/..%2F..%2Fbackend%2Fapp%2Fcore%2Fconfig.py"
# 修复前：返回 """全局配置。   ← 源码
```

更糟的是这条路径不以 `/api/` 开头，**鉴权中间件直接放行**；多退几层就能读到 `.env`（数据源账号）、`data/meta/quantlab.db`（全部回测与用户表）。
修复：`resolve()` 后用 `is_relative_to(DIST)` 判断，不在 dist 内就回落到 `index.html`。修复后同一条 curl 返回前端入口 HTML。
回归测试：`test_spa_does_not_serve_files_outside_dist`。

### #15【中】回测收藏/标签可按 id 改别人的（已修）

`set_run_meta()` 只查 `SELECT 1 FROM runs WHERE id=?`，不校验 owner；而 `get_run()` 有 `_visible_owner()`。
普通成员知道 run_id 就能改别人的收藏和标签。
修复：与 `get_run` 共用同一套可见性判断（owner 或 `local`）。测试：`test_set_run_meta_rejects_other_users_run`。

### #16【中】纸面账户可越权读/交易/删除（已修）

`GET /api/paper/accounts/{aid}`、`/rebalance`、`DELETE` 都只按 id 操作，`get_account()` 没有 owner 校验；
列表接口却有 `_owner_filter()`——**列表看不到，不代表按 id 拿不到**。
修复：新增 `paper.service.require_visible()`，三个入口统一走它；不存在与无权访问都返回"账户不存在"，避免拿 id 探测。
顺带收紧列表：去掉 `owner_id IS NULL` 的口子（历史账户只有管理员可见）。
测试：`test_paper_account_requires_owner`。

### #17【中】实盘域完全没有归属隔离（已修）

`/api/live/*` 九个端点（下单、回填、撤销、导出、审计、对账）没有任何 owner/admin 校验，`live_orders` / `live_audit` 表也没有 `user_id` 列。
多人环境下，任何登录用户都能看全站实盘单、给别人的单子点"已成交"。
修复：**实盘模块在开启鉴权后仅管理员可用**（单机模式不设门槛）。理由：实盘清单是账户级敏感数据，做 per-user 需要给两张表加列 + 迁移，收益不如直接收口。
前端同步：非管理员不显示"实盘清单"菜单。测试：`test_live_is_admin_only_when_auth_enabled`。

### #18【中】分享链接可被"同链接持有人"枚举和撤销（已修）

`GET /runs/{id}/shares` 和 `DELETE /share/{token}` 没有归属校验。
分享出去的 URL 本身就带 run_id——拿到一条链接的人可以列出这份回测的**其它有效 token**，甚至全部撤销。
修复：两个端点都先过 `service.get_run()` 的可见性；撤销前先确认 token 对应的 run 可见。

### #19【低】`limit=-1` 会吐出整张表（已修）

SQLite 里 `LIMIT -1` 等于不限量。实测 `GET /api/backtest/runs?limit=-1` 返回全部记录。
修复：统一夹到 `[1, 2000]`。

### #20【低】跑测试会触发真实日终任务（已修）

`TestClient` 进入 lifespan 会启动 scheduler；如果当时已过 17:30 且当天没有 success 记录，就直接跑一遍真实日终：拉行情、推纸面账户、往生产库写 `job_runs`。
修复：`tests/conftest.py` 里 `SCHEDULER_ENABLED=0`。
效果不只是"干净"：**全量测试从 305 秒降到 4.85 秒**，因为不再等 175 只股票的行情超时。

### #21【低】每次重启都补跑日终（已修）

`needs_catch_up()` 只判断"今天有没有 success"。今天是 `partial`（部分数据源超时），于是**重启一次跑一遍**，审计期间实测触发了两次全量拉取。
修复：当天有记录但没成功时，一小时内不重复补跑；超过一小时仍允许自愈重试。测试：`test_catch_up_has_cooldown_after_failed_attempt`。

### #22【低】缺基础安全响应头（已修）

补了 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`。
没上 CSP：报告页有内联样式，硬加会把渲染搞坏，需要单独排期。

### #23【低】`quality_value` 多声明了一个用不到的基本面字段（已修）

`meta.fundamentals` 里有 `revenue_yoy`，代码只用 `roe` / `profit_yoy`。多声明会让引擎多加载一列 223 万行的面板。已删。

### 索引

| 表 | 之前 | 现在 |
|---|---|---|
| `runs` | 只有 `(strategy_id, created_at)` | 加 `created_at DESC`、`(user_id, created_at DESC)`：列表默认按时间倒序 + 按用户过滤 |
| `live_audit` | 无索引 | 加 `ts DESC` |
| `fundamentals` | 主键 `(market,symbol,report_period,announce_date,item)` | 查询计划确认走 `(market,symbol)` 前缀，不需要动 |

`runs` 193 行、`data/runs` 193 个目录，一一对应，无孤儿文件。

---

## 3. 策略：没有前视，但有一处"窗口无关"的隐性偏差

### 3.1 前缀不变性：15/15 精确通过

做法：同一策略、同一区间起点，分别跑到 2023-12-31 和 2025-12-31；**2023 年底之前的净值必须逐日相同**。
任何差异只能来自前视、全窗口信息或不可复现。

结果：**15 个策略全部 `max_rel_diff = 0.000e+00`**（1,214 个交易日逐日比对），包括用了财务数据的 `accrual_quality` / `earnings_accel` / `value_quality`。
`index_ma_timing` 走指数模式、接口不同，未纳入本轮，需单独验。

脚本：`scripts/audit/prefix_invariance.py`（默认 demo 池，约 3 分钟）。这条现在可以当"改完策略先跑一遍"的常规体检。

### 3.2 参数与财务字段契约：全部一致

静态扫描 16 个策略：代码里读的 `ctx.params[...]` 全部在 `params_schema.properties` 里；用到的 `fund_*` 全部在 `meta.fundamentals` 里声明。
脚本：`scripts/audit/contract_check.py`（同时检查前端调用的接口是否存在）。

### 3.3【待决策】数据质量门禁与窗口无关

`gate()` 读的是 `datasets.quality`——按**全部历史**体检的结论，不区分回测区间。
实测 hs300 里 `000792` 因"468 天缺口"被整段排除；这个缺口在 2020–2021 年，但一个 2022 年之后的回测也同样排除它。

影响有两面：

- 保守的一面：不会把坏数据放进回测；
- 不保守的一面：**补一次数据，历史回测结果可能变**（某只票从 broken 变 ok）；而且用"未来才知道的数据问题"去否决过去，本质上是一种信息泄漏，只是方向偏保守。

可选修法：把门禁改成"只检查与 `[start-预热, end]` 重叠的缺口"，`datasets.issues` 需要带缺口区间（现在只有一句自然语言描述）。
这件事会动数据体检的落库结构，本轮不做，先记录。

---

## 4. 前端：契约一致，缺的是兜底和类型

- **接口契约**：77 条 `/api` 引用全部能在后端路由表里找到；反向有 10 个端点前端未使用（附件归因、对账、日历、指纹、指数分红同步、退市导入、PIT as-of 等），多为运维/高级功能，不算缺陷，列在 `contract_check.py` 的输出里。
- **404 兜底（已补）**：之前访问不存在的路径是一片空白；现在有 `Result 404` 页面和"回总览"。
- **实盘菜单（已改）**：非管理员隐藏，避免点进去吃 403。
- **XSS**：没有 `dangerouslySetInnerHTML` / `innerHTML`，报告页是后端渲染的独立 HTML。
- **定时器**：6 处 `setInterval/setTimeout`，4 处显式清理；未清理的两处是"点一次、轮询到结束"的局部循环（最多 24–60 次），组件卸载后会多跑一会儿，不构成泄漏。
- **类型（未修）**：`tsconfig` 是 `strict: false`、无 ESLint，`any` 173 处。翻 strict 会产生大量报错，属于独立工程，不在本轮硬上；先记录为技术债。
- **错误处理**：页面普遍 `catch → message.error`，没有全局 unhandledrejection 兜底；可接受。

---

## 5. 没修 / 需要拍板的

| # | 项 | 当时的判断 / 后续 |
|---|---|---|
| 24 | 质量门禁窗口无关（§3.3） | **已在 `docs/35` W1 修复**：`spans` + `issue_spans` + 窗口相交判定；评审纠正了"预热期"和"000792 是脏数据"两处误判 |
| 25 | 结论墙是全局 JSON，不按用户隔离 | **已修（W2）**：保持共享设计，接口返回 `scope:"global"`，界面明确声明 |
| 26 | 登录只发 token，`ql_session` cookie 是死代码 | **已修（W3）**：登录下发 HttpOnly cookie，cookie 写请求加 CSRF 校验，Bearer 兼容 |
| 27 | 前端 `strict: false`、无 ESLint | **已修（W4）**：strict + lint 全开，build 真跑 tsc；270 个 any 暂为 warn |
| 28 | `live_orders` / `live_audit` 无 `user_id` | **已修（W5）**：复用纸面账户 owner，不新增列；历史 `local/NULL` 归首个管理员 |
| 3/13 | PIT 成分、单日快照噪声 | 老问题，见 `docs/09` #3/#13 与 `docs/32` §5，未变 |

另外两条"看着像问题、实测不是"的，记下来省得下次再查：

- **`tasks.py` 的 `IN ({ph})` 拼接**是占位符拼接，不是注入。
- **CORS** 默认只有两个 localhost:5173，不是通配；密码是 pbkdf2 20 万轮 + 随机盐，登录有按 IP+用户名的节流。

---

## 6. 本轮补上的东西

| 类型 | 内容 |
|---|---|
| 体检脚本 | `scripts/audit/prefix_invariance.py`（前视）、`scripts/audit/contract_check.py`（策略/接口契约） |
| 回归测试 | `tests/test_p9_isolation.py`（4 条：文件越界、回测 IDOR、纸面 IDOR、实盘门禁）+ 调度冷却 1 条 |
| 测试基建 | `tests/conftest.py` 关掉 scheduler，测试不再碰生产库 |
| 安全 | 路径归属校验、owner 校验 ×3、分享链接归属、响应头、limit 夹取 |
| 运维 | 日终补跑 1 小时冷却、3 个索引 |
| 前端 | 404 页、实盘菜单按角色隐藏 |

验收：`196 passed`（原 191 + 5）、`ruff` 干净、`npm run build` 通过、漏洞 curl 复现由"返回源码"变为"返回前端入口"。

> 后续（`docs/35` 落地后）：`207 passed`、`ruff` 干净、`tsc`/ESLint 通过，五项整改完成。

---

## 7. 复现命令

```bash
# 1) 文件读取（修复后应返回 HTML，不含 "全局配置"）
curl -s --path-as-is "http://127.0.0.1:8000/..%2F..%2Fbackend%2Fapp%2Fcore%2Fconfig.py" | head -c 120

# 2) limit 夹取（应远小于全表）
curl -s "http://127.0.0.1:8000/api/backtest/runs?limit=-1" | python3 -c "import sys,json;print(len(json.load(sys.stdin)))"

# 3) 契约 + 前视
backend/.venv/bin/python scripts/audit/contract_check.py
backend/.venv/bin/python scripts/audit/prefix_invariance.py

# 4) 全量测试（应在 10 秒内完成，且 job_runs 不新增记录）
cd backend && .venv/bin/python -m pytest -q -p no:cacheprovider
```

---

## 8. 一句话总结

这轮把"能被利用的"和"会悄悄改变结论的"分开了：
前者（文件读取、四类越权）已修并有测试；后者只找到一处（质量门禁窗口无关），影响方向偏保守，先记录不动刀。
平台现在可以放心开多用户，也可以放心重启。
