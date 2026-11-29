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

from .config import (
    ASSETS_DIR,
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
from .parsers.npbind import parse_npbind
from .parsers.t2pd import parse_trophy_states
from .parsers.trophy_level import game_progress_pct
from .parsers.ucp import parse_ucp_and_extract_icons
from .providers import ConsoleProvider, ProviderError, create_provider, get_connection_config

_TITLE_IN_PATH_RE = re.compile(r"/(PPSA\d{5}|CUSA\d{5})/")
_NPWR_DIR_RE = re.compile(r"^NPWR\d{5}_\d{2}$")
_UCP_PARSE_VER = 2

_sync_lock = threading.Lock()
_live_lock = threading.Lock()
_media_locks_guard = threading.Lock()
_media_locks: dict[str, threading.Lock] = {}
_active_leases: dict[str, int] = {}
_pending_resync_flag = False

_live_state: dict = {
    "online": False,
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


def probe_console(provider: ConsoleProvider | None = None) -> dict:
    """Lightweight status check for PS5 online status and currently running game."""
    cfg = get_connection_config()
    now = int(time.time())
    if not cfg["configured"]:
        _set_live(online=False, current_title="", last_probe_at=now)
        return {"online": False, "current_title": "", "configured": False}

    own_provider = provider is None
    cli = provider or create_provider()
    try:
        if not cli.probe_online():
            _set_live(online=False, current_title="", last_probe_at=now)
            return {"online": False, "current_title": "", "configured": True}
        current_title = ""
        if cli.capabilities().get("activity"):
            try:
                act = cli.get_activity()
                current_title = str(act.get("current_title") or "")
            except ProviderError:
                pass
        _set_live(online=True, current_title=current_title, last_probe_at=now)
        return {"online": True, "current_title": current_title, "configured": True}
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
            avatar_file.write_bytes(avatar_bytes)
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

    # Check app.db mtime/size per uid so switching users parses their tbl_iconinfo cleanly
    appdb_map: dict[str, dict] = {}
    mms_entries: dict[str, dict] = {}
    appdb_sig = ""
    sig_key = f"appdb_sig_{effective_uid}"
    try:
        mms_entries = {e["name"]: e for e in cli.list_dir("/system_data/priv/mms")}
        db_e = mms_entries.get("app.db")
        if db_e:
            wal_e = mms_entries.get("app.db-wal")
            shm_e = mms_entries.get("app.db-shm")
            appdb_sig = (
                f"{effective_uid}:{db_e.get('mtime', 0)}:{db_e.get('size', 0)}:"
                f"{wal_e.get('mtime', 0) if wal_e else 0}:{wal_e.get('size', 0) if wal_e else 0}:"
                f"{shm_e.get('mtime', 0) if shm_e else 0}"
            )
    except ProviderError:
        mms_entries = {}

    prev_sig = get_settings().get(sig_key, "")
    new_appdb_sig = ""
    if appdb_sig and appdb_sig == prev_sig and existing_user_rows:
        summary["appdb_pulled"] = False
    else:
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
                    pass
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
            if is_inst and not trophy_set_id and tid.startswith("PPSA"):
                meta_dir = str(adb.get("metadata_dir") or "").strip()
                npbind_paths = []
                if meta_dir.startswith("/") and ".." not in meta_dir:
                    npbind_paths.append(f"{meta_dir}/trophy2/npbind.dat")
                npbind_paths.append(f"/system_data/priv/appmeta/{tid}/trophy2/npbind.dat")
                npbind_paths.append(f"/user/app/{tid}/sce_sys/trophy2/npbind.dat")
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
                        INSERT INTO trophies(np_comm_id, trophy_id, group_id, grade, hidden, name, detail, target_value, icon_path)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(np_comm_id, trophy_id) DO UPDATE SET
                            group_id = excluded.group_id,
                            grade = excluded.grade,
                            hidden = excluded.hidden,
                            name = excluded.name,
                            detail = excluded.detail,
                            target_value = excluded.target_value,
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
                f"DELETE FROM user_trophy_sets WHERE uid = ? AND np_comm_id NOT IN ({ph})",
                [effective_uid, *seen_user_np_ids],
            )


def _sync_media(cli: ConsoleProvider, now: int, summary: dict) -> None:
    auto_archive_videos = get_int_setting("auto_archive_videos", 1) == 1
    screenshot_max_width = get_int_setting("screenshot_max_width", 0)
    desired_ss_quality = "lite" if screenshot_max_width > 0 else "full"

    remote_items: dict[str, dict] = {}
    scan_ok: dict[str, bool] = {"screenshot": False, "video": False}
    for kind, scanner in (
        ("screenshot", cli.scan_screenshots),
        ("video", cli.scan_videos),
    ):
        try:
            items, complete = scanner()
            scan_ok[kind] = complete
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

        for r in conn.execute(
            "SELECT id, filename, local_path FROM media WHERE kind = 'video' AND local_path IS NOT NULL AND local_path != ''"
        ).fetchall():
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
                  AND (
                    archived = 0
                    OR local_path IS NULL
                    OR thumb_path IS NULL
                    OR (kind = 'screenshot' AND ? = 'full' AND archive_quality = 'lite')
                  )
                ORDER BY captured_at DESC
                """,
                (desired_ss_quality,),
            ).fetchall()
        ]

    for row in to_archive:
        mid = row["id"]
        kind = row["kind"]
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
        "screenshots_archived": 0,
        "videos_archived": 0,
        "videos_evicted": 0,
        "warnings": [],
    }
    try:
        cli = create_provider()
        now = int(time.time())
        if not cli.probe_online():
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
        _set_live(sync_stage="games")
        npbind_by_title = _sync_games_and_assets(cli, uid, now, summary)
        _set_live(sync_stage="trophies")
        _sync_trophies(cli, uid, uid_hex, npbind_by_title, preferred_lang, now, summary)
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
    if get_connection_config()["configured"]:
        run_sync(trigger="startup")
    last_full_sync = time.time()
    live = get_live_state()
    prev_online = bool(live["online"])
    prev_title = str(live["current_title"] or "")

    while not stop_event.wait(float(STATUS_POLL_SEC)):
        probe = probe_console()
        cur_online = bool(probe["online"])
        cur_title = str(probe["current_title"] or "")

        trigger = ""
        if not prev_online and cur_online:
            trigger = "online"
        elif cur_online and prev_title and cur_title != prev_title:
            if stop_event.wait(3.0):
                break
            trigger = "game_exit"
        else:
            interval = get_int_setting("sync_interval_sec", DEFAULT_SYNC_INTERVAL_SEC)
            latest_sync = max(last_full_sync, float(get_live_state().get("last_sync_at") or 0))
            if interval > 0 and cur_online and (time.time() - latest_sync >= interval):
                trigger = "auto"

        prev_online = cur_online
        prev_title = cur_title

        if trigger:
            run_sync(trigger=trigger)
            last_full_sync = time.time()
