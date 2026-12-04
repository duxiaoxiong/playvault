"""Normalized SQLite read/correlation queries for PlayVault API routes."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Iterable

from .config import DATA_DIR, game_asset_dirs
from .ps4_trophy_setup import resolve_key as resolve_ps4_trophy_key
from .db import db_session
from .parsers.trophy_level import compute_trophy_level, game_progress_pct
from .parsers.gta6save.wiki import load_gta6_wiki

_GRADE_ORDER = {"platinum": 0, "gold": 1, "silver": 2, "bronze": 3, "unknown": 4}


def asset_url(rel_path: str | None) -> str:
    return f"/api/assets/{rel_path}" if rel_path else ""


def resolve_uid(requested_uid: int | None, settings: dict[str, str], prof_rows: list[dict]) -> int:
    """Resolve effective user UID from query param, active_uid setting, or first profile."""
    if requested_uid is not None:
        if any(int(p["uid"]) == int(requested_uid) for p in prof_rows):
            return int(requested_uid)
    active_uid_str = settings.get("active_uid", "").strip()
    if active_uid_str.isdigit():
        uid_int = int(active_uid_str)
        if any(int(p["uid"]) == uid_int for p in prof_rows) or not prof_rows:
            return uid_int
    if prof_rows:
        return int(prof_rows[0]["uid"])
    return 0


def serialize_media(row: dict, game_names: dict[str, str]) -> dict:
    tid = row["title_id"] or ""
    has_local = bool(row["local_path"]) and (DATA_DIR / row["local_path"]).exists()
    has_thumb = bool(row["thumb_path"]) and (DATA_DIR / row["thumb_path"]).exists()
    archived = bool(row["archived"]) and has_local
    ps5_exists = bool(row["ps5_exists"])
    if archived:
        availability = "local_ready"
    elif ps5_exists:
        availability = "console_only"
    else:
        availability = "missing"
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title_id": tid,
        "game_name": game_names.get(tid) or tid or "Unlinked Title",
        "filename": row["filename"],
        "ps5_path": row["ps5_path"],
        "ps5_exists": ps5_exists,
        "ps5_size": int(row["ps5_size"] or 0),
        "captured_at": int(row["captured_at"] or 0),
        "local_size": int(row["local_size"] or 0),
        "archive_quality": row.get("archive_quality") or "full",
        "width": int(row["width"] or 0),
        "height": int(row["height"] or 0),
        "duration_sec": float(row["duration_sec"] or 0),
        "favorited": bool(row["favorited"]),
        "archived": archived,
        "availability": availability,
        "has_thumb": has_thumb,
        "thumb_url": f"/api/media/{row['id']}/thumb" if has_thumb else "",
        "file_url": f"/api/media/{row['id']}/file",
        "download_url": f"/api/media/{row['id']}/download",
    }


def _parse_groups_json(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [
                {
                    "id": str(g.get("id") or "0000"),
                    "name": str(g.get("name") or ""),
                    "is_base": bool(g.get("is_base", str(g.get("id") or "0000") == "0000")),
                    "icon_url": asset_url(g.get("icon_path")),
                }
                for g in parsed
                if isinstance(g, dict)
            ]
    except json.JSONDecodeError:
        pass
    return []


def _merge_user_set(base_set: dict, user_set: dict | None) -> dict:
    if not user_set:
        return {
            **base_set,
            "earned_count": 0,
            "platinum_earned": 0,
            "gold_earned": 0,
            "silver_earned": 0,
            "bronze_earned": 0,
            "progress_pct": 0,
            "last_earned_at": 0,
        }
    return {
        **base_set,
        "total_count": int(user_set.get("total_count") or base_set.get("total_count") or 0),
        "earned_count": int(user_set.get("earned_count") or 0),
        "platinum_earned": int(user_set.get("platinum_earned") or 0),
        "platinum_total": int(user_set.get("platinum_total") or base_set.get("platinum_total") or 0),
        "gold_earned": int(user_set.get("gold_earned") or 0),
        "gold_total": int(user_set.get("gold_total") or base_set.get("gold_total") or 0),
        "silver_earned": int(user_set.get("silver_earned") or 0),
        "silver_total": int(user_set.get("silver_total") or base_set.get("silver_total") or 0),
        "bronze_earned": int(user_set.get("bronze_earned") or 0),
        "bronze_total": int(user_set.get("bronze_total") or base_set.get("bronze_total") or 0),
        "progress_pct": int(user_set.get("progress_pct") or 0),
        "last_earned_at": int(user_set.get("last_earned_at") or 0),
    }


def _unique_sets_by_name(tsets: Iterable[dict]) -> dict[str, dict]:
    buckets: dict[str, list[dict]] = {}
    for s in tsets:
        nm = str(s.get("name") or "").strip().lower()
        if nm:
            buckets.setdefault(nm, []).append(s)
    return {k: v[0] for k, v in buckets.items() if len(v) == 1}


def _match_trophy_set_for_game(
    game: dict,
    tsets: dict[str, dict],
    tsets_by_tid: dict[str, dict],
    tsets_by_unique_name: dict[str, dict],
    duplicate_game_names: set[str],
) -> dict | None:
    if game.get("trophy_set_id") and game["trophy_set_id"] in tsets:
        return tsets[game["trophy_set_id"]]
    tid = game["title_id"]
    if tid in tsets_by_tid:
        return tsets_by_tid[tid]
    norm = str(game.get("name") or "").strip().lower()
    if norm and norm not in duplicate_game_names:
        return tsets_by_unique_name.get(norm)
    return None


def _serialize_game(
    row: dict,
    user_game: dict | None,
    trophy_row: dict | None,
    media_stats: dict | None,
    recent_media: list[dict],
    is_dup_name: bool = False,
    progress_meta: dict | None = None,
) -> dict:
    icon_rel = row["icon_path"] or (trophy_row["icon_path"] if trophy_row else "")
    ug = user_game or {}
    playtime_sec = int(ug["playtime_seconds"] if user_game is not None else (row.get("playtime_seconds") or 0))
    last_played = int(ug["last_played_at"] if user_game is not None else (row.get("last_played_at") or 0))
    launches = int(ug["helper_launches"] if user_game is not None else (row.get("helper_launches") or 0))
    pinned = bool(ug["pinned"] if user_game is not None else row.get("pinned"))
    tid = row["title_id"]
    is_gta6 = tid == "PPSA38500" or (trophy_row and trophy_row.get("np_comm_id") == "NPWR21085_00")
    return {
        "title_id": tid,
        "name": row["name"] or tid,
        "platform": row["platform"],
        "is_installed": bool(row["is_installed"]),
        "is_duplicate_name": is_dup_name,
        "pinned": pinned,
        "playtime_seconds": playtime_sec,
        "last_played_at": last_played,
        "launches": launches,
        "content_version": row["content_version"] or "",
        "icon_url": asset_url(icon_rel),
        "hero_url": asset_url(row["hero_path"]),
        "trophy_set_id": trophy_row["np_comm_id"] if trophy_row else "",
        "bound_np_comm_id": row["trophy_set_id"] or (trophy_row["np_comm_id"] if trophy_row else ""),
        "progress_profile": "gta6" if is_gta6 else "generic",
        "progress": progress_meta,
        "trophies": (
            {
                "np_comm_id": trophy_row["np_comm_id"],
                "progress_pct": int(trophy_row["progress_pct"] or 0),
                "earned_count": int(trophy_row["earned_count"] or 0),
                "total_count": int(trophy_row["total_count"] or 0),
                "platinum": {"earned": int(trophy_row["platinum_earned"] or 0), "total": int(trophy_row["platinum_total"] or 0)},
                "gold": {"earned": int(trophy_row["gold_earned"] or 0), "total": int(trophy_row["gold_total"] or 0)},
                "silver": {"earned": int(trophy_row["silver_earned"] or 0), "total": int(trophy_row["silver_total"] or 0)},
                "bronze": {"earned": int(trophy_row["bronze_earned"] or 0), "total": int(trophy_row["bronze_total"] or 0)},
            }
            if trophy_row
            else None
        ),
        "media_count": (media_stats or {}).get("total", 0),
        "screenshot_count": (media_stats or {}).get("screenshots", 0),
        "video_count": (media_stats or {}).get("videos", 0),
        "recent_media": recent_media,
    }


def _extract_progress_summary(prog_row: dict | None, save_rows: list[dict], has_progressive_trophies: bool, is_gta6: bool) -> dict | None:
    if not prog_row and not save_rows and not has_progressive_trophies and not is_gta6:
        return None
    story_pct: float | None = None
    if prog_row:
        try:
            ms = json.loads(prog_row.get("main_stats_json") or "{}")
            if isinstance(ms.get("EventMainStat1"), dict) and ms["EventMainStat1"].get("value") is not None:
                story_pct = round(float(ms["EventMainStat1"]["value"]), 2)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        if story_pct is None and is_gta6:
            try:
                us = json.loads(prog_row.get("uds_stats_json") or "{}")
                if isinstance(us.get("176"), dict) and us["176"].get("value") is not None:
                    story_pct = round(float(us["176"]["value"]), 2)
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
    story_saves = [s for s in save_rows if int(s.get("kind") or 0) == 1]
    if story_pct is None and story_saves:
        story_pct = round(max(float(s.get("completion_pct") or 0) for s in story_saves), 2)
    return {
        "has_progress": True,
        "story_pct": story_pct,
        "save_count": len(story_saves),
        "uds_updated_at": int((prog_row or {}).get("updated_at") or 0),
    }


def query_games(uid: int) -> dict:
    with db_session() as conn:
        games = [dict(r) for r in conn.execute("SELECT * FROM games WHERE is_game = 1").fetchall()]
        ug_map = {
            r["title_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_games WHERE uid = ?", (uid,)).fetchall()
        }
        base_sets = {r["np_comm_id"]: dict(r) for r in conn.execute("SELECT * FROM trophy_sets").fetchall()}
        user_sets = {
            r["np_comm_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_trophy_sets WHERE uid = ?", (uid,)).fetchall()
        }
        prog_map = {
            r["title_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_game_progress WHERE uid = ?", (uid,)).fetchall()
        }
        save_map: dict[str, list[dict]] = {}
        for r in conn.execute("SELECT * FROM user_game_saves WHERE uid = ?", (uid,)).fetchall():
            save_map.setdefault(r["title_id"], []).append(dict(r))
        prog_trophy_sets = {
            r["np_comm_id"]
            for r in conn.execute("SELECT DISTINCT np_comm_id FROM trophies WHERE target_value != ''").fetchall()
        }
        has_user_scope = bool(user_sets)
        effective_sets = {
            np_id: _merge_user_set(bs, user_sets.get(np_id))
            for np_id, bs in base_sets.items()
            if (np_id in user_sets) or not has_user_scope
        }
        media_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media WHERE deleted_from_nas = 0 ORDER BY captured_at DESC"
            ).fetchall()
        ]

    name_counts: dict[str, int] = {}
    for g in games:
        nm = str(g["name"] or "").strip().lower()
        if nm:
            name_counts[nm] = name_counts.get(nm, 0) + 1
    dup_names = {nm for nm, c in name_counts.items() if c > 1}

    tsets_by_tid = {s["title_id"]: s for s in effective_sets.values() if s.get("title_id")}
    tsets_by_unique_name = _unique_sets_by_name(effective_sets.values())
    names = {g["title_id"]: g["name"] or g["title_id"] for g in games}

    media_by_tid: dict[str, list[dict]] = {}
    stats_by_tid: dict[str, dict] = {}
    for m in media_rows:
        tid = m["title_id"] or ""
        if not tid:
            continue
        st = stats_by_tid.setdefault(tid, {"total": 0, "screenshots": 0, "videos": 0})
        st["total"] += 1
        st["screenshots" if m["kind"] == "screenshot" else "videos"] += 1
        bucket = media_by_tid.setdefault(tid, [])
        if len(bucket) < 4:
            bucket.append(serialize_media(m, names))

    items = []
    for g in games:
        tid = g["title_id"]
        tset = _match_trophy_set_for_game(g, effective_sets, tsets_by_tid, tsets_by_unique_name, dup_names)
        is_dup = str(g["name"] or "").strip().lower() in dup_names
        np_id = tset["np_comm_id"] if tset else ""
        is_gta6 = tid == "PPSA38500" or np_id == "NPWR21085_00"
        pmeta = _extract_progress_summary(
            prog_map.get(tid),
            save_map.get(tid, []),
            bool(np_id and np_id in prog_trophy_sets),
            is_gta6,
        )
        items.append(
            _serialize_game(
                g,
                ug_map.get(tid),
                tset,
                stats_by_tid.get(tid),
                media_by_tid.get(tid, []),
                is_dup,
                progress_meta=pmeta,
            )
        )

    items.sort(
        key=lambda x: (
            0 if x["pinned"] else 1,
            0 if x["is_installed"] else 1,
            -x["last_played_at"],
            -x["playtime_seconds"],
        )
    )
    return {
        "uid": uid,
        "games": items,
        "installed_count": sum(1 for x in items if x["is_installed"]),
        "total_playtime_seconds": sum(x["playtime_seconds"] for x in items),
    }


def query_single_game(title_id: str, uid: int) -> dict | None:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM games WHERE title_id = ?", (title_id,)).fetchone()
        if not row:
            return None
        g = dict(row)
        ug_row = conn.execute(
            "SELECT * FROM user_games WHERE uid = ? AND title_id = ?", (uid, title_id)
        ).fetchone()
        ug = dict(ug_row) if ug_row else None
        tset = None
        if g["trophy_set_id"]:
            bs = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (g["trophy_set_id"],)).fetchone()
            if bs:
                us = conn.execute(
                    "SELECT * FROM user_trophy_sets WHERE uid = ? AND np_comm_id = ?",
                    (uid, bs["np_comm_id"]),
                ).fetchone()
                tset = _merge_user_set(dict(bs), dict(us) if us else None)
        if not tset:
            bs = conn.execute("SELECT * FROM trophy_sets WHERE title_id = ?", (title_id,)).fetchone()
            if bs:
                us = conn.execute(
                    "SELECT * FROM user_trophy_sets WHERE uid = ? AND np_comm_id = ?",
                    (uid, bs["np_comm_id"]),
                ).fetchone()
                tset = _merge_user_set(dict(bs), dict(us) if us else None)
        media_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media WHERE title_id = ? AND deleted_from_nas = 0 ORDER BY captured_at DESC",
                (title_id,),
            ).fetchall()
        ]
    names = {title_id: g["name"] or title_id}
    recent = [serialize_media(m, names) for m in media_rows[:8]]
    stats = {
        "total": len(media_rows),
        "screenshots": sum(1 for m in media_rows if m["kind"] == "screenshot"),
        "videos": sum(1 for m in media_rows if m["kind"] == "video"),
    }
    return _serialize_game(g, ug, tset, stats, recent)


def _compute_group_summary(trophies_rows: list[dict], groups_meta: list[dict]) -> tuple[list[dict], dict]:
    """Compute per-group progress and base-game completion (protecting Platinum from DLC additions)."""
    by_gid: dict[str, list[dict]] = {}
    for t in trophies_rows:
        gid = str(t.get("group_id") or "0000")
        by_gid.setdefault(gid, []).append(t)

    meta_map = {str(g.get("id") or "0000"): g for g in groups_meta}
    all_gids = sorted(set(by_gid) | set(meta_map), key=lambda x: (0 if x == "0000" else 1, x))

    out_groups: list[dict] = []
    base_summary = {"earned_count": 0, "total_count": 0, "progress_pct": 0, "remaining_to_platinum": 0, "has_platinum": False, "platinum_earned": False}
    for gid in all_gids:
        items = by_gid.get(gid, [])
        if not items and gid not in meta_map:
            continue
        earned = sum(1 for x in items if x["earned"])
        total = len(items)
        pct = game_progress_pct(items)
        gm = meta_map.get(gid, {})
        out_groups.append(
            {
                "id": gid,
                "name": str(gm.get("name") or ""),
                "is_base": gid == "0000",
                "icon_url": gm.get("icon_url") or "",
                "earned_count": earned,
                "total_count": total,
                "progress_pct": pct,
            }
        )
        if gid == "0000":
            has_plat = any(x["grade"] == "platinum" for x in items)
            plat_earned = any(x["grade"] == "platinum" and x["earned"] for x in items)
            rem_non_plat = sum(1 for x in items if not x["earned"] and x["grade"] != "platinum")
            base_summary = {
                "earned_count": earned,
                "total_count": total,
                "progress_pct": pct,
                "remaining_to_platinum": 0 if (plat_earned or not has_plat) else rem_non_plat,
                "has_platinum": has_plat,
                "platinum_earned": plat_earned,
            }
    return out_groups, base_summary


def _correlate_trophy_media(
    earned_trophies: list[dict],
    title_media: list[dict],
    game_names: dict[str, str],
) -> dict[int, list[dict]]:
    """Match PS5 auto-captured screenshots (+0..15s) and ~15s trophy clips (+0..180s) to earned trophies."""
    if not earned_trophies or not title_media:
        return {}
    result: dict[int, list[dict]] = {}
    for tr in earned_trophies:
        ts = int(tr.get("earned_at") or 0)
        if not ts:
            continue
        shots: list[tuple[int, dict]] = []
        clips: list[tuple[int, dict]] = []
        for m in title_media:
            cts = int(m.get("captured_at") or 0)
            if not cts:
                continue
            delta = cts - ts
            if m["kind"] == "screenshot" and -5 <= delta <= 20:
                shots.append((abs(delta), m))
            elif m["kind"] == "video" and 0 <= delta <= 180 and float(m.get("duration_sec") or 0) <= 45.0:
                clips.append((delta, m))
        shots.sort(key=lambda pair: pair[0])
        clips.sort(key=lambda pair: pair[0])

        matched: list[dict] = []
        if shots:
            ser = serialize_media(shots[0][1], game_names)
            ser["moment_kind"] = "unlock_screenshot"
            matched.append(ser)
        if clips:
            ser = serialize_media(clips[0][1], game_names)
            ser["moment_kind"] = "unlock_clip"
            matched.append(ser)
        if matched:
            result[tr["trophy_id"]] = matched
    return result


def query_trophies_overview(uid: int, recent_limit: int = 30) -> dict:
    with db_session() as conn:
        base_sets = {r["np_comm_id"]: dict(r) for r in conn.execute("SELECT * FROM trophy_sets").fetchall()}
        user_sets = {
            r["np_comm_id"]: dict(r)
            for r in conn.execute("SELECT * FROM user_trophy_sets WHERE uid = ?", (uid,)).fetchall()
        }
        has_user_sets = bool(user_sets)
        sets = [
            _merge_user_set(bs, user_sets.get(np_id))
            for np_id, bs in base_sets.items()
            if (np_id in user_sets) or not has_user_sets
        ]
        sets.sort(key=lambda s: (-int(s["last_earned_at"] or 0), -int(s["earned_count"] or 0), str(s["name"] or "")))

        ut_rows = conn.execute(
            """
            SELECT t.np_comm_id, t.trophy_id, t.group_id, t.grade, t.hidden, t.name, t.detail, t.target_value, t.icon_path,
                   COALESCE(ut.earned, 0) AS earned,
                   COALESCE(ut.earned_at, 0) AS earned_at,
                   COALESCE(ut.pinned, 0) AS pinned
            FROM trophies t
            LEFT JOIN user_trophies ut
              ON ut.np_comm_id = t.np_comm_id AND ut.trophy_id = t.trophy_id AND ut.uid = ?
            """,
            (uid,),
        ).fetchall()

        games_rows = conn.execute("SELECT title_id, name, platform, trophy_set_id, icon_path, hero_path FROM games").fetchall()
        media_counts = {
            r["title_id"]: int(r["c"])
            for r in conn.execute(
                "SELECT title_id, COUNT(*) AS c FROM media WHERE deleted_from_nas = 0 AND title_id != '' GROUP BY title_id"
            ).fetchall()
        }

    games_map = {r["title_id"]: dict(r) for r in games_rows}
    trophies_by_set: dict[str, list[dict]] = {}
    recent_pool: list[dict] = []
    pinned_pool: list[dict] = []
    allowed_np_ids = {s["np_comm_id"] for s in sets}
    set_meta_map = {s["np_comm_id"]: s for s in sets}

    for raw in ut_rows:
        r = dict(raw)
        np_id = r["np_comm_id"]
        if np_id not in allowed_np_ids:
            continue
        trophies_by_set.setdefault(np_id, []).append(r)
        smeta = set_meta_map[np_id]
        if r["earned"]:
            recent_pool.append(
                {
                    "np_comm_id": np_id,
                    "trophy_id": r["trophy_id"],
                    "title_id": smeta["title_id"] or "",
                    "set_name": smeta["name"] or np_id,
                    "name": r["name"],
                    "detail": r["detail"],
                    "grade": r["grade"],
                    "earned_at": int(r["earned_at"] or 0),
                    "icon_url": asset_url(r["icon_path"]),
                }
            )
        elif r["pinned"]:
            pinned_pool.append(
                {
                    "np_comm_id": np_id,
                    "trophy_id": r["trophy_id"],
                    "title_id": smeta["title_id"] or "",
                    "set_name": smeta["name"] or np_id,
                    "name": r["name"],
                    "detail": r["detail"],
                    "grade": r["grade"],
                    "hidden": bool(r["hidden"]),
                    "icon_url": asset_url(r["icon_path"]),
                }
            )

    recent_pool.sort(key=lambda x: (-x["earned_at"], x["np_comm_id"], x["trophy_id"]))
    totals = {"platinum": 0, "gold": 0, "silver": 0, "bronze": 0, "earned": 0, "total": 0}
    out_sets = []
    for s in sets:
        np_id = s["np_comm_id"]
        totals["platinum"] += int(s["platinum_earned"] or 0)
        totals["gold"] += int(s["gold_earned"] or 0)
        totals["silver"] += int(s["silver_earned"] or 0)
        totals["bronze"] += int(s["bronze_earned"] or 0)
        totals["earned"] += int(s["earned_count"] or 0)
        totals["total"] += int(s["total_count"] or 0)
        g = games_map.get(s["title_id"])
        groups_meta = _parse_groups_json(s.get("groups_json"))
        set_trophies = trophies_by_set.get(np_id, [])
        groups_summary, base_summary = _compute_group_summary(set_trophies, groups_meta)

        out_sets.append(
            {
                "np_comm_id": np_id,
                "title_id": s["title_id"] or "",
                "platform": "PS4" if str(s.get("source") or "").startswith("ps4") else "PS5",
                "name": s["name"] or np_id,
                "icon_url": asset_url(s["icon_path"]) or (asset_url(g["icon_path"]) if g else ""),
                "hero_url": asset_url(g["hero_path"]) if g else "",
                "progress_pct": int(s["progress_pct"] or 0),
                "base_progress_pct": base_summary["progress_pct"],
                "has_platinum": base_summary["has_platinum"],
                "platinum_earned": base_summary["platinum_earned"],
                "remaining_to_platinum": base_summary["remaining_to_platinum"],
                "has_dlc": len(groups_summary) > 1,
                "groups": groups_summary,
                "media_count": media_counts.get(s["title_id"] or "", 0),
                "earned_count": int(s["earned_count"] or 0),
                "total_count": int(s["total_count"] or 0),
                "last_earned_at": int(s["last_earned_at"] or 0),
                "counts": {
                    "platinum": {"earned": s["platinum_earned"], "total": s["platinum_total"]},
                    "gold": {"earned": s["gold_earned"], "total": s["gold_total"]},
                    "silver": {"earned": s["silver_earned"], "total": s["silver_total"]},
                    "bronze": {"earned": s["bronze_earned"], "total": s["bronze_total"]},
                },
            }
        )

    level_info = compute_trophy_level(
        totals["bronze"], totals["silver"], totals["gold"], totals["platinum"]
    )
    ps4_sets = [s for s in out_sets if s["platform"] == "PS4"]
    ps4_games = sum(1 for g in games_map.values() if g.get("platform") == "PS4")
    ps4_status = {
        "sets": len(ps4_sets),
        "games": ps4_games,
        "key_configured": resolve_ps4_trophy_key()[0] is not None,
    }

    return {
        "uid": uid,
        "level": level_info,
        "totals": totals,
        "recent": recent_pool[: max(1, min(60, recent_limit))],
        "pinned_targets": pinned_pool,
        "sets": out_sets,
        "ps4_status": ps4_status,
    }


def query_trophy_set_detail(
    np_comm_id: str,
    uid: int,
    filter_mode: str = "all",
    sort_mode: str = "default",
    group_id: str = "all",
) -> dict | None:
    with db_session() as conn:
        s_row = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (np_comm_id,)).fetchone()
        if not s_row:
            return None
        us_row = conn.execute(
            "SELECT * FROM user_trophy_sets WHERE uid = ? AND np_comm_id = ?", (uid, np_comm_id)
        ).fetchone()
        s = _merge_user_set(dict(s_row), dict(us_row) if us_row else None)
        all_t_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.np_comm_id, t.trophy_id, t.group_id, t.grade, t.hidden, t.name, t.detail, t.target_value, t.uds_stat_id, t.icon_path,
                       COALESCE(ut.earned, 0) AS earned,
                       COALESCE(ut.earned_at, 0) AS earned_at,
                       COALESCE(ut.pinned, 0) AS pinned,
                       COALESCE(ut.progress_value, 0) AS progress_value,
                       COALESCE(ut.progress_updated_at, 0) AS progress_updated_at
                FROM trophies t
                LEFT JOIN user_trophies ut
                  ON ut.np_comm_id = t.np_comm_id AND ut.trophy_id = t.trophy_id AND ut.uid = ?
                WHERE t.np_comm_id = ?
                """,
                (uid, np_comm_id),
            ).fetchall()
        ]
        game = None
        title_media: list[dict] = []
        if s["title_id"]:
            gr = conn.execute("SELECT * FROM games WHERE title_id = ?", (s["title_id"],)).fetchone()
            game = dict(gr) if gr else None
            title_media = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM media WHERE title_id = ? AND deleted_from_nas = 0 ORDER BY captured_at DESC",
                    (s["title_id"],),
                ).fetchall()
            ]

    groups_meta = _parse_groups_json(s.get("groups_json"))
    groups_summary, base_summary = _compute_group_summary(all_t_rows, groups_meta)

    game_names = {s["title_id"]: (game["name"] if game else s["name"])} if s["title_id"] else {}
    earned_list = [t for t in all_t_rows if t["earned"]]
    matched_media_map = _correlate_trophy_media(earned_list, title_media, game_names)

    t_rows = list(all_t_rows)
    if group_id and group_id != "all":
        t_rows = [t for t in t_rows if str(t.get("group_id") or "0000") == group_id]
    if filter_mode == "earned":
        t_rows = [t for t in t_rows if t["earned"]]
    elif filter_mode == "locked":
        t_rows = [t for t in t_rows if not t["earned"]]
    elif filter_mode == "hidden":
        t_rows = [t for t in t_rows if t["hidden"]]
    elif filter_mode == "pinned":
        t_rows = [t for t in t_rows if t["pinned"] and not t["earned"]]

    if sort_mode == "grade":
        t_rows.sort(key=lambda t: (_GRADE_ORDER.get(t["grade"], 4), t["trophy_id"]))
    elif sort_mode == "earned":
        t_rows.sort(key=lambda t: (0 if t["earned"] else 1, -int(t["earned_at"] or 0), t["trophy_id"]))
    elif sort_mode == "locked_first":
        t_rows.sort(key=lambda t: (1 if t["earned"] else 0, 0 if t["pinned"] else 1, _GRADE_ORDER.get(t["grade"], 4), t["trophy_id"]))
    else:
        t_rows.sort(key=lambda t: (0 if str(t.get("group_id") or "0000") == "0000" else 1, str(t.get("group_id") or "0000"), t["trophy_id"]))

    return {
        "uid": uid,
        "set": {
            "np_comm_id": s["np_comm_id"],
            "title_id": s["title_id"] or "",
            "platform": "PS4" if str(s.get("source") or "").startswith("ps4") else "PS5",
            "name": s["name"] or s["np_comm_id"],
            "icon_url": asset_url(s["icon_path"]) or (asset_url(game["icon_path"]) if game else ""),
            "hero_url": asset_url(game["hero_path"]) if game else "",
            "game_installed": bool(game["is_installed"]) if game else False,
            "media_count": len(title_media),
            "progress_pct": int(s["progress_pct"] or 0),
            "base_progress_pct": base_summary["progress_pct"],
            "has_platinum": base_summary["has_platinum"],
            "platinum_earned": base_summary["platinum_earned"],
            "remaining_to_platinum": base_summary["remaining_to_platinum"],
            "has_dlc": len(groups_summary) > 1,
            "groups": groups_summary,
            "earned_count": int(s["earned_count"] or 0),
            "total_count": int(s["total_count"] or 0),
            "pinned_count": sum(1 for x in all_t_rows if x["pinned"] and not x["earned"]),
            "last_earned_at": int(s["last_earned_at"] or 0),
            "counts": {
                "platinum": {"earned": s["platinum_earned"], "total": s["platinum_total"]},
                "gold": {"earned": s["gold_earned"], "total": s["gold_total"]},
                "silver": {"earned": s["silver_earned"], "total": s["silver_total"]},
                "bronze": {"earned": s["bronze_earned"], "total": s["bronze_total"]},
            },
        },
        "trophies": [
            {
                "trophy_id": t["trophy_id"],
                "group_id": str(t.get("group_id") or "0000"),
                "grade": t["grade"],
                "hidden": bool(t["hidden"]),
                "name": t["name"],
                "detail": t["detail"],
                "target_value": t.get("target_value") or "",
                "progress_value": int(t.get("progress_value") or 0),
                "progress_updated_at": int(t.get("progress_updated_at") or 0),
                "icon_url": asset_url(t["icon_path"]),
                "earned": bool(t["earned"]),
                "earned_at": int(t["earned_at"] or 0),
                "pinned": bool(t.get("pinned")),
                "matched_media": matched_media_map.get(t["trophy_id"], []),
            }
            for t in t_rows
        ],
    }


_GTA6_CATEGORIES = [
    {
        "id": "vehicles",
        "accent": "pink",
        "trophy_ids": [34, 54, 53, 18],
    },
    {
        "id": "world",
        "accent": "violet",
        "trophy_ids": [41, 42, 39, 27, 19],
    },
    {
        "id": "activities",
        "accent": "coral",
        "trophy_ids": [13, 31, 15, 14, 24, 17, 29, 30, 16],
    },
    {
        "id": "economy",
        "accent": "gold",
        "trophy_ids": [52, 51, 47],
    },
]

_GTA6_CURRENCY_TIDS = {51, 52}
_GTA6_COMPENDIUM_TOTAL = 628
_GTA6_CHALLENGES_TOTAL = 80
_AUTOSAVE_PREFIX_RE = re.compile(r"^\s*[\(（]\s*(?:自动保存|自動保存|autosave|auto[\s-]*save)\s*[\)）]\s*", re.IGNORECASE)


def _clean_save_title(title: str) -> str:
    cleaned = _AUTOSAVE_PREFIX_RE.sub("", str(title or "")).strip()
    return cleaned or str(title or "").strip()


def _ascii_fold(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or "").strip())
    return s.encode("ascii", "ignore").decode("ascii").lower()


def _slugify_asset(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _ascii_fold(text)).strip("-")


def _slugify_compact(text: str) -> str:
    s = _ascii_fold(text).replace("'", "").replace("’", "").replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


_ANIMAL_EXACT_ALIASES: dict[str, str] = {
    "labrador-retriever": "labrador",
    "dog-labradorretriever": "labrador",
    "gloriana-dog": "carolina-dog",
    "dog-carolina": "carolina-dog",
    "american-flamingo": "flamingo",
    "double-crested-cormorant": "cormorant",
    "north-american-white-river-otter": "white-river-otter",
    "florida-cottonmouth": "leonida-cottonmouth",
    "permit": "permit-fish",
    "west-indian-manatee": "manatee",
}

_ANIMAL_SPECIES_FALLBACKS: tuple[tuple[str, str], ...] = (
    ("parrotfish", "parrotfish"),
    ("deer", "deer"),
    ("gull", "seagull"),
    ("cat_", "domestic-cat"),
    ("panther", "florida-panther"),
    ("fox", "american-red-fox"),
    ("hammerhead", "hammerhead-shark"),
    ("raccoon", "raccoon"),
    ("squirrel", "squirrel"),
    ("heron", "heron"),
    ("duck", "duck"),
    ("spoonbill", "spoonbill"),
    ("stingray", "stingray"),
    ("dolphin", "dolphin"),
    ("eel", "eel"),
    ("sea-turtle", "sea-turtle"),
    ("cormorant", "cormorant"),
    ("pelican", "pelican"),
    ("pit-bull", "pit-bull"),
    ("pitbull", "pit-bull"),
    ("lionfish", "lionfish"),
    ("shark", "shark"),
)


def _index_game_assets(title_id: str) -> dict[str, dict[str, str]]:
    """Index images with local artwork taking precedence over the bundled copy."""
    out: dict[str, dict[str, str]] = {
        "characters": {},
        "weapons": {},
        "vehicles": {},
        "animals": {},
        "collectibles": {},
    }
    allowed = {".webp", ".jpg", ".jpeg", ".png", ".svg"}
    # Prefer webp > png > jpg > svg
    rank = {".webp": 0, ".png": 1, ".jpg": 2, ".jpeg": 3, ".svg": 4}
    for bucket, index in out.items():
        first_token_hits: dict[str, list[str]] = {}
        for bdir in game_asset_dirs(title_id, bucket):
            if not bdir.is_dir():
                continue
            files = sorted(
                (p for p in bdir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in allowed),
                key=lambda p: (rank.get(p.suffix.lower(), 9), p.name),
            )
            for fp in files:
                url = f"/api/game-assets/{title_id}/{bucket}/{fp.name}"
                stem = fp.stem.lower()
                index.setdefault(stem, url)
                norm_stem = re.sub(r"-(192|256|320|512|1200)$", "", stem)
                index.setdefault(norm_stem, url)
                slug = _slugify_asset(norm_stem)
                index.setdefault(slug, url)
                index.setdefault(_slugify_compact(norm_stem), url)
                if bucket == "characters" and "-" in slug:
                    first = slug.split("-", 1)[0]
                    if len(first) >= 3:
                        first_token_hits.setdefault(first, []).append(url)
        if bucket == "characters":
            for first, urls in first_token_hits.items():
                if len(set(urls)) == 1:
                    index.setdefault(first, urls[0])
            if "joe-probation-officer" in index:
                index.setdefault("parole-officer", index["joe-probation-officer"])
    return out


def _resolve_weapon_image(w: dict, weps_map: dict[str, str]) -> tuple[str, str]:
    name = str(w.get("name") or "")
    akey = str(w.get("asset_key") or str(w.get("id") or "").removeprefix("weaponspec_")).lower()
    nslug = _slugify_asset(name)
    cslug = _slugify_compact(name)
    candidates = [
        nslug,
        cslug,
        cslug.replace("luxe", "lux"),
        akey,
        _slugify_asset(akey),
        re.sub(r"_default$", "", akey),
    ]
    if "binoculars" in nslug:
        candidates.append("binoculars")
    if "flashlight" in nslug:
        candidates.append("flashlight")
    if "bat" in akey and not cslug.startswith("bae-"):
        candidates.append("bat")
    for cand in candidates:
        if cand and cand in weps_map:
            return weps_map[cand], "exact"
    # Fallback to base model art for signature/gang variants (marked as representative)
    parts = [p for p in nslug.split("-") if p]
    for tail_len in (2, 1):
        if len(parts) > tail_len:
            tail = "-".join(parts[-tail_len:])
            if len(tail) >= 3 and tail in weps_map:
                return weps_map[tail], "representative"
    return "", ""


def _resolve_animal_image(a: dict, animals_map: dict[str, str]) -> tuple[str, str]:
    name = str(a.get("name") or "")
    aid = str(a.get("id") or "").removeprefix("discoverable_name_").lower()
    nslug = _slugify_asset(name)
    aslug = _slugify_asset(aid)
    for cand in (nslug, aslug, _ANIMAL_EXACT_ALIASES.get(nslug, ""), _ANIMAL_EXACT_ALIASES.get(aslug, "")):
        if cand and cand in animals_map:
            return animals_map[cand], "exact"
    haystack = f"{aid} {nslug}"
    for kw, target in _ANIMAL_SPECIES_FALLBACKS:
        if kw == "fox" and "foxhound" in haystack:
            continue
        if kw == "deer" and "killdeer" in haystack:
            continue
        if kw in haystack and target in animals_map:
            return animals_map[target], "representative"
    return "", ""


def _infer_ref_weapon_category(name: str, summary: str, detail: str) -> str:
    text = f"{name} {summary} {detail}".lower()
    if any(k in text for k in ("pistol", "revolver", "handgun", ".38", "k17", "es9", "kalinga", "nipper", "1922", "1992", "morgan", "mediator")):
        return "pistol"
    if any(k in text for k in ("smg", "submachine", "micro smg", "w-10", "pd-90", "vf5", "dw-9")):
        return "smg"
    if any(k in text for k in ("shotgun", "pump", "moreland", "hobo", "sawed-off", "bullhead")):
        return "shotgun"
    if any(k in text for k in ("sniper", "marksman", "sm-69", "tmr")):
        return "sniper"
    if any(k in text for k in ("lmg", "machine gun", "rpg", "launcher", "minigun", "m350", "lmg 6")):
        return "heavy"
    if any(k in text for k in ("rifle", "carbine", "assault", "kz-59", "556", "vf-g1", "w-22", "akulus", "laird", "fra")):
        return "rifle"
    if any(k in text for k in ("knife", "bat", "baton", "knuckles", "machete", "axe", "hammer", "crowbar", "melee", "katana", "bottle")):
        return "melee"
    if any(k in text for k in ("grenade", "molotov", "bomb", "mine", "smoke", "flare", "throwable", "c4")):
        return "throwable"
    return "other"


def _build_reference_weapons(sd: dict, weps_map: dict[str, str]) -> list[dict]:
    wiki = load_gta6_wiki()
    w_list = (wiki.get("buckets") or {}).get("weapons") or []
    if not w_list:
        return []
    save_weps = (sd.get("weapons") or []) + (sd.get("weapon_variants") or [])
    seen_norms: set[str] = set()
    seen_urls: set[str] = set()
    for w in save_weps:
        if not isinstance(w, dict):
            continue
        cn = re.sub(r"[^a-z0-9]+", "", _ascii_fold(w.get("name") or ""))
        if cn:
            seen_norms.add(cn)
            seen_norms.add(cn.replace("luxe", "lux"))
        if w.get("image_url"):
            seen_urls.add(w["image_url"])

    refs: list[dict] = []
    for ent in w_list:
        name = str(ent.get("name") or "").strip()
        slug = str(ent.get("slug") or "").strip()
        if not name or not slug:
            continue
        cn = re.sub(r"[^a-z0-9]+", "", _ascii_fold(name))
        if not cn or cn in seen_norms or cn.replace("luxe", "lux") in seen_norms:
            continue
        # Skip non-weapon consumables/gear that overlap with tools
        if slug in ("binoculars", "body-armor"):
            continue
        url, kind = _resolve_weapon_image({"name": name, "asset_key": slug, "id": slug}, weps_map)
        if not url and slug in weps_map:
            url, kind = weps_map[slug], "exact"
        # Dedupe if exact image already shown on a save-tracked weapon (e.g. spelling variant)
        if url and kind == "exact" and url in seen_urls:
            continue
        seen_norms.add(cn)
        if url and kind == "exact":
            seen_urls.add(url)
        refs.append(
            {
                "id": f"wikiref_{slug}",
                "slug": slug,
                "name": name,
                "category": _infer_ref_weapon_category(name, str(ent.get("summary") or ""), str(ent.get("detail") or "")),
                "variant": True,
                "reference_only": True,
                "discovered": False,
                "image_url": url,
                "image_kind": kind,
            }
        )
    refs.sort(key=lambda x: (0 if x.get("image_url") else 1, x["name"]))
    return refs


def _attach_save_asset_urls(sd: dict | None, assets: dict[str, dict[str, str]]) -> dict | None:
    if not isinstance(sd, dict):
        return sd
    chars_map = assets.get("characters") or {}
    weps_map = assets.get("weapons") or {}
    vehs_map = assets.get("vehicles") or {}
    animals_map = assets.get("animals") or {}
    cols_map = assets.get("collectibles") or {}
    has_pack = bool(chars_map or weps_map or vehs_map or animals_map or cols_map)
    sd["has_asset_pack"] = has_pack
    if not has_pack:
        return sd

    if chars_map:
        sd["character_avatars"] = chars_map

    veh = sd.get("vehicles")
    veh_img_by_name: dict[str, str] = {}
    if isinstance(veh, dict):
        for v in veh.get("items") or []:
            if not isinstance(v, dict):
                continue
            model = str(v.get("model") or "").lower()
            ckey = str(v.get("compendium_key") or "").lower()
            vimg = vehs_map.get(model) or vehs_map.get(ckey) or vehs_map.get(_slugify_asset(v.get("name") or "")) or ""
            v["image_url"] = vimg
            if vimg:
                if v.get("name"):
                    veh_img_by_name[str(v["name"]).lower()] = vimg
                if model:
                    veh_img_by_name[model] = vimg

    def _fav_veh_img(fv: dict) -> str:
        m = str(fv.get("model") or "").lower()
        n = str(fv.get("name") or "")
        return (
            vehs_map.get(m)
            or veh_img_by_name.get(m)
            or veh_img_by_name.get(n.lower())
            or vehs_map.get(_slugify_asset(n))
            or ""
        )

    chars = sd.get("characters")
    if isinstance(chars, dict):
        for key in ("jason", "lucia"):
            c = chars.get(key)
            if isinstance(c, dict):
                c["avatar_url"] = chars_map.get(key) or chars_map.get(f"{key}-avatar") or ""
                fw = c.get("favorite_weapon")
                if isinstance(fw, dict) and fw.get("name"):
                    url, _ = _resolve_weapon_image({"name": fw["name"]}, weps_map)
                    fw["image_url"] = url
                fv = c.get("favorite_vehicle")
                if isinstance(fv, dict) and fv.get("name"):
                    fv["image_url"] = _fav_veh_img(fv)

    favs = sd.get("favorites")
    if isinstance(favs, dict):
        fw = favs.get("weapon")
        if isinstance(fw, dict) and fw.get("name"):
            url, _ = _resolve_weapon_image({"name": fw["name"]}, weps_map)
            fw["image_url"] = url
        for vkey in ("vehicle", "land", "water", "air"):
            fv = favs.get(vkey)
            if isinstance(fv, dict) and fv.get("name"):
                fv["image_url"] = _fav_veh_img(fv)

    for w in sd.get("weapons") or []:
        if not isinstance(w, dict):
            continue
        url, kind = _resolve_weapon_image(w, weps_map)
        w["image_url"] = url
        if kind:
            w["image_kind"] = kind

    for w in sd.get("weapon_variants") or []:
        if isinstance(w, dict):
            url, kind = _resolve_weapon_image(w, weps_map)
            w["image_url"] = url
            if kind:
                w["image_kind"] = kind

    sd["weapon_reference_variants"] = _build_reference_weapons(sd, weps_map)

    ani = sd.get("animals")
    if isinstance(ani, dict) and animals_map:
        for a in ani.get("items") or []:
            if not isinstance(a, dict):
                continue
            aid_l = str(a.get("id") or "").lower()
            if "group_deer_" in aid_l and a.get("category") == "aquatic":
                a["category"] = "mammals"
            elif "killdeer" in aid_l and a.get("category") == "mammals":
                a["category"] = "birds"
            url, kind = _resolve_animal_image(a, animals_map)
            a["image_url"] = url
            if kind:
                a["image_kind"] = kind

    cols = sd.get("collectibles")
    if isinstance(cols, dict) and cols_map:
        for c in cols.get("categories") or []:
            if not isinstance(c, dict):
                continue
            c["image_url"] = cols_map.get(_slugify_asset(c.get("category") or "")) or ""
    return sd


def query_game_progress(title_id: str, uid: int) -> dict | None:
    """Build structured read-only game progress view (GTA VI curated + universal PS5 UDS)."""
    game = query_single_game(title_id, uid)
    if not game:
        return None

    np_id = game.get("trophy_set_id") or ""
    with db_session() as conn:
        prog_row = conn.execute(
            "SELECT * FROM user_game_progress WHERE uid = ? AND title_id = ?",
            (uid, title_id),
        ).fetchone()
        prog = dict(prog_row) if prog_row else None
        if not np_id and prog and prog.get("np_comm_id"):
            np_id = str(prog["np_comm_id"])

        save_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM user_game_saves WHERE uid = ? AND title_id = ? ORDER BY kind ASC, saved_at DESC, is_autosave DESC, slot_index DESC",
                (uid, title_id),
            ).fetchall()
        ]

        t_rows: list[dict] = []
        if np_id:
            t_rows = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT t.np_comm_id, t.trophy_id, t.group_id, t.grade, t.hidden, t.name, t.detail,
                           t.target_value, t.uds_stat_id, t.icon_path,
                           COALESCE(ut.earned, 0) AS earned,
                           COALESCE(ut.earned_at, 0) AS earned_at,
                           COALESCE(ut.pinned, 0) AS pinned,
                           COALESCE(ut.progress_value, 0) AS progress_value,
                           COALESCE(ut.progress_updated_at, 0) AS progress_updated_at
                    FROM trophies t
                    LEFT JOIN user_trophies ut
                      ON ut.np_comm_id = t.np_comm_id AND ut.trophy_id = t.trophy_id AND ut.uid = ?
                    WHERE t.np_comm_id = ?
                    ORDER BY t.trophy_id ASC
                    """,
                    (uid, np_id),
                ).fetchall()
            ]

    is_gta6 = title_id == "PPSA38500" or np_id == "NPWR21085_00"
    main_stats_raw: dict = {}
    uds_stats_raw: dict = {}
    if prog:
        try:
            main_stats_raw = json.loads(prog.get("main_stats_json") or "{}")
        except json.JSONDecodeError:
            main_stats_raw = {}
        try:
            uds_stats_raw = json.loads(prog.get("uds_stats_json") or "{}")
        except json.JSONDecodeError:
            uds_stats_raw = {}

    def _main_stat(name: str, fallback_uds_id: str = "") -> tuple[float | None, int]:
        ent = main_stats_raw.get(name)
        if isinstance(ent, dict) and ent.get("value") is not None:
            return float(ent["value"]), int(ent.get("updated_at") or 0)
        if fallback_uds_id and isinstance(uds_stats_raw.get(fallback_uds_id), dict):
            u = uds_stats_raw[fallback_uds_id]
            if u.get("value") is not None:
                return float(u["value"]), int(u.get("updated_at") or 0)
        return None, 0

    # Category lookup for GTA VI
    cat_by_tid: dict[int, str] = {}
    if is_gta6:
        for c in _GTA6_CATEGORIES:
            for tid in c["trophy_ids"]:
                cat_by_tid[tid] = c["id"]

    # Build trackers list
    trackers: list[dict] = []
    all_trophies: list[dict] = []
    for t in t_rows:
        tid = int(t["trophy_id"])
        target_str = str(t.get("target_value") or "").strip()
        target_num = int(target_str) if target_str.isdigit() else 0
        sid = str(t.get("uds_stat_id") or "").strip()
        cur = int(t.get("progress_value") or 0)
        pts = int(t.get("progress_updated_at") or 0)

        # Fallback live resolve from uds_stats_raw if user_trophies hasn't been backfilled yet
        if cur == 0 and sid and isinstance(uds_stats_raw.get(sid), dict):
            sv = uds_stats_raw[sid].get("value")
            if isinstance(sv, (int, float)):
                cur = int(sv)
                pts = int(uds_stats_raw[sid].get("updated_at") or 0)

        earned = bool(t["earned"])
        if earned and target_num > 0 and cur < target_num:
            cur = target_num

        item_dict = {
            "trophy_id": tid,
            "name": t["name"] or f"Trophy #{tid}",
            "detail": t["detail"] or "",
            "grade": t["grade"],
            "hidden": bool(t["hidden"]),
            "icon_url": asset_url(t["icon_path"]),
            "earned": earned,
            "earned_at": int(t["earned_at"] or 0),
            "pinned": bool(t.get("pinned")),
            "uds_stat_id": sid,
            "target": target_num,
            "current": cur,
            "updated_at": pts,
            "unit": "$" if (is_gta6 and tid in _GTA6_CURRENCY_TIDS) else "",
            "category": cat_by_tid.get(tid, "other") if is_gta6 else "progress",
        }
        all_trophies.append(item_dict)

        include_tracker = target_num > 0 or (is_gta6 and tid in cat_by_tid)
        if include_tracker:
            eff_target = target_num if target_num > 0 else 1
            eff_cur = min(cur, eff_target) if target_num > 0 else (1 if earned else 0)
            pct = round((eff_cur / eff_target) * 100.0, 1) if eff_target > 0 else (100.0 if earned else 0.0)
            trackers.append(
                {
                    **item_dict,
                    "target": eff_target,
                    "current": cur if target_num > 0 else (1 if earned else 0),
                    "pct": min(100.0, pct),
                    "status": "done" if (earned or (target_num > 0 and cur >= target_num)) else ("active" if cur > 0 else "locked"),
                    "is_milestone": target_num == 0,
                }
            )

    # Overview metrics
    story_pct, story_ts = _main_stat("EventMainStat1", "176" if is_gta6 else "")
    game_assets = _index_game_assets(title_id) if is_gta6 else {"characters": {}, "weapons": {}, "vehicles": {}}

    def _parse_decoded(raw_json: str | None) -> dict | None:
        if not raw_json:
            return None
        try:
            obj = json.loads(raw_json)
            return _attach_save_asset_urls(obj, game_assets) if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None

    story_saves = [
        {
            "id": f"{s['slot_name']}_{int(s['saved_at'] or 0)}",
            "slot_name": s["slot_name"],
            "slot_index": int(s["slot_index"] or 0),
            "kind": int(s["kind"] or 1),
            "title": _clean_save_title(s["title"] or ""),
            "completion_pct": round(float(s["completion_pct"] or 0), 2),
            "saved_at": int(s["saved_at"] or 0),
            "is_autosave": bool(s["is_autosave"]),
            "save_detail": _parse_decoded(s.get("decoded_json")),
        }
        for s in save_rows
        if int(s.get("kind") or 0) == 1
    ]
    story_saves.sort(key=lambda x: (-x["saved_at"], -int(x["is_autosave"]), -x["slot_index"]))
    latest_save = story_saves[0] if story_saves else None
    if story_pct is None and latest_save:
        story_pct = latest_save["completion_pct"]

    compendium = None
    challenges = None
    overall_completion_pct = None
    if is_gta6:
        latest_sd = (latest_save or {}).get("save_detail") if isinstance(latest_save, dict) else None
        latest_ts = int((latest_save or {}).get("saved_at") or 0)

        if isinstance(latest_sd, dict):
            comp_sum = latest_sd.get("compendium_summary")
            if isinstance(comp_sum, dict) and comp_sum.get("total"):
                compendium = {
                    "discovered": int(comp_sum.get("discovered") or 0),
                    "total": int(comp_sum.get("total") or 0),
                    "pct": round(float(comp_sum.get("pct") or 0.0), 1),
                    "updated_at": latest_ts,
                    "source": "save",
                }
            else:
                # Backward-compatible roll-up for schema_ver < 5 cached saves
                weps = latest_sd.get("weapons") or []
                wvars = latest_sd.get("weapon_variants") or []
                vehs = latest_sd.get("vehicles") or {}
                anis = latest_sd.get("animals") or {}
                c_disc = (
                    sum(1 for w in weps if isinstance(w, dict) and w.get("discovered"))
                    + sum(1 for v in wvars if isinstance(v, dict) and v.get("discovered"))
                    + int(vehs.get("discovered_total") or 0)
                    + int(anis.get("discovered_total") or 0)
                )
                c_tot = (
                    len(weps)
                    + len(wvars)
                    + int(vehs.get("compendium_total") or 0)
                    + int(anis.get("catalog_total") or len(anis.get("items") or []))
                )
                if c_tot > 0:
                    compendium = {
                        "discovered": c_disc,
                        "total": c_tot,
                        "pct": round((c_disc / c_tot) * 100.0, 1),
                        "updated_at": latest_ts,
                        "source": "save",
                    }

            ch_save = latest_sd.get("challenges")
            if isinstance(ch_save, dict) and int(ch_save.get("total") or 0) > 0:
                challenges = {
                    "completed": int(ch_save.get("completed") or 0),
                    "total": int(ch_save.get("total") or 0),
                    "pct": round(float(ch_save.get("pct") or 0.0), 1),
                    "categories": ch_save.get("categories") or [],
                    "cheats_unlocked": int(ch_save.get("cheats_unlocked") or 0),
                    "cheats_total": int(ch_save.get("cheats_total") or 0),
                    "updated_at": latest_ts,
                    "source": "save",
                }

            comp_info = latest_sd.get("completion")
            if isinstance(comp_info, dict) and comp_info.get("overall_pct") is not None:
                overall_completion_pct = round(float(comp_info["overall_pct"]), 2)

        if compendium is None:
            c_pct, c_ts = _main_stat("EventMainStat2", "177")
            if c_pct is not None:
                compendium = {
                    "discovered": int(round((c_pct / 100.0) * _GTA6_COMPENDIUM_TOTAL)),
                    "total": _GTA6_COMPENDIUM_TOTAL,
                    "pct": round(c_pct, 2),
                    "updated_at": c_ts,
                    "source": "uds",
                }
        if challenges is None:
            ch_pct, ch_ts = _main_stat("EventMainStat4", "179")
            if ch_pct is not None:
                challenges = {
                    "completed": int(round((ch_pct / 100.0) * _GTA6_CHALLENGES_TOTAL)),
                    "total": _GTA6_CHALLENGES_TOTAL,
                    "pct": round(ch_pct, 2),
                    "updated_at": ch_ts,
                    "source": "uds",
                }

    # Smart default ordering: in-progress (closest to done first) -> done (recent first) -> locked
    _status_rank = {"active": 0, "done": 1, "locked": 2}
    trackers.sort(
        key=lambda x: (
            _status_rank.get(x["status"], 3),
            -x["pct"] if x["status"] == "active" else 0.0,
            -int(x["earned_at"] or 0) if x["status"] == "done" else -int(x["updated_at"] or 0),
            x["trophy_id"],
        )
    )

    # Categories roll-up (no 1-item orphan pillars)
    categories: list[dict] = []
    if is_gta6:
        for cfg in _GTA6_CATEGORIES:
            cid = cfg["id"]
            c_items = [x for x in trackers if x["category"] == cid]
            if not c_items:
                continue
            done_c = sum(1 for x in c_items if x["status"] == "done")
            active_c = sum(1 for x in c_items if x["status"] == "active")
            categories.append(
                {
                    "id": cid,
                    "accent": cfg["accent"],
                    "tracker_count": len(c_items),
                    "done_count": done_c,
                    "active_count": active_c,
                }
            )
    else:
        if trackers:
            done_c = sum(1 for x in trackers if x["status"] == "done")
            active_c = sum(1 for x in trackers if x["status"] == "active")
            categories.append(
                {
                    "id": "progress",
                    "accent": "blue",
                    "tracker_count": len(trackers),
                    "done_count": done_c,
                    "active_count": active_c,
                }
            )

    next_up = [x for x in trackers if x["status"] == "active"][:4]

    main_stats_list = [
        {"name": k, "value": round(float(v.get("value") or 0), 2), "updated_at": int(v.get("updated_at") or 0)}
        for k, v in sorted(main_stats_raw.items())
        if isinstance(v, dict)
    ]

    return {
        "uid": uid,
        "profile": "gta6" if is_gta6 else "generic",
        "game": game,
        "overview": {
            "story_pct": round(story_pct, 2) if story_pct is not None else None,
            "overall_completion_pct": overall_completion_pct,
            "story_updated_at": story_ts,
            "compendium": compendium,
            "challenges": challenges,
            "trophies": game.get("trophies"),
        },
        "main_stats": main_stats_list,
        "categories": categories,
        "trackers": trackers,
        "next_up": next_up,
        "latest_save": latest_save,
        "saves": story_saves,
        "trophies": all_trophies,
        "data_sources": {
            "uds_synced_at": int((prog or {}).get("updated_at") or 0),
            "saves_synced_at": max((int(s.get("updated_at") or 0) for s in save_rows), default=0),
        },
    }


def query_media_list(
    kind: str = "all",
    title_id: str = "",
    favorited: int | None = None,
    archived: int | None = None,
    search_q: str = "",
    sort_mode: str = "newest",
    limit: int = 0,
    offset: int = 0,
) -> dict:
    clauses = ["deleted_from_nas = 0"]
    params: list = []
    if kind != "all":
        clauses.append("kind = ?")
        params.append(kind)
    if title_id:
        clauses.append("title_id = ?")
        params.append(title_id)
    if favorited in (0, 1):
        clauses.append("favorited = ?")
        params.append(favorited)
    if archived in (0, 1):
        clauses.append("archived = ?")
        params.append(archived)

    if sort_mode == "oldest":
        order = "captured_at ASC, created_at ASC, id ASC"
    elif sort_mode == "size":
        order = "COALESCE(NULLIF(local_size, 0), ps5_size) DESC, captured_at DESC"
    else:
        order = "captured_at DESC, created_at DESC, id DESC"
    where_sql = " AND ".join(clauses)

    with db_session() as conn:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM media WHERE {where_sql} ORDER BY {order}", params).fetchall()]
        game_rows = conn.execute("SELECT title_id, name, icon_path, trophy_set_id FROM games").fetchall()
        tset_by_id = {
            r["np_comm_id"]: dict(r)
            for r in conn.execute("SELECT np_comm_id, title_id, icon_path FROM trophy_sets").fetchall()
        }
        tset_by_tid = {s["title_id"]: s for s in tset_by_id.values() if s["title_id"]}
        title_counts = conn.execute(
            "SELECT title_id, COUNT(*) AS c FROM media WHERE deleted_from_nas = 0 AND title_id != '' GROUP BY title_id ORDER BY c DESC"
        ).fetchall()

    game_names = {r["title_id"]: r["name"] or r["title_id"] for r in game_rows}
    game_icons = {}
    for r in game_rows:
        tset = tset_by_id.get(r["trophy_set_id"]) or tset_by_tid.get(r["title_id"])
        icon_rel = r["icon_path"] or (tset["icon_path"] if tset else "")
        game_icons[r["title_id"]] = asset_url(icon_rel)

    all_serialized = [serialize_media(r, game_names) for r in rows]
    q_norm = search_q.strip().lower()
    if q_norm:
        all_serialized = [
            it
            for it in all_serialized
            if q_norm in it["filename"].lower()
            or q_norm in it["game_name"].lower()
            or q_norm in it["title_id"].lower()
        ]

    total = len(all_serialized)
    if limit > 0:
        sliced = all_serialized[offset : offset + limit]
    else:
        sliced = all_serialized

    games_filter = [
        {
            "title_id": r["title_id"],
            "name": game_names.get(r["title_id"], r["title_id"]),
            "icon_url": game_icons.get(r["title_id"], ""),
            "count": int(r["c"]),
        }
        for r in title_counts
    ]
    return {
        "items": sliced,
        "games": games_filter,
        "total": total,
        "has_more": limit > 0 and (offset + len(sliced)) < total,
    }


def cleanup_candidates(conn, kind: str, older_than_days: int) -> tuple[list[dict], int]:
    """Return (verified_full_candidates, excluded_lite_count) so Lite compressed copies never trigger PS5 deletion."""
    clauses = ["ps5_exists = 1", "archived = 1", "deleted_from_nas = 0", "local_path IS NOT NULL", "local_path != ''"]
    params: list = []
    if kind != "all":
        clauses.append("kind = ?")
        params.append(kind)
    if older_than_days > 0:
        cutoff = int(time.time()) - older_than_days * 86400
        clauses.append("captured_at <= ?")
        params.append(cutoff)
    rows = conn.execute(f"SELECT * FROM media WHERE {' AND '.join(clauses)} ORDER BY captured_at ASC", params).fetchall()
    verified: list[dict] = []
    excluded_lite = 0
    for r in rows:
        local_fp = DATA_DIR / r["local_path"]
        if not local_fp.is_file() or local_fp.stat().st_size <= 0:
            continue
        if (r["archive_quality"] or "full") != "full":
            excluded_lite += 1
            continue
        verified.append(dict(r))
    return verified, excluded_lite
