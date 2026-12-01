# -*- coding: utf-8 -*-
"""数据层：建表、连接、设置读写。全部标准库，无第三方 ORM。"""
import os
import sqlite3
from contextlib import contextmanager

# 数据目录：容器内默认 /data（volume 挂载点），本地调试回退到 ./data
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"
)

SCHEMA_VERSION = 3


def init_db() -> None:
    """初始化数据库与目录结构（幂等，可重复执行）。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS credentials (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                kind       TEXT NOT NULL UNIQUE,
                enc_value  TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS routes (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                tunnel_id     TEXT NOT NULL,
                hostname      TEXT NOT NULL,
                service       TEXT NOT NULL,
                no_tls_verify INTEGER NOT NULL DEFAULT 0,
                paused        INTEGER NOT NULL DEFAULT 0,
                note          TEXT NOT NULL DEFAULT '',
                created_at    TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS connector_state (
                tunnel_id  TEXT PRIMARY KEY,
                enabled    INTEGER NOT NULL DEFAULT 0,
                last_exit  TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_routes_tunnel ON routes(tunnel_id);
            """
        )
        conn.executemany(
            "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
            [
                ("connector_protocol", "http2"),
                ("edge_ip_version", "auto"),
                ("auto_start", "0"),
            ],
        )
        # v1→v2/v3 迁移：旧库的 routes 表幂等补列（paused 暂停标记 / note 备注）
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(routes)")}
        if "paused" not in cols:
            conn.execute(
                "ALTER TABLE routes ADD COLUMN paused INTEGER NOT NULL DEFAULT 0")
        if "note" not in cols:
            conn.execute(
                "ALTER TABLE routes ADD COLUMN note TEXT NOT NULL DEFAULT ''")


@contextmanager
def db():
    """按请求开启连接；WAL 模式提升并发读性能。"""
    conn = sqlite3.connect(os.path.join(DATA_DIR, "specus.db"), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
