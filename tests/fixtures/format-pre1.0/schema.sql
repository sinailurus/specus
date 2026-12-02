-- 来源：tag v1.0.0 的 routes 表去掉 paused / note 两列（db.py 注释中 v1→v2/v3 迁移所针对的更早格式） 的 app/db.py（冻结，不许改）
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
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS connector_state (
    tunnel_id  TEXT PRIMARY KEY,
    enabled    INTEGER NOT NULL DEFAULT 0,
    last_exit  TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_routes_tunnel ON routes(tunnel_id);
