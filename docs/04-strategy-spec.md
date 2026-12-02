# 策略开发规范

## 1. 策略是什么

一个目录：

```
backend/strategies/<strategy_id>/
├── meta.json      # 元信息 + 参数 JSON Schema（前端表单来源）
└── strategy.py    # 实现
```

`meta.json` 示例：

```json
{
  "id": "mom_20d",
  "name": "20 日动量轮动",
  "description": "按过去 N 日涨幅排序，持有最强的 top_n 只",
  "market": "cn",
  "freq": "1d",
  "tags": ["template", "momentum"],
  "params_schema": {
    "type": "object",
    "properties": {
      "lookback": {"type": "integer", "title": "动量回看天数", "default": 20, "minimum": 5, "maximum": 250},
      "top_n": {"type": "integer", "title": "持仓只数", "default": 10, "minimum": 1, "maximum": 50},
      "rebalance": {"type": "string", "title": "调仓频率", "default": "weekly", "enum": ["daily", "weekly", "monthly"]}
    },
    "required": ["lookback", "top_n", "rebalance"]
  }
}
```

**参数 schema 就是前端表单**：新增一个参数，前端零改动。校验（必填 / 类型 / 枚举 / 范围）在后端提交回测前统一执行。

## 2. 必须实现的接口

```python
class Strategy:
    def generate(self, ctx) -> pd.DataFrame:
        ...
```

可选：

```python
class Strategy:
    def __init__(self, params): ...   # 若不写，参数从 ctx.params 取
    def prepare(self, ctx): ...       # 预计算，结果放 ctx.meta 里共享
```

## 3. 返回值契约

| 返回 | 含义 |
|---|---|
| `bool`/`0-1` 矩阵 | 选中的标的等权持有（满仓） |
| `float` 矩阵 | 目标权重；行合计 > 1 时自动归一，≤ 1 时保留现金 |
| index | 信号日（通常是调仓日）；不在 index 里的日期沿用上一组权重 |
| columns | 标的代码；未知代码会被丢弃，缺失标的使用 0 权重 |

**执行时点**：`t` 日的信号，在下一个交易日**开盘**成交。这是引擎强制的，策略作者不需要（也无法）自己控制。

## 4. ctx 提供什么

```python
ctx.params          # dict，本次回测的参数
ctx.data["open"|"high"|"low"|"close"|"close_adj"|"volume"|"amount"]  # 宽表，index=日期, columns=标的
ctx.prices          # 等价于 ctx.data["close_adj"]，最常用
ctx.calendar        # 交易日索引
ctx.symbols         # 标的列表
ctx.start / ctx.end # 回测区间
ctx.rebalance_dates("daily"|"weekly"|"monthly")  # 调仓日索引
```

**刻意不给的东西**：数据库连接、文件读写、网络请求、下单接口。
策略只能看数据、算信号、返回权重 —— 这样同一份代码可以直接搬到纸面交易、实盘，也可以在沙箱里跑而不担心副作用。

## 5. 内置模板

| ID | 逻辑 | 教学价值 |
|---|---|---|
| `buy_hold` | 全池等权买入持有 | 基准，任何策略都要先打败它 |
| `mom_20d` | 20 日动量 + 周度调仓 | 截面选股的标准写法 |
| `mom_lowturn` | 同上 + 持仓缓冲带（跌出前 N×(1+buffer) 才卖） | 用缓冲带压换手；默认 top10/buffer1.0，见 docs/13 |
| `dual_ma` | 双均线趋势过滤 | 时序择时 + 选股混合 |
| `multi_factor` | 动量 + 反转 + 低波 zscore 打分 | 多因子的入门版本 |
| `rsi_reversal` | RSI 超卖反转 | 均值回归类 |

## 5.1 中文说明书（`guide` 段，新策略必填）

第二个评审轮之后，`meta.json` 多了一个 `guide` 段——**策略要能自己讲清楚自己**，
而不是把"这策略为什么可能有用"散落在 docs 里：

```json
"guide": {
  "thesis": "一句话收益来源：赚的是什么钱、谁在亏这笔钱",
  "logic": "信号怎么算、什么时候调仓、边界怎么处理",
  "params": {"lookback": "这个参数调大调小分别改变什么", "...": "..."},
  "works_when": "什么区制 / 什么池子 / 什么流动性环境下应该有效",
  "fails_when": "什么情况下会失效，历史上失效的样子",
  "risks": "换手与成本、容量、集中度、数据依赖等具体风险"
}
```

规则（`app/domains/strategy/guide.py` 强制，`scripts/audit/contract_check.py` 会跑）：

1. `params` 的键必须与 `params_schema.properties` **完全一致**——多一个少一个都报错。
   这条是为了防止"说明里写了 `window`、schema 里叫 `ma_window`"这种对不上的情况。
2. 每个字段有最小长度校验，`"待补充"` 这类占位过不了。
3. 前端策略详情页有独立「策略说明」tab，缺 guide 的策略在列表里标「缺少说明」，
   `guide_issues` 会在详情页红字列出。

18 个策略的完整说明书见 `docs/40-strategy-guide.md`。

## 6. 版本管理

- 前端保存代码 → 后端 `compile()` 语法检查 → 写文件 → `git add backend/strategies/<id>` → `git commit`
- 只提交该策略目录，不影响工作区其它改动
- 版本历史页可查看任一 commit 的代码、diff、并回滚
- 回测记录里保存 `strategy_version`（短 commit），报告可追溯"这组数字是哪个版本跑出来的"

## 7. 写策略的六条经验

1. **先写基线**：任何新想法先跑 `buy_hold`，跑不赢就别谈。
2. **不要用未来数据**：只用 `close_adj` 的滚动计算；财务数据在 Phase 3 之前不要碰（还没有 PIT）。
3. **控制换手**：周度调仓 + 8 只持仓在样例池上年换手能到 50 倍以上，成本会吃掉大半收益。
4. **参数别太多**：3 个以内。参数越多，越容易在样本内拟合噪声。
5. **看参数邻域**：扫描时希望看到"一片都还行"，而不是一个尖峰。
6. **承认不知道**：策略写清楚"它赚的是什么钱"（动量延续 / 均值回归 / 风险溢价），说不清就先别上。

## 8. 执行隔离

策略在**任务线程**中执行，与 Web 服务同进程但不同线程。当前阶段是个人单机、代码由本人编写，因此不做重沙箱；但已具备：

- 语法检查（保存时）
- 参数校验（回测前）
- 异常隔离（策略抛错 → 任务失败，不影响服务）
- 超时/取消（`TaskContext.report` 会检查取消信号）

> 若将来开放给他人使用，把 `strategy_service.load_module` + 引擎执行整体放进独立 worker 容器即可，接口不需要改。
