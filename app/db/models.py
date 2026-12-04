"""Phase 5: SQLite schema for incidents, ingested documents and the audit log."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    service     TEXT,
    severity    TEXT CHECK (severity IN ('Sev1','Sev2','Sev3','Sev4')),
    status      TEXT DEFAULT 'open',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id      TEXT PRIMARY KEY,      -- sha256 of file content
    filename    TEXT NOT NULL,
    doc_type    TEXT,                  -- runbook | sop | postmortem
    service     TEXT,
    chunks      INTEGER,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,       -- scrypt$salt$digest
    role          TEXT NOT NULL CHECK (role IN ('responder','admin')),
    created_at    TEXT NOT NULL,
    last_login    TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,      -- sha256 of the cookie value
    username    TEXT NOT NULL REFERENCES users(username),
    expires_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                TEXT NOT NULL,
    user              TEXT,
    incident_id       TEXT,
    action            TEXT,            -- chat | ingest | ...
    question          TEXT,
    rewritten_queries TEXT,            -- JSON list
    doc_ids           TEXT,            -- JSON list
    web_used          INTEGER,
    route_trace       TEXT,            -- JSON list
    grader_scores     TEXT,            -- JSON object
    latency_ms        INTEGER,
    status            TEXT,            -- ok | degraded | error
    error             TEXT
);

-- The answer text and sources of each chat (linked to its audit row), so feedback can be reviewed
CREATE TABLE IF NOT EXISTS answers (
    audit_id   INTEGER PRIMARY KEY REFERENCES audit_log(id),
    answer     TEXT,
    sources    TEXT                   -- JSON list
);

-- One rating per user per answer; a second vote replaces the first
CREATE TABLE IF NOT EXISTS feedback (
    audit_id   INTEGER NOT NULL REFERENCES audit_log(id),
    user       TEXT NOT NULL,
    rating     TEXT NOT NULL CHECK (rating IN ('up','down')),
    comment    TEXT,
    ts         TEXT NOT NULL,
    PRIMARY KEY (audit_id, user)
);
"""
