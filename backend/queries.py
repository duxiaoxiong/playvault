"""Normalized SQLite read/correlation queries for PlayVault API routes."""

from __future__ import annotations

import json
import time
from typing import Iterable

from .config import DATA_DIR
from .db import db_session
from .parsers.trophy_level import compute_trophy_level, game_progress_pct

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
) -> dict:
    icon_rel = row["icon_path"] or (trophy_row["icon_path"] if trophy_row else "")
    ug = user_game or {}
    playtime_sec = int(ug["playtime_seconds"] if user_game is not None else (row.get("playtime_seconds") or 0))
    last_played = int(ug["last_played_at"] if user_game is not None else (row.get("last_played_at") or 0))
    launches = int(ug["helper_launches"] if user_game is not None else (row.get("helper_launches") or 0))
    pinned = bool(ug["pinned"] if user_game is not None else row.get("pinned"))
    return {
        "title_id": row["title_id"],
        "name": row["name"] or row["title_id"],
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
        "trophy_set_id": row["trophy_set_id"] or (trophy_row["np_comm_id"] if trophy_row else ""),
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
        items.append(_serialize_game(g, ug_map.get(tid), tset, stats_by_tid.get(tid), media_by_tid.get(tid, []), is_dup))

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

        games_rows = conn.execute("SELECT title_id, name, icon_path, hero_path FROM games").fetchall()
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
    return {
        "uid": uid,
        "level": level_info,
        "totals": totals,
        "recent": recent_pool[: max(1, min(60, recent_limit))],
        "pinned_targets": pinned_pool,
        "sets": out_sets,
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
                SELECT t.np_comm_id, t.trophy_id, t.group_id, t.grade, t.hidden, t.name, t.detail, t.target_value, t.icon_path,
                       COALESCE(ut.earned, 0) AS earned,
                       COALESCE(ut.earned_at, 0) AS earned_at,
                       COALESCE(ut.pinned, 0) AS pinned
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
                "icon_url": asset_url(t["icon_path"]),
                "earned": bool(t["earned"]),
                "earned_at": int(t["earned_at"] or 0),
                "pinned": bool(t.get("pinned")),
                "matched_media": matched_media_map.get(t["trophy_id"], []),
            }
            for t in t_rows
        ],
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
