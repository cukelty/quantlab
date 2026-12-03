# UAT-A 实盘/交易台型 用户验收测试报告

> 测试时间：2026-12-03（周四，Asia/Shanghai）
> 被测系统：`http://127.0.0.1:8000`（后端进程 PID 45547，启动于 08:06；日志 `/tmp/ql8000.log`）
> 测试账号：`uat_trader` / `uat_trader-pass-2026`，role=member，id `u_9ccfea290100`
> 测试方式：全部通过 HTTP 接口真实调用（curl），不读后端源码做结论；源码仅用于定位缺陷位置（文件:行）。
> 隔离纪律：只用本账号 token；未查询/修改 `uat_quant`（`u_bc8d…`）与管理员 `uat_admin` 的任何数据；未重启服务、未改代码、未做 git 操作；自建对象全部保留待复核。
> 环境说明：本环境无可用浏览器自动化，UI 仅做「路由 + 前端源码 + 接口契约」级别核对，未做页面点击/截图（与既定规范一致，不假装点过页面）。
> 备注：测试时仓库工作区存在未提交改动（`git status` 10 个文件），运行中的 8000 进程加载的是启动时的代码；本报告记录的是**实测到的运行时行为**，源码行号用于定位。

---

## 1. 人格与资金画像

- 自有资金 30–80 万人民币，中低频多因子，月/周调仓，目标持仓 10–20 只，不写代码。
- 每天打开系统先看：今天该买什么、依据哪份策略哪组参数、数据新不新、这个策略敢不敢上实盘。
- 工作流预期：回测 → 纸面跑一段 → 出实盘清单 → 券商手动下单 → 成交回填 → 对账；关心风控阈值、可导出清单、手机上能看结果。

## 2. 需求清单表

| 编号 | 需求 | 档位 | 一句话为什么需要 |
|---|---|---|---|
| A1 | 多用户隔离：只能看到/操作自己名下的 run、纸面账户、实盘订单与审计；越权访问被拒 | 必须 | 两个人共用一套系统，看到对方持仓/结论是事故 |
| A2 | 数据新鲜度可见：最新行情日期、滞后天数、财务报告期与法定披露截止，滞后是否污染结论 | 必须 | 拿旧价格做今天的买入清单会直接亏钱 |
| A3 | 回测结论可追溯：run 带数据指纹、引擎版本、留出集/偏差说明，能一句话说清"哪份策略哪组参数哪段数据" | 必须 | 事后复盘和对外解释结论的底座 |
| A4 | 策略选型信息充分：凭什么赚钱、什么时候失效、风险是什么、适用域；仅凭界面能判断敢不敢用、给多少钱 | 重要 | 不写代码的人只能靠界面信息决策 |
| A5 | 纸面账户闭环：建账户 → 走信号 → 持仓/订单/净值；同一信号日不重复下单；订单记信号日与数据滞后 | 必须 | 纸面是上实盘前的验证场，重复下单等于噪音 |
| A6 | 实盘清单 + 风控：出买卖清单、被拒单及理由、限额规则；超限单被拦下并说明原因 | 必须 | 风控是实盘底线，拦不住就要出事 |
| A7 | 成交回填 + 对账：回填成交价量、与本地持仓核对差异；不能默默覆盖；价格异常要有校验 | 必须 | 对账不清就不知道实际持仓与系统建议差多少 |
| A8 | 审计可复盘：能回答"当时系统让我买什么、依据是什么、我为什么没买/没下单"；链上可校验；成员只看得到自己的 | 必须 | 出事后要能还原当时决策，说不清"当时为什么"即否定结论可信度 |
| A9 | 清单可导出给券商：CSV 含代码/方向/股数/参考价/信号日；防公式注入；能贴进券商客户端/Excel | 重要 | 手动下单的中间载体，不能带脏数据 |
| A10 | 报告可分享：生成限时分享链接，对方不用登录即可看；错误/过期链接被拒；可收回 | 重要 | 结论要能发给客户/同事，且不泄露私有结论 |
| A11 | 容量与成本：这个资金量策略能装多少、成本吃掉多少、超额 t 值是否显著 | 重要 | 判断 50 万放进去会不会被冲击成本/容量吃掉 |

档位判据：不满足就没法开始干活=必须；影响效率/质量=重要；锦上添花=期望。

---

## 3. 逐场景实测表

### 场景 1：隔离自检

**命令（可复现）**
```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"uat_trader","password":"uat_trader-pass-2026"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
H="Authorization: Bearer $TOKEN"
curl -s -H "$H" http://127.0.0.1:8000/api/auth/me
curl -s -H "$H" http://127.0.0.1:8000/api/backtest/runs
curl -s -H "$H" http://127.0.0.1:8000/api/paper/accounts
curl -s -H "$H" http://127.0.0.1:8000/api/live/audit
curl -s -w " HTTP=%{http_code}\n" -H "$H" http://127.0.0.1:8000/api/live/audit/verify
curl -s -w " HTTP=%{http_code}\n" -H "$H" http://127.0.0.1:8000/api/backtest/runs/e760b3a07cfdebf8
```

**实测结果**
- `/api/auth/me`：`username=uat_trader`，`role=member`，`id=u_9ccfea290100`。
- `/api/backtest/runs`：`[]`；`/api/paper/accounts`：`[]`；`/api/live/audit`：`[]`（初始均为空）。
- `/api/live/audit/verify`：**HTTP 403**，`{"detail":"仅管理员可用"}`。
- 他人 run `e760b3a07cfdebf8`：**HTTP 404**，`{"detail":"回测不存在"}`（不泄露存在性）。

**证据**：`/tmp/uatA_evidence/`；DB 只读 `SELECT id,username,role FROM users`。

**是否满足**：基本满足（成员视角的列表/审计初始为空、verify 403、他人 run 404）。
**差距与影响**：回测落库归属存在缺陷，见场景 3 与发现 P0-1；匿名报告泄露见场景 10（P0-2）。

### 场景 2：数据是否最新

**命令**
```bash
curl -s -H "$H" http://127.0.0.1:8000/api/market/overview
curl -s -H "$H" http://127.0.0.1:8000/api/market/fundamentals/status
curl -s -H "$H" http://127.0.0.1:8000/api/system/dashboard
curl -s -H "$H" http://127.0.0.1:8000/api/market/calendar
sqlite3 data/meta/quantlab.db "SELECT end_date, COUNT(*) FROM datasets GROUP BY end_date;"
```

**实测结果（真实字段）**
- 行情：`overview` 最新 `bars_end=2026-12-02`；DB `datasets` 分布：**302 行**截至 `2026-12-02`（含 000300/000905 指数；个股 291 只），**513 行**截至 `2026-11-30`（个股 503 只）。今天 2026-12-03（周四），即约 1/3 标的滞后 1 个交易日、2/3 滞后 2 个交易日。
- 财务：`period_end=20260930`（2026 三季报），`announce_end=2026-11-30`；PIT 规则 Q3 法定截止 10-31，当前可见符合时点；2026 年报（period 20261231）法定披露截止 2027-04-30，尚不可见，属正常。
- 交易日历：`/api/market/calendar` 末日 `2026-11-30`（比行情末日还早 2 天）。
- Dashboard：`latest_data=2026-12-02`，`delisted_with_bars=0`（无退市股留存，存在幸存者偏差风险，见发现 P2-5 备注）。

**对"今天该买什么"的影响**：日频信号用昨收，滞后 1 天属正常；但 503 只滞后 2 天的个股在清单里没有被单独标注（预览只给一个整体 `stale_days`），用旧价成交的风险不透明。

**证据**：`/tmp/uatA_evidence/`；DB `datasets` 表；`/api/market/fundamentals/status`。

**是否满足**：部分满足。最新日期可查，但个股级滞后不透明、日历滞后于行情。
**差距与影响**：见发现 P2-5。

### 场景 3：今天该买什么（回测 + 可追溯字段）

**命令**
```bash
curl -s -H "$H" -H 'Content-Type: application/json' -X POST http://127.0.0.1:8000/api/backtest/run \
  -d '{"strategy_id":"state_switch_mom","params":{"lookback":20,"top_n":10},
       "universe":"index:000300","start":"2024-01-01","end":"2026-11-30"}'
# 轮询 GET /api/system/tasks/c910a9f8e70f 至 done
curl -s -H "$H" http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb
```

**实测结果**
- 任务 `c910a9f8e70f` → 终态 `done`，`run_id=3e32867dc84fdafb`。
- 指标（`data/runs/3e32867dc84fdafb/result.json`，只读核对）：年化 **41.92%**，波动 32.75%，夏普 **1.28**，最大回撤 **−28.17%**，同池等权超额 CAGR **24.94%**，IR 0.853，年换手 1.13，成交 40 笔，费用 5207.19，期末权益 2,771,797.71（本金 100 万），基准 CAGR 16.98%。
- 可追溯字段逐项核对：

| 字段 | 有无 | 取值/位置 |
|---|---|---|
| `data_snapshot`（数据指纹） | 有 | `5ab1b4c28da5d41a`（顶层 + result 内） |
| `engine_version` | 有 | `1.6.1`（顶层 + result 内） |
| `engine` | 部分 | 顶层为 `null`；`result/metrics.engine=loop`、`result.engine=loop` |
| `engine_note` | 有 | 在 `result` 内（顶层未暴露） |
| `holdout` 状态 | 有 | `{start:2026-01-01, used:true, contaminated:true, days:238}`，注明"区间包含留出集，这段之后不再干净" |
| `data_bias`（成分快照偏差） | 有 | `universe_is_current_snapshot=true`，`universe_n=300`，注明"成分是 2026-11-30 单日快照，按今天名单回溯，结论偏乐观"；`warn_n=18`，`missing=0`，`missing_delisted=0` |
| 可信度评级 | 有 | `grade=C`，`score=56`，headline"别当结论：存在会让结果偏乐观的硬伤"，blockers：基准是自建等权、不能说跑赢大盘；α 不显著（t=1.27） |

**证据**：run `3e32867dc84fdafb`；task `c910a9f8e70f`；`/tmp/uatA_evidence/run_detail.json`；`data/runs/3e32867dc84fdafb/result.json`。

**是否满足**：可追溯底座基本具备（指纹/版本/留出集/偏差/可信度都在），但**本人这条回测在自己的列表里看不到**（见下）。
**差距与影响**：
- **P0-1**：DB 只读查询 `SELECT user_id FROM runs WHERE id='3e32867dc84fdafb'` → `local`，而非 `u_9ccfea290100`；回测完成后 `GET /api/backtest/runs` 仍返回 `n=0`。同配置派生的容量/成本 run 归属却是本人。后果：用户跑完回测后在列表里找不到自己的结论，只能靠手抄 run_id；且 `local` 记录在可见性判断里被当作公共记录（见 P0-1 详述）。定位：`backend/app/domains/backtest/service.py:464`、`:646`（落库用 `auth.current_user_id() or "local"`，而 worker 线程里 ContextVar 已丢失；同函数上方 430 行已算出 `owner = ctx.owner or ...` 却没用于落库）。

### 场景 4：策略选型

**命令**
```bash
curl -s -H "$H" http://127.0.0.1:8000/api/strategy          # 18 个内置策略，只读
curl -s -H "$H" http://127.0.0.1:8000/api/strategy/state_switch_mom
```

**实测结果**
- `/api/strategy` 返回 **18** 个内置策略（成员只读）。
- `state_switch_mom` 详情含：`thesis`（逻辑）、`logic`、`works_when`、`fails_when`、`risks`、`applicability`（verdict=robust，`uncertainty=±5pp`，附 evidence run 列表）、`params_schema`（`lookback/top_n/buffer/ma_window` 及默认值/范围/说明）。
- 仅凭界面能回答：**凭什么赚钱**（趋势状态择时 + 缓冲减交易）、**什么时候会失效**（震荡市、趋势切换频繁）、**主要风险**（列在 risks）。
- 不能仅凭策略卡片回答：**该给多少钱**（容量/仓位要另去看容量分析，见场景 11）；卡片没有与当前资金量挂钩的仓位建议。

**证据**：`/tmp/uatA_evidence/strategies.json`、`strategy_detail.json`。

**是否满足**：重要档基本满足；"给多少钱"需跨到容量接口，卡片本身不闭环。
**差距与影响**：见发现 P2-4。

### 场景 5：纸面账户闭环

**命令**
```bash
# 账户 A：目标策略 state_switch_mom
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/paper/accounts \
  -d '{"strategy_id":"state_switch_mom","params":{"lookback":20,"top_n":10},"universe":"index:000300","cash":500000}'
# 账户 B：普通动量策略（绕过指数依赖问题继续走完闭环）
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/paper/accounts \
  -d '{"strategy_id":"mom_20d","params":{"lookback":20,"top_n":10,"rebalance":"weekly"},"universe":"index:000300","cash":500000}'
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/paper/accounts/b97041ceae03/rebalance   # 走三步
```

**实测结果**
- 账户 `7140432e1e0b`（state_switch_mom）：`/rebalance` → **HTTP 400**，`{"detail":"本策略需要沪深300 指数日线，但引擎没有注入。检查 meta.json 的 index 声明，以及【数据中心 → 指数日线】是否已同步"}`。指数 000300 行情已同步到 12-02（`/api/market/index/list` 证实），问题在纸面计划环节未注入指数数据。
- 账户 `b97041ceae03`（mom_20d）：第一步成交 **8** 只持仓；订单 `note="信号日 2026-12-02，数据滞后 1 天"`，`signal_date=2026-12-02`，`stale_days=1`；净值 510,965.94。
- 连续再走两步（信号日未变，仍是 12-02）：第二步新增 3 笔增量买单（对已有持仓各加 100 股），第三步无新单；DB `paper_orders` 该账户累计 **11** 笔（8 + 3）。现金 153,533 → 147,359 → 140,054。同一信号日反复点击"走一步"会因整手取整产生小额增量买单，没有"本信号日已调仓"守卫。

**证据**：账户 `7140432e1e0b`、`b97041ceae03`；`/tmp/uatA_evidence/paper_reb1.json`、`paper_reb2a.json`；DB `paper_orders`（只读）。

**是否满足**：不满足闭环。目标策略（唯一跨池稳健的 state_switch_mom）卡在纸面第一步；普通策略能走，但存在同日重复增量下单。
**差距与影响**：
- **P0-3**：指数依赖策略在纸面/实盘计划环节拿不到指数数据。定位：`backend/app/domains/paper/service.py:141` 构造 `Context` 时未注入 `index_data`；回测路径在 `backtest/service.py` 有注入（`index_data`），两边不一致。
- **P1-5**：同日重复调仓产生整手取整增量单（体验/风控）。

### 场景 6：实盘清单 + 风控

**命令**
```bash
curl -s -H "$H" http://127.0.0.1:8000/api/live/limits
# 普通账户 6ab3c79c43b6（low_vol，参数显式传入）
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/preview -d '{"account_id":"6ab3c79c43b6","persist":false}'
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/preview -d '{"account_id":"6ab3c79c43b6","persist":true}'
# 故意构造超限：5 亿账户 bc3c90176add
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/preview -d '{"account_id":"bc3c90176add","persist":false}'
```

**实测结果**
- 限额（`/api/live/limits`）：单笔 `max_order_value=50000`，当日累计 `max_daily_value=200000`，日内单数 `max_orders_per_day=50`，单票仓位 `max_position_pct=0.2`，价格偏离 `max_price_deviation=0.03`，买入现金比 `max_buy_cash_ratio=1.0`。
- 账户 `6ab3c79c43b6`（50 万）：预览 **4 通过 / 6 被拒**；被拒理由为"当日累计金额超过上限 200,000"；`persist=true` 落 4 笔单（`2026-12-03-6ab3c7-000538-buy`、`-600900-buy`、`-600015-buy`、`-601800-buy`）。
- 5 亿账户 `bc3c90176add`：**10/10 全部被拒**，理由原文：`"单笔金额 49,996,565 超过上限 50,000"`、`"当日累计金额将达 49,996,565，超过上限 200,000"`（其余标的同构）。风控规则确实生效，理由可解释。
- 另：账户 `4992241dc6f6`（low_vol 建账户时未传参数）预览 → **HTTP 500** `Internal Server Error`；后端日志 `KeyError: 'window'`（`/tmp/ql8000.log`）。建账户环节没有用 schema 默认值补齐参数，缺参直接打到策略层崩 500。

**证据**：`/tmp/uatA_evidence/preview3b_pre.json`、`preview3b_persist.json`、`preview_big.json`、`preview3_pre.json`；账户 `6ab3c79c43b6`、`bc3c90176add`、`4992241dc6f6`；订单号见上。

**是否满足**：风控规则本身满足（超限被拦、理由原文可追溯）；但建账户缺参 500 是缺陷；50 万账户受 20 万/日 + 5 万/单笔限制只能买 4 只，限额与资金量不匹配且成员看不到可调项。
**差距与影响**：P1-4（缺参 500）、P2-3（限额硬编码）。

### 场景 7：成交回填 + 对账

**命令**
```bash
# 故意用与参考价不同的价格回填 000538（参考价 54.35）
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/orders/2026-12-03-6ab3c7-000538-buy/fill \
  -d '{"shares":900,"price":40.00}'
# 正常价格回填 600900（参考价 31.05）
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/orders/2026-12-03-6ab3c7-600900-buy/fill \
  -d '{"shares":1600,"price":31.05}'
# 用与本地持仓不一致的数字对账
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/reconcile \
  -d '{"account_id":"6ab3c79c43b6","actual":{"000538":100,"600519":100}}'
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/live/reconcile \
  -d '{"account_id":"b97041ceae03","actual":{"301165":100,"600584":800}}'
```

**实测结果**
- 回填 `000538` 900 股 @ **40.00**（参考价 54.35，偏离约 −26.4%）：**被接受**，状态 `filled`，`filled_price=40.00`；回填环节**没有价格偏离校验**（预览环节的 3% 偏离规则在回填时不生效）。
- `600900` 1600 股 @ 31.05：正常回填，`filled`。
- 对账 `6ab3c79c43b6`：返回差异明细 `000538 local=0/actual=100/diff=+100`、`600519 local=0/actual=100/diff=+100`；**只读比对，不覆盖本地**（这点正确）。
- 对账 `b97041ceae03`：返回 7 条差异（如 `000988 local=700/actual=0/diff=−700`、`301165 local=600/actual=100/diff=−500`）。
- **账本割裂问题**：`6ab3c79c43b6` 已回填 000538 900 股，但对账时 `local=0`——实盘回填的持仓没有进入对账所用的持仓账本，对账无法核对"我实际成交的是不是系统委托的"。

**证据**：`/tmp/uatA_evidence/fill_wrong.json`；审计 seq 22/23/24/25；DB `live_orders`、`paper_accounts`（只读）。

**是否满足**：部分满足。对账不静默覆盖（好）；但回填不校验价格、两套账本对不上成交。
**差距与影响**：P1-2（回填价格无校验）、P1-3（账本割裂）。

### 场景 8：审计复盘（最关键）

**命令**
```bash
curl -s -H "$H" "http://127.0.0.1:8000/api/live/audit?limit=200"
# DB 只读重算哈希链（不写库）
python3 - <<'EOF'
import sqlite3, hashlib, json, urllib.parse
con=sqlite3.connect("file:data/meta/quantlab.db?mode=ro", uri=True)
rows=con.execute("SELECT seq,ts,actor,action,ref,detail,prev_hash,hash FROM live_audit ORDER BY seq").fetchall()
prev="0"*64; broken=[]
for seq,ts,actor,action,ref,detail,ph,h in rows:
    body=json.dumps({"ts":ts,"actor":actor,"action":action,"ref":ref,
        "detail":json.loads(detail or "{}")},ensure_ascii=False,sort_keys=True,separators=(",",":"))
    expect=hashlib.sha256(f"{prev}|{body}".encode()).hexdigest()
    if ph!=prev or h!=expect: broken.append(seq)
    prev=h
print("rows=",len(rows),"broken=",broken)
EOF
```

**实测结果（成员视角，共 9 条，seq 17–25）**

| seq | action | ref | detail 字段 |
|---|---|---|---|
| 17 | preview | b97041ceae03 | passed, persist=false, rejected=[], signal_date, stale_days, warnings |
| 18 | preview | 6ab3c79c43b6 | 同上（persist=false） |
| 19 | preview | 6ab3c79c43b6 | 同上（persist=false） |
| 20 | submit | 6ab3c79c43b6 | client_order_ids, count, total_value |
| 21 | preview | bc3c90176add | passed=[], persist=false, rejected（10 条理由）, signal_date, stale_days, warnings |
| 22 | fill | …-000538-buy | symbol, side, shares, cum_shares, price, status |
| 23 | fill | …-600900-buy | 同上 |
| 24 | reconcile | 6ab3c79c43b6 | checked, diffs[] |
| 25 | reconcile | b97041ceae03 | checked, diffs[] |

- 全库 25 条：本人 9 条，系统/他人 16 条；**成员看不到后 16 条**（隔离生效）。
- 哈希链只读重算：25 条 seq 1–25 连续，`prev_hash/hash` 全部衔接，无断点；锚定文件 `data/meta/live_audit_anchor.txt` 记录锚定 `seq=3`。
- 三个复盘问题逐条回答见第 4 节。

**证据**：`/tmp/uatA_evidence/audit_member.json`；DB `live_audit`（只读）；锚定文件只读。

### 场景 9：导出给券商

**命令**
```bash
curl -s -H "$H" "http://127.0.0.1:8000/api/live/orders/6ab3c79c43b6/export"
# 注入防护：源码核对 _csv_safe，并试探 universe 非法值
.venv/bin/python -c "from app.domains.live.manual import _csv_safe; [print(v,'->',_csv_safe(v)) for v in ['=CMD','+1','-2','@x']]"
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/paper/accounts \
  -d '{"strategy_id":"mom_20d","params":{},"universe":"=evil","cash":100000}'
```

**实测结果**
- CSV 列：`证券代码,方向,委托数量,参考价,参考金额,信号日,订单号`；仅导出 `pending` 订单（已成交的不在内）。
- 公式注入防护：`_csv_safe("=CMD")` → `'=CMD`（前导单引号）；`+1/-2/@x` 同样加前缀，防护在位。
- 但建账户对 `universe` 不做合法性校验：`universe="=evil"` 被接受（账户 `abe2c38dcb91`），直到计划环节才会失败；该字段不进 CSV，故未形成注入路径，但属于输入校验缺口。
- 清单不含账户资金/策略名/委托类型（限价/市价），贴进券商客户端前需要人工补；CSV 无表头说明行。

**证据**：`/tmp/uatA_evidence/`；账户 `abe2c38dcb91`；`backend/app/domains/live/manual.py` `_csv_safe`。

**是否满足**：重要档基本满足（列齐、有注入防护）；输入校验与清单信息完整度有缺口。

### 场景 10：报告与分享

**命令**
```bash
# 登录态创建分享链接
curl -s -H "$H" -X POST "http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb/share?ttl_days=7"
# 不带任何 cookie/token 访问
curl -s -o rep.html -w "HTTP=%{http_code}\n" "http://127.0.0.1:8000/report/3e32867dc84fdafb?t=<token>"
curl -s -o /dev/null -w "HTTP=%{http_code}\n" "http://127.0.0.1:8000/report/3e32867dc84fdafb"          # 无 token
curl -s -o /dev/null -w "HTTP=%{http_code}\n" "http://127.0.0.1:8000/report/3e32867dc84fdafb?t=badtoken"
# 收回后再试
curl -s -H "$H" -X DELETE "http://127.0.0.1:8000/api/backtest/share/<token>"
curl -s -o /dev/null -w "HTTP=%{http_code}\n" "http://127.0.0.1:8000/report/3e32867dc84fdafb?t=<token>"
# 匿名访问他人（管理员）run 报告
curl -s -o /dev/null -w "HTTP=%{http_code}\n" "http://127.0.0.1:8000/report/ea992d01c9b6ca39"
```

**实测结果**
- 创建分享：token `CKAv_j7iGejTeK5qHtAMHg`，TTL 7 天；有效 token 匿名访问 **200**，页面含"只读分享"角标。
- **匿名无 token**：**HTTP 200**；**匿名错误 token**：**HTTP 200**——门控未生效。
- 匿名访问管理员 run 报告 `ea992d01c9b6ca39`、`1a7dcbec302bc7ab`、`d259b37dc05e4f93`：**全部 HTTP 200**（标题分别为对应回测报告）。
- DELETE 收回链接后，`/api/backtest/runs/.../shares` 为 `[]`；但匿名带旧 token 再访问仍 **200**。
- API 层匿名访问均为 401（已实测 `/api/backtest/runs`、`/api/paper/accounts`、`/api/live/audit` 等），泄露面仅限 `/report/{run_id}` 页面。

**证据**：`/tmp/uatA_evidence/share.json`、`report_shared.html`；DB `share_links`（只读，`created_by` 为空）。

**是否满足**：不满足。分享链接的"通行证"语义被绕过：知道 run_id 即可匿名打开任意报告，收回链接也挡不住。
**差距与影响**：**P0-2**（见第 4 节与发现清单）。定位：`backend/app/domains/backtest/router.py:140` `get_run(enforce=...)`；`service.py:959` 匿名请求 `_visible_owner()` 返回 `None`，enforce 下也不做归属过滤，于是任意行都被返回；401 判断只在 `not d` 时触发。

### 场景 11：绩效与容量

**命令**
```bash
curl -s -H "$H" http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb/capacity
curl -s -H "$H" http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb/cost-sensitivity
curl -s -H "$H" http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb/shares
curl -s -H "$H" -X POST http://127.0.0.1:8000/api/backtest/runs/3e32867dc84fdafb/attribution
```

**实测结果**
- 容量（capacity）：100 万 → 年化 41.92%/夏普 1.28/费用 5,207；500 万 → 43.48%/1.29/28,496；2000 万 → 43.56%/1.289/123,353；5000 万 → 43.19%/1.285/337,809；最大 vs 基准收益衰减 **1.27pp**。
- 成本敏感（cost-sensitivity）：成本 1x 费用占本金 0.52%、年费拖累 0.18%；2x 1.04%/0.36%；3x 1.55%/0.53%；换手约 1.13–1.14。
- `/shares`：是**分享链接列表**（非持仓股数），收回后 `[]`。
- 归因（attribution，GET 404，POST 重算成功）：α 年化 27.21%，**α t=1.27**；同池超额年化 23.14%，**超额 t=1.06**；34 个月；`verdict=分不清`；因子 β：mkt 0.406 / smb 0.297 / hml −0.014 / mom 0.813；VIF mom 4.94、hml 4.99；备注"|t|≥2 才算分得清"。

**回答"给 50 万能装多少"**：容量表从 100 万起步，没有 50 万档位；按 100 万行外推，成本拖累很小（费用占本金 0.52%/年），但结论本身 α 不显著（t<2），容量数字不能被当成"策略有效"的背书。

**证据**：`/tmp/uatA_evidence/attribution.json`；capacity/cost-sensitivity 响应；派生 run `cc99ba797ff1f9f4`、`f68c72f4d1cae214`、`933096e98246e2f0`、`7acc140e489ec037`、`82ec31d7aaf00d33`、`9633b8d56ea42884`。

**是否满足**：重要档部分满足。容量/成本/归因都有，且可信度提示克制；但缺小资金档位、归因结论与评级口径一致（都说分不清）。

---

## 4. 审计能力专章

### 4.1 三条复盘问题逐条回答

**Q1："当时系统让我买什么"——能从审计还原当时清单吗？**
- 能（仅限实盘清单）。`preview` 条目 `passed[]` 含 symbol/side/shares/ref_price；`submit` 条目含 `client_order_ids/count/total_value`；`fill` 条目回填了成交量价。证据：seq 18/19/20/22/23。
- 还原不到的部分：**纸面调仓**产生的 11 笔纸面订单没有进 `live_audit`；账户创建动作也没有审计条目。

**Q2："依据是什么"——审计里有没有记录哪份策略、哪组参数、哪个 run？**
- **没有直接记录**。preview/submit 的 detail 字段为 `persist/signal_date/stale_days/passed/rejected/warnings`（submit 为 `client_order_ids/count/total_value`），**不含 `strategy_id`、`params`、来源 `run_id`、`data_snapshot`**。只能通过 `ref=account_id` 反查纸面账户表拿到策略与参数；账户与某次回测 run 之间没有链接。
- 也就是说：单看审计条目，回答不出"这份清单是用哪份策略、哪组参数、哪次回测、哪份数据指纹算出来的"。这是**审计缺失/不可追溯**级缺口（P1-1）。

**Q3："我为什么没买"——被拒理由落进审计了吗？只看不下单留痕吗？**
- 被拒理由**已落审计**：seq 21 的 `rejected[].reasons` 原文保留（"单笔金额…超过上限…"、"当日累计…超过上限…"）。
- "看过清单但没下单"**有留痕**：`persist=false` 的预览同样写审计（seq 17/18/19/21，`persist=false` 字段在条目里）。
- 缺口：被拒条目只记理由文案，没记触发限额的具体阈值与当时的账户资金/持仓快照；回填条目不记录参考价与偏离幅度（seq 22 只记成交价量）。

### 4.2 成员视角能看到什么 / 看不到什么

- 能看到：自己名下账户相关的 preview/submit/fill/reconcile 条目（seq 17–25）。
- 看不到：系统/他人的 16 条审计；`/api/live/audit/verify` 对成员 403（仅管理员可校验整条链）。
- 链完整性：本次只读重算 25 条链内无断点、seq 连续；锚定文件记录锚定 seq=3。成员侧无法自己触发 verify。

### 4.3 审计缺口分级

**A. 审计缺失 / 不可追溯（直接影响结论可信度）**
1. **审计条目缺策略/参数/来源 run/数据指纹**（P1-1）：清单的"依据"无法从审计自洽还原，需反查表且账户-run 无链接。
2. **账户创建、纸面调仓未入审计**（P2-1）：纸面阶段的决策动作不可复盘。
3. **实盘回填与对账账本割裂**（P1-3）：已回填成交不在对账持仓账本里，无法核对"成交是否符合委托"。
4. **分享链接不记录创建者**（P2-2）：`share_links.created_by` 为空，追溯不到谁把结论外发。
5. **报告页匿名越权可读**（P0-2）：审计/归属门控在 `/report` 路径失效，属于隔离与可追溯双重缺陷。

**B. 体验不佳（不直接否定可信度）**
1. 回填不校验价格偏离（P1-2，偏风控；见清单分级）。
2. 预览只给整体 `stale_days`，个股级滞后不透明（P2-5）。
3. 审计无前端筛选/检索入口（成员只能翻全量自己的条目）。
4. 对账触发只在 API，前端无入口（P2-6）。

---

## 5. 结论：能否独立完成一轮完整工作流

**判定：当前不能独立完成"选策略 → 回测 → 纸面 → 实盘清单 → 成交 → 对账"一整轮闭环。**

按环节走查：

| 环节 | 能否走通 | 卡点 |
|---|---|---|
| 选策略 → 回测 | 能跑通，但**本人回测在列表不可见**（P0-1） | 结论回看要靠手抄 run_id；列表为空会误以为没跑成 |
| 回测 → 纸面 | **卡住**（P0-3） | 唯一跨池稳健的 state_switch_mom 在纸面环节 400（指数未注入）；只能换普通策略继续 |
| 纸面 → 实盘清单 | 普通策略能出清单，风控拦单与理由可见 | 同日重复调仓产生增量单（P1-5）；建账户缺参 500（P1-4） |
| 成交回填 → 对账 | API 能走通，但**对账对不上成交**（P1-3）；回填价格无校验（P1-2） | 两套账本割裂，回填不进持仓账本 |
| 结论分享 | 链接能生成，但**匿名越权可读、收回后仍可读**（P0-2） | 结论外发存在泄露面 |

**卡点性质**：除"对账触发无前端入口"属于体验外，其余卡点都是系统缺陷/审计链断裂，不是用户不会用。一个不写代码的实盘用户在当前版本上：跑完回测找不到记录、想用的稳健策略上不了纸面、回填后对账说不清实际持仓与建议差多少、分享出去的报告任何人都能打开。

### 给两类判定问题的直接回答（对照验收标准四问）
1. **今天该买什么、依据哪份策略哪个参数**：清单能出（preview passed），但审计/条目里不挂策略参数与 run，一句话说不"清依据"。
2. **数据是不是最新、滞后几天、会不会污染结论**：整体滞后 1 天可见，503 只滞后 2 天未单独标注；财务报告期与披露截止可查。
3. **出了事能不能复盘**：清单与被拒理由可还原；"依据哪份策略/参数/数据"不能从审计自洽还原；纸面动作与账户创建无留痕。
4. **结论能不能拿去跟别人说**：报告带可信度评级（C/56，α 不显著）是加分；但分享门控可被匿名绕过，未收回/已收回链接都能被陌生人打开。

---

## 6. 发现清单

| # | 严重度 | 类型 | 现象与证据 | 修复成本量级 | 建议 |
|---|---|---|---|---|---|
| P0-1 | 阻断 | 真 bug + 隔离/审计缺口 | 异步任务 worker 线程 ContextVar 丢失，回测落库 `user_id='local'`，本人 `/api/backtest/runs` 看不到自己的回测；`local` 在可见性判断中被当公共记录。证据：run `3e32867dc84fdafb` DB `user_id=local`，列表 `n=0`；定位 `backtest/service.py:464`、`:646`（应使用同函数已算出的 `owner` 变量落库）。工作区已有对应补丁雏形。 | 小（改落库取值 + 回归用例：多用户提交后列表可见、互不可见） | **做** |
| P0-2 | 阻断 | 真 bug / 安全 + 审计缺口 | `/report/{run_id}` 匿名（无 token / 错 token / 收回后）均 200，可打开任意管理员 run 报告。证据：匿名 200 on `ea992d01c9b6ca39`、`1a7dcbec302bc7ab`、`d259b37dc05e4f93`；定位 `router.py:140`、`service.py:959`（匿名 owner=None 时 enforce 不过滤）。 | 小（匿名且无有效分享链接时按未授权拒绝；补匿名越权回归） | **做** |
| P0-3 | 阻断 | 真 bug | 指数依赖策略在纸面/实盘计划环节拿不到指数数据，state_switch_mom 纸面 400。证据：账户 `7140432e1e0b` 400 原文；定位 `paper/service.py:141` Context 未注入 `index_data`（回测路径有注入）。 | 中（plan_target 构造 Context 时注入指数日线，与回测上下文对齐；补纸面跑通指数策略回归） | **做** |
| P1-1 | 高 | 审计缺失/不可追溯 | preview/submit 审计条目不含 strategy_id/params/来源 run_id/data_snapshot，依据不能自洽还原。证据：seq 18/19/20 detail keys。 | 中（条目 detail 序列化时带上策略、参数快照、关联 run 与数据指纹；审计只读视图可展开） | **做** |
| P1-2 | 高 | 风控/审计缺口 | 回填成交不校验价格偏离参考价，40.00 vs 54.35（−26.4%）被接受；条目不记参考价与偏离。证据：seq 22，`fill_wrong.json`；定位 `live/manual.py` fill。 | 小（超 `max_price_deviation` 告警或拒绝，条目记录 ref_price/deviation） | **做** |
| P1-3 | 高 | 审计缺口 / 真 bug | 实盘回填不进对账持仓账本，对账 local=0；无法核对成交与委托一致性。证据：seq 24，000538 已回填 900 股但对账 local=0。 | 中（统一持仓/成交账本，或对账同时比对 live 成交与纸面持仓；明确两套账的语义） | **做** |
| P1-4 | 高 | 真 bug / 体验 | 建账户不按 schema 补默认值、不校验参数与 universe，缺参直接 500（KeyError: window）；`universe="=evil"` 被接受。证据：账户 `4992241dc6f6` 500、`abe2c38dcb91`；定位 `paper/service.py` create_account。 | 小（建账户时 `defaults_from_schema` + `validate_params`，非法 universe/参数返回 400 与可读文案） | **做** |
| P1-5 | 中 | 体验 / 风控 | 同一信号日重复 rebalance 产生整手取整增量买单，无"本信号日已调仓"守卫。证据：账户 `b97041ceae03` 11 笔订单。 | 小-中（信号日已调仓则跳过或仅重估不重复下单；清单标注增量来源） | **做** |
| P2-1 | 中 | 审计缺失（轻） | 账户创建、纸面调仓动作未入 `live_audit`。 | 小（补 create/rebalance 条目） | 做，可排后 |
| P2-2 | 中 | 审计缺失（轻） | 分享链接 `created_by` 为空，追溯不到分享人。证据：DB `share_links.created_by=NULL`。 | 小（创建时写入当前用户） | 做，可排后 |
| P2-3 | 低 | 体验 | 风控限额硬编码、成员不可见可调；50 万账户被 20 万/日 + 5 万/单笔限制只能买 4 只。 | 中（限额按账户资金量分级或允许成员配置，界面展示生效中的限额） | 视用户规模决定 |
| P2-4 | 低 | 体验 | 容量分析从 100 万起步，30–80 万资金用户看不到自身档位。 | 小（容量档位加入 30 万/50 万/80 万） | 视优先级 |
| P2-5 | 低 | 体验 / 数据透明 | 行情滞后按面板末日给单一 `stale_days`，503 只滞后 2 天的个股未单独标注；`delisted_with_bars=0` 幸存者偏差未在清单侧提示。 | 中（清单标注个股数据日期；偏差说明进预览 warnings） | 视优先级 |
| P2-6 | 低 | 体验 | 对账（reconcile）仅有 API，前端无触发入口；本环境无浏览器自动化，UI 仅做路由/源码/契约核对。 | 小（Live 页面加"录入实际持仓 → 对账"入口） | 视优先级 |

### 未做/不在范围
- 未跑 sweep / walkforward / factor / sweep 重接口；未调用管理员接口（sync/jobs/audit-verify）；未清理自建对象（账户、订单、run、测试数据全部保留待复核）。
- UI 未做真实点击与截图（环境无浏览器自动化）；前端路由/源码核对见场景 9/10 与 `frontend/src/pages/Live.tsx`、`PaperTrade.tsx`、`src/api/client.ts`。
