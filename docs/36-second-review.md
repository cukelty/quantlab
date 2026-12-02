# 36 · 第二轮多专家评审报告 + 逐条处置结论

> 本文是第二轮评审（在 `docs/34` 全面审计、`docs/35` 整改方案之后）的收口文档：
> 汇总四位专家在同一基线 HEAD 上的只读评审意见，逐条给出处置结论、修复落点与回归测试对应关系，
> 并记录本轮最终验证证据与排查过程。
>
> - 仓库：`/Users/litianyuan/Documents/quantlab`
> - 评审起点 HEAD：`e2ec9f0d9297d15d8a065141c2e3821f8a81dd6b`（分支 `master`，工作区干净）
> - 评审性质：只读——不改代码、不 `git add/commit/checkout/stash`、不起服务、不触发日终任务或全市场拉数
> - 本文数字来源：`review-A.md`（安全/后端）、`review-B.md`（前端契约/回测方法论）、`remediation-log.md`（本轮实际改动与终态验证）；输入中没有的数字一律标注"未测"，不补估。
> - 同批另两份评审（量化因子 QuantA、量化统计 QuantB）的结论不在本文逐条展开，其落地项见 `remediation-log.md` §三/§四，合并分析见 `docs/37-quant-review-synthesis.md`。

---

## §0 本轮怎么做的

### 0.1 先冻结仓库，做完四份评审再动手

本轮流程刻意分成两段：**先冻结基线完成全部评审，再统一进入整改**。原因是评审意见的可复核性依赖 `file:line` 锚点：

1. 四份评审（A 安全/后端、B 前端契约/回测方法论、QuantA 因子与组合、QuantB 方法论与统计）全部在同一个 HEAD（`e2ec9f0d`）上只读走读 + 沙箱实测；同一条路由、同一个函数在四份报告里引用的行号可以互相印证。
2. 如果边评边改，函数增删会导致行号漂移：后一份评审引用的行号可能指到别的语句，整改时"报告说的位置"和"代码实际位置"对不上，回归测试也无法按意见落地。
3. 整改阶段集中动手后，本文 §5 把每条已修项映射到测试文件与用例；评审行号锚定的是评审时点的快照，整改后工作区行号已有移动，定位以"文件:函数"为准（见附录 A.2）。

### 0.2 评审范围与基线

| 项 | 值 | 来源 |
|---|---|---|
| Git HEAD | `e2ec9f0d9297d15d8a065141c2e3821f8a81dd6b`（`master`，`git status --porcelain` 无输出） | review-A §0 / review-B §0 |
| 运行时 | Python 3.12，venv `backend/.venv`，pandas 2.2.3 | review-A §0 / review-B 文末 |
| 评审基线测试 | `pytest -q`：209 passed，1 warning（review-A 记 5.01s，review-B 记 4.97s） | review-A §0 / review-B §0 |
| 评审基线 lint | `ruff check app tests`：All checks passed | review-A §0 |
| 评审基线契约 | 策略 16 个 · 前端静态接口引用 37 条 · 后端 `/api` 路由 84 条 · 契约一致 | review-A §0 / review-B §0 |
| 评审数据面板 | demo 30 只 / hs300 300 只 / zz500 500 只；2019-01-02 ~ 2026-12-02，1920 个交易日（临时副本） | review-B §0 |
| 前端基线 | build 通过、0 error / 270 warning（评审时未重跑构建，沿用既有基线） | review-B §0 |

评审覆盖的生产库只读抽样（`immutable=1` 只读连接，未做任何写入）：

| 表 | 行数 | 表 | 行数 |
|---|---:|---|---:|
| users | 0 | live_orders | 2 |
| runs | 224 | live_audit | 16 |
| paper_accounts | 1 | tasks | 123 |
| experiments | 0 | share_links | 1 |

### 0.3 只读纪律

- 评审未修改仓库内任何文件；所有写入型验证在 `$TMP/ql_review_*` 临时目录完成（覆盖 `DATA_DIR/DB_PATH/RUN_DIR/STRATEGY_DIR`），临时探针脚本留在评审 agent 工作区，未落入仓库。
- 整改阶段的改动均在工作区完成，未 `git add/commit`；本文不代表任何提交状态。
- 本轮未重启服务、未跑全量回测；验证证据见 §6。

### 0.4 编号与严重度口径

- 专家 A（安全/后端）：`A-H*` 高危、`A-M*` 中危、`A-L*` 低危，共 22 条（高 1 / 中 6 / 低 15）。
- 专家 B（前端契约/回测方法论）：`B-H*` 高危、`B-M*` 中危、`B-L*` 低危，共 22 条（高 2 / 中 9 / 低 11）。
- 处置三档：**已修**（本轮落地并有对应回归验证）、**不修**（保持现状，理由与可验证标准见 §4）、**backlog**（记录挂起，触发条件或前置依赖见 §4）。部分条目为"已修 + 残余 backlog"，主档计入已修，残余项在 §4 单列。

---

## §1 结论摘要

### 1.1 数量汇总

| 面 | 高危 | 中危 | 低危 | 合计 | 已修 | 不修 | backlog |
|---|---:|---:|---:|---:|---:|---:|---:|
| A 安全/后端 | 1 | 6 | 15 | 22 | 13 | 3 | 6 |
| B 前端/方法论 | 2 | 9 | 11 | 22 | 16 | 3 | 3 |
| **合计** | **3** | **15** | **26** | **44** | **29** | **6** | **9** |

> 计数口径：B-M3（DSR 试验次数）与 B-H2（vector 引擎）本轮落地的是披露层与引擎选择/标注层，残余的口径对齐与撮合阻断进 backlog，主档计入已修。
>
> 另有本轮自查新发现 **F-01**（指数择时策略误入组合入口的入口校验），不在四位专家 44 条意见之内，单列于 §2.3，处置：已修。

### 1.2 一句话总体判断

回测 / paper / live 三条主链路的归属校验在评审基线上基本到位，本轮缺口集中在**旁路端点的归属遗漏**（归因重算、任务、实验）、**数据面角色未分层**，以及**大池回测混用两套成交假设**；44 条意见中 29 条本轮落地，最高危的跨用户改写他人回测结果（A-H1）已堵死并有回归测试，剩余不修项均有明确的部署形态或口径取舍依据，backlog 项写清了触发条件。自查另发现 1 条入口误用报错不友好问题（F-01），已修并补回归用例。

### 1.3 本轮终态验证（数字来自 remediation-log §五）

| 验证项 | 终态结果 |
|---|---|
| 后端测试 | **240 passed**（`test_p11_second_review.py` 24 个测试函数 + `test_strategies_ext.py` 7 条；含 F-01 入口拒绝用例） |
| 后端 lint | `ruff check backend/app backend/tests scripts/audit`：**All checks passed** |
| 前端构建 | `npm run build` 通过 |
| 前端 lint | `npx eslint src`：**0 error / 265 warning**（warning 基线 270） |
| 契约校验 | **18 策略** · 前端静态接口引用 35 条 · 后端 `/api` 路由 86 条 · **契约一致**（含 guide 校验） |
| 前缀不变性（终态确认，引擎 1.6.1、按 PID 重启后的新进程） | demo **17/17**、hs300 **17/17**，`max_rel_diff` 全 `0.000e+00`，1214 个共同交易日；hs300 `buy_hold` 此前 0.77% 的 DIFF 已彻底消除（排查过程见 §6.3） |

> 评审基线（16 策略 / 37 引用 / 84 路由 / 209 passed）与终态（18 策略 / 35 引用 / 86 路由 / 240 passed）是前后两个时点的数字，差异来自本轮策略扩充、前端死方法清理与测试新增，不构成矛盾（附录 A.3）。

### 1.4 诚实标注

- 前缀不变性的成分快照只有 **2026-11-30 单日**；跨池结论带 ±5pp 量级噪声，不能外推为全区间因果性证明。
- 本轮新增的两个策略 `max_lottery`、`turnover_shock` 均判 **negative**（跑输同池等权），实测数字见 §7.3，照实回填，未做美化。
- 本文不使用"显著提升""大幅优化"这类无数字结论；所有效果判断均附测试、命令或实测指标。

---

## §2 安全与后端（专家 A）逐条结论

### 2.1 逐条总表

> "问题"一句话保留评审报告的 `file:line`（锚定 HEAD `e2ec9f0d` 快照）；"修在哪"给整改后的文件:函数；回归测试格式为 `测试文件::用例名`。未单列回归用例的条目明确标注。

| 编号 | 严重度 | 问题（一句话，含位置） | 处置 | 修在哪（文件:函数） | 回归测试 |
|---|---|---|---|---|---|
| A-H1 | 高 | 归因重算接口缺归属校验：`POST /api/backtest/runs/{run_id}/attribution` 直接调 `recompute_attribution`，跨用户可改写他人 `result.json`，且 `run_id` 拼路径未做字符校验（`backtest/router.py:209-216`；`backtest/service.py:1205-1230`） | 已修 | `backtest/router.py::recompute_attribution_endpoint`（先 `get_run` 可见性校验）；`backtest/service.py::recompute_attribution`（正则白名单 + `is_relative_to` + `_write_json_atomic`） | `test_p11_second_review.py::test_attribution_rejects_other_users_run`；`::test_attribution_rejects_path_traversal`；`::test_attribution_writes_atomically` |
| A-M1 | 中 | 任务系统无归属校验：`tasks` 表无 `owner_id`，`list/get/cancel/purge` 全不按当前会话过滤，成员可读他人任务 payload/result、取消他人任务、全局清理记录（`system/router.py:95-120`；`infra/tasks.py:156-195`） | 已修 | `infra/db.py`（tasks 表 `owner_id` + `_migrate` ALTER，索引建在补列之后）；`infra/tasks.py::runner.submit/get/list/cancel/purge`（`owner`/`see_all` 过滤，purge 仅清 success/failed/cancelled） | `test_p11_second_review.py::test_tasks_are_scoped_to_owner` |
| A-M2 | 中 | 实验 saved 无归属字段：`GET/POST /experiment/saved` 全表读写，成员可见他人实验名称、备注、关联 run_ids（`experiment/router.py:50-63`；`infra/db.py:222-228`） | 已修 | `experiment/router.py::_owner_filter`（单机不限 / 管理员全部 / 成员仅自己）；`save` 写入归属；顺带修实验 id 秒级时间戳撞主键（加 `uuid4().hex[:4]`） | `test_p11_second_review.py::test_experiments_are_scoped_to_owner` |
| A-M3 | 中 | 报告页门控条件误用遗留 `auth_password`：会话鉴权模式下未登录访问者知道 `run_id` 即可打开报告 HTML（`backtest/router.py:125-142`，判断在 136 行） | 已修 | `backtest/router.py` 报告路由：判断改为 `auth.auth_required()`；先 `share.check(token, run_id)`，再 `get_run(run_id, enforce=not bool(shared))` | `test_p11_second_review.py::test_report_requires_login_without_share_token` |
| A-M4 | 中 | 数据同步/写入类接口未做管理员校验：成员可触发全市场拉数、财务同步、体检、日终任务并改写本地行情/成分/退市/指数数据（`market/router.py` 多个端点；`market/universe_router.py:31-38`；`system/router.py:52-69`） | 已修（限流残余 backlog） | `market/router.py`、`market/universe_router.py`、`system/router.py` 写/同步端点统一加 `_require_admin()`（`auth_required() and not is_admin()` → 403，单机放行） | `test_p11_second_review.py::test_market_sync_requires_admin` |
| A-M5 | 中 | 本人重置密码旁路旧密码校验且不清会话：`/users/{uid}/password` 既不验旧密码也不吊销会话，与 `/me/password` 语义不一致（`auth/router.py:131-137`；`auth/service.py:181-184`） | 已修 | `auth/service.py::set_password(..., revoke_sessions=True)`（重置后吊销该用户全部会话，密码长度 ≥6）；`auth/router.py` `/users/{uid}/password` 改为管理员专属，成员自助走 `/api/auth/me/password` | `test_p11_second_review.py::test_self_password_reset_endpoint_is_admin_only`；`::test_admin_reset_revokes_sessions` |
| A-M6 | 中 | `/api/market/bars` 的 symbol/market/freq 无字符白名单，路径拼接可穿越读取 bars 目录外 parquet（`market/storage.py:23-26`；`market/router.py:157-169`；`market/service.py:235-236`） | 已修 | `market/storage.py`：`MARKET_RE/FREQ_RE/SYMBOL_RE` 白名单正则 + `bars_path()` 内 `is_relative_to(bars_dir)`；router 透传 market/freq 并把 `ValueError` 转 400 | `test_p11_second_review.py::test_bars_rejects_path_traversal` |
| A-L1 | 低 | 因子分析参数无边界校验：`horizon/groups/factors` 无 `ge/le` 与长度上限，越界在 `qcut/range` 抛 500；分析在请求线程同步重算（`factor/router.py:12-19,28-37`；`factor/service.py:9-11,28-29`） | 已修（队列化残余 backlog） | `factor/router.py`：`horizon` 1~60、`groups` 2~20、`factors` `max_length=20`（pydantic Field 边界，请求层拒绝） | 未单列回归用例（输入未提供对应测试用例名） |
| A-L2 | 低 | 登录限流为纯内存、按 IP+用户名；用户不存在时不跑伪哈希，存在用户枚举时序侧信道（`auth/service.py:207-235,240-245`；`auth/router.py:50-58`） | backlog | — | — |
| A-L3 | 低 | 会话 Cookie 安全属性偏弱：无 `__Host-` 前缀；`Secure` 按 `request.url.scheme` 判断，反代终止 TLS 时漏带；TTL 7 天无空闲超时（`auth/router.py:62-66`） | 不修（上反代/公网前复查） | — | — |
| A-L4 | 低 | `result.json` 非原子写；读取时 JSON 解析未兜底，损坏文件导致详情接口 500（写 `backtest/service.py:509`；读 `service.py:891`） | 已修 | `backtest/service.py::_write_json_atomic`（临时文件 + replace）；`get_run` 解析 `result` 包 try/except，损坏时降级 `result=None, result_corrupt=True` + warning | `test_p11_second_review.py::test_corrupt_result_json_degrades`；`::test_attribution_writes_atomically` |
| A-L5 | 低 | 任务失败后 `runs` 记录滞留 `running`，无回收/对账；进程重启只回收 tasks 表不回收 runs（`backtest/service.py:421-431,510-514`；`_abort_run` 仅取消路径） | 已修 | `backtest/service.py::_recover_run_on_failure` 装饰器：失败分支把 ctx.run_id 对应 runs 行 `running→failed` | `test_p11_second_review.py::test_failed_task_marks_run_failed` |
| A-L6 | 低 | paper 调仓 / live 成交存在并发 TOCTOU：无行锁或乐观锁，读后写可致现金/持仓背离、累计成交超委托（`paper/service.py:194-237`；`live/manual.py:133-159`） | backlog | — | — |
| A-L7 | 低 | 删除用户不清理业务数据；SQLite 外键未开启，runs/paper/live 等表残留孤儿记录（`auth/service.py:187-190`；`infra/db.py:240-244`） | 不修（待产品决策） | — | — |
| A-L8 | 低 | 实盘订单 CSV 导出未做公式注入转义：`= + - @` 开头单元格被 Excel/WPS 当公式执行（`live/manual.py:169-178`） | 已修 | `live/manual.py::_csv_safe()`：首字符为 `= + - @` 的单元格加前导单引号 | `test_p11_second_review.py::test_csv_export_escapes_formula_cells` |
| A-L9 | 低 | 内部异常文本经任务 error 字段 / 502 响应回显，可能暴露内部路径与数据源报错细节（`infra/tasks.py:150`；`market/router.py:52-53`；`market/index_sync.py:93,108`） | 不修 | — | — |
| A-L10 | 低 | 安全响应头不全；`/config` 暴露数据目录绝对路径；无 CSP / Permissions-Policy / HSTS（`main.py:89-99`；`system/router.py:38`） | backlog | — | — |
| A-L11 | 低 | 金额以 float 累加，多次调仓后二进制精度漂移；对账只对股数不对金额（`paper/service.py:213,233-234`；`live/broker.py:37`；`backtest/rules.py`） | backlog | — | — |
| A-L12 | 低 | 结论墙写/导出对任意登录成员开放，导出直接写 `docs/findings.md`，无审计留痕（`system/router.py:142-165`；`system/findings_store.py:247-281`） | backlog | — | — |
| A-L13 | 低 | 策略子进程超时只终止直接子进程；`RLIMIT_AS` 在 macOS 支持不完整，内存上限主要靠进程隔离兜底（`backtest/sandbox.py:63-69`；`backtest/worker.py:24-32`） | backlog | — | — |
| A-L14 | 低 | 过期会话记录从不清理：`purge_expired` 定义后无调用方，表只增不清（`auth/service.py:279-283`） | 已修 | `main.py::lifespan` 启动时调用 `auth.purge_expired()` | 未单列回归用例（输入未提供对应测试用例名） |
| A-L15 | 低 | paper 账户创建对现金/参数无边界校验：负现金、超大金额可入库，params 键值长度未约束（`paper/router.py:12-16`；`paper/service.py:59-71`） | 已修 | `paper/router.py::AccountRequest.cash`：`Field(1_000_000.0, gt=0, le=1e12)` | 未单列回归用例（输入未提供对应测试用例名） |

> 编号勘误：`remediation-log.md` §一 已修清单里 A-L8 / A-L14 / A-L15 三个标签与内容循环对调（CSV 转义对应评审 A-L8、现金边界对应 A-L15、过期会话清理对应 A-L14）。本文按内容归位，详见附录 A.1。

### 2.2 高危展开：A-H1 归因接口 IDOR + 路径穿越

#### 2.2.1 攻击路径（评审沙箱双用户实测）

评审在沙箱建双用户（admin / member），admin 名下有 run `adminrun000001`，实测序列：

```text
A1 GET detail as member -> 404 (期望 404)            # 对照：读路径有归属校验
A2 POST attribution as member -> 200 body={"applicable":false,"reason":"因子序列或收益序列为空"}
A2 result.json 含 attribution 段: True                # admin 的文件被 member 的请求回写
A3 GET shares as member -> 404                        # 对照：分享列表有归属校验
```

同模块的详情 / 收藏标签 / 删除 / 容量 / 成本敏感性都经过 `get_run(run_id)`（默认 `enforce=True`，按 `user_id` 过滤）；唯独归因重算这条路由直接调用服务层 `recompute_attribution`，服务层只按文件是否存在判断，**完全没有归属校验**。于是成员 A 拿成员 B 的 `run_id` 调这个接口，可以触发对 B 的 `result.json` 原地重算，覆盖 `attribution` / `credibility` 段。

影响分两层：

1. **跨用户完整性破坏**：他人回测报告的结论段可被静默改写；
2. **路径穿越落点**：该函数直接拼文件路径 `settings.data_dir / "runs" / run_id / "result.json"`，`run_id` 未做字符/归属校验，是路径穿越的潜在落点（与 A-M6 同类）。

#### 2.2.2 修法：三重防线 + 原子写

本轮修复按"先挡住人、再挡住串、最后保证写不坏"叠了三重防线：

1. **可见性校验（归属防线）**：路由入口先 `service.get_run(run_id)`（带当前会话可见性过滤）；`d is None` 即抛 `PermissionError`（路由映射 403/404），与 `delete_run` / `cost_sensitivity` 保持同一套可见性语义。member 对他人 run 调用不再进入重算逻辑。
2. **正则白名单（字符防线）**：`recompute_attribution` 内对 `run_id` 做 `re.fullmatch(r"[0-9a-f]{6,32}")` 白名单；含 `..`、`/`、空格、反斜杠、大写或其他字符的 id 直接拒绝，不进入路径拼接。
3. **`is_relative_to`（路径防线）**：解析后的路径断言 `Path.is_relative_to(root)`，与 `main.py:219-221` SPA 托管既有写法一致；白名单之外的异常字符即使绕过正则，也无法解析到 `runs` 目录之外。

#### 2.2.3 为什么 `result.json` 改写必须原子写

归因重算要回写他人（或本人）run 的结果文件。如果沿用"直接 `write_text` 落盘"：

- 进程被 kill / 中断 / 断电时会留下半截 JSON，文件损坏后详情接口解析抛 `JSONDecodeError`（评审实测：写入 `{not json` 后 `get_run` 直接抛异常，上抛 API 层即 500）；
- 回写中途失败会让原结论段与新结论段混在同一文件，比不写更难排查。

因此回写改走 `_write_json_atomic`：先写同目录临时文件，落盘完成后 `replace` 原子替换 `result.json`；对照既有先例——`storage.py:45-47`（parquet tmp+replace）、`findings_store.py:194-196`（JSON tmp+replace）。回归用例 `test_attribution_writes_atomically` 额外断言：成功回写后目录下不留 `*.tmp` 临时垃圾。

#### 2.2.4 回归断言点

- admin 建 run；member 带 Bearer `POST /api/backtest/runs/{admin_run}/attribution` → 404/403；
- 回读 admin 的 `result.json`，断言不含新写入的 `attribution` 段；
- 路径穿越 id（`../../etc`）在服务层抛 `RuntimeError`；
- 对照：member 对自己的 run 调用成功。

### 2.3 本轮自查新发现：F-01 指数择时策略误入组合入口，报错不可读

> 本条**不在四位专家的 44 条评审意见内**，是本轮对 18 个策略 × 2 个池做全量复测时自查发现的：两条失败记录都指向 `index_ma_timing`，查 `tasks.error` 定位到根因。

| 编号 | 严重度 | 问题（一句话，含位置） | 处置 | 修在哪（文件:函数） | 回归测试 |
|---|---|---|---|---|---|
| F-01 | 自查项（未评级，入口校验/可用性） | `index_ma_timing` 这类返回「仓位序列」（`pd.Series`，0~1）的指数择时策略，从组合入口 `POST /api/backtest/run`（`universe=index:000300`）提交后，一路走到 `_normalize_weights`，抛 pandas 底层错误 `Series.reindex() got an unexpected keyword argument 'columns'`；用户既看不懂也不知道该换哪个入口（`backtest/engine.py` 归一化段） | 已修 | `backtest/engine.py::run_backtest`：归一化之前判断 `isinstance(weights, pd.Series)`，抛中文 `ValueError`，指明只能走指数回测入口 `/api/backtest/run-index`（仓位 × 指数收益，不撮合） | `test_p11_second_review.py::test_position_series_strategy_rejected_on_portfolio_entry` |

#### 2.3.1 问题细节

指数择时策略（如 `index_ma_timing`）输出的是一条 0~1 仓位序列，随时间在空仓/满仓之间切换；组合引擎期待的是选股布尔矩阵或权重矩阵（行=交易日、列=标的）。两类入口的语义不同：

- **组合入口** `POST /api/backtest/run`：选股权重矩阵 → 逐日逐单撮合（整手/停牌/涨跌停/T+1/量能上限）；
- **指数入口** `POST /api/backtest/run-index`：仓位序列 × 指数收益，不撮合。

从组合入口提交仓位序列时，引擎把 Series 当成二维权重矩阵去 `reindex(columns=symbols)`，pandas 直接抛 `Series.reindex() got an unexpected keyword argument 'columns'`。报错是底层库信息，既没有说明策略类型，也没有提示正确入口。

#### 2.3.2 修法与回归断言

- `run_backtest` 在归一化之前先判 `isinstance(weights, pd.Series)`，命中即抛中文 `ValueError`：说明该策略返回「仓位序列」、属指数择时策略，只能通过 `/api/backtest/run-index` 提交；组合入口只接受选股或权重矩阵。
- 回归用例构造一条 `pd.Series` 权重走组合入口，断言：报错文案含「仓位序列」与「run-index」；`columns` 不再出现在报错里（不再是 pandas 底层报错）。

#### 2.3.3 发现方式与边界

- 发现方式：18 个策略 × 2 池全量复测，仅 `index_ma_timing` 两条失败；从任务 `error` 字段读到上述 pandas 报错后定位。
- 边界：本条只修"入口误用的报错可读性与引导"；指数择时策略本身的信号逻辑未改动。`index_ma_timing` 在前缀不变性脚本中本就按指数模式单列检验（`SKIP = {"index_ma_timing"}`）。

---

## §3 前端与回测方法论（专家 B）逐条结论

### 3.1 逐条总表

| 编号 | 严重度 | 问题（一句话，含位置） | 处置 | 修在哪（文件:函数/组件） | 回归测试 |
|---|---|---|---|---|---|
| B-H1 | 高 | `quality_value` 的 `quarterly` 调仓枚举会直接崩溃：schema enum 声明 `quarterly`，引擎 `context.rebalance_dates` 只认 daily/weekly/monthly，选中提交必然 `ValueError`（`strategies/quality_value/meta.json`；`backtest/context.py:54`；`strategies/quality_value/strategy.py:15`） | 已修 | `backtest/context.py::rebalance_dates`：补 `quarterly` 分支，`cal.to_period("Q")` 每组取最后一个交易日（3/6/9/12 月季末） | `test_p11_second_review.py::test_quarterly_rebalance_is_supported`；`::test_quarterly_enum_strategies_are_runnable` |
| B-H2 | 高 | ≥300 只自动走 vector 近似引擎：成交/成本为一阶近似，与 loop 引擎数字不可并列对比；大池结论建立在宽松成交假设上（`backtest/service.py:146`；`config.py:75` 阈值 300；`engine_vec.py:97-101,108,119-120`） | 已修（披露 + 引擎选择；成本对齐/阻断残余 backlog） | `backtest/service.py::_pick_engine`：`auto` 一律 `loop`，`vector` 仅显式请求；`config.vector_engine_threshold` 保留但停用；run id 用解析后的实际引擎参与哈希；payload 增 `engine_note`（中文一句）+ `engine_approximate`（bool），`list_runs` 同步返回；前端 `EngineBadge` 徽标 | `test_p2_capability.py::test_engine_auto_selection`；`test_p2_capability.py::test_vector_engine_matches_loop_engine`（宽松一致性门槛保留） |
| B-M1 | 中 | walk-forward 样本外换手取值键名错误：`metrics.get("turnover")` 恒为 `None`，指标字典实际键是 `annual_turnover`（`backtest/walkforward.py:127`；`metrics.py:106`） | 已修 | `backtest/walkforward.py`：`test_turnover` 改取 `r.metrics.get("annual_turnover")` | `test_p11_second_review.py::test_walkforward_reports_turnover` |
| B-M2 | 中 | DSR 的样本期数/偏度/峰度取了扫描结果第一行，而非最优组合自身（`service.py:739` `best=max(ok_rows,key=sharpe)`；`:744-746` 取 `ok_rows[0]`） | 已修 | `backtest/service.py::run_sweep_task`：DSR 入参改用最优组合行的 `periods/daily_skew/daily_kurt_excess` | `test_p11_second_review.py::test_sweep_dsr_uses_best_row_stats` |
| B-M3 | 中 | DSR 试验次数只数本次扫描成功组合，跨扫描/跨策略尝试不计入，多重检验惩罚偏轻（`service.py:732-733` `n_trials=len(ok_rows)`） | 部分已修（披露）；累计试验次数 backlog | `backtest/service.py`：sig 增 `n_trials_scope` 说明"本次扫描成功组合数，不含历史/其它策略" | `test_p11_second_review.py::test_sweep_dsr_uses_best_row_stats`（断言 `n_trials_scope` 文案） |
| B-M4 | 中 | 年化收益按 365 自然日、波动率按 252 交易日；Sharpe 分子用几何 CAGR 且不扣 rf，口径与标准 Sharpe/IR 不一致（`metrics.py:17,41,42,75`） | 不修（保持现状 + 文档化） | —（docs/05 已写明偏保守口径） | — |
| B-M5 | 中 | 实验对比图曲线未归一到同起点、未按日期对齐，对比表缺池子/成本/基准列（`Experiments.tsx:71,81,86-89`；`experiment/router.py:46,37-44`） | 已修 | 后端 compare 曲线按日期 outer join、每条首日归一 1.0，行内补 `universe/benchmark/cost_config`；`Experiments.tsx` 曲线统一 dates 轴 + nav 归一 + 池子/基准/引擎/成本列 + 不可比告警 | 前端组件层；后端归一/对齐无专项单测（输入未提供用例名） |
| B-M6 | 中 | 请求无 AbortController：切换策略/池子/区间时旧响应可能覆盖新状态（`api/client.ts:18-38`；`BacktestCenter.tsx:168`；`StrategyDetail.tsx:29-39`） | 已修 | `api/client.ts`：`signal` 透传 + `isAbortError`；`StrategyDetail/BacktestCenter/Experiments/RunDetail/PaperTrade` 加 seqRef 竞态保护 | client 层 signal 透传；组件乱序竞态未单列单测（输入未提供用例名） |
| B-M7 | 中 | 任务轮询 interval 未在卸载时清理，不看任务完成态，固定次数硬编码；`waitTask` 无限循环无超时（`client.ts:178-185`；`DataCenter.tsx:373-378,413-417`；`Settings.tsx:180-184`） | 已修 | `client.ts::waitTask(taskId,{timeout,interval,onProgress,signal})` 按终态结束；轮询 `timersRef` 统一 cleanup；卸载时取消 | 组件卸载后不再 setState 的断言未单列（输入未提供用例名） |
| B-M8 | 中 | 并发请求同时 401 时重复触发跳转，无去重锁（`client.ts:24-26,11-15`） | 已修 | `api/client.ts`：模块级 `redirecting` 单飞标志，跳转后置位，其他 401 直接 reject | 并发 401 只跳转一次的断言未单列（输入未提供用例名） |
| B-M9 | 中 | 多个页面池子硬编码 `demo`；回测中心下拉只给 demo/hs300，后端支持的 zz500/zz1000/all/custom 未暴露（`Validation.tsx:70,76`；`FactorLab.tsx:46`；`PaperTrade.tsx:34`；`Experiments.tsx:50,97`；`StrategyDetail.tsx:206`；`DataCenter.tsx:171`；`BacktestCenter.tsx:295`） | 已修 | `components/UniverseSelect.tsx` 共享池子选择组件，对齐后端 `resolve_universe` 可用集合；上述表单硬编码 `demo` 全部替换；默认值仍可 demo | 契约脚本 `contract_check.py`（前端表单 universe 取值 ⊆ 后端可用集合） |
| B-L1 | 低 | `state_switch_mom` 的 `pct_change` 未传 `fill_method=None`，停牌缺口上口径与其他策略不一致（`strategies/state_switch_mom/strategy.py:61`） | 已修 | 策略文件：`px.pct_change(lookback, fill_method=None)`，缺口处动量保留 NaN | `test_strategies_ext.py::test_prefix_invariance_no_lookahead`（专项缺口 NaN 断言输入未提供） |
| B-L2 | 低 | `value_quality` 的 `w_value` schema 无 min/max 边界，越权权重会翻转/忽略质量维度（`strategies/value_quality/meta.json`；`strategy.py:26`） | 已修 | `value_quality/meta.json`：`w_value` 加 `minimum: 0, maximum: 1` | `test_p11_second_review.py::test_value_quality_weight_is_bounded` |
| B-L3 | 低 | `dual_ma` 未约束 `fast < slow`，参数可退化为无金叉（`strategies/dual_ma/meta.json`；`strategy.py`） | 已修 | `dual_ma/meta.json`：`x-constraints: {fast_lt_slow: true}`；`strategy/service.py::validate_params` 跨字段校验（中文报错）；前端 `ParamForm` 同步即时校验 | `test_p11_second_review.py::test_dual_ma_requires_fast_lt_slow` |
| B-L4 | 低 | `exclusiveMinimum/exclusiveMaximum/multipleOf` 前后端均未实现（`ParamForm.tsx`；`strategy/service.py:155-169`） | 已修 | `strategy/service.py::validate_params` 支持三个关键字；`ParamForm` 对应渲染/即时校验 | `test_p11_second_review.py::test_validate_params_supports_exclusive_and_multiple_of` |
| B-L5 | 低 | `ew_bh` 基准：后入池标的按自身首日归一，退市/停牌股 ffill 留在均值里（`backtest/engine.py:116,124-125`） | 不修（docs/05 已知局限声明） | — | — |
| B-L6 | 低 | 分年度基准收益基期与策略不一致：基准用年内首日收盘，策略用上年末收盘（`backtest/engine.py:490-495`） | 已修 | `backtest/engine.py`：分年度基准基期从"年内首日收盘"改为"上年末净值"，与策略侧一致 | 既有 p5/p6 用例回归；未新增专项用例（输入未提供用例名） |
| B-L7 | 低 | 会话无滑动刷新：登录后固定 7 天过期，活跃用户到期仍被踢（`auth/service.py:247,258-266`；`auth/router.py:62-63`） | backlog | —（源码确认 `resolve_session` 只判 `expires_at > now`，不续期） | — |
| B-L8 | 低 | client 中 4 个方法在前端无调用点：`universeCoverage/universeAsof/markets/pitCoverage`（`client.ts:165,166,168,169`） | 已修 | `api/client.ts`：删除 4 个死方法 | 清理类，无测试 |
| B-L9 | 低 | 回测列表一次拉 500 条全量前端过滤，无服务端分页（`client.ts:95`；`BacktestCenter.tsx:35`） | backlog | — | — |
| B-L10 | 低 | `rsi_reversal` 用 SMA 平均涨跌，而非标准 Wilder 平滑 RSI（`strategies/rsi_reversal/strategy.py:10-13`） | 不修（记录口径变体，docs/40 已标注） | — | — |
| B-L11 | 低 | `BoardRules.t_plus_1` 字段声明了但引擎未消费，T+1 仅靠"先卖后买"下单顺序隐式保证（`backtest/rules.py:57`；`engine.py` 主循环） | backlog | —（字段保留，语义标注为"未实现"） | — |

### 3.2 高危展开：B-H1 `quality_value` 传 `quarterly` 直接崩

#### 3.2.1 问题

`quality_value/meta.json` 的 `params_schema.properties.rebalance.enum` 声明了 `["weekly","monthly","quarterly"]`，前端表单会从 enum 渲染出"季频"选项；但引擎侧 `context.rebalance_dates` 只实现 daily/weekly/monthly，传入 `quarterly` 直接抛：

```text
File ".../strategies/quality_value/strategy.py", line 15, in generate
    dates = ctx.rebalance_dates(ctx.params["rebalance"])
File ".../app/domains/backtest/context.py", line 54, in rebalance_dates
    raise ValueError(f"未知调仓频率: {freq}")
ValueError: 未知调仓频率: quarterly
```

其余策略的 enum 仅含 daily/weekly/monthly，无此问题。后果：用户在前端选中季频提交，回测必然失败；schema 与引擎支持的取值集不一致，属于"声明了不可用取值"的契约 bug。

#### 3.2.2 修法与回归

本轮选择补实现（而非删 enum）：`context.rebalance_dates` 增加 `quarterly` 分支，按自然季末（3/6/9/12 月最后一个交易日）取调仓日，实现用 `cal.to_period("Q")` 分组取每组最后一个交易日。

回归用例：

- `test_quarterly_rebalance_is_supported`：2023-01-02 ~ 2024-03-29 日历上，季频日期月份 ∈ {3,6,9,12}，首季末与年末季末分别等于对应季度最后一个交易日，且无重复日期；
- `test_quarterly_enum_strategies_are_runnable`：遍历全部策略 schema，凡 enum 声明 `quarterly` 的参数，选中后必须能在引擎取到非空调仓日（当前命中 `quality_value`）。

### 3.3 高危展开：B-H2 ≥300 只自动走 vector 近似引擎

#### 3.3.1 两套引擎的口径差（代码推导）

引擎选择：`service.py:146` 在 `n_symbols >= settings.vector_engine_threshold`（`config.py:75`，阈值 300）时走 vector。vector 侧：

- `engine_vec.py:97-101`：`one_way = 佣金率 + 过户费率 + 滑点 + 印花税/2 + 冲击系数×0.1`。印花税按买卖各半折半（实际仅卖出收）；冲击成本按固定 10% 参与率平摊，不随 `sqrt(参与率)` 缩放（loop 引擎 `rules.py:125-126` 是 `sqrt(participation)`）；**无单笔最低佣金 5 元、无整手、无停牌/涨跌停阻断、无成交量占比上限**。
- `engine_vec.py:108`：换手金额 = `turnover.sum() × initial_cash`，固定用初始本金做基数，不随净值变化。
- `engine_vec.py:119-120`：`fill_quality.engine = "vector"`，无成交阻断统计字段。

结果：vector 的换手被系统性低估，但费用因冲击平摊反而被高估；两个方向的偏差都不是保守方向。

#### 3.3.2 实测差距（评审临时副本，同一组 mom_20d 权重）

hs300（300 只，实际走 vector 的池子）：

| 指标 | loop 引擎 | vector 引擎 | 差（loop−vector） |
|---|---:|---:|---:|
| 年化收益 | 0.1566 | 0.1241 | +3.25pp |
| 年化波动 | 0.3868 | 0.3920 | −0.52pp |
| Sharpe | 0.405 | 0.317 | +0.088 |
| 最大回撤 | −0.5961 | −0.5870 | −0.91pp |
| 年换手 | 50.11 | 23.89 | +26.22 |
| 累计费用 | 691,153.64 | 1,502,324.19 | −811,170.55 |

demo（30 只）同口径对照：年化 0.1306 vs 0.1013；Sharpe 0.619 vs 0.478；换手 29.05 vs 17.39；费用 373.8k vs 709.1k。

本轮本机库 in-process 复核（hs300，2019-01-01 ~ 2026-11-30）：`mom_20d` loop 年化 16.14% / 夏普 0.418 / 年换手 50.17，vector 12.89% / 0.329 / 23.91（**+3.25pp**）；`state_switch_mom` loop 28.57% / 1.047 / 1.43，vector 29.82% / 1.086 / 0.63（−1.25pp）。loop 跑 300 只 × 8 年 ≈ 1.0s。

> 两组绝对收益水平不同（评审临时副本 vs 本机库，数据快照/运行时点不同），但 mom_20d 的 loop−vector 年化差均为 +3.25pp，方向一致（附录 A.4）。

#### 3.3.3 本轮修法与残余 backlog

短期先修披露与引擎选择（本轮落地）：

1. `_pick_engine`：`auto` 一律 `loop`；`vector` 仅在显式请求时使用，结果标注 approximate。大池不再"自动降级成近似撮合"——用近似引擎的数字给策略定有效/无效，等于把不可成交的收益算进净值。
2. run id 用解析后的**实际引擎**参与哈希，避免缓存拿旧口径结果冒充新口径。
3. 结果 payload 增 `engine_note`（中文口径说明）与 `engine_approximate`（bool），列表接口同步返回；前端 `EngineBadge` 徽标区分。

残余 backlog（中期/长期，见 §4）：vector 成本公式对齐 loop（印花税仅卖出、冲击按 `sqrt(参与率)`、换手金额按当日净值基数）；vector 侧补停牌/涨跌停/量能/整手逐日阻断与阻断统计；长期大池也接 loop 撮合。

---

## §4 明确不采纳的条目与理由

> 每条给出"为什么不修"和**可验证的判断标准**；不写"资源不足"这类空话。判断标准满足后应重新评估，而不是永久挂起。

### 4.1 不修（保持现状，口径/定位已记录）

#### A-L3 会话 Cookie 安全属性偏弱

- **为什么不修**：`__Host-` 前缀 cookie 要求 `Secure` + `Path=/`，本地/内网 HTTP 部署下发会被浏览器直接丢弃；`Secure` 按 `request.url.scheme` 判断在反代终止 TLS 时需要额外配置项。当前部署形态是本机/局域网，风险有限。
- **可验证标准**：一旦部署到 HTTPS 反代或公网，复查三项——是否启用 `__Host-` 前缀、`Secure` 是否由配置而非请求 scheme 决定、是否需要空闲超时；在此之前保持现状。

#### A-L7 删除用户不清理业务数据

- **为什么不修**：级联删除会销毁该用户的 runs、paper 记录与 live 订单；这些与 `live_audit` 哈希链同属回测证据，"离职用户数据保留还是归档"是产品/合规决策，不是技术取舍。
- **可验证标准**：先明确数据保留策略（删除即归档 vs 保留只读）；策略拍板后再做级联或归档，SQLite 外键约束一并评估。

#### A-L9 内部异常文本回显

- **为什么不修**：FastAPI 非 debug 模式下未捕获异常不回吐堆栈；任务 error 通道是第二条泄漏面，但当前为本机定位，对外不暴露。
- **可验证标准**：公网部署前补一轮异常脱敏——对外只留人话，细节进日志，任务详情对非管理员脱敏内部异常。

#### B-M4 指标年化/Sharpe 口径

- **为什么不修**：现状是收益年化 365 自然日、波动 252 交易日、Sharpe 分子为几何 CAGR、rf=0。改口径（统一 252、Sharpe 改算术日均超额、扣 rf）会改变全库历史数字，所有旧 run 与旧结论不可直接对照；而口径偏保守方向（几何 ≤ 算术），不构成单边乐观。docs/05 已写明该口径与"跨库对比请注意"的提示。
- **可验证标准**：若要改，必须随 `ENGINE_VERSION` 升版并重跑全库；外部对照时不得把本库 Sharpe 与标准 Sharpe 直接比。排序结论对口径变动的敏感度有限，故本轮不动。

#### B-L5 `ew_bh` 后入池归一 / 停牌 ffill

- **为什么不修**：后入池标的按自身首日收盘归一并入等权均值，退市/停牌标的价格 ffill 后留在基准均值中，方向不保证单边乐观；修正需改基准成分口径，会影响所有历史基准序列。docs/05「已知局限」已声明。
- **可验证标准**：若后续基准口径升级，只在"首日已有行情"的标的上等权，并对后入池/退市标的单独标注覆盖率；升级同样需要升版重跑。

#### B-L10 RSI 用 SMA 而非 Wilder 平滑

- **为什么不修**：改成 Wilder 平滑（α=1/n 的 EMA）会改变全库历史 RSI 数值与入选组，所有相关 run 失效；收益是因子口径纯净化，代价是历史数字不可比。当前实现是显式变体：`up/down = delta.clip(...).rolling(n).mean()`，docs/40 策略页已标注 SMA 口径。方向核对仍正确（入选 RSI 36.98 vs 全池 51.06）。
- **可验证标准**：新策略可直接按 Wilder 实现；存量 `rsi_reversal` 不回溯改口径，除非随引擎大版本重跑全库。

### 4.2 backlog（记录挂起，写清触发条件）

#### A-L2 限流内存态 / 时序枚举

- **为什么挂起**：限流计数在进程内存，重启即失效，多进程不共享；用户不存在时不跑 pbkdf2，响应时长差可枚举用户名。当前单机部署、多进程未启用；落库/Redis 计数属架构级改造。
- **触发条件**：一旦上多 worker 或公网部署，先补固定一次伪哈希比较消除时序差，再把计数落库或加全局计数。

#### A-L6 paper/live 并发 TOCTOU

- **为什么挂起**：`rebalance` 事务外读持仓/现金、事务内逐笔成交；`mark_filled` 读后写无条件更新。单机低并发下不会触发；修法是账户级串行锁 + 成交类条件 UPDATE（`WHERE filled_shares + ? <= shares`）。
- **触发条件**：出现多客户端并发操作同一账户，或接入实盘多终端前，补事务化改造与超卖回归用例。

#### A-L10 安全响应头 / 配置路径暴露

- **为什么挂起**：本地/内网 HTTP 下 HSTS 无意义；CSP 需要前端资源内联化后排期（报告页有内联样式）。`/api/system/config` 返回服务器绝对路径是独立小项，可先裁剪。
- **触发条件**：公网部署前补 Permissions-Policy，排期做 CSP；`/config` 不返回绝对路径可随时先做。

#### A-L11 金额 float 累加

- **为什么挂起**：现金、持仓成本、成交额用 IEEE754 float 累加，多次调仓尾差累积；对账只对股数。改 `Decimal` 或定点整数（分）是全库财务口径重构，波及 paper/live/回测成本多处，风险大于收益。
- **触发条件**：金额对账出现可见尾差，或接入实盘记账前，按定点整数重构；展示层再格式化。

#### A-L12 结论墙导出无审计留痕

- **为什么挂起**：新增/编辑结论保留协作设计；但 `export` 直接覆盖仓库内 `docs/findings.md`，没有像 live 审计那样留痕。低危，先确认协作定位。
- **触发条件**：若收敛为管理员操作，写操作落一条审计条目；保持开放协作则补导出留痕。

#### A-L13 子进程只杀直接子进程

- **为什么挂起**：`subprocess.run(timeout=...)` 超时杀直接子进程，策略代码派生的孙进程可能孤儿；`RLIMIT_AS` 在 macOS 支持不完整。本轮实测 loop 引擎 300 只 × 8 年 ≈ 1.0s，任务基本秒级完成，孤儿窗口小。
- **触发条件**：策略可能派生长原子进程，或部署到 Linux 多进程前，改 `start_new_session=True` + 超时后 `killpg` 整组，并文档标注内存上限的平台差异。

#### B-L7 会话滑动续期

- **为什么挂起**：体验问题，非安全漏洞；当前固定 7 天过期，`resolve_session` 不延长 `expires_at`。remediation-log 未把该条列入已修或不修（附录 A.5），本轮归 backlog。
- **触发条件**：活跃用户频繁到期被投诉时，鉴权通过时滑动续期（更新 `expires_at` 与 cookie max_age），或提供"记住登录"档位。

#### B-L9 回测列表服务端分页

- **为什么挂起**：当前 runs 量级数百~数千，前端分页足够；一次拉 500 条前端过滤在记录量增长后才会成为压力。
- **触发条件**：runs 量级上万后，过滤条件下推后端查询，服务端分页。

#### B-L11 `t_plus_1` 未被引擎消费

- **为什么挂起**：当前 loop 撮合卖→买顺序保证 T+1，合成验证通过（买入 2024-01-15、最早卖出 2024-01-16）；字段保留但语义标注"未实现"。
- **触发条件**：接入 vector 撮合、或调整下单顺序前，必须按份额记录买入日期，卖出时显式校验当日买入不可卖；在此之前不得删除字段以免误导。

#### B-H2 残余：vector 成本对齐与撮合阻断

- **为什么挂起**：本轮先堵"自动降级近似引擎"与披露；vector 成本公式（印花税仅卖出、冲击 `sqrt(参与率)`、换手按当日净值）与停牌/涨跌停/量能/整手阻断属于中期改造。
- **触发条件**：大池结论需要与 loop 同口径时，先对齐成本公式并补阻断统计；长期大池接 loop 撮合。

#### B-M3 残余：DSR 累计试验次数

- **为什么挂起**：本轮只在输出注明 `n_trials` 仅本次扫描成功组合；跨扫描/跨策略的历史尝试未计入，多重检验惩罚偏轻。
- **触发条件**：按策略/参数空间持久化累计试验次数（runs 表按 `strategy_id + sweep 批次` 聚合）后，DSR 用累计次数；在此之前结论文案必须保留"本次扫描"口径。

---

## §5 修复与测试的对应关系

### 5.1 已修项 → 测试映射总表

| 编号 | 处置 | 测试文件 | 用例名 | 断言要点 |
|---|---|---|---|---|
| A-H1 | 已修 | `backend/tests/test_p11_second_review.py` | `test_attribution_rejects_other_users_run` | member 调他人 run 归因 → 404；`result.json` 不含新 attribution 段 |
| A-H1 | 已修 | 同上 | `test_attribution_rejects_path_traversal` | `recompute_attribution("../../etc")` 抛 `RuntimeError` |
| A-H1 / A-L4 | 已修 | 同上 | `test_attribution_writes_atomically` | 本人归因重算成功；目录无残留 `*.tmp` |
| A-M3 | 已修 | 同上 | `test_report_requires_login_without_share_token` | 账号模式下匿名 `GET /api/report/{run}` → 401 |
| A-M5 | 已修 | 同上 | `test_self_password_reset_endpoint_is_admin_only` | 成员走 `/users/{uid}/password` → 403 |
| A-M5 | 已修 | 同上 | `test_admin_reset_revokes_sessions` | 管理员重置后旧 token `resolve_session` 为 `None` |
| A-M6 | 已修 | 同上 | `test_bars_rejects_path_traversal` | `../../evil` / `market=../x` 抛 `ValueError`；合法代码返回空列表不抛异常 |
| A-M1 | 已修 | 同上 | `test_tasks_are_scoped_to_owner` | member 列表不含他人任务；`get` 他人 → None；`cancel` 他人 → False；`purge` 不删他人 success 记录 |
| A-M2 | 已修 | 同上 | `test_experiments_are_scoped_to_owner` | member `GET /saved` 不见他人实验；admin 可见全部 |
| A-M4 | 已修 | 同上 | `test_market_sync_requires_admin` | member 调索引同步 / 成分导入 → 403；admin 放行（只验权限判断，不联网拉数） |
| A-L4 | 已修 | 同上 | `test_corrupt_result_json_degrades` | 损坏 `result.json` 下 `get_run` 返回 `result=None, result_corrupt=True`，不 500 |
| A-L5 | 已修 | 同上 | `test_failed_task_marks_run_failed` | 装饰器捕获异常后 runs 行 `running→failed` |
| B-H1 | 已修 | 同上 | `test_quarterly_rebalance_is_supported` | 季频日期 ∈ 3/6/9/12 月末，首季末/年末季末与日历一致，无重复 |
| B-H1 | 已修 | 同上 | `test_quarterly_enum_strategies_are_runnable` | 凡 schema enum 声明 `quarterly` 的策略，引擎可取到非空调仓日 |
| B-L2 | 已修 | 同上 | `test_value_quality_weight_is_bounded` | `w_value=−0.5 / 1.5` 报错；`0.6` 通过；schema 边界 0~1 |
| B-L3 | 已修 | 同上 | `test_dual_ma_requires_fast_lt_slow` | `fast=60,slow=20` 拒绝且报错含 fast；`fast=20,slow=60` 通过 |
| B-L4 | 已修 | 同上 | `test_validate_params_supports_exclusive_and_multiple_of` | exclusive 边界 0/1 拒绝；`0.33` 非 0.05 倍数拒绝；`0.35` 通过 |
| B-M1 | 已修 | 同上 | `test_walkforward_reports_turnover` | 2 窗口 walk-forward 样本外 `test_turnover` 取到非空数值 7.25 |
| B-M2 / B-M3 | 已修 | 同上 | `test_sweep_dsr_uses_best_row_stats` | DSR 入参 periods/skew/kurt 取最优行 b（250 / 0.11 / 1.5）；`n_trials_scope` 文案以"本次扫描"开头 |
| A-L8 | 已修 | 同上 | `test_csv_export_escapes_formula_cells` | `=1+1`、`@SUM(A1)` 前导单引号；纯代码 `600519` 不动；None → 空串 |
| QB-01（跨评审） | 已落地 | 同上 | `test_benjamini_hochberg_known_example` | BH 步进上升两个已知例子：5 条全拒 / 2 条拒；空列表安全 |
| QB-01（跨评审） | 已落地 | 同上 | `test_p_value_and_expected_max` | 单侧 p 值 0.5 / <0.05 / None；零假设下最好夏普随试验次数上升 |
| QB-03（跨评审） | 已落地 | 同上 | `test_holdout_status_flags_spent` | 留出集已花费：`spent=True`，纯留出 run ≥1，note 含 holdout |
| B-H2 | 已修 | `backend/tests/test_p2_capability.py` | `test_engine_auto_selection` | `auto` 30 只 / 5000 只均 loop；显式 loop loop；显式 vector 仍可用并标注 approximate |
| B-H2 | 已修 | 同上 | `test_vector_engine_matches_loop_engine` | 合成面板两套引擎净值相关 >0.95、年化差 <3pp（宽松一致性门槛） |
| B-L1 / 新策略 | 已修 | `backend/tests/test_strategies_ext.py` | `test_max_lottery_direction_picks_low_max` | 彩票偏好反向方向正确 |
| B-L1 / 新策略 | 已修 | 同上 | `test_max_lottery_top1_is_steady_symbol` | 头部标的为低波动稳态股 |
| B-L1 / 新策略 | 已修 | 同上 | `test_turnover_shock_direction_picks_low_shock` | 异常换手反向方向正确 |
| B-L1 | 已修 | 同上 | `test_prefix_invariance_no_lookahead` | 策略无前视（参数化覆盖） |
| B-L2/L3/L4 | 已修 | 同上 | `test_params_out_of_range_rejected` | 越界参数被 `validate_params` 拒绝（参数化展开） |
| F-01 | 已修 | `backend/tests/test_p11_second_review.py` | `test_position_series_strategy_rejected_on_portfolio_entry` | 仓位序列走组合入口抛中文 `ValueError`；文案含「仓位序列」「run-index」；不再出现 `columns` |

### 5.2 `test_p11_second_review.py` 覆盖范围

文件共 24 个测试函数，分五组：

1. **A 面归属/权限/路径**（12 条）：A-H1 ×3、A-M3、A-M5 ×2、A-M6、A-M1、A-M2、A-M4、A-L4、A-L5。
2. **B 面真 bug / 参数契约**（7 条）：B-H1 ×2、B-L2、B-L3、B-L4、B-M1、B-M2（含 B-M3 文案断言）。
3. **跨评审量化统计**（3 条）：BH 已知例子、p 值/期望最大夏普、留出集状态（对应 QuantB 的 QB-01/QB-03，落地在同一份回归文件里）。
4. **A-L8 CSV 转义**（1 条）。
5. **自查入口校验**（1 条）：F-01 仓位序列误入组合入口的中文报错拒绝。

未在该文件单列用例的已修项（A-L1 参数边界、A-L14 会话清理、A-L15 现金边界）：实现已落地，断言由 pydantic Field 边界 / 启动钩子承担；输入未提供对应测试用例名，本文不补造。

### 5.3 被改写断言的既有测试

#### `test_p2_capability.py::test_engine_auto_selection`

- **改动前断言**：`_pick_engine(None, 5000) == "vector"`（≥阈值自动切 vector）。
- **改动后断言**：`_pick_engine(None, 5000) == "loop"`；显式 `_pick_engine("vector", 10) == "vector"` 保留，注释注明"显式请求仍可用，但结果标注 approximate"。
- **为什么改写**：B-H2 修复把 `auto` 一律改为 loop；旧断言锁定的是"大池自动降级近似撮合"的行为，与新口径直接冲突。用例 docstring 写明理由：vector 不判涨跌停/整手/停牌/量能，用它的数字给策略定有效/无效，等于把不可成交的收益算进净值。

#### `test_p6_delist_pit.py::test_fundamentals_as_of_never_leaks_future`

- **改动前断言**：按 `announce_date` 对齐——`2024-04-19` 公告前一天看不见，`2024-04-22` 公告后生效。
- **改动后断言**：口径统一为"法定披露截止日"（`fundamentals._known_dates`：年报 04-30、半年报 08-31、Q1 04-30、Q3 10-31）——`2024-04-22` 截止日之前仍为 NaN，`2024-04-30` 截止日当天可见（保守上界），`2024-09-02` 新一期覆盖旧的。
- **为什么改写**：库里 `announce_date` 存在系统性错位，PIT 可见起点弃用公告日、改用法定截止日；旧断言锁定的公告日口径已不成立。用例注释保留了两条日期口径的对照，防止下次重构又按公告日对齐。

### 5.4 测试文件与本轮新增策略

`test_strategies_ext.py` 共 7 条（参数化展开）：覆盖 `max_lottery` / `turnover_shock` 两个新策略的方向正确性、前缀无前视，以及参数越界拒绝。

---

## §6 验证证据

### 6.1 终态验证命令与结果

| 验证项 | 命令（前缀 `cd backend`，venv `.venv`） | 终态结果 |
|---|---|---|
| 后端测试 | `.venv/bin/python -m pytest -q -p no:cacheprovider`（`SCHEDULER_ENABLED=0`） | **240 passed** |
| 后端 lint | `.venv/bin/ruff check backend/app backend/tests scripts/audit` | **All checks passed** |
| 前端构建 | `npm run build` | 通过 |
| 前端 lint | `npx eslint src` | **0 error / 265 warning**（warning 基线 270，本轮净减 5） |
| 契约校验 | `.venv/bin/python ../scripts/audit/contract_check.py` | **18 策略** · 前端静态接口引用 35 条 · 后端 `/api` 路由 86 条 · **契约一致**（含 guide 校验） |
| 前缀不变性（终态确认，引擎 1.6.1、按 PID 重启后的新进程） | `python scripts/audit/prefix_invariance.py`（demo / `--universe hs300`） | demo **17/17**、hs300 **17/17**，`max_rel_diff` 全 `0.000e+00`，1214 个共同交易日；hs300 `buy_hold` 此前 0.77% 的 DIFF 已彻底消除 |

> 评审基线的 209 passed / 16 策略 / 37 引用 / 84 路由见 §0.2；终态数字来自 remediation-log §五。两轮之间的测试增量：`test_p11_second_review.py` 24 个测试函数（含 F-01 入口拒绝用例）+ `test_strategies_ext.py` 7 条。

### 6.2 前缀不变性：方法

脚本：`scripts/audit/prefix_invariance.py`。原理很朴素——如果策略是因果的，"跑到 2023 年底"和"跑到 2026-11-30"两次回测，在 2023 年底之前的净值/权重必须**逐日相同**。任何差异只可能来自三种情况：

1. 策略读了未来数据（真前视）；
2. 引擎在某个环节用了全窗口信息（按整段数据做门禁、按整段算基准）；
3. 回测不可复现（随机性/线程顺序）。

第 2、3 种同样要修——它们会让"历史回测"在补数据之后悄悄变样。

- 区间：`2019-01-01` 起；短窗截 `2023-12-31`，全量 `2026-11-30`；比较共同标的逐日权重。
- 通过阈值：`max_rel_diff <= 1e-9`（脚本 `ok = worst <= 1e-9`）。
- 覆盖策略：磁盘 18 个策略，跳过 `index_ma_timing`（指数模式走另一套接口，单独验），共 **17** 个；buy_hold 参与检验。
- 共同交易日：1214 个。

### 6.3 排查过程：hs300 `buy_hold` 0.77% 差异是怎么定位的

这一段是本轮最有价值的排障记录，后来人照此可复走一遍。

#### 6.3.1 现象

修完前几项后复跑前缀不变性，demo 池通过；**hs300 池首轮 `buy_hold` 出现 DIFF 0.77%**（短窗 vs 全量，共同交易日权重不一致）。buy_hold 是首日全仓基准策略，自身不产生信号，按理最不该出现前缀差异。

#### 6.3.2 第一步误判：以为是陈旧服务进程

先怀疑环境：`pkill` 没杀掉老的 uvicorn 进程，API 还在返回旧进程的缓存结果，导致两次比对拿到的是不同版本引擎的数字。

- 按 PID `kill -9` 杀掉残留进程，重启后端；
- 复跑前缀不变性，**差异仍然在**（0.77% 量级未消失）。

排除"陈旧进程"假设：如果是旧进程缓存，重启后差异应消失；仍在说明问题在引擎计算口径里。

#### 6.3.3 根因：未上市新股被算进等权分母

定位到 `engine._normalize_weights`：布尔选股矩阵按当日 mask 行数等权归一，但**没有剔除"当日还没上市"的标的**。池子里当日尚未上市的新股占了一份等权权重，却没有价格参与净值；同一份 buy_hold，回测跑到 2023 年和跑到 2026 年，池中已上市标的集合不同，等权分母不同，权重因此不同。

这不是前视偏差（没有读未来行情），但会让历史回测随数据更新而变，同样不能接受——前缀不变性要防的正是这种"补数据之后历史悄悄变样"。

#### 6.3.4 修法与版本升级

- 在 loop 引擎构造 `listed` 掩码：`listed = close_px.notna().cummax()`——"曾经有过行情"之后就一直算已上市，停牌日仍算持有（只用原始 close 判断，避免把停牌当成退市、把仓位强行归零）。
- `_normalize_weights(raw, symbols, listed)`：归一前用 `listed` 掩码把未上市标的置 False（布尔矩阵）或 0.0（浮点权重），新股不占等权分母。
- 该改动会改变历史数字，`ENGINE_VERSION` 从 **1.6.0 → 1.6.1**，并进入 run_id 哈希，防止缓存拿旧口径结果冒充新口径。

版本链（`backtest/__init__.py`）：**1.5.0 → 1.6.0 → 1.6.1**：

- 1.6.0：auto 不再切向量引擎（标准池一律逐日撮合）；财务面板改用法定披露截止日并按"当天有没有行情"遮罩；年化基准分年基期改用上年末净值。
- 1.6.1：等权/权重归一先剔除"当天还没上市"的标的。

#### 6.3.5 复验

终态复跑（引擎 1.6.1、按 PID `kill -9` 重启后的新进程，排除陈旧服务进程干扰）：demo 17/17、hs300 17/17，全部 `max_rel_diff=0.000e+00`；此前 hs300 `buy_hold` 0.77% 的 DIFF 已彻底消除，未再复现。

### 6.4 本轮其它实测（remediation-log §四/§五）

多重检验（2026-12-03，本机库，`GET /api/backtest/multiple-testing`）：

- `n_trials=223`；raw p<0.05 命中 88；Bonferroni 阈值 0.00022422 / 命中 **0**；BH 命中 **30**；`sharpe_std=0.4144`；`expected_max_sharpe_null=1.161`（全是噪音时 223 次尝试的最大夏普期望）。库内最高夏普（mom_lowturn hs300 1.353）仅略高于噪声期望。
- 留出集状态（`GET /api/backtest/holdout-status`）：`holdout_start=2026-01-01`、`pure_holdout_runs=6`、`crossing_runs=137`、`spent=true`，结论标注"holdout 已花费"。

引擎 A/B（in-process，hs300，2019-01-01 ~ 2026-11-30）：见 §3.3.2。

### 6.5 不确定性标注

- 前缀不变性的成分快照只有 **2026-11-30 单日**；跨池结论带 ±5pp 量级噪声，不能外推为全区间因果性证明。
- 多重检验的 `n_trials` 仅本次扫描成功组合（B-M3 口径），不含历史/跨策略尝试；BH 命中 30 条的显著性解读需结合该口径。
- 未测项：本轮未重启服务、未跑全量回测；前端组件层竞态/卸载用例未单列（见 §5.1 备注）；除 §6.1 列明项外的其它前端交互实测未测。

---

## §7 遗留与下一步

### 7.1 下一轮第一件事：三条策略 `applicability.verdict` 与 1.6.1 复测不一致的复核

1.6.1 全库复测中发现 3 个策略的旧判定与新数字对不上，逐条原因已写进 `docs/40-strategy-guide.md` §6（含 vector 对照与原因拆解，§6.1 逐个查清）。**本轮不改这三者 verdict，只记录**；下一轮第一件事就是按补跑结果复核并更新判定：

| 策略 | 旧判定依据 | 1.6.1 复测 | 性质与待办 |
|---|---|---|---|
| `multi_factor` | 只依据 demo 池相关系数（ρ=−0.80，方向与预期相反），从未在标准池跑过 | 补跑 hs300 **+12.76pp** / zz500 **+0.65pp**；hs300 两种引擎下都为正、zz500 接近零或为负 | 判定本身没跑过标准池；正确判定应为 `pool_specific`，不是 `negative`。下一轮确认池子划分后改 verdict |
| `earnings_accel` | docs/32：hs300 年化 6.37%、zz500 −0.75%，超额 −10.80pp / −13.90pp | 同 vector 口径年化 6.37%→**16.07%**（hs300）、−0.75%→**23.33%**（zz500）；hs300 +0.21pp / zz500 +14.44pp | 主因是 PIT：财务面板时间对齐从 `announce_date` 改为法定截止日 `known_date`（原整体晚 12~16 个月）；引擎再叠加 1~4pp。待单日快照噪声复核（zz500 +14pp 带 ±5pp）后再定 verdict |
| `reversal_1m` | `negative`：hs300 跑输 3.53pp；zz500 快照 +5.25%，剔除未上市成分后只剩 +0.21%（幸存者偏差） | hs300 **−3.74pp** / zz500 +4.97pp | **没翻**，旧判定成立：hs300 仍为负，zz500 正超额仍落在幸存者偏差可解释范围内。维持旧判定，记录对照即可 |

> F-01（§2.3）与以上三条复核记录均已同步进 `docs/40-strategy-guide.md` §6；本节只列下一步动作，数字与 run_id 以 docs/40 §6 为准。

### 7.2 量化合并台账：docs/37

QuantA（因子与组合）、QuantB（方法论与统计）两份评审的合并去重、影响×成本排序与落地状态，见 **`docs/37-quant-review-synthesis.md`**；本文不展开。相关 backlog 包括多因子正交化、风险暴露代理、容量上限、CSCV 全矩阵 PBO、拥挤度监控等议题。

### 7.3 backlog 汇总（指向 §4）

- A 面：A-L2 限流/时序、A-L6 并发 TOCTOU、A-L10 安全头、A-L11 金额定点化、A-L12 结论墙审计、A-L13 子进程组 kill。
- B 面：B-L7 会话滑动续期、B-L9 服务端分页、B-L11 T+1 显式校验；B-H2 残余 vector 成本对齐与撮合阻断；B-M3 残余 DSR 累计试验次数。
- 跨评审 backlog（remediation-log §三/§四）：多因子正交化（mom60-skip 与 vol20-vol60 相关 0.86~0.89）、停止扩张动量簇、风险暴露代理、容量上限入结果卡、信号层剔除不可成交标的、现金按 rf 计息、因子入库 IC+单调性双门槛、IC 年度稳定性、行业中性化（无行业数据）；标准 CSCV 全矩阵 PBO（现为 4 折近似，hs300 PBO 0.118、zz500 0.442 为近似值）、策略结论附四个极端窗口、拥挤度监控（缺每日持仓落库）、容量真实性（10% 参与率在 100 万本金下从不触发）、基本面留出集验证、参数级 CSCV 矩阵、T<2 年短窗降权、补全滚动 WF。

### 7.4 本轮新增策略实测结果（negative，照实记录）

两个新策略均判 **negative**（跑输同池等权），ENGINE_VERSION 1.6.1 重跑，数字与 1.6.0 完全一致：

| 策略 | 池子 | run_id | 年化 | 夏普 | 最大回撤 | 年换手 | 超额（vs 同池等权） |
|---|---|---|---:|---:|---:|---:|---:|
| `max_lottery` | hs300 | `8461299ecd006bdf` | 2.05% | 0.143 | −25.99% | 17.86 | −15.12% |
| `max_lottery` | zz500 | `e20bd8dae8e9de37` | 7.75% | 0.424 | −24.56% | 20.43 | −5.40% |
| `turnover_shock` | hs300 | `062c22c324d25766` | 9.22% | 0.382 | −41.38% | 20.49 | −7.95% |
| `turnover_shock` | zz500 | `b14cd3eb8502d7c0` | 7.66% | 0.294 | −39.69% | 20.95 | −5.49% |

否决候选 `margin_trend`（毛利率趋势）：代码未并入策略库，仅留研究 run——hs300 `b4346047f8c01668` 4.66% / 0.191 / −48.69% / 超额 −12.51%；zz500 `8b7080d19ca8a7ad` 0.91% / 0.037 / −47.39% / −12.23%。

### 7.5 口径遗留提示

- 42 条旧 run 缺 exEW（费用后超额 vs 同池等权）口径标注；`library_summary` 以 exEW 为主口径，docs/40 已按 exEW 书写。
- 印花税默认 0.1% 高于现行卖出 0.05%，属保守多收，不高估收益，记录即可。
- PIT 成分单日快照、名称历史非 PIT、免费源仅摘要级财务指标、个股面板无回测起点预热、ST 标的不从股票池剔除——均为已知局限，见 docs/05。

---

## 附录 A 口径核对与冲突清单

### A.1 remediation-log 编号错位（A-L8 / A-L14 / A-L15）

`remediation-log.md` §一 已修清单第 11~13 条把三个低危编号循环对调：

| 日志标签 | 日志描述的实际内容 | 评审报告对应编号 | 本文归位 |
|---|---|---|---|
| A-L8 | paper 账户 cash `Field(gt=0, le=1e12)` | A-L15（paper 现金/参数边界） | 已修，落点 `paper/router.py::AccountRequest.cash` |
| A-L14 | `live/manual._csv_safe()` CSV 公式注入 | A-L8（CSV 导出转义） | 已修，落点 `live/manual.py::_csv_safe` |
| A-L15 | `main.lifespan` 调 `auth.purge_expired()` | A-L14（过期会话清理） | 已修，落点 `main.py::lifespan` |

本文 §2.1 按内容归位；引用日志时请注意标签与内容的这处错位。

### A.2 行号漂移说明

评审报告的 `file:line` 锚定 HEAD `e2ec9f0d` 只读快照；整改后工作区行号已移动。例：A-H1 服务函数评审记 `service.py:1205-1230`，现工作区为 `service.py:1284 def recompute_attribution`。定位以"文件:函数"为准，行号仅作评审时点参考。

### A.3 评审基线 vs 终态的时点差异

| 项 | 评审基线（e2ec9f0） | 终态（本轮整改后） | 差异来源 |
|---|---|---|---|
| 策略数 | 16 | 18 | 新增 `max_lottery`、`turnover_shock` |
| 前端静态接口引用 | 37 条 | 35 条 | 删除 4 个死方法（B-L8） |
| 后端路由 | 84 条 | 86 条 | 新增多重检验/留出集等接口 |
| 后端测试 | 209 passed | 240 passed | p11 24 个测试函数（含 F-01 入口拒绝用例）+ strategies_ext 7 条 |
| 前端 warning | 270（评审时未重跑） | 265 | 死方法清理 + 本轮前端整改 |

两组数字不构成矛盾，是前后两个时点。

### A.4 B-H2 两套实测水平差异

评审临时副本 mom_20d hs300：loop 15.66% vs vector 12.41%；remediation-log 本机库：loop 16.14% vs vector 12.89%。绝对水平不同（数据快照/运行时点不同），loop−vector 年化差均为 **+3.25pp**，方向一致。本文两处数字分别标注来源，未混用。

### A.5 B-L7 在 remediation-log 中的遗漏

B-L7（会话无滑动刷新）在 `remediation-log.md` §二 已修清单与"明确不修/记录"清单中均未出现；源码确认 `resolve_session` 只判 `expires_at > now`、不续期。本文按 backlog 处置，并在此标注该条目在整改日志中的遗漏。

### A.6 复核命令索引

```bash
# 后端测试
cd /Users/litianyuan/Documents/quantlab/backend
SCHEDULER_ENABLED=0 .venv/bin/python -m pytest -q -p no:cacheprovider

# 后端 lint
.venv/bin/ruff check backend/app backend/tests scripts/audit

# 契约
.venv/bin/python ../scripts/audit/contract_check.py

# 前缀不变性
python ../scripts/audit/prefix_invariance.py                  # demo
python ../scripts/audit/prefix_invariance.py --universe hs300   # hs300
```

---

*本文数字均可回溯至 review-A.md / review-B.md / remediation-log.md；未在输入中出现的实测数字标注"未测"。整改未提交 git，仓库状态以工作区为准。*
