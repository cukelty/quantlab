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
    is_active   INTEGER DEFAULT 1,
    updated_at  TEXT,
    PRIMARY KEY (market, symbol)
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
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id              TEXT PRIMARY KEY,
    user_id         TEXT DEFAULT 'local',
    strategy_id     TEXT,
    strategy_version TEXT,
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
    finished_at     TEXT
);

CREATE TABLE IF NOT EXISTS experiments (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    note        TEXT,
    run_ids     TEXT,
    created_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_strategy ON runs(strategy_id, created_at);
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
