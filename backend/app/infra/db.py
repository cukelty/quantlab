"""SQLite 元数据库。

设计说明：
- 行情数据（重）放 Parquet，元数据/任务/实验（轻）放 SQLite。
- 表结构里预留 user_id / tenant，将来上 PostgreSQL 或拆服务时不用改模型。
- 这里只做连接与建表，不做业务逻辑；业务逻辑在各自 domain/service 里。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator

from app.core.config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS symbols (
    market      TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    name        TEXT,
    exchange    TEXT,
    board       TEXT,
    listed_date TEXT,
    delisted_date TEXT,
    is_active   INTEGER DEFAULT 1,
    updated_at  TEXT,
    PRIMARY KEY (market, symbol)
);

CREATE TABLE IF NOT EXISTS trading_days (
    market TEXT NOT NULL,
    date   TEXT NOT NULL,
    PRIMARY KEY (market, date)
);

CREATE TABLE IF NOT EXISTS universe_members (
    universe  TEXT NOT NULL,
    symbol    TEXT NOT NULL,
    start_date TEXT,
    end_date   TEXT,
    PRIMARY KEY (universe, symbol, start_date)
);

CREATE TABLE IF NOT EXISTS paper_accounts (
    id          TEXT PRIMARY KEY,
    strategy_id TEXT,
    params      TEXT,
    universe    TEXT,
    cash        REAL,
    created_at  TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS paper_holdings (
    account_id TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    shares     INTEGER,
    cost       REAL,
    updated_at TEXT,
    PRIMARY KEY (account_id, symbol)
);

CREATE TABLE IF NOT EXISTS paper_orders (
    id          TEXT PRIMARY KEY,
    account_id  TEXT,
    trade_date  TEXT,
    symbol      TEXT,
    side        TEXT,
    shares      INTEGER,
    price       REAL,
    amount      REAL,
    fee         REAL,
    status      TEXT,
    note        TEXT,
    created_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_paper_orders ON paper_orders(account_id, trade_date);

-- 实盘待执行订单（P0 人工单）。和 paper_orders 分开是因为语义不同：
-- paper_orders 是"已经模拟成交过的历史"，live_orders 是"还没进券商的意图"。
CREATE TABLE IF NOT EXISTS live_orders (
    id             TEXT PRIMARY KEY,
    account_id     TEXT NOT NULL,
    signal_date    TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    side           TEXT NOT NULL,
    shares         INTEGER NOT NULL,
    ref_price      REAL,
    amount         REAL,
    status         TEXT NOT NULL DEFAULT 'pending',
    broker_order_id TEXT,
    filled_shares  INTEGER DEFAULT 0,
    filled_price   REAL,
    filled_at      TEXT,
    note           TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT
);

CREATE INDEX IF NOT EXISTS idx_live_orders ON live_orders(account_id, status);

-- 审计日志：链式哈希，只 append 不 update/delete。改任何一条，verify() 就会断链。
CREATE TABLE IF NOT EXISTS live_audit (
    seq       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    actor     TEXT,
    action    TEXT NOT NULL,
    ref       TEXT,
    detail    TEXT,
    prev_hash TEXT,
    hash      TEXT NOT NULL
);

-- 财务数据按公告日入库（PIT）：同一 report_period 可能因更正而多次公告
CREATE TABLE IF NOT EXISTS fundamentals (
    market        TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    report_period TEXT NOT NULL,
    announce_date TEXT NOT NULL,
    item          TEXT NOT NULL,
    value         REAL,
    source        TEXT,
    updated_at    TEXT,
    PRIMARY KEY (market, symbol, report_period, announce_date, item)
);

CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    username      TEXT UNIQUE NOT NULL,
    display_name  TEXT,
    password_hash TEXT NOT NULL,
    role          TEXT DEFAULT 'member',
    created_at    TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    created_at TEXT,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS share_links (
    token      TEXT PRIMARY KEY,
    run_id     TEXT NOT NULL,
    created_at TEXT,
    expires_at TEXT,
    created_by TEXT,
    views      INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS job_runs (
    job        TEXT NOT NULL,
    run_date   TEXT NOT NULL,
    status     TEXT,
    detail     TEXT,
    created_at TEXT,
    PRIMARY KEY (job, run_date)
);

-- 名称历史：ST 状态是按时间变的（戴帽/摘帽），不能拿今天的名字去判 2019 年
CREATE TABLE IF NOT EXISTS symbol_names (
    market TEXT NOT NULL,
    symbol TEXT NOT NULL,
    as_of  TEXT NOT NULL,
    name   TEXT,
    source TEXT,
    PRIMARY KEY (market, symbol, as_of)
);

CREATE TABLE IF NOT EXISTS datasets (
    market      TEXT NOT NULL,
    freq        TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    start_date  TEXT,
    end_date    TEXT,
    rows        INTEGER,
    source      TEXT,
    quality     TEXT,            -- ok | warn | broken
    issues      TEXT,            -- 体检发现的问题（JSON 列表），给人看
    issue_spans TEXT,            -- 问题发生的日期区间（JSON），门禁按回测窗口判断
    updated_at  TEXT,
    PRIMARY KEY (market, freq, symbol)
);

CREATE TABLE IF NOT EXISTS tasks (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    status      TEXT NOT NULL,   -- queued | running | success | failed | cancelled
    progress    REAL DEFAULT 0,
    message     TEXT,
    payload     TEXT,
    result      TEXT,
    error       TEXT,
    owner_id    TEXT,            -- 归属：成员只能看/取消自己的任务；系统任务为 NULL
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id              TEXT PRIMARY KEY,
    user_id         TEXT DEFAULT 'local',
    strategy_id     TEXT,
    strategy_version TEXT,
    engine_version  TEXT,
    params          TEXT,
    universe        TEXT,
    start_date      TEXT,
    end_date        TEXT,
    cost_config     TEXT,
    data_snapshot   TEXT,
    metrics         TEXT,
    status          TEXT,        -- running | success | failed
    result_path     TEXT,
    created_at      TEXT,
    finished_at     TEXT,
    favorite        INTEGER DEFAULT 0,
    tags            TEXT         -- 逗号分隔；一个 run 平均 2-3 个主题标签
);

CREATE TABLE IF NOT EXISTS experiments (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    note        TEXT,
    run_ids     TEXT,
    owner_id    TEXT,            -- 归属：成员只看自己的；老记录迁移后归首个管理员
    created_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_strategy ON runs(strategy_id, created_at);
-- 回测列表按 created_at DESC 翻页、按 user_id 过滤，之前只能全表扫 + 排序
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_user ON runs(user_id, created_at DESC);
-- 审计日志按时间倒序取，seq 是主键只能顺序扫，补一个 ts 索引
CREATE INDEX IF NOT EXISTS idx_live_audit_ts ON live_audit(ts DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _migrate(conn: sqlite3.Connection) -> None:
    """轻量迁移：给老库补列，避免用户必须删库重建。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
    if "engine_version" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN engine_version TEXT")
    # 派生回测（成本敏感度、容量测算）不该混进实验列表，否则一次敏感度分析
    # 就往列表里塞 4 条看不出关系的记录。
    if "purpose" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN purpose TEXT")
    # 口径世代：引擎没变、但输入口径变了（参数表单 bug、超额未扣分红）。
    # 老记录一律标 pre1.6，新 run 由服务层写当前 CALC_ERA。
    if "calc_era" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN calc_era TEXT DEFAULT 'pre1.6'")
        conn.execute("UPDATE runs SET calc_era='pre1.6' WHERE calc_era IS NULL")
    sym_cols = {r["name"] for r in conn.execute("PRAGMA table_info(symbols)").fetchall()}
    if "delisted_date" not in sym_cols:
        conn.execute("ALTER TABLE symbols ADD COLUMN delisted_date TEXT")

    # 多用户：老数据统一归到 admin（owner 为空的历史记录 = 迁移前建的）
    if "user_id" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN user_id TEXT")
    ds_cols = {r["name"] for r in conn.execute("PRAGMA table_info(datasets)").fetchall()}
    if "issues" not in ds_cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN issues TEXT")
    # 老库补 spans 列：没有 spans 的记录会退回"整段拦截"，不会因此放松
    if "issue_spans" not in ds_cols:
        conn.execute("ALTER TABLE datasets ADD COLUMN issue_spans TEXT")

    # 收藏与研究主题标签：155 条记录靠翻页找太慢，需要"这条属于哪个研究"的抓手。
    if "favorite" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN favorite INTEGER DEFAULT 0")
    if "tags" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN tags TEXT")

    paper_cols = {r["name"] for r in conn.execute("PRAGMA table_info(paper_accounts)").fetchall()}
    if "owner_id" not in paper_cols:
        conn.execute("ALTER TABLE paper_accounts ADD COLUMN owner_id TEXT")

    # 任务与实验也要有归属：任务 payload/result 含策略参数与整份回测结果，
    # 实验记忆里存着研究备注与他人 run_id；没有归属等于全员可见。
    task_cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    if "owner_id" not in task_cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN owner_id TEXT")
    # 索引必须放在补列之后：老库里 SCHEMA 的 CREATE TABLE 是 no-op，
    # 直接在 SCHEMA 里建索引会因为"列还不存在"启动失败（踩过一次）。
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_owner ON tasks(owner_id, created_at DESC)")
    exp_cols = {r["name"] for r in conn.execute("PRAGMA table_info(experiments)").fetchall()}
    if "owner_id" not in exp_cols:
        conn.execute("ALTER TABLE experiments ADD COLUMN owner_id TEXT")


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
