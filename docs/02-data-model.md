# 数据模型

## 1. 行情存储（Parquet）

### 目录

```
data/bars/market=cn/freq=1d/600519.parquet
```

一个标的 = 一个文件，天然支持增量更新与按标的删除。Hive 风格路径为将来扩市场做准备：

```
data/bars/market=hk/freq=1d/00700.parquet
data/bars/market=us/freq=1d/AAPL.parquet
data/bars/market=crypto/freq=1d/BTCUSDT.parquet
```

### 文件结构

| 列 | 类型 | 说明 |
|---|---|---|
| `date` | index, datetime64 | 交易日 |
| `open/high/low/close` | float | **未复权真实价格**，用于涨跌停判断 |
| `volume` | float | 成交量（股） |
| `amount` | float | 成交额（元） |
| `adj_factor` | float | 复权因子 = 后复权价 / 真实价 |
| `symbol` | string | 冗余存一列，供 DuckDB 跨文件查询 |

分析收益时用 `close_adj = close × adj_factor`，判断涨跌停时用原始 `close/open`。
两套价格都保留是**故意的**：只存一套必然会在某处出现假信号。

## 2. 元数据表（SQLite）

```sql
symbols(market, symbol, name, exchange, board, listed_date, is_active, updated_at)
datasets(market, freq, symbol, start_date, end_date, rows, source, quality, updated_at)
tasks(id, type, status, progress, message, payload, result, error, created_at, started_at, finished_at)
runs(id, user_id, strategy_id, strategy_version, params, universe, start_date, end_date,
     cost_config, data_snapshot, metrics, status, result_path, created_at, finished_at)
experiments(id, name, note, run_ids, created_at)
```

设计要点：

- `datasets.quality` 用 `ok / warn / broken` 三档分级，按以下规则判定：
  - `broken`：出现非正价格、high < low
  - `warn`：缺失日超过 25%，或单日涨跌幅超过 25%
  - 否则 `ok`
- `runs.user_id` 现为固定 `local`，为将来多用户预留；`experiments` 同理
- `tasks.result` 存 JSON 摘要，避免前端为了看结果而多次请求

## 3. 回测结果文件

```
data/runs/<run_id>/result.json
```

结构：

```json
{
  "run_id": "...", "strategy": {"id","name","version"}, "params": {...},
  "universe": "demo", "symbols": [{symbol,name}], "start": "...", "end": "...",
  "cost": {...}, "data_snapshot": "...",
  "metrics": {...}, "timeline": [{date,equity,cash,benchmark,drawdown,positions}],
  "yearly": [{year,ret,benchmark,maxdd}], "monthly": [{year,month,ret}],
  "trades": [{date,symbol,side,shares,price,amount,fee}],
  "positions": [{symbol,shares,price,value,weight}],
  "stats": {...}
}
```

体积控制：`timeline` 为日频（10 年约 2400 点），`trades` 最多保留最近 3000 条。

## 4. 数据快照与复现

```python
data_snapshot_id = sha1(标的数 | 总行数 | 起始日期 | 结束日期)[:12]
```

写入 `runs.data_snapshot`。它不保证逐字节一致，但能快速判断"这份回测用的是哪批数据"。
Phase 3 会升级成内容哈希（对 Parquet 目录做 Merkle 摘要），做到字节级复现。

## 5. 已知的数据局限（必须知道）

| 局限 | 影响 | 计划 |
|---|---|---|
| 标的池是**当前**成分股 | 幸存者偏差，长期年化虚高 | Phase 3 引入退市股 + 历史成分股表 |
| 无 point-in-time 财务数据 | 财务因子会泄漏未来 | Phase 3 按公告日入库 |
| 免费源无逐笔/盘口 | 无法做高频与撮合细节 | 不在本期范围 |
| 复权因子来自日频后复权 | 大体够用，极端分红需校对 | Phase 3 接独立复权因子表 |
