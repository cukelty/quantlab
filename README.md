# QuantLab · 本地 A 股量化研究平台

> 行情 → 策略 → 回测 → 实验，一条闭环。**免费数据源 + 单机部署 + 零云成本**，专注"把策略想法验证清楚"这件事。

![python](https://img.shields.io/badge/Python-3.12-3776AB)
![fastapi](https://img.shields.io/badge/FastAPI-0.115-009688)
![react](https://img.shields.io/badge/React-18-61DAFB)
![license](https://img.shields.io/badge/license-MIT-green)

<p align="center">
  <img src="docs/images/overview.png" alt="总览页" width="860"><br>
  <sub>总览页 · 数据覆盖 / 收藏回测净值 / 数据源状态 / 最近回测列表，一屏看完</sub>
</p>

---

## 这是什么

一个给个人研究者用的量化工作台，不是交易系统：

- **数据中心**：免费数据源（AkShare / baostock / 合成兜底）接入，Parquet 落库，DuckDB 查询，质量分级
- **策略中心**：策略就是 Python 文件，内置 Monaco 编辑器，**保存即 Git 提交**，版本可 diff、可回滚
- **回测中心**：A 股规则完整模拟（T+1 / 涨跌停 / 整手 / 停牌 / 成交量约束 / 费用 / 滑点），异步任务执行
- **实验对比**：多回测并排对比、参数扫描（看参数平原，而非单点最优）
- **因子实验室**：13 个内置因子 + 等权合成，IC / IR / t 值（**Newey-West 校正**）/ IC 衰减 / 分层单调性 / 月度热力图 / 分布直方图
- **验证工作台**：70-30 切分与滚动 walk-forward，输出"样本外保留率"，把过拟合自查变成流程
- **结论墙**：研究结论单独成库，不再散落在对话和笔记里，可归档、可导出 Markdown
- **纸面交易**：每天只走一步，检验信号在真实时间流里能不能落地（不投真钱）
- **实盘清单**：把纸面信号变成可打印/可导出的**人工下单清单**，带七条风控与链式哈希审计（不连券商）
- **前端控制台**：React + Ant Design + ECharts 深色主题，14 个页面

不做：券商 API 自动下单（只到"出清单、人工报单"这一层）、分布式集群。

**从没打开过？先看 [docs/25-user-guide.md](docs/25-user-guide.md)** —— 那是操作手册，本页只是门面。

---

## 快速开始

```bash
# 1. 安装依赖（需要 uv 和 node）
./scripts/setup.sh

# 2. 开发模式（前端热更新）
./scripts/dev.sh
#    后端 http://127.0.0.1:8000/docs
#    前端 http://127.0.0.1:5173

# 3. 或者：构建前端后单端口演示
cd frontend && npm run build && cd ..
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
#    打开 http://127.0.0.1:8000
```

首次打开后：

1. 进「数据中心」→ 选 `demo` 标的池、数据源 `akshare` → 点「开始更新」（约 2 分钟，30 只标的 6 年日线）
2. 进「回测中心」→ 选 `20 日动量轮动` → 提交回测
3. 进「实验对比」→ 勾选两条回测对比，或做一次参数扫描

> 数据源受限（公司网络 / 被限流）时，平台会自动降级到内置合成数据，保证流程永远能跑通，只是数据不是真实的。

---

## 目录结构

```
quantlab/
├── backend/
│   ├── app/
│   │   ├── core/                # 配置、日志
│   │   ├── infra/               # SQLite 元数据库、异步任务执行器
│   │   ├── domains/             # ★ 业务域（未来微服务的天然边界）
│   │   │   ├── market/          #   行情：providers / storage / service / router
│   │   │   ├── strategy/        #   策略：repository(文件+git) / templates / service
│   │   │   ├── backtest/        #   回测：engine(逐日撮合) / engine_vec(向量化) / walkforward
│   │   │   ├── experiment/      #   实验对比
│   │   │   ├── factor/          #   因子库 / IC（含 Newey-West）/ 分层分析
│   │   │   ├── paper/           #   纸面交易
│   │   │   ├── live/            #   实盘清单：broker 抽象 / 风控 / 审计链 / 人工报单
│   │   │   └── system/          #   健康检查、任务、仪表盘、结论墙
│   │   ├── cli.py               # 命令行入口（fetch / status / backtest）
│   │   └── main.py              # 装配层，只做路由挂载
│   ├── strategies/              # 策略文件（git 管理）
│   └── tests/
├── frontend/                    # React + TS + AntD + ECharts + Monaco
├── data/                        # Parquet 行情、SQLite 元数据、回测结果（不入库）
├── docs/                        # 设计文档
└── scripts/                     # setup / dev / start
```

---

## 架构一句话版

```
React 控制台 ──REST/轮询──► FastAPI 装配层
                              ├── market   服务：取数、落库、质量校验
                              ├── strategy 服务：文件、schema、git 版本
                              ├── backtest 服务：任务提交、引擎、报告
                              ├── factor  服务：因子、IC、分层
                              ├── live    服务：清单预览、风控、审计
                              └── experiment 服务：对比、扫描
                                    │
                        DuckDB+Parquet（行情） / SQLite（元数据、任务、实验）
```

**分层规则**（也是将来拆微服务的依据）：

1. `router` 只做参数校验和 DTO，不写业务
2. `service` 承载业务，跨域只通过 service 调用，不直接读别的域的表
3. 每个域对外是一个 HTTP 前缀（`/api/market`、`/api/strategy`…），拆服务时整目录搬走即可
4. 重数据（行情）与轻数据（元数据）物理分离，换 ClickHouse / PostgreSQL 只动 storage 层

详见 [docs/01-architecture.md](docs/01-architecture.md)。

---

## 策略开发

策略 = 一个目录，两个文件：

```
backend/strategies/<strategy_id>/
├── meta.json      # 名称、描述、参数 JSON Schema
└── strategy.py    # 策略实现
```

最小实现：

```python
import pandas as pd

class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        px = ctx.data["close_adj"]                       # 复权收盘价宽表
        score = px.pct_change(int(ctx.params["lookback"]))
        dates = ctx.rebalance_dates(ctx.params["rebalance"])
        s = score.loc[score.index.intersection(dates)]
        return s.rank(axis=1, ascending=False).le(int(ctx.params["top_n"]))
```

规则：

- **只输出目标权重/选股掩码**，不取数、不下单、不算成本 —— 同一份代码可直接复用于回测、纸面、实盘
- 返回 `bool` 矩阵 = 等权持有选中标的；返回 `float` 矩阵 = 按权重（合计 > 1 会自动归一）
- 信号在 `t` 日产生，引擎在 `t+1` 交易日**开盘**执行，天然无未来函数
- 参数表单由 `meta.json` 的 JSON Schema 自动渲染，加参数前端零改动

内置 16 个策略：

| 方向 | id |
|---|---|
| 动量 | `mom_20d`（20 日动量）、`mom_lowturn`（动量 + 低换手）、`risk_adj_mom`（动量/波动）、`trend_filter_mom`（净值在 MA60 上方才持仓） |
| 状态切换 | `state_switch_mom`（沪深300 趋势 + 缓冲，牛市持有动量、熊市空仓） |
| 反转 / 趋势 | `reversal_1m`（一月反转，带流动性下限）、`rsi_reversal`（RSI 超卖）、`dual_ma`（双均线） |
| 低波 / 多因子 | `low_vol`（60 日波动升序）、`multi_factor`（三因子打分）、`value_quality`（PB + ROE） |
| 财务 | `quality_value`（PIT 质量+成长）、`accrual_quality`（应计质量，利润的现金含量）、`earnings_accel`（盈利加速，增速的二阶变化） |
| 指数择时 | `index_ma_timing`（指数 MA 择时，可跨市场比） |
| 基线 | `buy_hold`（等权买入持有） |

每个策略的 `meta.json` 里带一段 `applicability`：实测过哪些池子、区间、误差量级和结论。
策略列表出标签，回测详情页在池子超出实测范围时直接标「外推」，不再靠人记。
字段约定与 16 个策略的判定见 [docs/33-strategy-applicability.md](docs/33-strategy-applicability.md)；
每个策略的已知结论见 [docs/25-user-guide.md](docs/25-user-guide.md#41-内置策略清单) 4.1 节；
2026-12 的跨池复核（为什么应计和反转的 alpha 都被撤回）见
[docs/32-zz500-robustness.md](docs/32-zz500-robustness.md)。

细节与 ctx 全部接口见 [docs/04-strategy-spec.md](docs/04-strategy-spec.md)。

---

## 因子与 IC（为什么不只看 t 值）

因子实验室做三件事，第三件是最容易漏的：

1. **IC 序列**：日度 Rank IC、胜率、中位数、ICIR
2. **Newey-West 校正**：`horizon=5` 的日度 IC 相邻样本重叠 4 天，实测 lag1 自相关 **0.719**，
   直接算 `t = IR·√n` 会高估显著性。`newey_west_t()` 取 `lag = horizon − 1`，每个持有期各自校正
3. **IC 与分层打架时，谁说了算**

第 3 点不是理论，是实测：

| mom_20 @ hs300 | 值 |
|---|---|
| IC 均值 | −0.0123 |
| naive t / NW t (lag=4) | −2.58 / **−1.48** |
| 分层 Q5 / Q1 年化 | **30.0% / 17.0%** |
| 分层夏普 Q5 / Q1 | 1.16 / 0.69 |

IC 看着无效，头部组合却明显更强。原因是 IC 分布**肥左尾**：最差 −0.70，负值日平均 −0.179，正值日只有 +0.155。
少数极端反转日把均值拽下去了，但没破坏排名。

所以判定逻辑不看 t 一条腿：

- NW t 显著 → 通过
- NW 不显著 **但分层 ρ ≥ 0.7** → 提示"IC 被极端日稀释，看头部组合"
- 两者都不行 → 判定无效

配套还有**月度热力图**（缺月返回 `None` 而不是 0，否则会把没数据的月份画成"IC=0"）
和**分布直方图**（21 箱、偏度、中位数），用来判断"是信号弱"还是"是分布歪"。
完整六步判断顺序见手册第 8 章。

---

## 回测规则（A 股）

| 规则 | 处理方式 |
|---|---|
| T+1 | 当日买入不可卖（先卖后买的执行顺序天然满足） |
| 涨跌停 | 按板别（主板 10% / 创业板·科创 20% / 北交所 30%），开盘触板则不成交；主板 ST 按 5%（名称先验 + 当日振幅否决，见下） |
| 整手 | 100 股向下取整 |
| 停牌 | 当日成交量 0 视为不可交易 |
| 成交量约束 | 单标的单日不超过当日成交量的 10% |
| 费用 | 佣金万 2.5（最低 5 元）+ 印花税 0.1%（卖出）+ 过户费 |
| 滑点 | 默认 5 bps 单边，可调 |
| 复权 | 收益用复权价（close × adj_factor），涨跌停用原始价 |

指标定义（夏普用 252 交易日、无风险利率 0）见 [docs/05-backtest-rules.md](docs/05-backtest-rules.md)。

### 基准口径（别把自建等权当成指数）

| 基准 | 是什么 | 能不能说"跑赢大盘" |
|---|---|---|
| `index:000300` / `index:000905` | 真·沪深300 / 中证500 指数日线（默认） | 能 |
| `ew_bh` / `ew_daily` | 你选的这篮子票的等权组合，自建 | 不能，只能做风格对照 |
| `none` | 不对比 | — |

同一策略换基准结论会翻面：mom_20d 跑 hs300 池，对池内等权是 -5.1% 超额，对真沪深300 是 +7.1%。
指数日线没同步时**直接报错、不静默降级**，同步命令 `python -m app.cli index 000300`
或数据中心页的「指数日线 → 同步」。细节见 [docs/08-account-and-ops.md](docs/08-account-and-ops.md)。

### 单指数回测

同样的指数还能反过来当**标的**：选一个指数，跑"满仓 / 空仓"的择时策略，
基准固定为这只指数的买入持有，超额就是择时到底有没有用。
它把选股和口径两件事都拆掉了，是平台上最干净的实验台，也是唯一能跨市场比的地方
（A 股 / 美股同一套代码）。已内置 `index_ma_timing`，结论见
[docs/14-index-backtest.md](docs/14-index-backtest.md)：

> 200 日均线择时在沪深300、科创50、纳指100、标普500 上全部跑输买入持有 3~5 个百分点。
> 回撤确实降了，但那是用收益换的，不是免费的。

### 口径世代与分红（为什么列表里要分代）

`ENGINE_VERSION` 管"怎么算净值"，`CALC_ERA` 管"喂进去的东西对不对"，两个版本号分工：

- 引擎改规则 → `ENGINE_VERSION` +1，`run_id` 变，旧缓存自动失效；
- 只是输入口径变了（参数表单 bug 修了、超额开始扣分红）→ `CALC_ERA` +1，`run_id` **不变**，
  否则 141 个算得没错的历史 run 会一起作废。

回测列表按 `口径 / 引擎 / 关键词` 筛选，旧记录标 `pre1.6`（那一代从界面改的参数没提交，
跑的都是默认值）。详情页的"超额年化"下面有一行小字：策略含分红、基准是价格指数不含，
要扣掉这只指数的股息率（沪深300 2.94%、科创50 0.26%，差 13 倍，不能用常数）。
详见 [docs/15-credibility-ops.md](docs/15-credibility-ops.md)。

### 数据边界（幸存者偏差与 PIT）

- **退市股拿不到行情**：新浪/腾讯/东财对已退市代码普遍返回空（实测），所以退市股在回测里仍然"不存在"。
  平台不假装没这回事：数据中心显示"退市股中已有行情 0 只"并给黄色提示，每次回测结果里带 `data_bias`。
- **僵尸持仓已修**：持仓连续 10 个交易日无行情且后续再无 K 线 → 按最后有效价清算并留痕，
  不再让净值冻结在旧价上。中间断十几天但后面又复牌的，按停牌处理，不误判。
- **ST 5% 涨跌停**：主板 ST 是 5%，但免费源拿不到"历史简称"——东财业绩报表的「股票简称」返回的是
  抓取当时的名字（全库 11,653 个代码里"不同期不同名"的记录数为 0，不可能）。所以口径是
  **名称先验 + 当日振幅否决**：只有当天整根 K 线都在 ±5.2% 以内、且名称说是 ST，才按 5% 处理；
  当天振幅超过 5.2% 就说明限幅不是 5%，直接否决。要点：只有拿到真正的简称变更历史（交易所/巨潮公告）才能彻底解决。
- **PIT 财务**：`python -m app.cli fundamentals 2019 2026` 拉业绩报表（自带公告日），
  只用"当时已公布"的数字；策略在 `meta.json` 声明 `fundamentals: ["roe", ...]` 后可用 `ctx.data["fund_roe"]`。
  内置策略「PIT 质量+成长（财务）」是完整示例。

### 成分口径（当前快照 ≠ 历史 PIT）

`universe_members` 存的是拍快照那天的名单，而回测要回溯到几年前。结果里因此带
`data_bias.universe_is_current_snapshot` 和一句人话说明；是当前快照时详情页显示黄条。
**没有伪成分重建**——这个偏差的上界要靠对照实验量化，不靠补数据假装。

### 数据体检（回测前置门禁）

`python -m app.cli audit` 逐只票检查：样本过少、重复日期、收盘缺失、OHLC 不自洽、
**复权后**单日涨跌超 45%、零成交占比、16 天以上的行情缺口、复权因子跳变。
判 `broken` 的标的在回测加载数据时直接排除（并告诉你是哪几只、怎么重拉），
`warn` 放行但写进结果的 `data_bias.quality`。实测 799 只：ok 730 / warn 67 / broken 2。

### 多重检验惩罚（DSR / PBO）

扫 6 组参数挑最好的那组，夏普 0.47 听着还行；扣掉"试 6 次"的运气门槛（SR0≈0.13）后
DSR=0.83 —— 只能算边缘。参数扫描结果里直接给 `significance`，滚动验证结果里给 PBO 近似值。
两个数字都不改回测结果，只回答一个问题：**这个夏普是不是我试出来的。**

### 引擎口径（1.5.0 起）

两条容易搞错、错了也不报错的规则：

- **分红按再投处理**：除权日按 `adj_factor` 比例补股数，成交与估值仍用真实价。
  不做这件事，每一笔分红都会变成亏损、每次 10 转 6 都变成单日腰斩。
- **只在信号日调仓**：月频策略就是月频，不会每天被拉回目标权重；
  信号日被涨跌停挡住的单子次日重试。

引擎语义一改必须升 `ENGINE_VERSION`（它进 run_id，否则缓存会拿旧口径的结果冒充新的）。
`1.5.0` 之前的所有 run 结论作废，自查过程见 [docs/10-self-check.md](docs/10-self-check.md)。

### 可信度评级（A / B / C）

每次回测、每次参数扫描、每次 walk-forward，结果里都带一个 `credibility`：

- **A 可以拿去决策** / **B 能看，但要打折** / **C 别当结论**

它不是新算的东西，只是把散落的证据收成一张检查表：样本长度、数据完整性、基准是不是真指数、
基准覆盖率、撮合口径是否完整（向量引擎不模拟涨跌停/整手/停牌/ST → 一票降 C）、成交阻断率、
DSR、PBO、保留率、留出集是否被污染。一票降 C 的只有四类硬伤，其余降 B。

回测列表有「可信度」列，详情页顶部是逐条 ✓/✗ 的检查表——**先看这个，再看夏普**。

### 成本敏感度与盈亏平衡点

`GET /api/backtest/runs/{id}/cost-sensitivity` 会把佣金/印花税/过户费/滑点/冲击成本
按 1×/2×/3×/5× 放大重跑（最低佣金 5 元是定额，不缩放），并给出：

- `fee_pct_of_capital`（费用吃掉多少本金）、`fee_drag_annual`（年化拖累）
- `breakeven_multiple`：超额年化过零时的成本倍数

实测 hs300 `trend_filter_mom`：超额 +6.01%，**breakeven 只有 2.93×**——成本翻三倍，
"跑赢大盘 6 个点"就没了。高换手策略的价值判断，看这个数比看夏普靠谱。

### 留出集（holdout）

`settings.holdout_start`（默认 `2026-01-01`）之后的数据是留出集。回测照常允许跑，
但结果会标 `holdout.contaminated = true` 并在详情页/列表/walk-forward 三处显形，
同时扣掉可信度评级的一档。**留出集的价值在于干净，不在于禁止**——看过就留痕。

### 成交质量

每次逐日回测都会记下"这些单子当时到底能不能成交"：买卖被停牌/涨跌停挡掉的占比（hs300 实测 0.34%）、
成交量参与率砍单、现金不足、停牌日估值占比（0.18%）。详情页有「成交质量」卡片，
向量引擎不逐单撮合，不展示该卡片。

---

## 报告、分享与账户

- 回测详情页点「打印报告」→ `/report/{run_id}`，浏览器 `Cmd/Ctrl+P` 存 PDF
- 点「分享」生成只读链 `?t=<token>`：默认 7 天过期、可撤销、带访问计数。
  对方只能看这一份报告，看不到代码、数据、任务列表，也改不了任何东西
- **账户系统**：首次打开 `http://127.0.0.1:8000/login` 会让你建第一个管理员，
  之后进入"需要登录"模式（在此之前系统完全开放，等同单机自用）
  - 每个账号有自己的策略仓库（`backend/strategies/u_<id>/`）、回测记录、纸面账户
  - 内置策略对成员**只读**，卡片上点「复制到我的」变成自己的副本再改
  - 管理员能看所有人的回测、能建/删用户；登录态是服务端会话表，能随时踢人
- 只想用老办法（一把密码锁全站、不要用户体系）：`backend/.env` 设 `AUTH_PASSWORD`
  且不建任何账号即可，退化为 HTTP Basic
- **隔离边界**（2026-12 全面审计后）：回测记录、策略仓库、纸面账户按 owner 隔离；
  实盘清单开鉴权后**仅管理员**可见（它连着账户级数据）；结论墙是全局研究笔记，不按人分
- 长期常驻：`./scripts/install-launchd.sh`（LaunchAgent，开机自启）
- 日志：`data/logs/quantlab.log`；CI：`.github/workflows/ci.yml`

详见 [docs/07-deploy.md](docs/07-deploy.md)；安全与越权边界见 [docs/34-full-audit.md](docs/34-full-audit.md)。

## 实盘清单（P0：不连券商）

纸面交易告诉你"信号长什么样"，实盘清单告诉你"今天到底该报哪几笔"。这一层**故意不到券商**：

```
纸面账户 → 目标组合 → 与当前持仓的差额 → 风控 → 订单草稿 → 导出 CSV → 手工报单 → 回填成交价
```

- **同一套目标**：`paper` 与 `live` 共用 `plan_target()`，账面与实盘不会算出两个答案
- **七条风控**（单笔 5 万 / 单日 20 万 / 单日 50 笔 / 单票 20% / 价格偏离 3% / 可用现金比例 / 自有仓位校验），
  任何一条不过就整单拒绝，不做"部分放行"
- **幂等**：每张单带 `client_order_id`，网络抖动重复提交不会变成两笔
- **审计链**：每次预览/成交/撤单都写一条 `sha256(prev_hash | 规范化 JSON)`，只 append。
  `GET /api/live/audit/verify` 回 `{"ok":true,"checked":16,"broken_at":null}`，改一个字就断链
- **支持部分成交**：回填可填多笔价格+数量，按成交量加权均价入账
- **CSV 可直接念**：导出的表就是给人照着敲的，不要求装任何客户端

页面在「实盘清单」，`/api/live/*` 共 9 个端点。QMT 只读与自动下单在 [docs/29-live-trading-plan.md](docs/29-live-trading-plan.md) 里，
**前提是先纸面跑够 30–90 天**，不是先接通道。

---

## 每日定时任务

收盘后自动往前跑，不用每天手点：

1. 增量更新行情（近 7 天，upsert 合并）
2. 同步沪深 300 / 中证 500 指数日线（失败只记 errors，不阻断后续）
3. 拍沪深 300 / 中证 500 成分快照（**PIT 只能靠每天累积**）
4. 所有纸面账户按最新行情走一步
5. 写一条 `job_runs` 记录

**漏跑会补**：进程启动时若发现今天该跑而没跑成（或只跑了一半），会先打 warning 再补跑一次 —— 笔记本 17:30 关机不用管。

配置：`SCHEDULER_ENABLED`（默认开）、`DAILY_JOB_TIME`（默认 17:30）、`DAILY_UNIVERSE`（默认 hs300）。
页面入口在「设置 → 每日定时任务」，可看上次结果、可手动补跑（同一天已成功会自动跳过）。
任务池按车道分开：拉数（`market.*`，`MAX_WORKERS_MARKET=3`）与回测（`backtest.*`，`MAX_WORKERS_BACKTEST=2`）
不再互相堵；白天补全市场不影响你同时跑回测。

## 接口

启动后自动生成：`/docs`（Swagger UI）、`/openapi.json`。

主要端点：

```
GET  /api/system/dashboard          首页概览
GET  /api/market/providers          数据源可用性
POST /api/market/update             触发数据更新（异步任务）
GET  /api/market/bars               单标的 K 线
POST /api/market/index/sync-dividend 指数股息率同步（超额口径修正用）

GET  /api/auth/status               是否需要登录 / 有没有账号
POST /api/auth/login                登录（返回 Bearer token）
GET  /api/auth/users                用户列表（管理员）

GET  /api/strategy                  策略列表（私有的排在前面）
POST /api/strategy/{id}/fork        复制到我的仓库
PUT  /api/strategy/{id}/code        保存代码（自动 git commit）
GET  /api/strategy/{id}/versions    版本历史

POST /api/backtest/run              提交回测（异步）
POST /api/backtest/runs/{id}/share  生成只读分享链接
GET  /api/backtest/runs             回测列表（era / engine / q 过滤）
GET  /api/backtest/runs/{id}        回测详情（含完整结果 + credibility + holdout + benchmark_dividend）
GET  /api/backtest/runs/{id}/cost-sensitivity   成本 1×/2×/3×/5× + breakeven
GET  /api/backtest/runs/{id}/capacity           资金容量（冲击成本）
POST /api/backtest/sweep            参数扫描（异步，含 DSR 与 credibility）
POST /api/backtest/walkforward      滚动验证（异步，含 PBO、保留率、credibility）
GET  /api/experiment/compare        多回测对比

POST /api/factors/analyze           单因子分析（IC / Newey-West t / 分层 / 月度 / 分布）
GET  /api/factors                   因子列表

POST /api/live/preview              生成今日订单草稿（过风控）
GET  /api/live/orders               订单列表
POST /api/live/orders/{id}/fill     回填成交（支持部分成交）
POST /api/live/orders/{id}/cancel   撤单
GET  /api/live/orders/{account_id}/export  导出 CSV
GET  /api/live/audit                审计日志
GET  /api/live/audit/verify         校验哈希链
GET  /api/system/findings           结论墙
```

任务模型：`POST` 返回 `task_id`，前端轮询 `GET /api/system/tasks/{id}` 拿 `progress` 和 `status`。
详见 [docs/03-api.md](docs/03-api.md)。

---

## 配置

所有配置集中在 `backend/app/core/config.py`，可用 `.env` 覆盖：

```bash
cp backend/.env.example backend/.env
```

常用项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `DEFAULT_PROVIDER` | `auto` | auto / akshare / baostock / synthetic |
| `DEFAULT_UNIVERSE` | `demo` | 标的池 |
| `INITIAL_CASH` | `1000000` | 回测初始资金 |
| `COMMISSION_RATE` | `0.00025` | 佣金率 |
| `SLIPPAGE_BPS` | `5` | 滑点（bps） |
| `MAX_WORKERS` | `2` | 回测并发任务数 |
| `SCHEDULER_ENABLED` | `true` | 是否启用每日定时任务 |
| `DAILY_JOB_TIME` | `17:30` | 日终任务触发时间（本地时间） |
| `DAILY_UNIVERSE` | `hs300` | 日终增量更新哪个池 |
| `AUTH_PASSWORD` | 空 | 设了就开 HTTP Basic（不建用户时生效） |

---

## 推送到 Gitee / GitHub

本仓库已经是 Git 仓库，策略保存会自动产生提交。推送到远端：

```bash
# GitHub
git remote add origin git@github.com:<you>/quantlab.git
git push -u origin main

# Gitee
git remote add origin git@gitee.com:<you>/quantlab.git
git push -u origin main
```

> `.gitignore` 已排除 `data/`（行情与回测结果体积大、可重建）、`.venv`、`node_modules`。
> 策略目录 `backend/strategies/` 会入库 —— 这是你最有价值的资产。

---

## 常见问题

**Q：数据更新报"Connection aborted"？**
免费接口（东方财富/新浪）有频控。平台已做重试 + 节流 + 多源降级；仍失败时可改用 `baostock` 或 `synthetic`，或在终端直接跑：

```bash
cd backend && .venv/bin/python -m app.cli fetch --universe demo --size 30
```

**Q：回测很慢？**
单标的日频约 0.1–0.3 秒；30 标的 8 年 ≈ 5–10 秒。全市场用向量化引擎（`backtest/engine_vec.py`，不模拟逐单撮合，可信度会被降级）。

**Q：为什么结果和别处不一样？**
大概率是这四点之一：复权处理、成交时点（开盘 vs 收盘）、费用/滑点、是否剔除退市股。本平台的每个假设都写在文档里。

**Q：能实盘吗？**
**不能自动下单。** 现在做到「实盘清单」：纸面账户算出目标组合 → 与真实持仓取差 → 过七条风控 → 导出 CSV → 你在券商 App 里手工报单 → 回填成交价。
这一步能覆盖 90% 的落地摩擦（停牌、涨跌停、手数、T+1 可用余额），且没有任何"程序替你按按钮"的风险。
接 QMT 的三条路径与门槛写在 [docs/29-live-trading-plan.md](docs/29-live-trading-plan.md)，前置条件是纸面跑够 30–90 天。

---

## 研究流程建议

一套诚实的验证顺序，缺一步结论都不可信：

1. **因子层**：跑 IC 与分层，先确认信号有预测力（`因子实验室`）
2. **策略层**：把因子做成策略，跑单次回测看成本和换手是否合理
3. **稳健性**：看成本表里的 breakeven 倍数、资金 1M→50M，看结论在什么条件下崩掉（回测详情页）
4. **样本外**：walk-forward，看保留率。保留率 < 0.5 基本等于拟合历史
5. **纸面交易**：让它自己跑几天，看信号频率、下单手数、停牌与涨跌停的真实摩擦
6. **实盘清单**：纸面稳了再切清单，先小资金手工报单，把"回填 vs 实际成交"的差记下来

> 示例结论（30 只样例池，2019-01~2026-11）：`mom_20d` 样本内夏普 ~2.0，
> walk-forward 样本外夏普为负，保留率 -0.43。**这不是 bug，是这类工具的用处**。

---

## 路线图

- [x] Phase 1 数据层：多源接入、增量落库、质量校验
- [x] Phase 2 回测：A 股规则、异步任务、报告、实验对比
- [x] Phase 3 研究增强：因子库与 IC 分析（Newey-West 校正、月度热力图、分布）、walk-forward、归因
- [x] Phase 4 纸面交易：每日信号、模拟持仓、日终定时任务
- [x] Phase 5 多用户与权限、分享链接、可信度评级、结论墙
- [x] Phase 6 部分：
  - [x] 实盘 P0（人工单清单 + 七条风控 + 哈希审计链）
  - [x] 港股/美股可行性侦察：港股（新浪源 + 668 只港股通）可行，美股全量清单**无源** → [docs/27](docs/27-hk-us-feasibility.md)
  - [ ] 港股全量校验（8 天计划，[docs/28](docs/28-hk-verification-plan.md)）
  - [ ] QMT 只读 / 自动下单（须纸面 30–90 天，[docs/29](docs/29-live-trading-plan.md)）

研究结论与待办见 [docs/24-state-split-result.md](docs/24-state-split-result.md)、[docs/06-roadmap.md](docs/06-roadmap.md)。

---

## License

MIT
