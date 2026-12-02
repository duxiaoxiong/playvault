"""SQLite persistence layer for PlayVault (WAL mode, per-user isolation, safe migrations)."""

from __future__ import annotations

import json
import shutil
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
    pinned INTEGER NOT NULL DEFAULT 0,
    first_seen_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_games (
    uid INTEGER NOT NULL,
    title_id TEXT NOT NULL,
    appdb_seconds INTEGER NOT NULL DEFAULT 0,
    appdb_last_played INTEGER NOT NULL DEFAULT 0,
    helper_seconds INTEGER NOT NULL DEFAULT 0,
    helper_launches INTEGER NOT NULL DEFAULT 0,
    helper_last_seen INTEGER NOT NULL DEFAULT 0,
    playtime_seconds INTEGER NOT NULL DEFAULT 0,
    last_played_at INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, title_id)
);

CREATE TABLE IF NOT EXISTS trophy_sets (
    np_comm_id TEXT PRIMARY KEY,
    title_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    alt_names TEXT NOT NULL DEFAULT '',
    groups_json TEXT NOT NULL DEFAULT '[]',
    ucp_lang TEXT NOT NULL DEFAULT '',
    ucp_parse_ver INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'trophy2',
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

CREATE TABLE IF NOT EXISTS user_trophy_sets (
    uid INTEGER NOT NULL,
    np_comm_id TEXT NOT NULL,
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
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, np_comm_id)
);

CREATE TABLE IF NOT EXISTS trophies (
    np_comm_id TEXT NOT NULL,
    trophy_id INTEGER NOT NULL,
    group_id TEXT NOT NULL DEFAULT '0000',
    grade TEXT NOT NULL DEFAULT 'unknown',
    hidden INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    target_value TEXT NOT NULL DEFAULT '',
    uds_stat_id TEXT NOT NULL DEFAULT '',
    icon_path TEXT NOT NULL DEFAULT '',
    earned INTEGER NOT NULL DEFAULT 0,
    earned_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (np_comm_id, trophy_id)
);

CREATE TABLE IF NOT EXISTS user_trophies (
    uid INTEGER NOT NULL,
    np_comm_id TEXT NOT NULL,
    trophy_id INTEGER NOT NULL,
    earned INTEGER NOT NULL DEFAULT 0,
    earned_at INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    progress_value INTEGER NOT NULL DEFAULT 0,
    progress_updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, np_comm_id, trophy_id)
);

CREATE TABLE IF NOT EXISTS user_game_progress (
    uid INTEGER NOT NULL,
    title_id TEXT NOT NULL,
    np_comm_id TEXT NOT NULL DEFAULT '',
    events_mtime INTEGER NOT NULL DEFAULT 0,
    events_size INTEGER NOT NULL DEFAULT 0,
    stats_mtime INTEGER NOT NULL DEFAULT 0,
    stats_size INTEGER NOT NULL DEFAULT 0,
    main_stats_json TEXT NOT NULL DEFAULT '{}',
    uds_stats_json TEXT NOT NULL DEFAULT '{}',
    event_count INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, title_id)
);

CREATE TABLE IF NOT EXISTS user_game_saves (
    uid INTEGER NOT NULL,
    title_id TEXT NOT NULL,
    slot_name TEXT NOT NULL,
    slot_index INTEGER NOT NULL DEFAULT 0,
    kind INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    completion_pct REAL NOT NULL DEFAULT 0,
    saved_at INTEGER NOT NULL DEFAULT 0,
    is_autosave INTEGER NOT NULL DEFAULT 0,
    uncompressed_size INTEGER NOT NULL DEFAULT 0,
    source_file TEXT NOT NULL DEFAULT '',
    decoded_json TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (uid, title_id, slot_name)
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
    archive_quality TEXT NOT NULL DEFAULT 'full',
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
CREATE INDEX IF NOT EXISTS idx_user_trophies_uid_earned ON user_trophies(uid, earned, earned_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_trophy_sets_uid ON user_trophy_sets(uid, last_earned_at DESC);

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
    "data_rev": "1",
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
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


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def _backup_db_once(tag: str) -> None:
    if not DB_PATH.is_file() or DB_PATH.stat().st_size == 0:
        return
    bak = DB_PATH.with_name(f"{DB_PATH.name}.bak-{tag}")
    if bak.exists():
        return
    try:
        shutil.copy2(DB_PATH, bak)
    except OSError:
        pass


def init_db() -> None:
    """Create tables, run backward-compatible column/user-scope migrations, and seed settings."""
    needs_backup = False
    if DB_PATH.is_file() and DB_PATH.stat().st_size > 0:
        try:
            tmp_conn = _connect()
            try:
                tbls = {
                    r[0]
                    for r in tmp_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "settings" in tbls:
                    row = tmp_conn.execute(
                        "SELECT value FROM settings WHERE key = 'user_scope_migrated_v1'"
                    ).fetchone()
                    needs_backup = row is None
            finally:
                tmp_conn.close()
        except sqlite3.Error:
            needs_backup = False

    if needs_backup:
        _backup_db_once("v24")

    with db_session(write=True) as conn:
        conn.executescript(_SCHEMA)

        # Additive column migrations for older DB files
        _ensure_column(conn, "games", "pinned", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "trophy_sets", "alt_names", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "trophy_sets", "groups_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(conn, "trophy_sets", "ucp_lang", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "trophy_sets", "ucp_parse_ver", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(conn, "trophy_sets", "source", "TEXT NOT NULL DEFAULT 'trophy2'")
        _ensure_column(conn, "trophies", "group_id", "TEXT NOT NULL DEFAULT '0000'")
        _ensure_column(conn, "trophies", "target_value", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "trophies", "uds_stat_id", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "user_trophies", "progress_value", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "user_trophies", "progress_updated_at", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(conn, "user_game_saves", "decoded_json", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "media", "archive_quality", "TEXT NOT NULL DEFAULT 'full'")

        for k, v in _DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))

        # One-time migration from legacy 180s default to 1800s (30m)
        migrated_int = conn.execute(
            "SELECT value FROM settings WHERE key = 'sync_interval_migrated_v2'"
        ).fetchone()
        if not migrated_int:
            cur_int = conn.execute(
                "SELECT value FROM settings WHERE key = 'sync_interval_sec'"
            ).fetchone()
            if cur_int and str(cur_int["value"]) == "180":
                conn.execute(
                    "UPDATE settings SET value = ? WHERE key = 'sync_interval_sec'",
                    (str(DEFAULT_SYNC_INTERVAL_SEC),),
                )
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES ('sync_interval_migrated_v2', '1')"
            )

        # Mark stale interrupted sync_runs from prior container stop/crash
        now = int(time.time())
        conn.execute(
            """
            UPDATE sync_runs
            SET status = 'error',
                finished_at = CASE WHEN finished_at = 0 THEN ? ELSE finished_at END,
                error = CASE WHEN error = '' THEN 'interrupted by restart' ELSE error END
            WHERE status = 'running'
            """,
            (now,),
        )

        # One-time backfill into per-user tables preserving existing single-user data
        migrated_scope = conn.execute(
            "SELECT value FROM settings WHERE key = 'user_scope_migrated_v1'"
        ).fetchone()
        if not migrated_scope:
            active_row = conn.execute("SELECT value FROM settings WHERE key = 'active_uid'").fetchone()
            owner_uid = 0
            if active_row and str(active_row["value"]).strip().isdigit():
                owner_uid = int(str(active_row["value"]).strip())
            else:
                prof_first = conn.execute("SELECT uid FROM profile ORDER BY uid ASC LIMIT 1").fetchone()
                if prof_first:
                    owner_uid = int(prof_first["uid"])

            conn.execute(
                "UPDATE games SET playtime_seconds = appdb_seconds WHERE appdb_seconds > 0 AND playtime_seconds != appdb_seconds"
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_games(
                    uid, title_id, appdb_seconds, appdb_last_played,
                    helper_seconds, helper_launches, helper_last_seen,
                    playtime_seconds, last_played_at, pinned, updated_at
                )
                SELECT ?, title_id, appdb_seconds, appdb_last_played,
                       helper_seconds, helper_launches, helper_last_seen,
                       playtime_seconds, last_played_at, pinned, updated_at
                FROM games
                """,
                (owner_uid,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_trophy_sets(
                    uid, np_comm_id, dat_mtime, dat_size, total_count, earned_count,
                    platinum_earned, platinum_total, gold_earned, gold_total,
                    silver_earned, silver_total, bronze_earned, bronze_total,
                    progress_pct, last_earned_at, updated_at
                )
                SELECT ?, np_comm_id, dat_mtime, dat_size, total_count, earned_count,
                       platinum_earned, platinum_total, gold_earned, gold_total,
                       silver_earned, silver_total, bronze_earned, bronze_total,
                       progress_pct, last_earned_at, updated_at
                FROM trophy_sets
                """,
                (owner_uid,),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_trophies(uid, np_comm_id, trophy_id, earned, earned_at, pinned)
                SELECT ?, np_comm_id, trophy_id, earned, earned_at, 0
                FROM trophies
                """,
                (owner_uid,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value) VALUES ('user_scope_migrated_v1', '1')"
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


def set_setting(key: str, value: Any, conn: sqlite3.Connection | None = None) -> None:
    if conn is not None:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        return
    with db_session(write=True) as own:
        own.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def bump_data_rev(conn: sqlite3.Connection | None = None) -> int:
    """Increment monotonic data revision counter so frontends refresh only on real changes."""
    def _do(c: sqlite3.Connection) -> int:
        row = c.execute("SELECT value FROM settings WHERE key = 'data_rev'").fetchone()
        try:
            cur = int(row["value"]) if row else 1
        except (TypeError, ValueError):
            cur = 1
        nxt = cur + 1
        set_setting("data_rev", nxt, conn=c)
        return nxt

    if conn is not None:
        return _do(conn)
    with db_session(write=True) as own:
        return _do(own)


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
        conn.execute(
            "DELETE FROM sync_runs WHERE id NOT IN (SELECT id FROM sync_runs ORDER BY id DESC LIMIT 60)"
        )
