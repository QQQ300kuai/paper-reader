-- Base table: file registry + read status
-- Idempotent: IF NOT EXISTS
CREATE TABLE IF NOT EXISTS read_status (
    key TEXT PRIMARY KEY,
    read INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
