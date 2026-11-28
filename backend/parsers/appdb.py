"""Reader for Sony PS5 /system_data/priv/mms/app.db SQLite database."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    try:
        return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error:
        return sqlite3.connect(f"file:{db_path}?immutable=1", uri=True, timeout=5.0)


def _table_columns(cur: sqlite3.Cursor, table: str) -> set[str]:
    if not _SAFE_IDENT_RE.match(table):
        return set()
    return {row[1] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}


def _first_col_expr(cols: set[str], candidates: list[str], fallback: str) -> str:
    for name in candidates:
        if name in cols:
            return f"COALESCE({name}, {fallback})"
    return fallback


def parse_appdb_timestamp(value: Any) -> int:
    """Convert app.db date strings or epoch numbers into UTC Unix seconds."""
    if value is None or value == "" or value == 0:
        return 0
    if isinstance(value, (int, float)):
        num = float(value)
        if num <= 0:
            return 0
        if num > 1e12:
            num /= 1000.0
        return int(num)
    text = str(value).strip()
    if not text:
        return 0
    if text.isdigit():
        return parse_appdb_timestamp(int(text))
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return 0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0, int(dt.timestamp()))


def _pick_iconinfo_tables(cur: sqlite3.Cursor, uid: int | None) -> list[str]:
    tables = [
        row[0]
        for row in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'tbl_iconinfo_%' ORDER BY name"
        ).fetchall()
        if "titleId" in _table_columns(cur, row[0])
    ]
    if uid is not None:
        targets = {
            f"tbl_iconinfo_{uid:010d}".lower(),
            f"tbl_iconinfo_{uid:08x}".lower(),
        }
        matched = [t for t in tables if t.lower() in targets]
        if matched:
            return matched
    return tables


def verify_sqlite_integrity(db_path: Path) -> bool:
    """Run SQLite PRAGMA quick_check to reject half-copied or corrupt databases."""
    try:
        conn = _open_readonly(db_path)
    except sqlite3.Error:
        return False
    try:
        row = conn.execute("PRAGMA quick_check").fetchone()
        return bool(row and str(row[0]).lower() == "ok")
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def parse_appdb(db_path: Path, uid: int | None = None) -> dict[str, dict[str, Any]]:
    """Read game metadata, playedTimeOnConsole, and lastPlayedDateOnConsole from app.db."""
    conn = _open_readonly(db_path)
    try:
        cur = conn.cursor()
        meta: dict[str, dict[str, Any]] = {}

        ci_cols = _table_columns(cur, "tbl_contentinfo")
        if "titleId" in ci_cols:
            sql = (
                "SELECT titleId, "
                f"{_first_col_expr(ci_cols, ['titleName'], chr(39) + chr(39))}, "
                f"{_first_col_expr(ci_cols, ['is3rdPartyVideoApp'], '0')}, "
                f"{_first_col_expr(ci_cols, ['categoryType'], '0')}, "
                f"{_first_col_expr(ci_cols, ['metaDataPath'], chr(39) + chr(39))} "
                "FROM tbl_contentinfo"
            )
            for title_id, title_name, is_video, cat_type, meta_path in cur.execute(sql).fetchall():
                if not title_id:
                    continue
                entry = meta.setdefault(title_id, {"name": "", "metadata_dir": "", "is_app": False})
                if not entry["name"] and title_name:
                    entry["name"] = str(title_name)
                if not entry["metadata_dir"] and meta_path:
                    entry["metadata_dir"] = str(meta_path)
                entry["is_app"] = entry["is_app"] or bool(is_video) or ((int(cat_type or 0) & 0x10000) != 0)

        ab_cols = _table_columns(cur, "tbl_appbrowse")
        if "titleId" in ab_cols and "titleName" in ab_cols:
            for title_id, title_name in cur.execute(
                "SELECT titleId, titleName FROM tbl_appbrowse WHERE titleName IS NOT NULL AND titleName != ''"
            ).fetchall():
                if not title_id:
                    continue
                entry = meta.setdefault(title_id, {"name": "", "metadata_dir": "", "is_app": False})
                if not entry["name"]:
                    entry["name"] = str(title_name)

        results: dict[str, dict[str, Any]] = {}
        for table in _pick_iconinfo_tables(cur, uid):
            cols = _table_columns(cur, table)
            played_expr = _first_col_expr(cols, ["playedTimeOnConsole", "gltTotalPlayedTime"], "0")
            last_expr = _first_col_expr(
                cols,
                ["lastPlayedDateOnConsole", "gltlastPlayedDate", "lastAccessTime"],
                "''",
            )
            for title_id, played_sec, last_raw in cur.execute(
                f"SELECT titleId, {played_expr}, {last_expr} FROM {table}"
            ).fetchall():
                if not title_id or not str(title_id).startswith(("PPSA", "CUSA")):
                    continue
                tid = str(title_id)
                info = meta.get(tid, {})
                sec = max(0, int(played_sec or 0))
                last_ts = parse_appdb_timestamp(last_raw)
                prev = results.get(tid)
                if prev is None:
                    results[tid] = {
                        "title_id": tid,
                        "name": info.get("name", ""),
                        "metadata_dir": info.get("metadata_dir", ""),
                        "is_app": bool(info.get("is_app", False)),
                        "playtime_seconds": sec,
                        "last_played_at": last_ts,
                    }
                else:
                    prev["playtime_seconds"] = max(prev["playtime_seconds"], sec)
                    prev["last_played_at"] = max(prev["last_played_at"], last_ts)
                    if not prev["name"] and info.get("name"):
                        prev["name"] = info["name"]
                    if not prev["metadata_dir"] and info.get("metadata_dir"):
                        prev["metadata_dir"] = info["metadata_dir"]
        return results
    finally:
        conn.close()
