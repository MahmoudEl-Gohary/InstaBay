"""SQLite connection and schema initialization."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    objective TEXT NOT NULL,
    target_audience TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS content_items (
    content_id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    calendar_item_id TEXT NOT NULL,
    day_number INTEGER NOT NULL,
    pillar TEXT NOT NULL,
    content_format TEXT NOT NULL,
    status TEXT NOT NULL,
    revision_count INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_id TEXT NOT NULL,
    average_score REAL NOT NULL,
    recommendation TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content_items(content_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS approval_events (
    decision_id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    feedback TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content_items(content_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS publishing_events (
    publish_id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL,
    status TEXT NOT NULL,
    media_id TEXT,
    is_mock INTEGER NOT NULL,
    error_message TEXT,
    published_at TEXT NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content_items(content_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS engagement_metrics (
    metric_id TEXT PRIMARY KEY,
    content_id TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    data_source TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (content_id) REFERENCES content_items(content_id) ON DELETE CASCADE,
    FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS optimization_recommendations (
    recommendation_id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id) ON DELETE CASCADE
);
"""


@contextmanager
def get_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with foreign keys enabled and close on exit.

    Args:
        db_path: Path to SQLite database file.

    Yields:
        Configured sqlite3.Connection.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_database(db_path: Path) -> None:
    """Create all database tables if they do not exist.

    Args:
        db_path: Path to SQLite database file.
    """
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
