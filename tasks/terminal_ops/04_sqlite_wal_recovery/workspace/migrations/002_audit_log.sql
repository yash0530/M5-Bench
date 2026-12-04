-- 002: append-only audit trail (2025-06)
CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    detail     TEXT
);

CREATE INDEX idx_audit_created ON audit_log(created_at);

PRAGMA user_version = 2;
