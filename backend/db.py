"""SQLite persistence layer for PlayVault (WAL mode, thread-safe write lock)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

from .config import (
    DB_PATH,
    DEFAULT_PREFERRED_LANG,
    DEFAULT_SYNC_INTERVAL_SEC,
    DEFAULT_VIDEO_CACHE_LIMIT_MB,
)

_DB_LOCK = threading.RLock()

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS profile (
    uid INTEGER PRIMARY KEY,
    uid_hex TEXT NOT NULL,
    username TEXT NOT NULL,
    avatar_path TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS games (
    title_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT 'PS5',
    is_installed INTEGER NOT NULL DEFAULT 0,
    is_game INTEGER NOT NULL DEFAULT 1,
    appdb_seconds INTEGER NOT NULL DEFAULT 0,
    appdb_last_played INTEGER NOT NULL DEFAULT 0,
    helper_seconds INTEGER NOT NULL DEFAULT 0,
    helper_launches INTEGER NOT NULL DEFAULT 0,
    helper_last_seen INTEGER NOT NULL DEFAULT 0,
    playtime_seconds INTEGER NOT NULL DEFAULT 0,
    last_played_at INTEGER NOT NULL DEFAULT 0,
    content_version TEXT NOT NULL DEFAULT '',
    icon_path TEXT NOT NULL DEFAULT '',
    hero_path TEXT NOT NULL DEFAULT '',
    trophy_set_id TEXT NOT NULL DEFAULT '',
    first_seen_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS trophy_sets (
    np_comm_id TEXT PRIMARY KEY,
    title_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    alt_names TEXT NOT NULL DEFAULT '',
    icon_path TEXT NOT NULL DEFAULT '',
    ucp_mtime INTEGER NOT NULL DEFAULT 0,
    ucp_size INTEGER NOT NULL DEFAULT 0,
    dat_mtime INTEGER NOT NULL DEFAULT 0,
    dat_size INTEGER NOT NULL DEFAULT 0,
    total_count INTEGER NOT NULL DEFAULT 0,
    earned_count INTEGER NOT NULL DEFAULT 0,
    platinum_earned INTEGER NOT NULL DEFAULT 0,
    platinum_total INTEGER NOT NULL DEFAULT 0,
    gold_earned INTEGER NOT NULL DEFAULT 0,
    gold_total INTEGER NOT NULL DEFAULT 0,
    silver_earned INTEGER NOT NULL DEFAULT 0,
    silver_total INTEGER NOT NULL DEFAULT 0,
    bronze_earned INTEGER NOT NULL DEFAULT 0,
    bronze_total INTEGER NOT NULL DEFAULT 0,
    progress_pct INTEGER NOT NULL DEFAULT 0,
    last_earned_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS trophies (
    np_comm_id TEXT NOT NULL,
    trophy_id INTEGER NOT NULL,
    grade TEXT NOT NULL DEFAULT 'unknown',
    hidden INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    icon_path TEXT NOT NULL DEFAULT '',
    earned INTEGER NOT NULL DEFAULT 0,
    earned_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (np_comm_id, trophy_id)
);

CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title_id TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    ps5_path TEXT NOT NULL UNIQUE,
    ps5_exists INTEGER NOT NULL DEFAULT 1,
    ps5_size INTEGER NOT NULL DEFAULT 0,
    captured_at INTEGER NOT NULL DEFAULT 0,
    local_path TEXT,
    thumb_path TEXT,
    local_size INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    duration_sec REAL NOT NULL DEFAULT 0,
    favorited INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    last_accessed_at INTEGER NOT NULL DEFAULT 0,
    deleted_from_nas INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_media_kind_captured ON media(kind, captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_title_captured ON media(title_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at INTEGER NOT NULL,
    finished_at INTEGER NOT NULL DEFAULT 0,
    trigger TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'running',
    summary_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT ''
);
"""

_DEFAULT_SETTINGS = {
    "video_cache_limit_mb": str(DEFAULT_VIDEO_CACHE_LIMIT_MB),
    "sync_interval_sec": str(DEFAULT_SYNC_INTERVAL_SEC),
    "preferred_lang": DEFAULT_PREFERRED_LANG,
    "storage_profile": "balanced",
    "auto_archive_videos": "1",
    "screenshot_max_width": "0",
    "active_uid": "",
    "ui_lang": "auto",
    "ui_theme": "ps-blue",
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def db_session(write: bool = False) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection; acquire process-wide lock for writes."""
    if write:
        with _DB_LOCK:
            conn = _connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
    else:
        conn = _connect()
        try:
            yield conn
        finally:
            conn.close()


def init_db() -> None:
    """Create tables and seed default settings."""
    with db_session(write=True) as conn:
        conn.executescript(_SCHEMA)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(trophy_sets)").fetchall()}
        if "alt_names" not in cols:
            conn.execute("ALTER TABLE trophy_sets ADD COLUMN alt_names TEXT NOT NULL DEFAULT ''")
        for k, v in _DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        # One-time migration from legacy 180s default to 1800s (30m)
        migrated = conn.execute(
            "SELECT value FROM settings WHERE key = 'sync_interval_migrated_v2'"
        ).fetchone()
        if not migrated:
            cur_int = conn.execute("SELECT value FROM settings WHERE key = 'sync_interval_sec'").fetchone()
            if cur_int and str(cur_int["value"]) == "180":
                conn.execute(
                    "UPDATE settings SET value = ? WHERE key = 'sync_interval_sec'",
                    (str(DEFAULT_SYNC_INTERVAL_SEC),),
                )
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES ('sync_interval_migrated_v2', '1')"
            )
        conn.execute(
            "UPDATE games SET playtime_seconds = appdb_seconds WHERE appdb_seconds > 0 AND playtime_seconds != appdb_seconds"
        )


def get_settings() -> dict[str, str]:
    with db_session() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        out = dict(_DEFAULT_SETTINGS)
        for r in rows:
            out[r["key"]] = r["value"]
        return out


def get_int_setting(key: str, default: int) -> int:
    try:
        return int(get_settings().get(key, default))
    except (TypeError, ValueError):
        return default


def set_setting(key: str, value: Any) -> None:
    with db_session(write=True) as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def start_sync_run(trigger: str) -> int:
    now = int(time.time())
    with db_session(write=True) as conn:
        cur = conn.execute(
            "INSERT INTO sync_runs(started_at, trigger, status) VALUES (?, ?, 'running')",
            (now, trigger),
        )
        return int(cur.lastrowid)


def finish_sync_run(run_id: int, status: str, summary: dict | None = None, error: str = "") -> None:
    now = int(time.time())
    with db_session(write=True) as conn:
        conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = ?, summary_json = ?, error = ? WHERE id = ?",
            (now, status, json.dumps(summary or {}, ensure_ascii=False), error[:1000], run_id),
        )
        # Keep only the latest 60 sync logs
        conn.execute(
            "DELETE FROM sync_runs WHERE id NOT IN (SELECT id FROM sync_runs ORDER BY id DESC LIMIT 60)"
        )
