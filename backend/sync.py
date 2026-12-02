"""Incremental background and manual sync orchestrator for PlayVault."""

from __future__ import annotations

import gc
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .ava1_status import read_helper_status
from .config import (
    ASSETS_DIR,
    CONSOLE_ADDR,
    DATA_DIR,
    DEFAULT_SYNC_INTERVAL_SEC,
    GAMES_ASSETS_DIR,
    PROFILE_ASSETS_DIR,
    STATUS_POLL_SEC,
    TROPHY_ASSETS_DIR,
)
from .db import (
    bump_data_rev,
    db_session,
    finish_sync_run,
    get_int_setting,
    get_settings,
    set_setting,
    start_sync_run,
)
from .media import (
    convert_hero_image,
    convert_screenshot,
    enforce_video_cache_limit,
    process_video,
    repair_archived_videos,
)
from .parsers.appdb import parse_appdb, verify_sqlite_integrity
from .save_import import GTA6_TITLE_ID
from .save_sync import engine_save_export_enabled, scan_engine_saves, scan_ftp_saves, scan_helper_saves
from .parsers.npbind import parse_npbind
from .parsers.t2pd import parse_trophy_states
from .parsers.trophy_level import game_progress_pct
from .parsers.trp import extract_trp_assets_and_metadata
from .parsers.ucp import parse_ucp_and_extract_icons
from .parsers.uds import parse_uds_events, parse_uds_stats
from .providers import ConsoleProvider, ProviderError, create_provider, get_connection_config
from .providers.ava1_provider import Ava1Provider
from .ps4_trophy_dump import Ps4TrophyDumper
from .ps4_trophy_setup import resolve_key as resolve_ps4_trophy_key

_TITLE_IN_PATH_RE = re.compile(r"/(PPSA\d{5}|CUSA\d{5})/")
_NPWR_DIR_RE = re.compile(r"^NPWR\d{5}_\d{2}$")
_UDS_EVENT_DIR_RE = re.compile(r"^(PPSA\d{5}|CUSA\d{5})_\d{2}$")
_UCP_PARSE_VER = 3

_sync_lock = threading.Lock()
_live_lock = threading.Lock()
_media_locks_guard = threading.Lock()
_media_locks: dict[str, threading.Lock] = {}
_active_leases: dict[str, int] = {}
_pending_resync_flag = False

_live_state: dict = {
    "online": False,
    "helper_status": None,
    "helper_status_host": "",
    "helper_status_port": 0,
    "current_title": "",
    "syncing": False,
    "sync_stage": "",
    "last_probe_at": 0,
    "last_sync_at": 0,
    "last_error": "",
}


def get_live_state() -> dict:
    with _live_lock:
        return dict(_live_state)


def _set_live(**kwargs) -> None:
    with _live_lock:
        _live_state.update(kwargs)


def request_follow_up_sync() -> None:
    """Queue a follow-up sync if a profile switch or request arrives mid-sync."""
    global _pending_resync_flag
    with _live_lock:
        _pending_resync_flag = True


def active_media_lease_ids() -> set[str]:
    with _media_locks_guard:
        return {mid for mid, cnt in _active_leases.items() if cnt > 0}


@contextmanager
def media_item_lock(media_id: str) -> Iterator[None]:
    """Serialize downloads, deletes, and on-demand streaming per media item while protecting from LRU."""
    with _media_locks_guard:
        lk = _media_locks.setdefault(media_id, threading.Lock())
        _active_leases[media_id] = _active_leases.get(media_id, 0) + 1
    try:
        with lk:
            yield
    finally:
        with _media_locks_guard:
            nxt = _active_leases.get(media_id, 1) - 1
            if nxt <= 0:
                _active_leases.pop(media_id, None)
            else:
                _active_leases[media_id] = nxt


def _pick_localized_name(param_json: dict) -> str:
    loc = param_json.get("localizedParameters")
    if not isinstance(loc, dict):
        return ""
    default_lang = str(loc.get("defaultLanguage") or "")
    for lang in ["zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "en-US", default_lang]:
        entry = loc.get(lang)
        if isinstance(entry, dict) and entry.get("titleName"):
            return str(entry["titleName"]).strip()
    for val in loc.values():
        if isinstance(val, dict) and val.get("titleName"):
            return str(val["titleName"]).strip()
    return ""


def _extract_title_from_media_path(path: str) -> str:
    m = _TITLE_IN_PATH_RE.search(path)
    if m:
        return m.group(1)
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 5:
        return parts[4]
    return ""


def _media_id(ps5_path: str) -> str:
    return hashlib.sha256(ps5_path.encode("utf-8")).hexdigest()[:16]


def _lookup_title_cached(cli: ConsoleProvider, tid: str, now: int) -> str:
    raw_cache = get_settings().get("title_lookup_miss", "{}")
    try:
        miss = json.loads(raw_cache) if raw_cache else {}
    except json.JSONDecodeError:
        miss = {}
    last_miss = int(miss.get(tid, 0) or 0)
    if last_miss and (now - last_miss) < 86400:
        return ""
    resolved = cli.lookup_title_name(tid)
    if resolved and resolved.upper() != tid.upper():
        return resolved
    miss[tid] = now
    if len(miss) > 256:
        cutoff = now - 86400
        miss = {k: v for k, v in miss.items() if int(v) > cutoff}
    set_setting("title_lookup_miss", json.dumps(miss))
    return ""


def refresh_helper_status() -> dict | None:
    return _poll_helper(get_connection_config())


def _poll_helper(cfg: dict, *, include_titles: bool = False) -> dict | None:
    host = cfg["console_addr"]
    port = cfg["ava1_port"]
    st = read_helper_status(host, port=port, include_titles=include_titles)
    public_status = {k: v for k, v in st.items() if k != "titles"} if st else None
    _set_live(helper_status=public_status, helper_status_host=host, helper_status_port=port)
    return st


def probe_console(provider: ConsoleProvider | None = None, *, poll_helper: bool = False) -> dict:
    """Check the selected connection used for library sync."""
    cfg = get_connection_config()
    now = int(time.time())
    if not cfg["configured"]:
        _set_live(online=False, current_title="", last_probe_at=now)
        return {"online": False, "current_title": "", "configured": False}

    own_provider = provider is None
    cli = provider or create_provider()
    try:
        direct = isinstance(cli, Ava1Provider)
        status = {}
        if direct or poll_helper:
            status = _poll_helper(cfg, include_titles=direct) or {}
        online = status.get("state") == "reachable" if direct else cli.probe_online()
        if not online:
            _set_live(online=False, current_title="", last_probe_at=now)
            return {"online": False, "current_title": "", "configured": True}
        current_title = ""
        ended_titles: set[str] = set()
        if cli.capabilities().get("activity"):
            try:
                act = cli.activity_from_status(status) if direct else cli.get_activity()
                current_title = str(act.get("current_title") or "")
                ended_titles = {
                    row["title_id"] for row in act.get("titles", [])
                    if isinstance(row.get("title_id"), str) and row.get("session_active") is False
                }
            except ProviderError:
                pass
        _set_live(online=True, current_title=current_title, last_probe_at=now)
        return {"online": True, "current_title": current_title, "configured": True,
                "ended_titles": ended_titles}
    finally:
        if own_provider:
            cli.close()


def _sync_profiles(cli: ConsoleProvider, now: int) -> tuple[int | None, str]:
    profiles = cli.get_profiles()
    if not profiles:
        return None, ""

    with db_session() as conn:
        existing_users = {
            int(r["uid"]): dict(r) for r in conn.execute("SELECT * FROM profile").fetchall()
        }

    for p in profiles:
        uid = int(p["uid"])
        uid_hex = str(p["uid_hex"]).lower()
        username = str(p["username"] or f"User ({uid_hex})")
        ex = existing_users.get(uid)
        if ex and ex.get("username") and not str(ex["username"]).startswith("User ("):
            if username.startswith("User ("):
                username = str(ex["username"])

        avatar_rel = ""
        avatar_bytes = cli.get_avatar_bytes(uid)
        avatar_file = PROFILE_ASSETS_DIR / f"{uid_hex}.png"
        if avatar_bytes:
            PROFILE_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
            if not avatar_file.is_file() or avatar_file.read_bytes() != avatar_bytes:
                temp = avatar_file.with_suffix(".png.part")
                temp.write_bytes(avatar_bytes)
                temp.replace(avatar_file)
            avatar_rel = f"profile/{uid_hex}.png"
        elif avatar_file.exists():
            avatar_rel = f"profile/{uid_hex}.png"

        with db_session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO profile(uid, uid_hex, username, avatar_path, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    uid_hex = excluded.uid_hex,
                    username = excluded.username,
                    avatar_path = CASE WHEN excluded.avatar_path != '' THEN excluded.avatar_path ELSE profile.avatar_path END,
                    updated_at = excluded.updated_at
                """,
                (uid, uid_hex, username, avatar_rel, now),
            )

    active_uid_str = get_settings().get("active_uid", "").strip()
    if active_uid_str.isdigit():
        target = int(active_uid_str)
        for p in profiles:
            if int(p["uid"]) == target:
                return target, str(p["uid_hex"]).lower()

    chosen = profiles[0]
    for p in profiles:
        try:
            entries = cli.list_dir(f"/user/home/{p['uid_hex']}/trophy2/nobackup/data")
            if entries:
                chosen = p
                break
        except ProviderError:
            continue

    set_setting("active_uid", str(chosen["uid"]))
    return int(chosen["uid"]), str(chosen["uid_hex"]).lower()


def _sync_games_and_assets(
    cli: ConsoleProvider,
    uid: int | None,
    now: int,
    summary: dict,
) -> dict[str, str]:
    installed_scan_ok = False
    installed_rows: list[dict] = []
    try:
        installed_rows, installed_scan_ok = cli.scan_installed_apps()
    except ProviderError as exc:
        summary["warnings"].append(f"installed_apps: {exc}")

    installed_map: dict[str, str] = {}
    for row in installed_rows:
        tid = str(row.get("title_id") or "")
        if tid.startswith(("PPSA", "CUSA")):
            installed_map[tid] = str(row.get("title_name") or "").strip()

    act_data = cli.get_activity() if cli.capabilities().get("activity") else {"titles": [], "current_title": ""}
    current_title = str(act_data.get("current_title") or "")
    _set_live(current_title=current_title)
    activity_map: dict[str, dict] = {}
    if cli.provider_name == "ava1":
        with db_session() as conn:
            if uid is None or conn.execute("SELECT COUNT(*) FROM profile").fetchone()[0] != 1:
                # The assistant reports console-wide history, without a user ID.
                act_data = {"titles": []}
    for row in act_data.get("titles") or []:
        tid = str(row.get("title_id") or "")
        if tid.startswith(("PPSA", "CUSA")):
            activity_map[tid] = row

    effective_uid = int(uid) if uid is not None else 0
    with db_session() as conn:
        existing_rows = {r["title_id"]: dict(r) for r in conn.execute("SELECT * FROM games").fetchall()}
        existing_user_rows = {
            r["title_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_games WHERE uid = ?", (effective_uid,)).fetchall()
        }

    # Check app.db mtime/size per uid so unchanged files are not transferred again.
    appdb_map: dict[str, dict] = {}
    mms_entries: dict[str, dict] = {}
    appdb_sig = ""
    sig_key = f"appdb_sig_{effective_uid}"
    try:
        if cli.capabilities().get("appdb", True):
            mms_entries = {e["name"]: e for e in cli.list_appdb_files()}
        db_e = mms_entries.get("app.db")
        if db_e:
            wal_e = mms_entries.get("app.db-wal")
            shm_e = mms_entries.get("app.db-shm")
            appdb_sig = (
                f"{effective_uid}:{db_e.get('mtime', 0)}:{db_e.get('size', 0)}:"
                f"{wal_e.get('mtime', 0) if wal_e else 0}:{wal_e.get('size', 0) if wal_e else 0}:"
                f"{shm_e.get('mtime', 0) if shm_e else 0}"
            )
    except ProviderError as exc:
        mms_entries = {}
        if cli.provider_name == "ava1":
            summary["warnings"].append(f"app.db metadata: {exc}")

    prev_sig = get_settings().get(sig_key, "")
    new_appdb_sig = ""
    if appdb_sig and appdb_sig == prev_sig and existing_user_rows:
        summary["appdb_pulled"] = False
    elif cli.capabilities().get("appdb", True) and (cli.provider_name != "ava1" or "app.db" in mms_entries):
        tmp_db_dir = DATA_DIR / "tmp_sync" / uuid.uuid4().hex[:10]
        tmp_db_dir.mkdir(parents=True, exist_ok=True)
        try:
            local_appdb = tmp_db_dir / "app.db"
            cli.download_file("/system_data/priv/mms/app.db", local_appdb, unsafe_read=True, timeout_sec=60.0)
            for ext in ("-wal", "-shm"):
                entry = mms_entries.get(f"app.db{ext}")
                if entry is None and mms_entries:
                    continue
                try:
                    cli.download_file(
                        f"/system_data/priv/mms/app.db{ext}",
                        tmp_db_dir / f"app.db{ext}",
                        unsafe_read=True,
                        timeout_sec=15.0,
                    )
                except ProviderError:
                    if cli.provider_name == "ava1" and ext == "-wal" and entry and entry.get("size"):
                        raise
            if cli.provider_name == "ava1":
                after = {e["name"]: e for e in cli.list_appdb_files()}
                if any(after.get(name) != mms_entries.get(name) for name in ("app.db", "app.db-wal")):
                    raise ProviderError("PS5 playtime database changed during transfer; will retry on the next sync")
            if not verify_sqlite_integrity(local_appdb):
                raise RuntimeError("app.db integrity check failed")
            appdb_map = parse_appdb(local_appdb, uid=uid)
            summary["appdb_pulled"] = True
            new_appdb_sig = appdb_sig
        except Exception as exc:
            summary["warnings"].append(f"app.db: {exc}")
        finally:
            shutil.rmtree(tmp_db_dir, ignore_errors=True)

    all_tids = sorted(set(installed_map) | set(activity_map) | set(appdb_map))
    npbind_by_title: dict[str, str] = {}

    with db_session(write=True) as conn:
        for tid in all_tids:
            ex = existing_rows.get(tid) or {}
            ex_u = existing_user_rows.get(tid) or {}
            is_inst = 1 if tid in installed_map else int(ex.get("is_installed") or 0) if not installed_scan_ok else 0
            platform = "PS5" if tid.startswith("PPSA") else "PS4"
            adb = appdb_map.get(tid) or {}
            act = activity_map.get(tid) or {}

            appdb_sec = int(adb["playtime_seconds"]) if adb else int(ex_u.get("appdb_seconds") or 0)
            appdb_last = int(adb["last_played_at"]) if adb else int(ex_u.get("appdb_last_played") or 0)
            helper_sec = int(act.get("total_seconds") or 0)
            helper_launches = int(act.get("launches") or 0)
            helper_last = int(act.get("last_seen_ts") or act.get("last_launch_ts") or 0)

            name = ""
            content_version = str(ex.get("content_version") or "")
            if is_inst and tid.startswith("PPSA") and (not content_version or not ex.get("name")):
                raw_param = cli.read_bytes(f"/user/appmeta/{tid}/param.json", max_bytes=262144)
                if raw_param:
                    try:
                        pj = json.loads(raw_param.decode("utf-8"))
                        loc_name = _pick_localized_name(pj)
                        if loc_name:
                            name = loc_name
                        ver = str(pj.get("contentVersion") or pj.get("masterVersion") or "")
                        if ver:
                            content_version = ver
                    except Exception:
                        pass

            for cand in (
                name,
                adb.get("name"),
                installed_map.get(tid),
                act.get("name"),
                ex.get("name"),
            ):
                if cand and str(cand).strip() and str(cand).strip().upper() != tid.upper():
                    name = str(cand).strip()
                    break
            if not name or name.upper() == tid.upper():
                name = _lookup_title_cached(cli, tid, now) or tid

            game_dir = GAMES_ASSETS_DIR / tid
            icon_rel = str(ex.get("icon_path") or "")
            if is_inst and (not icon_rel or not (ASSETS_DIR / icon_rel).exists()):
                icon_bytes = cli.get_app_icon(tid)
                if icon_bytes:
                    game_dir.mkdir(parents=True, exist_ok=True)
                    (game_dir / "icon0.png").write_bytes(icon_bytes)
                    icon_rel = f"games/{tid}/icon0.png"

            hero_rel = str(ex.get("hero_path") or "")
            if is_inst and (not hero_rel or not (ASSETS_DIR / hero_rel).exists()):
                hero_candidates = (
                    [f"/user/appmeta/{tid}/pic0.png", f"/user/appmeta/{tid}/pic1.png"]
                    if tid.startswith("PPSA")
                    else [f"/user/appmeta/{tid}/pic1.png", f"/user/appmeta/{tid}/pic0.png"]
                )
                tmp_hero = DATA_DIR / "tmp_sync" / f"hero_{tid}_{uuid.uuid4().hex[:6]}.png"
                for hsrc in hero_candidates:
                    try:
                        cli.download_file(hsrc, tmp_hero, unsafe_read=False, timeout_sec=30.0)
                        saved_hero = convert_hero_image(tmp_hero.read_bytes(), game_dir / "hero.jpg")
                        if saved_hero:
                            hero_rel = f"games/{tid}/{saved_hero.name}"
                            break
                    except ProviderError:
                        continue
                    finally:
                        tmp_hero.unlink(missing_ok=True)

            trophy_set_id = str(ex.get("trophy_set_id") or "")
            if is_inst and not trophy_set_id and tid.startswith(("PPSA", "CUSA")):
                meta_dir = str(adb.get("metadata_dir") or "").strip()
                npbind_paths = []
                if tid.startswith("PPSA"):
                    if meta_dir.startswith("/") and ".." not in meta_dir:
                        npbind_paths.append(f"{meta_dir}/trophy2/npbind.dat")
                    npbind_paths.append(f"/system_data/priv/appmeta/{tid}/trophy2/npbind.dat")
                    npbind_paths.append(f"/user/app/{tid}/sce_sys/trophy2/npbind.dat")
                else:
                    if meta_dir.startswith("/system_data/priv/appmeta/") and ".." not in meta_dir:
                        npbind_paths.append(f"{meta_dir}/npbind.dat")
                    fallback_np = f"/system_data/priv/appmeta/{tid}/npbind.dat"
                    if fallback_np not in npbind_paths:
                        npbind_paths.append(fallback_np)
                tmp_np = DATA_DIR / "tmp_sync" / f"np_{tid}_{uuid.uuid4().hex[:6]}.dat"
                for npath in npbind_paths:
                    try:
                        cli.download_file(
                            npath,
                            tmp_np,
                            unsafe_read=npath.startswith("/system_data/"),
                            timeout_sec=15.0,
                        )
                        parsed = parse_npbind(tmp_np.read_bytes())
                        if parsed:
                            trophy_set_id = parsed
                            break
                    except ProviderError:
                        continue
                    finally:
                        tmp_np.unlink(missing_ok=True)

            if trophy_set_id:
                npbind_by_title[tid] = trophy_set_id

            effective_appdb = max(int(ex_u.get("appdb_seconds") or 0), appdb_sec)
            merged_playtime = (
                effective_appdb
                if effective_appdb > 0
                else max(int(ex_u.get("playtime_seconds") or 0), helper_sec)
            )
            merged_last = max(int(ex_u.get("last_played_at") or 0), appdb_last, helper_last)
            first_seen = int(ex.get("first_seen_at") or 0) or now
            is_game = 0 if adb.get("is_app") else 1

            conn.execute(
                """
                INSERT INTO games(
                    title_id, name, platform, is_installed, is_game,
                    appdb_seconds, appdb_last_played,
                    helper_seconds, helper_launches, helper_last_seen,
                    playtime_seconds, last_played_at, content_version,
                    icon_path, hero_path, trophy_set_id, first_seen_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(title_id) DO UPDATE SET
                    name = excluded.name,
                    platform = excluded.platform,
                    is_installed = excluded.is_installed,
                    is_game = excluded.is_game,
                    appdb_seconds = excluded.appdb_seconds,
                    appdb_last_played = excluded.appdb_last_played,
                    helper_seconds = MAX(games.helper_seconds, excluded.helper_seconds),
                    helper_launches = MAX(games.helper_launches, excluded.helper_launches),
                    helper_last_seen = MAX(games.helper_last_seen, excluded.helper_last_seen),
                    playtime_seconds = excluded.playtime_seconds,
                    last_played_at = excluded.last_played_at,
                    content_version = CASE WHEN excluded.content_version != '' THEN excluded.content_version ELSE games.content_version END,
                    icon_path = CASE WHEN excluded.icon_path != '' THEN excluded.icon_path ELSE games.icon_path END,
                    hero_path = CASE WHEN excluded.hero_path != '' THEN excluded.hero_path ELSE games.hero_path END,
                    trophy_set_id = CASE WHEN excluded.trophy_set_id != '' THEN excluded.trophy_set_id ELSE games.trophy_set_id END,
                    updated_at = excluded.updated_at
                """,
                (
                    tid, name, platform, is_inst, is_game,
                    appdb_sec, appdb_last, helper_sec, helper_launches, helper_last,
                    merged_playtime, merged_last, content_version,
                    icon_rel, hero_rel, trophy_set_id, first_seen, now,
                ),
            )
            conn.execute(
                """
                INSERT INTO user_games(
                    uid, title_id, appdb_seconds, appdb_last_played,
                    helper_seconds, helper_launches, helper_last_seen,
                    playtime_seconds, last_played_at, pinned, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(uid, title_id) DO UPDATE SET
                    appdb_seconds = MAX(user_games.appdb_seconds, excluded.appdb_seconds),
                    appdb_last_played = MAX(user_games.appdb_last_played, excluded.appdb_last_played),
                    helper_seconds = MAX(user_games.helper_seconds, excluded.helper_seconds),
                    helper_launches = MAX(user_games.helper_launches, excluded.helper_launches),
                    helper_last_seen = MAX(user_games.helper_last_seen, excluded.helper_last_seen),
                    playtime_seconds = CASE
                        WHEN MAX(user_games.appdb_seconds, excluded.appdb_seconds) > 0
                        THEN MAX(user_games.appdb_seconds, excluded.appdb_seconds)
                        ELSE MAX(user_games.playtime_seconds, excluded.playtime_seconds)
                    END,
                    last_played_at = MAX(user_games.last_played_at, excluded.last_played_at),
                    updated_at = excluded.updated_at
                """,
                (
                    effective_uid, tid, appdb_sec, appdb_last,
                    helper_sec, helper_launches, helper_last,
                    merged_playtime, merged_last, now,
                ),
            )
            summary["games_synced"] += 1

        if new_appdb_sig:
            set_setting(sig_key, new_appdb_sig, conn=conn)

        # Only clear stale is_installed flags when appmeta root scan actually succeeded
        if installed_scan_ok and installed_map:
            placeholders = ",".join("?" for _ in installed_map)
            conn.execute(
                f"UPDATE games SET is_installed = 0 WHERE is_installed = 1 AND title_id NOT IN ({placeholders})",
                list(installed_map.keys()),
            )

    return npbind_by_title


def _unique_name_title_map(conn) -> dict[str, str]:
    """Build normalized-name -> title_id ONLY for names that map uniquely without ambiguity."""
    buckets: dict[str, list[str]] = {}
    for r in conn.execute("SELECT title_id, name FROM games WHERE name != '' AND is_game = 1").fetchall():
        key = str(r["name"]).strip().lower()
        if key:
            buckets.setdefault(key, []).append(r["title_id"])
    return {k: v[0] for k, v in buckets.items() if len(v) == 1}


def _sync_trophies(
    cli: ConsoleProvider,
    uid: int | None,
    uid_hex: str,
    npbind_by_title: dict[str, str],
    preferred_lang: str,
    now: int,
    summary: dict,
) -> None:
    if not uid_hex:
        return
    effective_uid = int(uid) if uid is not None else 0
    data_root = f"/user/home/{uid_hex}/trophy2/nobackup/data"
    try:
        np_dirs = cli.list_dir(data_root)
    except ProviderError as exc:
        summary["warnings"].append(f"trophy dir list: {exc}")
        _sync_ps4_trophies(cli, uid, uid_hex, npbind_by_title, preferred_lang, now, summary)
        return

    title_for_set = {np_id: tid for tid, np_id in npbind_by_title.items()}
    with db_session() as conn:
        existing_sets = {r["np_comm_id"]: dict(r) for r in conn.execute("SELECT * FROM trophy_sets").fetchall()}
        existing_user_sets = {
            r["np_comm_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_trophy_sets WHERE uid = ?", (effective_uid,)).fetchall()
        }
        games_by_unique_name = _unique_name_title_map(conn)
        for r in conn.execute("SELECT title_id, trophy_set_id FROM games WHERE trophy_set_id != ''").fetchall():
            title_for_set.setdefault(r["trophy_set_id"], r["title_id"])

    seen_user_np_ids: set[str] = set()
    for entry in np_dirs:
        np_id = str(entry.get("name") or "")
        if entry.get("kind") != "dir" or not _NPWR_DIR_RE.match(np_id):
            continue
        seen_user_np_ids.add(np_id)

        conf_dir = f"/user/trophy2/nobackup/conf/{np_id}"
        user_dir = f"{data_root}/{np_id}"
        try:
            conf_entries = {e["name"]: e for e in cli.list_dir(conf_dir)}
            user_entries = {e["name"]: e for e in cli.list_dir(user_dir)}
        except ProviderError as exc:
            summary["warnings"].append(f"trophy {np_id} stat: {exc}")
            continue

        ucp_meta = conf_entries.get("TROPHY.UCP")
        dat_meta = user_entries.get("TRPTITLE.DAT")
        if not ucp_meta or not dat_meta:
            continue

        ucp_mtime = int(ucp_meta.get("mtime") or 0)
        ucp_size = int(ucp_meta.get("size") or 0)
        dat_mtime = int(dat_meta.get("mtime") or 0)
        dat_size = int(dat_meta.get("size") or 0)

        ex_set = existing_sets.get(np_id)
        ex_user_set = existing_user_sets.get(np_id)
        ucp_changed = (
            ex_set is None
            or int(ex_set.get("ucp_mtime") or 0) != ucp_mtime
            or int(ex_set.get("ucp_size") or 0) != ucp_size
            or int(ex_set.get("ucp_parse_ver") or 1) < _UCP_PARSE_VER
            or (ex_set.get("ucp_lang") or "") != preferred_lang
        )
        dat_changed = (
            ex_user_set is None
            or int(ex_user_set.get("dat_mtime") or 0) != dat_mtime
            or int(ex_user_set.get("dat_size") or 0) != dat_size
        )

        if not ucp_changed and not dat_changed:
            linked_tid = title_for_set.get(np_id) or str(ex_set.get("title_id") or "")
            if not linked_tid:
                candidates = [str(ex_set.get("name") or "")]
                try:
                    candidates.extend(json.loads(ex_set.get("alt_names") or "[]"))
                except json.JSONDecodeError:
                    pass
                for cand_nm in candidates:
                    linked_tid = games_by_unique_name.get(cand_nm.strip().lower(), "")
                    if linked_tid:
                        break
            if linked_tid and linked_tid != ex_set.get("title_id"):
                with db_session(write=True) as conn:
                    conn.execute("UPDATE trophy_sets SET title_id = ? WHERE np_comm_id = ?", (linked_tid, np_id))
                    conn.execute(
                        "UPDATE games SET trophy_set_id = ? WHERE title_id = ? AND trophy_set_id = ''",
                        (np_id, linked_tid),
                    )
            continue

        parsed_ucp: dict | None = None
        if ucp_changed:
            tmp_ucp = DATA_DIR / "tmp_sync" / f"{np_id}_{uuid.uuid4().hex[:6]}.ucp"
            try:
                cli.download_file(f"{conf_dir}/TROPHY.UCP", tmp_ucp, unsafe_read=False, timeout_sec=120.0)
                parsed_ucp = parse_ucp_and_extract_icons(
                    tmp_ucp, np_id, TROPHY_ASSETS_DIR / np_id, preferred_lang=preferred_lang
                )
            except Exception as exc:
                summary["warnings"].append(f"UCP {np_id}: {exc}")
                continue
            finally:
                tmp_ucp.unlink(missing_ok=True)

        states = None
        if dat_changed or ucp_changed:
            raw_dat = cli.read_bytes(f"{user_dir}/TRPTITLE.DAT", max_bytes=4 * 1024 * 1024)
            if not raw_dat:
                tmp_dat = DATA_DIR / "tmp_sync" / f"{np_id}_{uuid.uuid4().hex[:6]}.dat"
                try:
                    cli.download_file(f"{user_dir}/TRPTITLE.DAT", tmp_dat, unsafe_read=False, timeout_sec=30.0)
                    raw_dat = tmp_dat.read_bytes()
                except Exception as exc:
                    summary["warnings"].append(f"TRPTITLE download {np_id}: {exc}")
                    continue
                finally:
                    tmp_dat.unlink(missing_ok=True)
            try:
                states = parse_trophy_states(raw_dat)
            except Exception as exc:
                summary["warnings"].append(f"TRPTITLE {np_id}: {exc}")
                continue

        # Atomic commit of trophy definitions + user progress
        with db_session(write=True) as conn:
            set_name = parsed_ucp["name"] if parsed_ucp else str((ex_set or {}).get("name") or np_id)
            set_icon = parsed_ucp["icon_path"] if parsed_ucp else str((ex_set or {}).get("icon_path") or "")
            alt_names = (parsed_ucp.get("alt_names") or []) if parsed_ucp else []
            if not parsed_ucp and ex_set and ex_set.get("alt_names"):
                try:
                    alt_names = json.loads(ex_set["alt_names"])
                except json.JSONDecodeError:
                    alt_names = []
            groups_json = (
                json.dumps(parsed_ucp.get("groups") or [], ensure_ascii=False)
                if parsed_ucp
                else str((ex_set or {}).get("groups_json") or "[]")
            )

            if parsed_ucp:
                for t in parsed_ucp["trophies"]:
                    conn.execute(
                        """
                        INSERT INTO trophies(np_comm_id, trophy_id, group_id, grade, hidden, name, detail, target_value, uds_stat_id, icon_path)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(np_comm_id, trophy_id) DO UPDATE SET
                            group_id = excluded.group_id,
                            grade = excluded.grade,
                            hidden = excluded.hidden,
                            name = excluded.name,
                            detail = excluded.detail,
                            target_value = excluded.target_value,
                            uds_stat_id = excluded.uds_stat_id,
                            icon_path = CASE WHEN excluded.icon_path != '' THEN excluded.icon_path ELSE trophies.icon_path END
                        """,
                        (
                            np_id,
                            t["trophy_id"],
                            t.get("group_id", "0000"),
                            t["grade"],
                            1 if t["hidden"] else 0,
                            t["name"],
                            t["detail"],
                            t.get("target_value", ""),
                            t.get("uds_stat_id", ""),
                            t["icon_path"],
                        ),
                    )

            state_by_tid = {st.trophy_id: st for st in (states or [])}
            t_defs = conn.execute(
                "SELECT trophy_id, grade FROM trophies WHERE np_comm_id = ?", (np_id,)
            ).fetchall()
            existing_ut = {
                r["trophy_id"]: dict(r)
                for r in conn.execute(
                    "SELECT trophy_id, earned, earned_at, pinned FROM user_trophies WHERE uid = ? AND np_comm_id = ?",
                    (effective_uid, np_id),
                ).fetchall()
            }

            t_rows_eval: list[dict] = []
            counts = {g: {"earned": 0, "total": 0} for g in ("platinum", "gold", "silver", "bronze")}
            total_c = len(t_defs)
            earned_c = 0
            last_earned = 0

            for td in t_defs:
                tid = td["trophy_id"]
                st = state_by_tid.get(tid)
                prev_ut = existing_ut.get(tid)
                if st is not None:
                    earned = 1 if st.earned else 0
                    earned_at = st.earned_at
                    pinned = int((prev_ut or {}).get("pinned") or 0)
                    conn.execute(
                        """
                        INSERT INTO user_trophies(uid, np_comm_id, trophy_id, earned, earned_at, pinned)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(uid, np_comm_id, trophy_id) DO UPDATE SET
                            earned = excluded.earned,
                            earned_at = excluded.earned_at
                        """,
                        (effective_uid, np_id, tid, earned, earned_at, pinned),
                    )
                    conn.execute(
                        "UPDATE trophies SET earned = ?, earned_at = ? WHERE np_comm_id = ? AND trophy_id = ?",
                        (earned, earned_at, np_id, tid),
                    )
                else:
                    earned = int((prev_ut or {}).get("earned") or 0)
                    earned_at = int((prev_ut or {}).get("earned_at") or 0)

                if earned:
                    earned_c += 1
                    last_earned = max(last_earned, int(earned_at or 0))
                g = td["grade"]
                t_rows_eval.append({"grade": g, "earned": bool(earned)})
                if g in counts:
                    counts[g]["total"] += 1
                    if earned:
                        counts[g]["earned"] += 1

            pct = game_progress_pct(t_rows_eval)
            linked_tid = title_for_set.get(np_id) or str((ex_set or {}).get("title_id") or "")
            if not linked_tid:
                for cand_nm in [set_name, *alt_names]:
                    linked_tid = games_by_unique_name.get(cand_nm.strip().lower(), "")
                    if linked_tid:
                        break

            conn.execute(
                """
                INSERT INTO trophy_sets(
                    np_comm_id, title_id, name, alt_names, groups_json, ucp_lang, ucp_parse_ver, icon_path,
                    ucp_mtime, ucp_size, dat_mtime, dat_size,
                    total_count, earned_count,
                    platinum_earned, platinum_total,
                    gold_earned, gold_total,
                    silver_earned, silver_total,
                    bronze_earned, bronze_total,
                    progress_pct, last_earned_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(np_comm_id) DO UPDATE SET
                    title_id = CASE WHEN excluded.title_id != '' THEN excluded.title_id ELSE trophy_sets.title_id END,
                    name = excluded.name,
                    alt_names = CASE WHEN excluded.alt_names != '[]' THEN excluded.alt_names ELSE trophy_sets.alt_names END,
                    groups_json = excluded.groups_json,
                    ucp_lang = CASE WHEN excluded.ucp_lang != '' THEN excluded.ucp_lang ELSE trophy_sets.ucp_lang END,
                    ucp_parse_ver = excluded.ucp_parse_ver,
                    icon_path = CASE WHEN excluded.icon_path != '' THEN excluded.icon_path ELSE trophy_sets.icon_path END,
                    ucp_mtime = excluded.ucp_mtime,
                    ucp_size = excluded.ucp_size,
                    dat_mtime = excluded.dat_mtime,
                    dat_size = excluded.dat_size,
                    total_count = excluded.total_count,
                    earned_count = excluded.earned_count,
                    platinum_earned = excluded.platinum_earned,
                    platinum_total = excluded.platinum_total,
                    gold_earned = excluded.gold_earned,
                    gold_total = excluded.gold_total,
                    silver_earned = excluded.silver_earned,
                    silver_total = excluded.silver_total,
                    bronze_earned = excluded.bronze_earned,
                    bronze_total = excluded.bronze_total,
                    progress_pct = excluded.progress_pct,
                    last_earned_at = excluded.last_earned_at,
                    updated_at = excluded.updated_at
                """,
                (
                    np_id, linked_tid, set_name, json.dumps(alt_names, ensure_ascii=False),
                    groups_json, preferred_lang, _UCP_PARSE_VER, set_icon,
                    ucp_mtime, ucp_size, dat_mtime, dat_size, total_c, earned_c,
                    counts["platinum"]["earned"], counts["platinum"]["total"],
                    counts["gold"]["earned"], counts["gold"]["total"],
                    counts["silver"]["earned"], counts["silver"]["total"],
                    counts["bronze"]["earned"], counts["bronze"]["total"],
                    pct, last_earned, now,
                ),
            )
            conn.execute(
                """
                INSERT INTO user_trophy_sets(
                    uid, np_comm_id, dat_mtime, dat_size, total_count, earned_count,
                    platinum_earned, platinum_total, gold_earned, gold_total,
                    silver_earned, silver_total, bronze_earned, bronze_total,
                    progress_pct, last_earned_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid, np_comm_id) DO UPDATE SET
                    dat_mtime = excluded.dat_mtime,
                    dat_size = excluded.dat_size,
                    total_count = excluded.total_count,
                    earned_count = excluded.earned_count,
                    platinum_earned = excluded.platinum_earned,
                    platinum_total = excluded.platinum_total,
                    gold_earned = excluded.gold_earned,
                    gold_total = excluded.gold_total,
                    silver_earned = excluded.silver_earned,
                    silver_total = excluded.silver_total,
                    bronze_earned = excluded.bronze_earned,
                    bronze_total = excluded.bronze_total,
                    progress_pct = excluded.progress_pct,
                    last_earned_at = excluded.last_earned_at,
                    updated_at = excluded.updated_at
                """,
                (
                    effective_uid, np_id, dat_mtime, dat_size, total_c, earned_c,
                    counts["platinum"]["earned"], counts["platinum"]["total"],
                    counts["gold"]["earned"], counts["gold"]["total"],
                    counts["silver"]["earned"], counts["silver"]["total"],
                    counts["bronze"]["earned"], counts["bronze"]["total"],
                    pct, last_earned, now,
                ),
            )
            if linked_tid:
                conn.execute(
                    "UPDATE games SET trophy_set_id = ? WHERE title_id = ? AND trophy_set_id = ''",
                    (np_id, linked_tid),
                )
        summary["trophies_synced"] += 1

    # Prune user_trophy_sets that do not exist under this specific user's trophy2 dir
    if seen_user_np_ids:
        with db_session(write=True) as conn:
            ph = ",".join("?" for _ in seen_user_np_ids)
            conn.execute(
                f"DELETE FROM user_trophy_sets WHERE uid = ? AND np_comm_id NOT IN ({ph}) "
                "AND np_comm_id IN (SELECT np_comm_id FROM trophy_sets WHERE source = 'trophy2')",
                [effective_uid, *seen_user_np_ids],
            )

    _sync_ps4_trophies(cli, uid, uid_hex, npbind_by_title, preferred_lang, now, summary)


def _recompute_trophy_set_totals(
    conn,
    effective_uid: int,
    np_id: str,
    *,
    set_name: str,
    alt_names: list[str],
    groups_json: str,
    set_icon: str,
    set_source: str,
    linked_tid: str,
    now: int,
) -> tuple[int, int]:
    t_defs = conn.execute(
        "SELECT trophy_id, grade FROM trophies WHERE np_comm_id = ?", (np_id,)
    ).fetchall()
    ut_map = {
        int(r["trophy_id"]): dict(r)
        for r in conn.execute(
            "SELECT trophy_id, earned, earned_at FROM user_trophies WHERE uid = ? AND np_comm_id = ?",
            (effective_uid, np_id),
        ).fetchall()
    }
    counts = {g: {"earned": 0, "total": 0} for g in ("platinum", "gold", "silver", "bronze")}
    t_rows_eval: list[dict] = []
    earned_c = 0
    last_earned = 0
    for td in t_defs:
        tid = int(td["trophy_id"])
        ut = ut_map.get(tid) or {}
        earned = bool(ut.get("earned"))
        earned_at = int(ut.get("earned_at") or 0) if earned else 0
        if earned:
            earned_c += 1
            last_earned = max(last_earned, earned_at)
        g = td["grade"]
        t_rows_eval.append({"grade": g, "earned": earned})
        if g in counts:
            counts[g]["total"] += 1
            if earned:
                counts[g]["earned"] += 1

    total_c = len(t_defs)
    pct = game_progress_pct(t_rows_eval)
    ex_set = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (np_id,)).fetchone()
    eff_source = set_source
    if ex_set and ex_set["source"] == "ps4_v1" and set_source == "ps4_trp":
        # Keep the state-only marker when definitions land afterwards.
        eff_source = ex_set["source"]

    conn.execute(
        """
        INSERT INTO trophy_sets(
            np_comm_id, title_id, name, alt_names, groups_json, ucp_lang, ucp_parse_ver, source, icon_path,
            ucp_mtime, ucp_size, dat_mtime, dat_size,
            total_count, earned_count,
            platinum_earned, platinum_total,
            gold_earned, gold_total,
            silver_earned, silver_total,
            bronze_earned, bronze_total,
            progress_pct, last_earned_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, 0, 0, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(np_comm_id) DO UPDATE SET
            title_id = CASE WHEN excluded.title_id != '' THEN excluded.title_id ELSE trophy_sets.title_id END,
            name = CASE WHEN excluded.name != '' AND excluded.name != excluded.np_comm_id THEN excluded.name ELSE trophy_sets.name END,
            alt_names = CASE WHEN excluded.alt_names != '[]' THEN excluded.alt_names ELSE trophy_sets.alt_names END,
            groups_json = CASE WHEN excluded.groups_json != '[]' THEN excluded.groups_json ELSE trophy_sets.groups_json END,
            ucp_parse_ver = excluded.ucp_parse_ver,
            source = excluded.source,
            icon_path = CASE WHEN excluded.icon_path != '' THEN excluded.icon_path ELSE trophy_sets.icon_path END,
            total_count = excluded.total_count,
            earned_count = excluded.earned_count,
            platinum_earned = excluded.platinum_earned,
            platinum_total = excluded.platinum_total,
            gold_earned = excluded.gold_earned,
            gold_total = excluded.gold_total,
            silver_earned = excluded.silver_earned,
            silver_total = excluded.silver_total,
            bronze_earned = excluded.bronze_earned,
            bronze_total = excluded.bronze_total,
            progress_pct = excluded.progress_pct,
            last_earned_at = excluded.last_earned_at,
            updated_at = excluded.updated_at
        """,
        (
            np_id, linked_tid, set_name or np_id, json.dumps(alt_names, ensure_ascii=False),
            groups_json, _UCP_PARSE_VER, eff_source, set_icon,
            total_c, earned_c,
            counts["platinum"]["earned"], counts["platinum"]["total"],
            counts["gold"]["earned"], counts["gold"]["total"],
            counts["silver"]["earned"], counts["silver"]["total"],
            counts["bronze"]["earned"], counts["bronze"]["total"],
            pct, last_earned, now,
        ),
    )
    conn.execute(
        """
        INSERT INTO user_trophy_sets(
            uid, np_comm_id, dat_mtime, dat_size, total_count, earned_count,
            platinum_earned, platinum_total, gold_earned, gold_total,
            silver_earned, silver_total, bronze_earned, bronze_total,
            progress_pct, last_earned_at, updated_at
        ) VALUES (?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(uid, np_comm_id) DO UPDATE SET
            total_count = excluded.total_count,
            earned_count = excluded.earned_count,
            platinum_earned = excluded.platinum_earned,
            platinum_total = excluded.platinum_total,
            gold_earned = excluded.gold_earned,
            gold_total = excluded.gold_total,
            silver_earned = excluded.silver_earned,
            silver_total = excluded.silver_total,
            bronze_earned = excluded.bronze_earned,
            bronze_total = excluded.bronze_total,
            progress_pct = excluded.progress_pct,
            last_earned_at = excluded.last_earned_at,
            updated_at = excluded.updated_at
        """,
        (
            effective_uid, np_id, total_c, earned_c,
            counts["platinum"]["earned"], counts["platinum"]["total"],
            counts["gold"]["earned"], counts["gold"]["total"],
            counts["silver"]["earned"], counts["silver"]["total"],
            counts["bronze"]["earned"], counts["bronze"]["total"],
            pct, last_earned, now,
        ),
    )
    if linked_tid:
        conn.execute(
            "UPDATE games SET trophy_set_id = ? WHERE title_id = ? AND trophy_set_id = ''",
            (np_id, linked_tid),
        )
    return total_c, earned_c


def store_ps4_trophy_sets(
    uid: int,
    parsed_sets: list[dict],
    *,
    states_by_np: dict[str, list] | None = None,
    now: int | None = None,
    source: str = "ps4_trp",
) -> dict[str, int]:
    """Persist parsed PS4 trophy sets and unlock states into SQLite per user."""
    effective_uid = int(uid)
    ts_now = int(now if now is not None else time.time())
    states_map = states_by_np or {}
    sets_imported = 0
    trophies_imported = 0
    trophies_earned = 0
    handled_nps: set[str] = set()

    with db_session(write=True) as conn:
        title_for_set: dict[str, str] = {}
        for r in conn.execute("SELECT title_id, trophy_set_id FROM games WHERE trophy_set_id != ''").fetchall():
            title_for_set.setdefault(r["trophy_set_id"], r["title_id"])
        for r in conn.execute("SELECT np_comm_id, title_id FROM trophy_sets WHERE title_id != ''").fetchall():
            title_for_set.setdefault(r["np_comm_id"], r["title_id"])
        games_by_unique_name = _unique_name_title_map(conn)

        for pset in parsed_sets:
            np_id = str(pset.get("np_comm_id") or "").strip().upper()
            if not _NPWR_DIR_RE.match(np_id):
                continue
            trophies_in = pset.get("trophies") or []
            if not trophies_in:
                continue
            handled_nps.add(np_id)
            t_dir = TROPHY_ASSETS_DIR / np_id
            set_icon = str(pset.get("icon_path") or "")
            if not set_icon and (t_dir / "icon0.png").is_file():
                set_icon = f"trophies/{np_id}/icon0.png"

            groups_out: list[dict] = []
            for grp in pset.get("groups") or []:
                gid4 = str(grp.get("id") or "0000")
                g_icon = str(grp.get("icon_path") or "")
                if not g_icon and (t_dir / f"gr{gid4}.png").is_file():
                    g_icon = f"trophies/{np_id}/gr{gid4}.png"
                groups_out.append(
                    {
                        "id": gid4,
                        "name": str(grp.get("name") or ""),
                        "is_base": bool(grp.get("is_base", gid4 == "0000")),
                        "icon_path": g_icon or set_icon,
                    }
                )

            existing_ut = {
                int(r["trophy_id"]): dict(r)
                for r in conn.execute(
                    "SELECT trophy_id, earned, earned_at, pinned FROM user_trophies WHERE uid = ? AND np_comm_id = ?",
                    (effective_uid, np_id),
                ).fetchall()
            }
            override_states = {int(st.trophy_id): st for st in states_map.get(np_id, [])}

            for t in trophies_in:
                tid = int(t["trophy_id"])
                t_icon = str(t.get("icon_path") or "")
                if not t_icon and (t_dir / f"trop{tid:04d}.png").is_file():
                    t_icon = f"trophies/{np_id}/trop{tid:04d}.png"
                conn.execute(
                    """
                    INSERT INTO trophies(np_comm_id, trophy_id, group_id, grade, hidden, name, detail, target_value, uds_stat_id, icon_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?)
                    ON CONFLICT(np_comm_id, trophy_id) DO UPDATE SET
                        group_id = excluded.group_id,
                        grade = CASE WHEN excluded.grade != 'unknown' THEN excluded.grade ELSE trophies.grade END,
                        hidden = excluded.hidden,
                        name = CASE WHEN excluded.name != '' THEN excluded.name ELSE trophies.name END,
                        detail = CASE WHEN excluded.detail != '' THEN excluded.detail ELSE trophies.detail END,
                        icon_path = CASE WHEN excluded.icon_path != '' THEN excluded.icon_path ELSE trophies.icon_path END
                    """,
                    (
                        np_id,
                        tid,
                        str(t.get("group_id") or "0000"),
                        str(t.get("grade") or "unknown"),
                        1 if t.get("hidden") else 0,
                        str(t.get("name") or ""),
                        str(t.get("detail") or ""),
                        t_icon,
                    ),
                )
                prev_ut = existing_ut.get(tid)
                pinned = int((prev_ut or {}).get("pinned") or 0)
                if tid in override_states:
                    st = override_states[tid]
                    has_state = True
                    earned = 1 if st.earned else 0
                    earned_at = int(st.earned_at or 0) if earned else 0
                elif "earned" in t:
                    has_state = True
                    earned = 1 if t.get("earned") else 0
                    earned_at = int(t.get("earned_at") or 0) if earned else 0
                else:
                    has_state = False
                    earned = 0
                    earned_at = 0

                if has_state:
                    conn.execute(
                        """
                        INSERT INTO user_trophies(uid, np_comm_id, trophy_id, earned, earned_at, pinned)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(uid, np_comm_id, trophy_id) DO UPDATE SET
                            earned = excluded.earned,
                            earned_at = excluded.earned_at
                        """,
                        (effective_uid, np_id, tid, earned, earned_at, pinned),
                    )
                    conn.execute(
                        "UPDATE trophies SET earned = ?, earned_at = ? WHERE np_comm_id = ? AND trophy_id = ?",
                        (earned, earned_at, np_id, tid),
                    )

            set_name = str(pset.get("name") or np_id)
            alt_names = list(pset.get("alt_names") or [])
            linked_tid = title_for_set.get(np_id, "")
            if not linked_tid:
                for cand_nm in [set_name, *alt_names]:
                    linked_tid = games_by_unique_name.get(cand_nm.strip().lower(), "")
                    if linked_tid:
                        break
            total_c, earned_c = _recompute_trophy_set_totals(
                conn,
                effective_uid,
                np_id,
                set_name=set_name,
                alt_names=alt_names,
                groups_json=json.dumps(groups_out, ensure_ascii=False),
                set_icon=set_icon,
                set_source=str(pset.get("source") or source),
                linked_tid=linked_tid,
                now=ts_now,
            )
            sets_imported += 1
            trophies_imported += total_c
            trophies_earned += earned_c

        for np_id, states in states_map.items():
            if np_id in handled_nps or not _NPWR_DIR_RE.match(np_id) or not states:
                continue
            ex_set = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (np_id,)).fetchone()
            t_defs = conn.execute("SELECT trophy_id FROM trophies WHERE np_comm_id = ?", (np_id,)).fetchall()
            if not t_defs:
                continue
            known_tids = {int(r["trophy_id"]) for r in t_defs}
            existing_ut = {
                int(r["trophy_id"]): dict(r)
                for r in conn.execute(
                    "SELECT trophy_id, pinned FROM user_trophies WHERE uid = ? AND np_comm_id = ?",
                    (effective_uid, np_id),
                ).fetchall()
            }
            for st in states:
                tid = int(st.trophy_id)
                if tid not in known_tids:
                    continue
                pinned = int((existing_ut.get(tid) or {}).get("pinned") or 0)
                earned = 1 if st.earned else 0
                earned_at = int(st.earned_at or 0) if earned else 0
                conn.execute(
                    """
                    INSERT INTO user_trophies(uid, np_comm_id, trophy_id, earned, earned_at, pinned)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(uid, np_comm_id, trophy_id) DO UPDATE SET
                        earned = excluded.earned,
                        earned_at = excluded.earned_at
                    """,
                    (effective_uid, np_id, tid, earned, earned_at, pinned),
                )
                conn.execute(
                    "UPDATE trophies SET earned = ?, earned_at = ? WHERE np_comm_id = ? AND trophy_id = ?",
                    (earned, earned_at, np_id, tid),
                )

            alt_names = []
            if ex_set and ex_set["alt_names"]:
                try:
                    alt_names = json.loads(ex_set["alt_names"])
                except json.JSONDecodeError:
                    alt_names = []
            total_c, earned_c = _recompute_trophy_set_totals(
                conn,
                effective_uid,
                np_id,
                set_name=str(ex_set["name"]) if ex_set else np_id,
                alt_names=alt_names,
                groups_json=str(ex_set["groups_json"]) if ex_set else "[]",
                set_icon=str(ex_set["icon_path"]) if ex_set else "",
                set_source=str(ex_set["source"]) if ex_set and str(ex_set["source"]).startswith("ps4") else source,
                linked_tid=title_for_set.get(np_id) or (str(ex_set["title_id"]) if ex_set else ""),
                now=ts_now,
            )
            sets_imported += 1
            trophies_imported += total_c
            trophies_earned += earned_c

        if sets_imported > 0 or trophies_imported > 0:
            bump_data_rev(conn)

    return {
        "sets_imported": sets_imported,
        "trophies_imported": trophies_imported,
        "trophies_earned": trophies_earned,
    }


def _sync_ps4_trophies(
    cli: ConsoleProvider,
    uid: int | None,
    uid_hex: str,
    npbind_by_title: dict[str, str],
    preferred_lang: str,
    now: int,
    summary: dict,
) -> None:
    """Sync PS4 trophy definitions (TROPHY.TRP) and unlock states (TRPTITLE.DAT).

    Definitions come from the readable ``/user/trophy/conf/<NPWR>/TROPHY.TRP``
    container (PNG icons as-is, trophy text decrypted from ``*.ESFM`` when a
    trophy key is configured in settings or ``PS4_TROPHY_KEY``). Unlock state and
    timestamps live in a sealed per-title PFS image, so they are pulled through
    the read-only helper payload driven by :mod:`backend.ps4_trophy_dump` when the
    provider can talk to the console payload loader.
    """
    caps = cli.capabilities()
    if not uid_hex or not caps.get("ps4_trophy_definitions"):
        return
    effective_uid = int(uid) if uid is not None else 0
    settings = get_settings()
    data_root = f"/user/home/{uid_hex}/trophy/data"
    conf_root = "/user/trophy/conf"

    trophy_key, _key_source, key_error = resolve_ps4_trophy_key()
    if key_error:
        summary["warnings"].append(f"PS4 trophy key: {key_error}")

    user_np_ids: set[str] = set()
    try:
        for entry in cli.list_dir(data_root):
            np_id = str(entry.get("name") or "")
            if entry.get("kind") == "dir" and _NPWR_DIR_RE.match(np_id):
                user_np_ids.add(np_id)
    except ProviderError:
        pass

    conf_np_ids: set[str] = set()
    try:
        for entry in cli.list_dir(conf_root):
            np_id = str(entry.get("name") or "")
            if entry.get("kind") == "dir" and _NPWR_DIR_RE.match(np_id):
                conf_np_ids.add(np_id)
    except ProviderError:
        pass

    if not user_np_ids and not conf_np_ids:
        return

    with db_session() as conn:
        stored_ps4_sets = {
            str(r["np_comm_id"])
            for r in conn.execute(
                "SELECT np_comm_id FROM trophy_sets WHERE source LIKE 'ps4%'"
            ).fetchall()
        }

    # 1. Trophy definitions and icons from the readable TROPHY.TRP container.
    for np_id in sorted(conf_np_ids | (user_np_ids & conf_np_ids)):
        conf_dir = f"{conf_root}/{np_id}"
        try:
            conf_entries = {str(e.get("name") or ""): e for e in cli.list_dir(conf_dir)}
        except ProviderError:
            continue
        trp_meta = conf_entries.get("TROPHY.TRP")
        if not trp_meta or int(trp_meta.get("size") or 0) <= 0:
            continue
        trp_sig = f"{int(trp_meta.get('mtime') or 0)}:{int(trp_meta.get('size') or 0)}"
        sig_key = f"ps4_trp_sig_{np_id}"
        needs_key_key = f"ps4_trp_locked_{np_id}"
        assets_ready = (TROPHY_ASSETS_DIR / np_id / "icon0.png").is_file()
        stored_ready = np_id in stored_ps4_sets and assets_ready
        if settings.get(sig_key, "") == trp_sig and stored_ready and not (
            trophy_key and settings.get(needs_key_key)
        ):
            continue
        tmp_trp = DATA_DIR / "tmp_sync" / f"trp_{np_id}_{uuid.uuid4().hex[:6]}.trp"
        try:
            cli.download_file(f"{conf_dir}/TROPHY.TRP", tmp_trp, timeout_sec=120.0)
            extracted = extract_trp_assets_and_metadata(
                tmp_trp,
                np_id,
                TROPHY_ASSETS_DIR / np_id,
                preferred_lang=preferred_lang,
                trophy_key=trophy_key,
            )
            if extracted.get("has_metadata"):
                res = store_ps4_trophy_sets(effective_uid, [extracted], now=now, source="ps4_trp")
                summary["trophies_synced"] += res["sets_imported"]
                set_setting(sig_key, trp_sig)
                set_setting(needs_key_key, "")
            elif extracted.get("metadata_locked"):
                set_setting(needs_key_key, "1")
                summary["warnings"].append(
                    f"PS4 trophy {np_id}: trophy text is encrypted; set the PS4 trophy key in settings to decode it"
                )
            else:
                set_setting(sig_key, trp_sig)
                summary["warnings"].append(f"PS4 trophy {np_id}: TROPHY.TRP contains no trophy metadata")
        except Exception as exc:
            summary["warnings"].append(f"PS4 TRP {np_id}: {exc}")
        finally:
            tmp_trp.unlink(missing_ok=True)

    # 2. Unlock state and timestamps from the sealed per-title trophy.img container.
    if not caps.get("ps4_trophy_states"):
        return
    img_meta: dict[str, dict] = {}
    for np_id in sorted(user_np_ids):
        try:
            for entry in cli.list_dir(f"{data_root}/{np_id}"):
                if str(entry.get("name") or "") == "trophy.img" and entry.get("kind") == "file":
                    img_meta[np_id] = {
                        "mtime": int(entry.get("mtime") or 0),
                        "size": int(entry.get("size") or 0),
                    }
                    break
        except ProviderError:
            continue

    if not img_meta:
        return

    host = str(getattr(cli, "host", "") or CONSOLE_ADDR).strip()
    if not host:
        summary["warnings"].append("PS4 trophy helper: console address is unknown")
        return
    try:
        states_map, dump_warnings = Ps4TrophyDumper(host).load_states(
            cli, uid_hex=uid_hex, titles=img_meta
        )
    except Exception as exc:  # pragma: no cover - defensive
        summary["warnings"].append(f"PS4 trophy helper: {exc}")
        return
    for warning in dump_warnings:
        summary["warnings"].append(warning)
    if states_map:
        res = store_ps4_trophy_sets(
            effective_uid, [], states_by_np=states_map, now=now, source="ps4_v1"
        )
        summary["trophies_synced"] += res["sets_imported"]


def _read_console_file_bytes(cli: ConsoleProvider, remote_path: str, size_hint: int = 0) -> bytes | None:
    """Read a console file into memory; use read_bytes for small files and download_file for larger ones."""
    if 0 < size_hint <= 220 * 1024:
        raw = cli.read_bytes(remote_path, max_bytes=256 * 1024)
        if raw and len(raw) >= size_hint:
            return raw
    tmp_file = DATA_DIR / "tmp_sync" / f"uds_{uuid.uuid4().hex[:8]}.dat"
    try:
        cli.download_file(remote_path, tmp_file, unsafe_read=False, timeout_sec=60.0)
        return tmp_file.read_bytes()
    except Exception:
        if size_hint <= 256 * 1024:
            return cli.read_bytes(remote_path, max_bytes=256 * 1024)
        return None
    finally:
        tmp_file.unlink(missing_ok=True)


def _sync_uds_progress(
    cli: ConsoleProvider,
    uid: int | None,
    uid_hex: str,
    now: int,
    summary: dict,
) -> None:
    """Read-only sync of PS5 np_uds events.dat and stats.dat."""
    if not uid_hex:
        return
    effective_uid = int(uid) if uid is not None else 0
    events_root = f"/user/home/{uid_hex}/np_uds/nobackup/events"
    stats_root = f"/user/home/{uid_hex}/np_uds/nobackup/stats"

    events_dirs: dict[str, str] = {}
    try:
        for e in cli.list_dir(events_root):
            nm = str(e.get("name") or "")
            m = _UDS_EVENT_DIR_RE.match(nm)
            if e.get("kind") == "dir" and m:
                events_dirs[m.group(1)] = f"{events_root}/{nm}"
    except ProviderError:
        pass

    stats_dirs: dict[str, str] = {}
    try:
        for e in cli.list_dir(stats_root):
            nm = str(e.get("name") or "")
            if e.get("kind") == "dir" and _NPWR_DIR_RE.match(nm):
                stats_dirs[nm] = f"{stats_root}/{nm}"
    except ProviderError:
        pass

    if not events_dirs and not stats_dirs:
        return

    with db_session() as conn:
        tsets = [dict(r) for r in conn.execute("SELECT np_comm_id, title_id FROM trophy_sets").fetchall()]
        games = [dict(r) for r in conn.execute("SELECT title_id, trophy_set_id FROM games").fetchall()]
        existing_prog = {
            r["title_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_game_progress WHERE uid = ?", (effective_uid,)).fetchall()
        }

    np_by_tid: dict[str, str] = {}
    tid_by_np: dict[str, str] = {}
    for g in games:
        if g.get("trophy_set_id"):
            np_by_tid[g["title_id"]] = g["trophy_set_id"]
            tid_by_np.setdefault(g["trophy_set_id"], g["title_id"])
    for ts in tsets:
        if ts.get("title_id"):
            np_by_tid.setdefault(ts["title_id"], ts["np_comm_id"])
            tid_by_np[ts["np_comm_id"]] = ts["title_id"]

    # Build unified targets keyed by title_id (fallback np_comm_id if unlinked)
    targets: dict[str, tuple[str, str]] = {}
    for tid, ev_dir in events_dirs.items():
        targets[tid] = (ev_dir, np_by_tid.get(tid, ""))
    for np_id in stats_dirs:
        tid = tid_by_np.get(np_id)
        if tid:
            ev_dir, _ = targets.get(tid, ("", ""))
            targets[tid] = (ev_dir, np_id)

    for tid, (ev_dir, np_id) in targets.items():
        ev_meta = None
        if ev_dir:
            try:
                ev_entries = {e["name"]: e for e in cli.list_dir(ev_dir)}
                ev_meta = ev_entries.get("events.dat")
            except ProviderError:
                ev_meta = None

        st_meta = None
        st_dir = stats_dirs.get(np_id, "") if np_id else ""
        if st_dir:
            try:
                st_entries = {e["name"]: e for e in cli.list_dir(st_dir)}
                st_meta = st_entries.get("stats.dat")
            except ProviderError:
                st_meta = None

        if not ev_meta and not st_meta:
            continue

        ev_mtime = int((ev_meta or {}).get("mtime") or 0)
        ev_size = int((ev_meta or {}).get("size") or 0)
        st_mtime = int((st_meta or {}).get("mtime") or 0)
        st_size = int((st_meta or {}).get("size") or 0)

        prev = existing_prog.get(tid)
        ev_changed = bool(ev_meta) and (
            prev is None
            or int(prev.get("events_mtime") or 0) != ev_mtime
            or int(prev.get("events_size") or 0) != ev_size
        )
        st_changed = bool(st_meta) and (
            prev is None
            or int(prev.get("stats_mtime") or 0) != st_mtime
            or int(prev.get("stats_size") or 0) != st_size
        )
        if not ev_changed and not st_changed:
            continue

        main_stats: dict = {}
        event_count = int((prev or {}).get("event_count") or 0)
        ev_trophy_prog: dict[int, dict] = {}
        if prev and prev.get("main_stats_json"):
            try:
                main_stats = json.loads(prev["main_stats_json"])
            except json.JSONDecodeError:
                main_stats = {}

        if ev_changed and ev_dir:
            raw_ev = _read_console_file_bytes(cli, f"{ev_dir}/events.dat", size_hint=ev_size)
            if raw_ev:
                try:
                    parsed_ev = parse_uds_events(raw_ev)
                    main_stats = parsed_ev.get("main_stats") or {}
                    event_count = int(parsed_ev.get("event_count") or 0)
                    ev_trophy_prog = parsed_ev.get("trophy_progress") or {}
                except Exception as exc:
                    summary["warnings"].append(f"UDS events {tid}: {exc}")

        uds_stats: dict[str, dict] = {}
        if prev and prev.get("uds_stats_json"):
            try:
                uds_stats = json.loads(prev["uds_stats_json"])
            except json.JSONDecodeError:
                uds_stats = {}

        if st_changed and st_dir:
            raw_st = _read_console_file_bytes(cli, f"{st_dir}/stats.dat", size_hint=st_size)
            if raw_st:
                try:
                    parsed_st = parse_uds_stats(raw_st)
                    uds_stats = {str(k): v for k, v in (parsed_st.get("stats") or {}).items()}
                except Exception as exc:
                    summary["warnings"].append(f"UDS stats {np_id}: {exc}")

        with db_session(write=True) as conn:
            conn.execute(
                """
                INSERT INTO user_game_progress(
                    uid, title_id, np_comm_id, events_mtime, events_size,
                    stats_mtime, stats_size, main_stats_json, uds_stats_json,
                    event_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid, title_id) DO UPDATE SET
                    np_comm_id = CASE WHEN excluded.np_comm_id != '' THEN excluded.np_comm_id ELSE user_game_progress.np_comm_id END,
                    events_mtime = excluded.events_mtime,
                    events_size = excluded.events_size,
                    stats_mtime = excluded.stats_mtime,
                    stats_size = excluded.stats_size,
                    main_stats_json = excluded.main_stats_json,
                    uds_stats_json = excluded.uds_stats_json,
                    event_count = excluded.event_count,
                    updated_at = excluded.updated_at
                """,
                (
                    effective_uid,
                    tid,
                    np_id,
                    ev_mtime,
                    ev_size,
                    st_mtime,
                    st_size,
                    json.dumps(main_stats, ensure_ascii=False),
                    json.dumps(uds_stats, ensure_ascii=False),
                    event_count,
                    now,
                ),
            )

            # Backfill per-trophy progress into user_trophies from both stats.dat (uds_stat_id) and events.dat
            if np_id:
                t_defs = conn.execute(
                    "SELECT trophy_id, uds_stat_id FROM trophies WHERE np_comm_id = ?", (np_id,)
                ).fetchall()
                for td in t_defs:
                    t_id = int(td["trophy_id"])
                    sid = str(td["uds_stat_id"] or "").strip()
                    pval = None
                    pts = 0
                    if sid and sid in uds_stats:
                        st_v = uds_stats[sid].get("value")
                        if isinstance(st_v, (int, float)):
                            pval = int(st_v)
                            pts = int(uds_stats[sid].get("updated_at") or 0)
                    if t_id in ev_trophy_prog:
                        ev_p = ev_trophy_prog[t_id]
                        if pval is None or int(ev_p.get("updated_at") or 0) > pts:
                            pval = int(ev_p["value"])
                            pts = int(ev_p.get("updated_at") or 0)
                    if pval is not None:
                        conn.execute(
                            """
                            INSERT INTO user_trophies(uid, np_comm_id, trophy_id, progress_value, progress_updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(uid, np_comm_id, trophy_id) DO UPDATE SET
                                progress_value = excluded.progress_value,
                                progress_updated_at = excluded.progress_updated_at
                            """,
                            (effective_uid, np_id, t_id, pval, pts),
                        )

        summary["uds_synced"] = summary.get("uds_synced", 0) + 1


def save_scan_source(cfg: dict) -> str:
    if cfg["provider"] == "ftp":
        return "ftp" if cfg["ftp_save_root"] else ""
    if cfg["provider"] != "ava1":
        return ""
    with _live_lock:
        status = _live_state.get("helper_status") or {}
        if (
            _live_state["helper_status_host"] == cfg["console_addr"]
            and _live_state["helper_status_port"] == cfg.get("ava1_port")
            and status.get("state") == "reachable"
            and "save_snapshot_v1" in status
        ):
            if status["save_snapshot_v1"] is True:
                return "helper"
            if status["save_snapshot_v1"] is None:
                return ""  # Do not use the legacy path after an inconclusive capability check.
    return "engine" if engine_save_export_enabled() else ""


def _scan_saves(source: str, cli: ConsoleProvider, cfg: dict, uid: int, uid_hex: str) -> dict:
    if source == "helper":
        # A failed direct export must never retry through the legacy mount path.
        return scan_helper_saves(cfg, uid, uid_hex)
    if source == "engine":
        return scan_engine_saves(cli, uid, uid_hex, cfg["console_addr"])
    if source == "ftp":
        return scan_ftp_saves(cli, cfg, uid, uid_hex)
    raise ProviderError("当前连接尚未配置存档导出")


def scan_game_saves(title_id: str, uid: int) -> dict:
    if title_id != GTA6_TITLE_ID:
        raise ProviderError("当前游戏不支持存档刷新")
    with db_session() as conn:
        prof = conn.execute("SELECT uid_hex FROM profile WHERE uid = ?", (uid,)).fetchone()
    if not prof:
        raise ProviderError("请先同步 PS5 用户档案")
    cfg = get_connection_config()
    cli = create_provider(cfg)
    try:
        direct = isinstance(cli, Ava1Provider)
        online = (_poll_helper(cfg) or {}).get("state") == "reachable" if direct else cli.probe_online()
        if not online:
            raise ProviderError("PS5 当前离线，请先开机后再试")
        uid_hex = str(prof["uid_hex"]).lower()
        return _scan_saves(save_scan_source(cfg), cli, cfg, uid, uid_hex)
    finally:
        cli.close()


def _sync_media(cli: ConsoleProvider, now: int, summary: dict) -> None:
    include_videos = cli.capabilities().get("videos", True)
    auto_archive_videos = get_int_setting("auto_archive_videos", 1) == 1
    screenshot_max_width = get_int_setting("screenshot_max_width", 0)
    desired_ss_quality = "lite" if screenshot_max_width > 0 else "full"

    remote_items: dict[str, dict] = {}
    scan_ok: dict[str, bool] = {"screenshot": False, "video": False}
    for kind, scanner in (
        ("screenshot", cli.scan_screenshots),
        ("video", cli.scan_videos),
    ):
        if kind == "video" and not include_videos:
            continue
        try:
            items, complete = scanner()
            scan_ok[kind] = complete
            if not complete and cli.provider_name == "ava1":
                summary["warnings"].append(f"{kind} directory scan incomplete")
        except ProviderError as exc:
            summary["warnings"].append(f"{kind} scan: {exc}")
            items = []
            scan_ok[kind] = False
        for it in items:
            ps5_path = str(it.get("path") or "")
            if not ps5_path:
                continue
            remote_items[ps5_path] = {
                "id": _media_id(ps5_path),
                "kind": kind,
                "title_id": _extract_title_from_media_path(ps5_path),
                "filename": Path(ps5_path).name,
                "ps5_path": ps5_path,
                "ps5_size": int(it.get("size") or 0),
                "captured_at": int(it.get("mtime") or 0),
            }

    with db_session(write=True) as conn:
        existing_by_path = {
            r["ps5_path"]: dict(r) for r in conn.execute("SELECT * FROM media").fetchall()
        }
        for path, row in existing_by_path.items():
            kind = row["kind"]
            if scan_ok.get(kind) and path not in remote_items and int(row["ps5_exists"]) == 1:
                conn.execute(
                    "UPDATE media SET ps5_exists = 0, updated_at = ? WHERE id = ?",
                    (now, row["id"]),
                )
        for path, item in remote_items.items():
            ex = existing_by_path.get(path)
            if ex is None:
                conn.execute(
                    """
                    INSERT INTO media(
                        id, kind, title_id, filename, ps5_path, ps5_exists, ps5_size,
                        captured_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        item["id"], item["kind"], item["title_id"], item["filename"],
                        path, item["ps5_size"], item["captured_at"], now, now,
                    ),
                )
            else:
                size_changed = (
                    item["ps5_size"] > 0
                    and int(ex.get("ps5_size") or 0) > 0
                    and item["ps5_size"] != int(ex.get("ps5_size") or 0)
                    and int(ex.get("archived") or 0) == 1
                    and int(ex.get("deleted_from_nas") or 0) == 0
                )
                if size_changed:
                    conn.execute(
                        "UPDATE media SET ps5_exists = 1, ps5_size = ?, archived = 0, title_id = ?, updated_at = ? WHERE id = ?",
                        (item["ps5_size"], item["title_id"] or ex["title_id"], now, ex["id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE media SET ps5_exists = 1, ps5_size = ?, title_id = ?, updated_at = ? WHERE id = ?",
                        (item["ps5_size"], item["title_id"] or ex["title_id"], now, ex["id"]),
                    )

        videos = conn.execute(
            "SELECT id, filename, local_path FROM media WHERE kind = 'video' AND local_path IS NOT NULL AND local_path != ''"
        ).fetchall() if include_videos else []
        for r in videos:
            ext = Path(r["filename"]).suffix.lower()
            if ext not in (".mp4", ".webm", ".mkv", ".mov"):
                ext = ".mp4"
            expected_rel = f"media/videos/{r['id']}{ext}"
            if r["local_path"] != expected_rel:
                old_abs = DATA_DIR / r["local_path"]
                new_abs = DATA_DIR / expected_rel
                if old_abs.is_file() and not new_abs.exists():
                    old_abs.rename(new_abs)
                    conn.execute("UPDATE media SET local_path = ? WHERE id = ?", (expected_rel, r["id"]))

        # Also upgrade Lite screenshots to Full when user switches to Balanced / Full Archive
        to_archive = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM media
                WHERE ps5_exists = 1 AND deleted_from_nas = 0
                  AND (? OR kind = 'screenshot')
                  AND (
                    archived = 0
                    OR local_path IS NULL
                    OR thumb_path IS NULL
                    OR (kind = 'screenshot' AND ? = 'full' AND archive_quality = 'lite')
                  )
                ORDER BY captured_at DESC
                """,
                (include_videos, desired_ss_quality),
            ).fetchall()
        ]

    for row in to_archive:
        mid = row["id"]
        kind = row["kind"]
        if cli.provider_name == "ava1" and row["ps5_path"] not in remote_items:
            continue
        thumb_rel = f"media/thumbs/{mid}.jpg"
        thumb_abs = DATA_DIR / thumb_rel

        if kind == "screenshot":
            with media_item_lock(mid):
                with db_session() as conn:
                    cur = conn.execute("SELECT deleted_from_nas FROM media WHERE id = ?", (mid,)).fetchone()
                if not cur or int(cur["deleted_from_nas"]) == 1:
                    continue

                full_rel = f"media/screenshots/{mid}.jpg"
                full_abs = DATA_DIR / full_rel
                needs_upgrade = desired_ss_quality == "full" and row.get("archive_quality") == "lite"
                if not needs_upgrade and int(row.get("archived") or 0) == 1 and full_abs.exists() and thumb_abs.exists():
                    with db_session(write=True) as conn:
                        conn.execute(
                            "UPDATE media SET local_path = ?, thumb_path = ?, local_size = ?, archived = 1, updated_at = ? WHERE id = ?",
                            (full_rel, thumb_rel, full_abs.stat().st_size, int(time.time()), mid),
                        )
                    continue

                tmp_raw = DATA_DIR / "tmp_sync" / f"{mid}{Path(row['filename']).suffix or '.jxr'}"
                try:
                    cli.download_file(row["ps5_path"], tmp_raw, unsafe_read=False, timeout_sec=120.0)
                    w, h, sz = convert_screenshot(
                        tmp_raw, full_abs, thumb_abs, max_width=screenshot_max_width
                    )
                    with db_session(write=True) as conn:
                        conn.execute(
                            """
                            UPDATE media
                            SET local_path = ?, thumb_path = ?, local_size = ?, archive_quality = ?,
                                width = ?, height = ?, archived = 1, updated_at = ?
                            WHERE id = ?
                            """,
                            (full_rel, thumb_rel, sz, desired_ss_quality, w, h, int(time.time()), mid),
                        )
                    summary["screenshots_archived"] += 1
                except Exception as exc:
                    summary["warnings"].append(f"screenshot {row['filename']}: {exc}")
                finally:
                    tmp_raw.unlink(missing_ok=True)
        else:
            if not auto_archive_videos:
                continue
            ext = Path(row["filename"]).suffix.lower()
            if ext not in (".mp4", ".webm", ".mkv", ".mov"):
                ext = ".mp4"
            vid_rel = f"media/videos/{mid}{ext}"
            vid_abs = DATA_DIR / vid_rel

            with media_item_lock(mid):
                with db_session() as conn:
                    cur = conn.execute("SELECT deleted_from_nas, thumb_path, local_path FROM media WHERE id = ?", (mid,)).fetchone()
                if not cur or int(cur["deleted_from_nas"]) == 1:
                    continue
                if cur["thumb_path"] and (DATA_DIR / cur["thumb_path"]).exists() and not cur["local_path"]:
                    # Evicted previously; wait for explicit on-demand stream
                    continue
                try:
                    if not vid_abs.exists() or vid_abs.stat().st_size == 0 or int(row.get("archived") or 0) == 0:
                        cli.download_file(row["ps5_path"], vid_abs, unsafe_read=False, timeout_sec=300.0)
                    w, h, dur = process_video(vid_abs, thumb_abs)
                    sz = vid_abs.stat().st_size
                    with db_session(write=True) as conn:
                        conn.execute(
                            """
                            UPDATE media
                            SET local_path = ?, thumb_path = ?, local_size = ?, archive_quality = 'full',
                                width = ?, height = ?, duration_sec = ?, archived = 1,
                                last_accessed_at = COALESCE(NULLIF(last_accessed_at, 0), ?),
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (vid_rel, thumb_rel, sz, w, h, dur, row["captured_at"], int(time.time()), mid),
                        )
                    summary["videos_archived"] += 1
                except Exception as exc:
                    summary["warnings"].append(f"video {row['filename']}: {exc}")

    with db_session() as conn:
        media_tids = {
            r["title_id"]
            for r in conn.execute("SELECT DISTINCT title_id FROM media WHERE title_id != ''").fetchall()
        }
        known_tids = {
            r["title_id"]
            for r in conn.execute("SELECT title_id FROM games WHERE name != '' AND name != title_id").fetchall()
        }
    for tid in sorted(media_tids - known_tids):
        if not tid.startswith(("PPSA", "CUSA")):
            continue
        resolved = _lookup_title_cached(cli, tid, now)
        if resolved:
            with db_session(write=True) as conn:
                conn.execute(
                    """
                    INSERT INTO games(title_id, name, platform, is_installed, is_game, first_seen_at, updated_at)
                    VALUES (?, ?, ?, 0, 1, ?, ?)
                    ON CONFLICT(title_id) DO UPDATE SET
                        name = CASE WHEN games.name = '' OR games.name = games.title_id THEN excluded.name ELSE games.name END,
                        updated_at = excluded.updated_at
                    """,
                    (tid, resolved, "PS5" if tid.startswith("PPSA") else "PS4", now, now),
                )

    if include_videos:
        evict_res = enforce_video_cache_limit(active_leases=active_media_lease_ids())
        summary["videos_evicted"] = evict_res["evicted"]


def run_sync(trigger: str = "auto") -> dict:
    """Run an incremental sync cycle if PS5 is configured, online, and no sync is running."""
    global _pending_resync_flag
    cfg = get_connection_config()
    if not cfg["configured"]:
        return {"started": False, "reason": "not_configured"}

    if not _sync_lock.acquire(blocking=False):
        return {"started": False, "reason": "sync_already_running"}

    _set_live(syncing=True, sync_stage="probing")
    cli = None
    run_id = None
    summary = {
        "games_synced": 0,
        "appdb_pulled": False,
        "trophies_synced": 0,
        "uds_synced": 0,
        "screenshots_archived": 0,
        "videos_archived": 0,
        "videos_evicted": 0,
        "warnings": [],
    }
    try:
        cli = create_provider(cfg)
        now = int(time.time())
        direct = isinstance(cli, Ava1Provider)
        online = (_poll_helper(cfg) or {}).get("state") == "reachable" if direct else cli.probe_online()
        if not online:
            _set_live(online=False, current_title="", last_probe_at=now)
            if trigger == "manual":
                rid = start_sync_run(trigger)
                finish_sync_run(rid, "skipped", summary=summary, error="PS5 当前离线")
            return {"started": False, "reason": "console_offline"}

        _set_live(online=True, last_probe_at=now, sync_stage="profiles")
        run_id = start_sync_run(trigger)
        settings = get_settings()
        preferred_lang = settings.get("preferred_lang", "zh-Hans")

        uid, uid_hex = _sync_profiles(cli, now)
        if cfg["provider"] == "ava1" and uid is None:
            raise ProviderError("AVA1 未读取到 PS5 用户，无法同步奖杯")
        _set_live(sync_stage="games")
        npbind_by_title = _sync_games_and_assets(cli, uid, now, summary)
        _set_live(sync_stage="trophies")
        _sync_trophies(cli, uid, uid_hex, npbind_by_title, preferred_lang, now, summary)
        _set_live(sync_stage="progress")
        _sync_uds_progress(cli, uid, uid_hex, now, summary)
        save_source = save_scan_source(cfg)
        if uid is not None and save_source:
            with db_session() as conn:
                has_gta6 = conn.execute("SELECT 1 FROM games WHERE title_id = ?", (GTA6_TITLE_ID,)).fetchone()
            if has_gta6:
                try:
                    last_attempt = f"{save_source}_save_attempt_{uid}"
                    due = now - get_int_setting(last_attempt, 0) >= 1800
                    if save_source == "ftp" or due or trigger in ("manual", "online", "game_exit"):
                        if save_source != "ftp":
                            set_setting(last_attempt, now)
                        save_result = _scan_saves(save_source, cli, cfg, uid, uid_hex)
                        summary["saves_synced"] = save_result["slots_updated"]
                        summary["warnings"].extend(save_result["warnings"])
                    else:
                        summary["saves_synced"] = 0
                except ProviderError as exc:
                    summary["warnings"].append(f"GTA VI saves: {exc}")
        _set_live(sync_stage="media")
        _sync_media(cli, now, summary)

        bump_data_rev()
        finish_sync_run(run_id, "ok", summary=summary)
        _set_live(last_sync_at=int(time.time()), last_error="")
        return {"started": True, "status": "ok", "summary": summary}
    except Exception as exc:
        err = str(exc)
        _set_live(last_error=err)
        if run_id is not None:
            finish_sync_run(run_id, "error", summary=summary, error=err)
        return {"started": True, "status": "error", "error": err, "summary": summary}
    finally:
        _set_live(syncing=False, sync_stage="")
        shutil.rmtree(DATA_DIR / "tmp_sync", ignore_errors=True)
        if cli is not None:
            try:
                cli.close()
            except Exception:
                pass
        if summary["screenshots_archived"] or summary["videos_archived"] or summary["trophies_synced"]:
            gc.collect()
        run_followup = False
        with _live_lock:
            if _pending_resync_flag:
                _pending_resync_flag = False
                run_followup = True
        _sync_lock.release()
        if run_followup:
            threading.Thread(target=run_sync, kwargs={"trigger": "profile_switch"}, daemon=True).start()


def fetch_video_on_demand(media_row: dict) -> Path:
    """Re-download an evicted/lite-mode video from PS5 on demand under a per-media lease."""
    ps5_path = media_row["ps5_path"]
    mid = media_row["id"]
    ext = Path(media_row["filename"]).suffix.lower()
    if ext not in (".mp4", ".webm", ".mkv", ".mov"):
        ext = ".mp4"
    vid_rel = f"media/videos/{mid}{ext}"
    vid_abs = DATA_DIR / vid_rel
    thumb_rel = f"media/thumbs/{mid}.jpg"
    thumb_abs = DATA_DIR / thumb_rel

    with media_item_lock(mid):
        with db_session() as conn:
            latest = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
        if not latest or int(latest["deleted_from_nas"]) == 1:
            raise ProviderError("该媒体已从本地库删除")
        if latest["local_path"] and (DATA_DIR / latest["local_path"]).is_file():
            return (DATA_DIR / latest["local_path"]).resolve()

        cli = create_provider()
        try:
            if not cli.probe_online():
                raise ProviderError("PS5 当前离线，该录像尚未缓存在本地，待主机开机后可在线播放")
            cli.download_file(ps5_path, vid_abs, unsafe_read=False, timeout_sec=300.0)
            w, h, dur = process_video(vid_abs, thumb_abs)
            sz = vid_abs.stat().st_size
            now = int(time.time())
            with db_session(write=True) as conn:
                conn.execute(
                    """
                    UPDATE media
                    SET local_path = ?, thumb_path = ?, local_size = ?, archive_quality = 'full',
                        width = ?, height = ?, duration_sec = ?, archived = 1,
                        last_accessed_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (vid_rel, thumb_rel, sz, w, h, dur, now, now, mid),
                )
            enforce_video_cache_limit(active_leases=active_media_lease_ids())
            return vid_abs
        finally:
            cli.close()


def background_loop(stop_event: threading.Event) -> None:
    """Poll console online/playing state; trigger sync on online, game exit, or fallback cadence."""
    try:
        if not get_settings().get("ts_repaired_v1"):
            repair_archived_videos()
            set_setting("ts_repaired_v1", "1")
    except Exception:
        pass
    refresh_helper_status()
    if get_connection_config()["configured"]:
        run_sync(trigger="startup")
    last_full_sync = time.time()
    live = get_live_state()
    prev_online = bool(live["online"])
    prev_title = str(live["current_title"] or "")
    pending_trigger = ""

    while not stop_event.wait(float(STATUS_POLL_SEC)):
        probe = probe_console(poll_helper=True)
        cur_online = bool(probe["online"])
        cur_title = str(probe["current_title"] or "")

        exited = (
            prev_title and prev_title != cur_title
            and prev_title in probe.get("ended_titles", ())
        )
        if not cur_online:
            pending_trigger = ""
        elif not prev_online:
            pending_trigger = "online"
        elif exited:
            if stop_event.wait(3.0):
                break
            pending_trigger = "game_exit"
        elif not pending_trigger:
            interval = get_int_setting("sync_interval_sec", DEFAULT_SYNC_INTERVAL_SEC)
            latest_sync = max(last_full_sync, float(get_live_state().get("last_sync_at") or 0))
            if interval > 0 and cur_online and (time.time() - latest_sync >= interval):
                pending_trigger = "auto"

        prev_online = cur_online
        # An empty foreground title alone may mean there was no usable observation.
        if not cur_online or cur_title or exited:
            prev_title = cur_title

        if pending_trigger:
            result = run_sync(trigger=pending_trigger)
            if result.get("reason") != "sync_already_running":
                pending_trigger = ""
                last_full_sync = time.time()
