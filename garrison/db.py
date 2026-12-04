"""SQLite storage. One file, no server to run. Fine for the first thousands of sites."""
import json
import os
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY,              -- ACLED event_id_cnty, or SAMPLE-n
    source TEXT NOT NULL,             -- 'acled' or 'sample'
    event_date TEXT NOT NULL,         -- YYYY-MM-DD
    event_type TEXT,
    sub_event_type TEXT,
    country TEXT,
    admin1 TEXT,
    location TEXT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    fatalities INTEGER DEFAULT 0,
    civilian_targeting INTEGER DEFAULT 0,
    ingested_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_inc_lat ON incidents(lat);
CREATE INDEX IF NOT EXISTS ix_inc_lon ON incidents(lon);
CREATE INDEX IF NOT EXISTS ix_inc_date ON incidents(event_date);
CREATE INDEX IF NOT EXISTS ix_inc_country ON incidents(country);

CREATE TABLE IF NOT EXISTS portfolios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    client TEXT,
    prepared_for TEXT,                -- broker or underwriter name shown on the Risk File
    contact_email TEXT,
    kind TEXT DEFAULT 'portfolio',    -- 'portfolio' or 'free_score'
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    ref TEXT,
    name TEXT,
    address TEXT,
    country TEXT,
    lat REAL,
    lon REAL,
    geocode_note TEXT,
    asset_type TEXT,
    tiv REAL,                          -- total insured value, EUR
    bi REAL,                           -- business interruption value, EUR
    headcount INTEGER,
    visibility TEXT,                   -- low / medium / high
    near_sensitive INTEGER DEFAULT 0,  -- near government, diplomatic, energy or military target
    symbolic INTEGER DEFAULT 0,        -- flagship, foreign-owned or politically symbolic
    controls_declared TEXT,            -- free text, as declared by the client
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    computed_at TEXT NOT NULL,
    index_version TEXT NOT NULL,
    data_source TEXT NOT NULL,         -- 'acled', 'sample' or 'none'
    idx REAL NOT NULL,
    t REAL, a REAL, j REAL, c REAL,
    details TEXT                       -- JSON
);
CREATE INDEX IF NOT EXISTS ix_scores_site ON scores(site_id, computed_at);

CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    address TEXT NOT NULL,
    asset_type TEXT,
    email TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new', -- new, scored, sent, rejected
    portfolio_id INTEGER,
    ip TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS riskfiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    pdf_path TEXT,
    csv_path TEXT,
    data_source TEXT,
    approved_at TEXT,
    sent_to TEXT,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id INTEGER REFERENCES sites(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    kind TEXT,                          -- 'score_move' or 'incident_nearby'
    message TEXT,
    notified_at TEXT
);

CREATE TABLE IF NOT EXISTS jurisdiction (
    country TEXT PRIMARY KEY,
    stability_percentile REAL,          -- e.g. World Bank WGI political stability, 0-100
    source TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS geocache (
    query TEXT PRIMARY KEY,
    lat REAL, lon REAL, country TEXT, display TEXT, created_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)))
    conn.commit()


def data_source(conn):
    """Which incident source is loaded: 'acled', 'sample', 'mixed' or 'none'."""
    rows = conn.execute("SELECT DISTINCT source FROM incidents").fetchall()
    sources = {r["source"] for r in rows}
    if not sources:
        return "none"
    if len(sources) > 1:
        return "mixed"
    return sources.pop()
