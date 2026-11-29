"""FastAPI application and HTTP endpoints for PlayVault."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import threading
import time
from contextlib import asynccontextmanager
from hmac import compare_digest
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (
    ADMIN_PIN,
    APP_NAME,
    APP_VERSION,
    ASSETS_DIR,
    DATA_DIR,
    DB_PATH,
    FRONTEND_DIR,
    SCREENSHOTS_DIR,
    STORAGE_PROFILES,
    THUMBS_DIR,
    VIDEOS_DIR,
    ensure_directories,
)
from .db import db_session, get_settings, init_db, set_setting
from .media import enforce_video_cache_limit
from .parsers.trophy_level import compute_trophy_level
from .providers import ProviderError, create_provider, get_connection_config
from .sync import (
    background_loop,
    fetch_video_on_demand,
    get_live_state,
    probe_console,
    run_sync,
)

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_GRADE_ORDER = {"platinum": 0, "gold": 1, "silver": 2, "bronze": 3, "unknown": 4}


class PinVerifyReq(BaseModel):
    pin: str


class FavoriteReq(BaseModel):
    favorited: bool


class ConnectionReq(BaseModel):
    provider: Literal["ftp", "ps5upload"] = "ftp"
    console_addr: str = ""
    ftp_port: int = 2121
    ftp_user: str = "anonymous"
    ftp_pass: str | None = None
    engine_url: str = ""


class ProfileSelectReq(BaseModel):
    uid: int


class ProfileRenameReq(BaseModel):
    uid: int
    username: str


class SettingsReq(BaseModel):
    storage_profile: Literal["lite", "balanced", "archive"] | None = None
    video_cache_limit_mb: int | None = None
    sync_interval_sec: int | None = None
    preferred_lang: str | None = None
    ui_lang: Literal["auto", "zh", "en"] | None = None
    ui_theme: Literal["ps-blue", "ps5-white", "cosmic-red", "galactic-purple", "emerald-cyber", "amber-gold", "graphite-oled"] | None = None


class CleanupReq(BaseModel):
    confirm: bool = False
    kind: Literal["all", "screenshot", "video"] = "all"
    older_than_days: int = 0


def require_admin(request: Request) -> None:
    """Enforce optional ADMIN_PIN header check on mutating/control endpoints."""
    if not ADMIN_PIN:
        return
    pin = (request.headers.get("X-Admin-Pin") or "").strip()
    if not compare_digest(pin, ADMIN_PIN):
        raise HTTPException(401, "需要管理员口令")


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _asset_url(rel_path: str | None) -> str:
    return f"/api/assets/{rel_path}" if rel_path else ""


def _serialize_game(row: dict, trophy_row: dict | None, media_stats: dict | None, recent_media: list[dict]) -> dict:
    icon_rel = row["icon_path"] or (trophy_row["icon_path"] if trophy_row else "")
    return {
        "title_id": row["title_id"],
        "name": row["name"] or row["title_id"],
        "platform": row["platform"],
        "is_installed": bool(row["is_installed"]),
        "playtime_seconds": int(row["playtime_seconds"] or 0),
        "last_played_at": int(row["last_played_at"] or 0),
        "launches": int(row["helper_launches"] or 0),
        "content_version": row["content_version"] or "",
        "icon_url": _asset_url(icon_rel),
        "hero_url": _asset_url(row["hero_path"]),
        "trophy_set_id": row["trophy_set_id"] or (trophy_row["np_comm_id"] if trophy_row else ""),
        "trophies": (
            {
                "np_comm_id": trophy_row["np_comm_id"],
                "progress_pct": trophy_row["progress_pct"],
                "earned_count": trophy_row["earned_count"],
                "total_count": trophy_row["total_count"],
                "platinum": {"earned": trophy_row["platinum_earned"], "total": trophy_row["platinum_total"]},
                "gold": {"earned": trophy_row["gold_earned"], "total": trophy_row["gold_total"]},
                "silver": {"earned": trophy_row["silver_earned"], "total": trophy_row["silver_total"]},
                "bronze": {"earned": trophy_row["bronze_earned"], "total": trophy_row["bronze_total"]},
            }
            if trophy_row
            else None
        ),
        "media_count": (media_stats or {}).get("total", 0),
        "screenshot_count": (media_stats or {}).get("screenshots", 0),
        "video_count": (media_stats or {}).get("videos", 0),
        "recent_media": recent_media,
    }


def _serialize_media(row: dict, game_names: dict[str, str]) -> dict:
    tid = row["title_id"] or ""
    has_local = bool(row["local_path"]) and (DATA_DIR / row["local_path"]).exists()
    has_thumb = bool(row["thumb_path"]) and (DATA_DIR / row["thumb_path"]).exists()
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title_id": tid,
        "game_name": game_names.get(tid) or tid or "未关联游戏",
        "filename": row["filename"],
        "ps5_path": row["ps5_path"],
        "ps5_exists": bool(row["ps5_exists"]),
        "ps5_size": int(row["ps5_size"] or 0),
        "captured_at": int(row["captured_at"] or 0),
        "local_size": int(row["local_size"] or 0),
        "width": int(row["width"] or 0),
        "height": int(row["height"] or 0),
        "duration_sec": float(row["duration_sec"] or 0),
        "favorited": bool(row["favorited"]),
        "archived": bool(row["archived"]) and has_local,
        "has_thumb": has_thumb,
        "thumb_url": f"/api/media/{row['id']}/thumb" if has_thumb else "",
        "file_url": f"/api/media/{row['id']}/file",
        "download_url": f"/api/media/{row['id']}/download",
    }


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_directories()
    init_db()
    stop_event = threading.Event()
    worker = threading.Thread(target=background_loop, args=(stop_event,), daemon=True, name="playvault-sync")
    worker.start()
    try:
        yield
    finally:
        stop_event.set()
        worker.join(timeout=3.0)


def _compute_frontend_rev(frontend_dir: Path) -> str:
    """Compute a short deterministic hash of frontend assets for cache-busting."""
    h = hashlib.sha256()
    if frontend_dir.is_dir():
        for p in sorted(frontend_dir.rglob("*")):
            if p.is_file():
                st = p.stat()
                rel = p.relative_to(frontend_dir).as_posix()
                h.update(f"{rel}:{st.st_size}:{st.st_mtime_ns}\n".encode())
    return f"{APP_VERSION}-{h.hexdigest()[:8]}"


FRONTEND_REV = _compute_frontend_rev(FRONTEND_DIR)
FRONTEND_MOUNT = f"/v/{FRONTEND_REV}"


app = FastAPI(title="PlayVault", version=APP_VERSION, lifespan=lifespan)


@app.middleware("http")
async def _cache_headers_middleware(request: Request, call_next):
    resp = await call_next(request)
    path = request.url.path
    if path.startswith(FRONTEND_MOUNT + "/"):
        resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    elif not path.startswith("/api/") and (
        path in ("/", "/index.html", "/manifest.webmanifest", "/icon.svg")
        or path.endswith((".html", ".js", ".css"))
    ):
        resp.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
    return resp


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "app": APP_NAME, "version": APP_VERSION}


@app.post("/api/auth/verify")
def verify_pin(body: PinVerifyReq) -> dict:
    if not ADMIN_PIN:
        return {"ok": True, "auth_required": False}
    if not compare_digest(body.pin.strip(), ADMIN_PIN):
        raise HTTPException(401, "口令错误")
    return {"ok": True, "auth_required": True}


@app.get("/api/connection")
def get_connection() -> dict:
    cfg = get_connection_config()
    cli = create_provider()
    try:
        caps = cli.capabilities()
    finally:
        cli.close()
    return {
        "configured": cfg["configured"],
        "provider": cfg["provider"],
        "console_addr": cfg["console_addr"],
        "ftp_port": cfg["ftp_port"],
        "ftp_user": cfg["ftp_user"],
        "has_ftp_pass": bool(cfg["ftp_pass"]),
        "engine_url": cfg["engine_url"],
        "capabilities": caps,
    }


@app.put("/api/connection")
def update_connection(body: ConnectionReq, request: Request) -> dict:
    require_admin(request)
    addr = body.console_addr.strip()
    if not addr:
        raise HTTPException(400, "请输入 PS5 IP 地址")
    if body.provider == "ps5upload" and not body.engine_url.strip():
        raise HTTPException(400, "PS5Upload 模式需要填写引擎地址")

    set_setting("provider", body.provider)
    set_setting("console_addr", addr)
    set_setting("ftp_port", max(1, min(65535, int(body.ftp_port or 2121))))
    set_setting("ftp_user", body.ftp_user.strip() or "anonymous")
    if body.ftp_pass is not None:
        set_setting("ftp_pass", body.ftp_pass)
    if body.engine_url.strip() or body.provider == "ftp":
        set_setting("engine_url", body.engine_url.strip().rstrip("/"))

    threading.Thread(target=lambda: (probe_console(), run_sync(trigger="manual")), daemon=True).start()
    return get_connection()


@app.post("/api/connection/test")
def test_connection(body: ConnectionReq, request: Request) -> dict:
    if get_connection_config()["configured"]:
        require_admin(request)
    override = {
        "provider": body.provider,
        "console_addr": body.console_addr.strip(),
        "ftp_port": body.ftp_port,
        "ftp_user": body.ftp_user.strip() or "anonymous",
        "ftp_pass": body.ftp_pass if body.ftp_pass is not None else None,
        "engine_url": body.engine_url.strip().rstrip("/"),
    }
    cli = create_provider(override)
    try:
        return cli.test_connection()
    finally:
        cli.close()


@app.get("/api/status")
def status() -> dict:
    live = get_live_state()
    cfg = get_connection_config()
    settings = get_settings()
    cli = create_provider()
    try:
        caps = cli.capabilities()
    finally:
        cli.close()

    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT * FROM profile ORDER BY updated_at DESC").fetchall()]
        last_run = conn.execute(
            "SELECT id, started_at, finished_at, trigger, status, summary_json, error FROM sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        game_rows = conn.execute("SELECT title_id, name, playtime_seconds, is_installed FROM games WHERE is_game = 1").fetchall()
        sets = conn.execute("SELECT * FROM trophy_sets").fetchall()
        media_counts = conn.execute("SELECT kind, COUNT(*) AS c FROM media GROUP BY kind").fetchall()

    active_uid_str = settings.get("active_uid", "").strip()
    active_prof = None
    if active_uid_str.isdigit():
        uid_int = int(active_uid_str)
        active_prof = next((p for p in prof_rows if int(p["uid"]) == uid_int), None)
    if active_prof is None and prof_rows:
        active_prof = prof_rows[0]

    names = {r["title_id"]: r["name"] for r in game_rows}
    total_playtime = sum(int(r["playtime_seconds"] or 0) for r in game_rows)
    installed_count = sum(1 for r in game_rows if r["is_installed"])

    grades = {"platinum": 0, "gold": 0, "silver": 0, "bronze": 0, "total_earned": 0, "total_possible": 0}
    for s in sets:
        grades["platinum"] += int(s["platinum_earned"] or 0)
        grades["gold"] += int(s["gold_earned"] or 0)
        grades["silver"] += int(s["silver_earned"] or 0)
        grades["bronze"] += int(s["bronze_earned"] or 0)
        grades["total_earned"] += int(s["earned_count"] or 0)
        grades["total_possible"] += int(s["total_count"] or 0)

    level_info = compute_trophy_level(
        grades["bronze"], grades["silver"], grades["gold"], grades["platinum"]
    )
    media_map = {r["kind"]: int(r["c"]) for r in media_counts}
    cur_tid = live["current_title"]

    return {
        "configured": cfg["configured"],
        "auth_required": bool(ADMIN_PIN),
        "ui_theme": settings.get("ui_theme", "ps-blue"),
        "capabilities": caps,
        "online": live["online"],
        "syncing": live["syncing"],
        "current_title": cur_tid,
        "current_game_name": names.get(cur_tid, cur_tid) if cur_tid else "",
        "last_probe_at": live["last_probe_at"],
        "last_sync_at": (int(last_run["finished_at"]) if last_run and last_run["finished_at"] else live["last_sync_at"]),
        "last_sync": dict(last_run) if last_run else None,
        "last_error": live["last_error"],
        "profile": (
            {
                "uid": active_prof["uid"],
                "uid_hex": active_prof["uid_hex"],
                "username": active_prof["username"],
                "avatar_url": _asset_url(active_prof["avatar_path"]),
            }
            if active_prof
            else {"uid": None, "uid_hex": "", "username": "Player", "avatar_url": ""}
        ),
        "profiles": [
            {
                "uid": p["uid"],
                "uid_hex": p["uid_hex"],
                "username": p["username"],
                "avatar_url": _asset_url(p["avatar_path"]),
            }
            for p in prof_rows
        ],
        "trophy_level": level_info,
        "totals": {
            "games": len(game_rows),
            "installed_games": installed_count,
            "playtime_seconds": total_playtime,
            "trophies": grades,
            "screenshots": media_map.get("screenshot", 0),
            "videos": media_map.get("video", 0),
        },
    }


@app.post("/api/profile/select")
def select_profile(body: ProfileSelectReq, request: Request) -> dict:
    require_admin(request)
    with db_session() as conn:
        row = conn.execute("SELECT uid FROM profile WHERE uid = ?", (body.uid,)).fetchone()
    if not row:
        raise HTTPException(404, "用户不存在")
    set_setting("active_uid", str(body.uid))
    threading.Thread(target=run_sync, kwargs={"trigger": "manual"}, daemon=True).start()
    return {"ok": True, "uid": body.uid}


@app.post("/api/profile/rename")
def rename_profile(body: ProfileRenameReq, request: Request) -> dict:
    require_admin(request)
    name = body.username.strip()
    if not name:
        raise HTTPException(400, "用户名不能为空")
    with db_session(write=True) as conn:
        res = conn.execute("UPDATE profile SET username = ? WHERE uid = ?", (name[:48], body.uid))
        if res.rowcount == 0:
            raise HTTPException(404, "用户不存在")
    return {"ok": True, "uid": body.uid, "username": name[:48]}


@app.post("/api/sync")
def trigger_sync(request: Request) -> dict:
    require_admin(request)
    if not get_connection_config()["configured"]:
        raise HTTPException(400, "请先配置 PS5 主机连接")
    live = get_live_state()
    if live["syncing"]:
        return {"started": False, "reason": "sync_already_running"}
    threading.Thread(target=run_sync, kwargs={"trigger": "manual"}, daemon=True).start()
    return {"started": True}


@app.get("/api/games")
def list_games() -> dict:
    with db_session() as conn:
        games = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM games WHERE is_game = 1 ORDER BY is_installed DESC, last_played_at DESC, playtime_seconds DESC"
            ).fetchall()
        ]
        tsets = {r["np_comm_id"]: dict(r) for r in conn.execute("SELECT * FROM trophy_sets").fetchall()}
        tsets_by_tid = {s["title_id"]: s for s in tsets.values() if s["title_id"]}
        tsets_by_name = {str(s["name"]).strip().lower(): s for s in tsets.values() if s["name"]}
        media_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media WHERE deleted_from_nas = 0 ORDER BY captured_at DESC"
            ).fetchall()
        ]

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
            bucket.append(_serialize_media(m, names))

    items = []
    for g in games:
        tid = g["title_id"]
        tset = tsets.get(g["trophy_set_id"]) or tsets_by_tid.get(tid) or tsets_by_name.get(str(g["name"]).strip().lower())
        items.append(_serialize_game(g, tset, stats_by_tid.get(tid), media_by_tid.get(tid, [])))

    return {
        "games": items,
        "installed_count": sum(1 for g in games if g["is_installed"]),
        "total_playtime_seconds": sum(int(g["playtime_seconds"] or 0) for g in games),
    }


@app.get("/api/games/{title_id}")
def get_game(title_id: str) -> dict:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM games WHERE title_id = ?", (title_id,)).fetchone()
        if not row:
            raise HTTPException(404, "game not found")
        g = dict(row)
        tset = None
        if g["trophy_set_id"]:
            tr = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (g["trophy_set_id"],)).fetchone()
            tset = dict(tr) if tr else None
        if not tset:
            tr = conn.execute("SELECT * FROM trophy_sets WHERE title_id = ?", (title_id,)).fetchone()
            tset = dict(tr) if tr else None
        media_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media WHERE title_id = ? AND deleted_from_nas = 0 ORDER BY captured_at DESC",
                (title_id,),
            ).fetchall()
        ]
    names = {title_id: g["name"] or title_id}
    recent = [_serialize_media(m, names) for m in media_rows[:8]]
    stats = {
        "total": len(media_rows),
        "screenshots": sum(1 for m in media_rows if m["kind"] == "screenshot"),
        "videos": sum(1 for m in media_rows if m["kind"] == "video"),
    }
    return _serialize_game(g, tset, stats, recent)


@app.post("/api/games/{title_id}/launch")
def launch_game(title_id: str, request: Request) -> dict:
    require_admin(request)
    with db_session() as conn:
        row = conn.execute("SELECT title_id, name, is_installed FROM games WHERE title_id = ?", (title_id,)).fetchone()
    if not row:
        raise HTTPException(404, "游戏不存在")
    if not row["is_installed"]:
        raise HTTPException(400, "该游戏未安装在主机上，无法启动")

    cli = create_provider()
    try:
        if not cli.capabilities().get("launch"):
            raise HTTPException(400, "当前为纯 FTP 模式，不支持远程启动游戏")
        if not cli.probe_online():
            raise HTTPException(503, "PS5 当前离线或未加载 helper")
        res = cli.launch_app(title_id)
        return {"ok": True, "title_id": title_id, "result": res}
    except ProviderError as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        cli.close()


@app.get("/api/trophies")
def list_trophies() -> dict:
    with db_session() as conn:
        sets = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM trophy_sets ORDER BY last_earned_at DESC, earned_count DESC, name ASC"
            ).fetchall()
        ]
        recent_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.*, s.name AS set_name, s.title_id, s.icon_path AS set_icon_path
                FROM trophies t
                JOIN trophy_sets s ON s.np_comm_id = t.np_comm_id
                WHERE t.earned = 1
                ORDER BY t.earned_at DESC, t.np_comm_id ASC, t.trophy_id ASC
                LIMIT 12
                """
            ).fetchall()
        ]
        games_map = {r["title_id"]: dict(r) for r in conn.execute("SELECT title_id, name, icon_path FROM games").fetchall()}

    totals = {"platinum": 0, "gold": 0, "silver": 0, "bronze": 0, "earned": 0, "total": 0}
    out_sets = []
    for s in sets:
        totals["platinum"] += int(s["platinum_earned"] or 0)
        totals["gold"] += int(s["gold_earned"] or 0)
        totals["silver"] += int(s["silver_earned"] or 0)
        totals["bronze"] += int(s["bronze_earned"] or 0)
        totals["earned"] += int(s["earned_count"] or 0)
        totals["total"] += int(s["total_count"] or 0)
        g = games_map.get(s["title_id"])
        out_sets.append(
            {
                "np_comm_id": s["np_comm_id"],
                "title_id": s["title_id"] or "",
                "name": s["name"] or s["np_comm_id"],
                "icon_url": _asset_url(s["icon_path"]) or (_asset_url(g["icon_path"]) if g else ""),
                "progress_pct": int(s["progress_pct"] or 0),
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

    recent = [
        {
            "np_comm_id": r["np_comm_id"],
            "trophy_id": r["trophy_id"],
            "title_id": r["title_id"] or "",
            "set_name": r["set_name"] or r["np_comm_id"],
            "name": r["name"],
            "detail": r["detail"],
            "grade": r["grade"],
            "earned_at": int(r["earned_at"] or 0),
            "icon_url": _asset_url(r["icon_path"]),
        }
        for r in recent_rows
    ]

    level_info = compute_trophy_level(
        totals["bronze"], totals["silver"], totals["gold"], totals["platinum"]
    )
    return {
        "level": level_info,
        "totals": totals,
        "recent": recent,
        "sets": out_sets,
    }


@app.get("/api/trophies/{np_comm_id}")
def get_trophy_set(
    np_comm_id: str,
    filter: Literal["all", "earned", "locked"] = Query("all"),
    sort: Literal["default", "earned", "grade"] = Query("default"),
) -> dict:
    with db_session() as conn:
        s_row = conn.execute("SELECT * FROM trophy_sets WHERE np_comm_id = ?", (np_comm_id,)).fetchone()
        if not s_row:
            raise HTTPException(404, "trophy set not found")
        s = dict(s_row)
        t_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM trophies WHERE np_comm_id = ?", (np_comm_id,)).fetchall()
        ]
        game = None
        if s["title_id"]:
            gr = conn.execute("SELECT * FROM games WHERE title_id = ?", (s["title_id"],)).fetchone()
            game = dict(gr) if gr else None

    if filter == "earned":
        t_rows = [t for t in t_rows if t["earned"]]
    elif filter == "locked":
        t_rows = [t for t in t_rows if not t["earned"]]

    if sort == "grade":
        t_rows.sort(key=lambda t: (_GRADE_ORDER.get(t["grade"], 4), t["trophy_id"]))
    elif sort == "earned":
        t_rows.sort(key=lambda t: (0 if t["earned"] else 1, -int(t["earned_at"] or 0), t["trophy_id"]))
    else:
        t_rows.sort(key=lambda t: t["trophy_id"])

    return {
        "set": {
            "np_comm_id": s["np_comm_id"],
            "title_id": s["title_id"] or "",
            "name": s["name"] or s["np_comm_id"],
            "icon_url": _asset_url(s["icon_path"]) or (_asset_url(game["icon_path"]) if game else ""),
            "hero_url": _asset_url(game["hero_path"]) if game else "",
            "progress_pct": int(s["progress_pct"] or 0),
            "earned_count": int(s["earned_count"] or 0),
            "total_count": int(s["total_count"] or 0),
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
                "grade": t["grade"],
                "hidden": bool(t["hidden"]),
                "name": t["name"],
                "detail": t["detail"],
                "icon_url": _asset_url(t["icon_path"]),
                "earned": bool(t["earned"]),
                "earned_at": int(t["earned_at"] or 0),
            }
            for t in t_rows
        ],
    }


@app.get("/api/media")
def list_media(
    kind: Literal["all", "screenshot", "video"] = Query("all"),
    title_id: str = Query(""),
    favorited: int | None = Query(None),
    sort: Literal["newest", "oldest"] = Query("newest"),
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

    order = "captured_at DESC, created_at DESC" if sort == "newest" else "captured_at ASC, created_at ASC"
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
        game_icons[r["title_id"]] = _asset_url(icon_rel)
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
        "items": [_serialize_media(r, game_names) for r in rows],
        "games": games_filter,
        "total": len(rows),
    }


@app.post("/api/media/{media_id}/favorite")
def set_favorite(media_id: str, body: FavoriteReq, request: Request) -> dict:
    require_admin(request)
    with db_session(write=True) as conn:
        row = conn.execute("SELECT id FROM media WHERE id = ?", (media_id,)).fetchone()
        if not row:
            raise HTTPException(404, "media not found")
        conn.execute(
            "UPDATE media SET favorited = ?, updated_at = ? WHERE id = ?",
            (1 if body.favorited else 0, int(time.time()), media_id),
        )
    return {"id": media_id, "favorited": body.favorited}


@app.delete("/api/media/{media_id}")
def delete_media(
    media_id: str,
    request: Request,
    scope: Literal["nas", "ps5", "both"] = Query("nas"),
) -> dict:
    require_admin(request)
    with db_session() as conn:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(404, "media not found")
    item = dict(row)

    if scope in ("ps5", "both") and item["ps5_exists"]:
        cli = create_provider()
        try:
            if not cli.probe_online():
                raise HTTPException(503, "PS5 当前离线，无法删除主机上的原文件")
            cli.delete_file(item["ps5_path"])
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        finally:
            cli.close()

    if scope in ("nas", "both"):
        for col in ("local_path", "thumb_path"):
            rel = item.get(col)
            if rel:
                (DATA_DIR / rel).unlink(missing_ok=True)

    now = int(time.time())
    with db_session(write=True) as conn:
        if scope == "both":
            conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
        elif scope == "ps5":
            conn.execute(
                "UPDATE media SET ps5_exists = 0, updated_at = ? WHERE id = ?",
                (now, media_id),
            )
            if item.get("deleted_from_nas"):
                conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
        else:
            if not item["ps5_exists"]:
                conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
            else:
                conn.execute(
                    """
                    UPDATE media
                    SET local_path = NULL, thumb_path = NULL, local_size = 0,
                        archived = 0, deleted_from_nas = 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, media_id),
                )
    return {"ok": True, "id": media_id, "scope": scope}


@app.get("/api/media/{media_id}/thumb")
def get_media_thumb(media_id: str) -> Response:
    with db_session() as conn:
        row = conn.execute("SELECT thumb_path FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row or not row["thumb_path"]:
        raise HTTPException(404, "thumbnail not found")
    fp = (DATA_DIR / row["thumb_path"]).resolve()
    if not str(fp).startswith(str(THUMBS_DIR.resolve())) or not fp.is_file():
        raise HTTPException(404, "thumbnail missing")
    return FileResponse(fp, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


def _resolve_media_file(media_id: str) -> tuple[dict, Path]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(404, "media not found")
    item = dict(row)
    local_rel = item.get("local_path")
    if local_rel and (DATA_DIR / local_rel).is_file():
        return item, (DATA_DIR / local_rel).resolve()

    if item["kind"] == "video" and item["ps5_exists"]:
        try:
            fp = fetch_video_on_demand(item)
            return item, fp.resolve()
        except ProviderError as exc:
            raise HTTPException(503, str(exc)) from exc
    raise HTTPException(404, "media file not available locally")


def _stream_range(fp: Path, media_type: str, range_header: str | None) -> Response:
    file_size = fp.stat().st_size
    start = 0
    end = file_size - 1
    status = 200

    if range_header:
        m = _RANGE_RE.match(range_header.strip())
        if not m:
            raise HTTPException(416, "Invalid Range header")
        g1, g2 = m.group(1), m.group(2)
        if g1 == "" and g2 == "":
            raise HTTPException(416, "Invalid Range header")
        if g1 == "":
            suffix = int(g2)
            start = max(0, file_size - suffix)
        else:
            start = int(g1)
            if g2:
                end = min(int(g2), file_size - 1)
        if start >= file_size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        status = 206

    length = end - start + 1

    def iter_chunks():
        with fp.open("rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Cache-Control": "public, max-age=3600",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
    return StreamingResponse(iter_chunks(), status_code=status, media_type=media_type, headers=headers)


@app.get("/api/media/{media_id}/file")
def get_media_file(media_id: str, request: Request) -> Response:
    item, fp = _resolve_media_file(media_id)
    with db_session(write=True) as conn:
        conn.execute("UPDATE media SET last_accessed_at = ? WHERE id = ?", (int(time.time()), media_id))
    if item["kind"] == "screenshot":
        return FileResponse(fp, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})
    ctype = "video/webm" if fp.suffix.lower() == ".webm" else "video/mp4"
    return _stream_range(fp, ctype, request.headers.get("range"))


@app.get("/api/media/{media_id}/download")
def download_media_file(media_id: str) -> Response:
    item, fp = _resolve_media_file(media_id)
    ext = ".jpg" if item["kind"] == "screenshot" else (fp.suffix.lower() or ".mp4")
    stem = Path(item["filename"]).stem
    dl_name = f"{stem}{ext}"
    ctype = "image/jpeg" if item["kind"] == "screenshot" else ("video/webm" if ext == ".webm" else "video/mp4")
    return FileResponse(fp, media_type=ctype, filename=dl_name)


@app.get("/api/assets/{subpath:path}")
def get_asset(subpath: str) -> Response:
    root = ASSETS_DIR.resolve()
    target = (root / subpath).resolve()
    if not str(target).startswith(str(root) + "/") or not target.is_file():
        raise HTTPException(404, "asset not found")
    ctype, _ = mimetypes.guess_type(str(target))
    return FileResponse(
        target,
        media_type=ctype or "application/octet-stream",
        headers={"Cache-Control": "public, max-age=604800"},
    )


def _cleanup_candidates(conn, kind: str, older_than_days: int) -> list[dict]:
    clauses = ["ps5_exists = 1", "archived = 1", "local_path IS NOT NULL", "local_path != ''"]
    params: list = []
    if kind != "all":
        clauses.append("kind = ?")
        params.append(kind)
    if older_than_days > 0:
        cutoff = int(time.time()) - older_than_days * 86400
        clauses.append("captured_at <= ?")
        params.append(cutoff)
    rows = conn.execute(f"SELECT * FROM media WHERE {' AND '.join(clauses)} ORDER BY captured_at ASC", params).fetchall()
    verified = []
    for r in rows:
        local_fp = DATA_DIR / r["local_path"]
        if local_fp.is_file() and local_fp.stat().st_size > 0:
            verified.append(dict(r))
    return verified


def _serialize_settings(settings: dict) -> dict:
    return {
        "storage_profile": settings.get("storage_profile", "balanced"),
        "auto_archive_videos": settings.get("auto_archive_videos", "1") == "1",
        "screenshot_max_width": int(settings.get("screenshot_max_width", 0)),
        "video_cache_limit_mb": int(settings.get("video_cache_limit_mb", 10240)),
        "sync_interval_sec": int(settings.get("sync_interval_sec", 1800)),
        "preferred_lang": settings.get("preferred_lang", "zh-Hans"),
        "ui_lang": settings.get("ui_lang", "auto"),
        "ui_theme": settings.get("ui_theme", "ps-blue"),
    }


@app.get("/api/storage")
def get_storage() -> dict:
    live = get_live_state()
    settings = get_settings()
    cfg = get_connection_config()
    cli = create_provider()
    try:
        caps = cli.capabilities()
    finally:
        cli.close()

    screenshots_bytes = _dir_size(SCREENSHOTS_DIR)
    videos_bytes = _dir_size(VIDEOS_DIR)
    thumbs_bytes = _dir_size(THUMBS_DIR)
    assets_bytes = _dir_size(ASSETS_DIR)
    db_bytes = DB_PATH.stat().st_size if DB_PATH.exists() else 0

    with db_session() as conn:
        runs = [dict(r) for r in conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 10").fetchall()]
        candidates = _cleanup_candidates(conn, "all", 0)
        ss_cnt = conn.execute("SELECT COUNT(*) FROM media WHERE kind='screenshot' AND archived=1").fetchone()[0]
        vid_cnt = conn.execute("SELECT COUNT(*) FROM media WHERE kind='video' AND archived=1").fetchone()[0]
        evicted_cnt = conn.execute(
            "SELECT COUNT(*) FROM media WHERE kind='video' AND archived=0 AND ps5_exists=1 AND deleted_from_nas=0"
        ).fetchone()[0]

    for r in runs:
        try:
            r["summary"] = json.loads(r.pop("summary_json") or "{}")
        except json.JSONDecodeError:
            r["summary"] = {}

    return {
        "configured": cfg["configured"],
        "capabilities": caps,
        "online": live["online"],
        "syncing": live["syncing"],
        "nas": {
            "db_bytes": db_bytes,
            "assets_bytes": assets_bytes,
            "thumbs_bytes": thumbs_bytes,
            "screenshots_bytes": screenshots_bytes,
            "videos_bytes": videos_bytes,
            "total_bytes": db_bytes + assets_bytes + thumbs_bytes + screenshots_bytes + videos_bytes,
            "archived_screenshots": int(ss_cnt),
            "archived_videos": int(vid_cnt),
            "evicted_videos": int(evicted_cnt),
        },
        "ps5_reclaimable": {
            "count": len(candidates),
            "bytes": sum(int(c["ps5_size"] or 0) for c in candidates),
        },
        "settings": _serialize_settings(settings),
        "sync_runs": runs,
    }


@app.patch("/api/settings")
def update_settings(body: SettingsReq, request: Request) -> dict:
    require_admin(request)
    evict_res = None
    if body.storage_profile is not None:
        preset = STORAGE_PROFILES[body.storage_profile]
        set_setting("storage_profile", body.storage_profile)
        set_setting("screenshot_max_width", preset["screenshot_max_width"])
        set_setting("auto_archive_videos", "1" if preset["auto_archive_videos"] else "0")
        set_setting("video_cache_limit_mb", preset["video_cache_limit_mb"])
        evict_res = enforce_video_cache_limit()
    if body.video_cache_limit_mb is not None:
        if body.video_cache_limit_mb != 0 and body.video_cache_limit_mb < 512:
            raise HTTPException(400, "视频缓存上限须为 0（不限）或至少 512 MB")
        set_setting("video_cache_limit_mb", body.video_cache_limit_mb)
        evict_res = enforce_video_cache_limit()
    if body.sync_interval_sec is not None:
        if body.sync_interval_sec != 0 and body.sync_interval_sec < 300:
            raise HTTPException(400, "同步周期须为 0（仅事件/手动）或至少 300 秒")
        set_setting("sync_interval_sec", body.sync_interval_sec)
    if body.preferred_lang is not None and body.preferred_lang.strip():
        set_setting("preferred_lang", body.preferred_lang.strip())
    if body.ui_lang is not None:
        set_setting("ui_lang", body.ui_lang)
    if body.ui_theme is not None:
        set_setting("ui_theme", body.ui_theme)
    return {"ok": True, "settings": _serialize_settings(get_settings()), "eviction": evict_res}


@app.get("/api/storage/ps5-cleanup/preview")
def preview_ps5_cleanup(
    kind: Literal["all", "screenshot", "video"] = Query("all"),
    older_than_days: int = Query(0, ge=0),
) -> dict:
    with db_session() as conn:
        candidates = _cleanup_candidates(conn, kind, older_than_days)
    return {
        "kind": kind,
        "older_than_days": older_than_days,
        "count": len(candidates),
        "bytes": sum(int(c["ps5_size"] or 0) for c in candidates),
        "screenshots": sum(1 for c in candidates if c["kind"] == "screenshot"),
        "videos": sum(1 for c in candidates if c["kind"] == "video"),
        "sample_names": [c["filename"] for c in candidates[:6]],
    }


@app.post("/api/storage/ps5-cleanup")
def execute_ps5_cleanup(body: CleanupReq, request: Request) -> dict:
    require_admin(request)
    if not body.confirm:
        raise HTTPException(400, "请先确认后再删除 PS5 上的已归档文件")

    with db_session() as conn:
        candidates = _cleanup_candidates(conn, body.kind, body.older_than_days)
    if not candidates:
        return {"deleted": 0, "freed_bytes": 0, "errors": []}

    cli = create_provider()
    deleted = 0
    freed = 0
    errors = []
    try:
        if not cli.probe_online():
            raise HTTPException(503, "PS5 当前离线，无法清理主机空间")
        now = int(time.time())
        for item in candidates:
            try:
                cli.delete_file(item["ps5_path"])
                with db_session(write=True) as conn:
                    conn.execute(
                        "UPDATE media SET ps5_exists = 0, updated_at = ? WHERE id = ?",
                        (now, item["id"]),
                    )
                deleted += 1
                freed += int(item["ps5_size"] or 0)
            except ProviderError as exc:
                errors.append(f"{item['filename']}: {exc}")
    finally:
        cli.close()

    return {"deleted": deleted, "freed_bytes": freed, "errors": errors}


def _render_index_html() -> HTMLResponse:
    idx = FRONTEND_DIR / "index.html"
    if not idx.is_file():
        raise HTTPException(404, "frontend missing")
    html = idx.read_text(encoding="utf-8")
    html = html.replace('href="/css/app.css"', f'href="{FRONTEND_MOUNT}/css/app.css"')
    html = html.replace('src="/js/app.js"', f'src="{FRONTEND_MOUNT}/js/app.js"')
    return HTMLResponse(
        content=html,
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/")
def serve_root() -> HTMLResponse:
    return _render_index_html()


@app.get("/index.html")
def serve_index_html() -> HTMLResponse:
    return _render_index_html()


if FRONTEND_DIR.is_dir():
    app.mount(FRONTEND_MOUNT, StaticFiles(directory=str(FRONTEND_DIR)), name="frontend_rev")
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
