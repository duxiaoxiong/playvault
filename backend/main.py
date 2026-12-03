"""FastAPI application and HTTP endpoints for PlayVault."""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import uuid

log = logging.getLogger("playvault")
from contextlib import asynccontextmanager
from hmac import compare_digest
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .ava1_status import (
    cancel_pairing,
    check_helper,
    confirm_pairing,
    forget_paired_console,
    inspect_local_identity,
    start_pairing,
)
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
    game_asset_dirs,
)
from .db import bump_data_rev, db_session, get_settings, init_db, set_setting
from .media import enforce_video_cache_limit, preview_video_cache_eviction
from .parsers.trophy_level import compute_trophy_level
from .providers import ProviderError, create_provider, get_connection_config
from .providers.ava1_provider import Ava1Provider
from .providers.factory import normalize_save_root
from .parsers.esfm import EsfmKeyError
from .ps4_trophy_setup import (
    clear_key as clear_ps4_key,
    describe,
    resolve_key as resolve_ps4_trophy_key,
    save_key,
    save_loader_port,
    verify_key as verify_ps4_key,
)
from .queries import (
    asset_url,
    cleanup_candidates,
    query_game_progress,
    query_games,
    query_media_list,
    query_single_game,
    query_trophies_overview,
    query_trophy_set_detail,
    resolve_uid,
)
from .save_import import GTA6_TITLE_ID, MAX_IMPORT_BYTES, parse_import, store_save_snapshots
from .sync import (
    active_media_lease_ids,
    background_loop,
    fetch_video_on_demand,
    get_live_state,
    media_item_lock,
    probe_console,
    refresh_helper_status,
    request_follow_up_sync,
    run_sync,
    save_scan_source,
    scan_game_saves,
)

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_AUTH_FAIL_LOCK = threading.Lock()
_AUTH_FAILURES: dict[str, list[float]] = {}
_MANIFEST_LOCK = threading.Lock()
_CLEANUP_MANIFESTS: dict[str, tuple[float, str, int, dict[str, tuple[str, int, int]]]] = {}
_SAVE_IMPORT_LOCK = threading.Lock()


class PinVerifyReq(BaseModel):
    pin: str


class FavoriteReq(BaseModel):
    favorited: bool


class PinToggleReq(BaseModel):
    pinned: bool


class BatchFavoriteReq(BaseModel):
    ids: list[str]
    favorited: bool


class BatchDeleteReq(BaseModel):
    ids: list[str]
    scope: Literal["nas", "ps5", "both"] = "nas"


class ConnectionReq(BaseModel):
    provider: Literal["ftp", "ava1"] | None = None
    console_addr: str = ""
    ftp_port: int = 2121
    ftp_user: str = "anonymous"
    ftp_pass: str | None = None
    clear_ftp_pass: bool = False
    ftp_save_root: str | None = None
    ava1_port: int | None = None


class HelperCheckReq(BaseModel):
    console_addr: str = ""
    ava1_port: int = 9120


class HelperPairStartReq(BaseModel):
    console_addr: str = ""
    ava1_port: int = 9120
    console_key: str | None = None


class HelperPairConfirmReq(BaseModel):
    session_id: str
    code: str


class HelperPairCancelReq(BaseModel):
    session_id: str | None = None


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
    ui_theme: Literal[
        "ps-blue", "ps5-white", "cosmic-red", "galactic-purple", "emerald-cyber", "amber-gold", "graphite-oled"
    ] | None = None


class CleanupReq(BaseModel):
    confirm: bool = False
    kind: Literal["all", "screenshot", "video"] = "all"
    older_than_days: int = 0
    manifest_id: str = ""


def _safe_pin_equal(a: str, b: str) -> bool:
    return compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def require_admin(request: Request) -> None:
    """Enforce optional ADMIN_PIN header check on mutating/control endpoints."""
    if not ADMIN_PIN:
        return
    pin = (request.headers.get("X-Admin-Pin") or "").strip()
    if not _safe_pin_equal(pin, ADMIN_PIN):
        raise HTTPException(401, "需要管理员口令")


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _is_under_dir(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _video_media_type(fp: Path) -> str:
    ext = fp.suffix.lower()
    if ext == ".webm":
        return "video/webm"
    if ext == ".mkv":
        return "video/x-matroska"
    if ext == ".mov":
        return "video/quicktime"
    return "video/mp4"


def _ensure_gta6_assets_async() -> None:
    """Auto-populate GTA VI compendium images into /data/game_assets/PPSA38500 when missing."""
    if os.environ.get("AUTO_FETCH_GAME_ASSETS", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    min_expected = {
        "characters": 50,
        "weapons": 100,
        "vehicles": 200,
        "animals": 50,
        "collectibles": 8,
    }
    missing = False
    for bucket, minimum in min_expected.items():
        count = 0
        for bdir in game_asset_dirs("PPSA38500", bucket):
            if bdir.is_dir():
                count = max(count, sum(1 for p in bdir.iterdir() if p.is_file() and not p.name.startswith(".")))
        if count < minimum:
            missing = True
            break
    if not missing:
        return
    script = Path(__file__).resolve().parent.parent / "scripts" / "fetch_gta6_assets.py"
    if not script.is_file():
        return
    dest = DATA_DIR / "game_assets" / "PPSA38500"
    try:
        log.info("Auto-fetching GTA VI compendium image assets into %s ...", dest)
        subprocess.run([sys.executable, str(script), "--out", str(dest)], check=False, timeout=300)
    except Exception as exc:
        log.warning("Auto-fetch GTA VI image assets skipped/failed: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_directories()
    init_db()
    stop_event = threading.Event()
    worker = threading.Thread(target=background_loop, args=(stop_event,), daemon=True, name="playvault-sync")
    worker.start()
    threading.Thread(target=_ensure_gta6_assets_async, daemon=True, name="playvault-assets").start()
    try:
        yield
    finally:
        stop_event.set()
        worker.join(timeout=3.0)


def _compute_frontend_rev(frontend_dir: Path) -> str:
    """Compute deterministic content hash of frontend assets for cache-busting."""
    h = hashlib.sha256()
    if frontend_dir.is_dir():
        for p in sorted(frontend_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(frontend_dir).as_posix()
                h.update(f"{rel}:".encode())
                h.update(p.read_bytes())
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
def verify_pin(body: PinVerifyReq, request: Request) -> dict:
    if not ADMIN_PIN:
        return {"ok": True, "auth_required": False}
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    with _AUTH_FAIL_LOCK:
        hist = [ts for ts in _AUTH_FAILURES.get(ip, []) if (now - ts) < 60.0]
        if len(hist) >= 10:
            _AUTH_FAILURES[ip] = hist
            raise HTTPException(429, "口令尝试过于频繁，请 1 分钟后再试")
        if _safe_pin_equal(body.pin.strip(), ADMIN_PIN):
            _AUTH_FAILURES.pop(ip, None)
            return {"ok": True, "auth_required": True}
        hist.append(now)
        _AUTH_FAILURES[ip] = hist
    raise HTTPException(401, "口令错误")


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
        "ftp_save_root": cfg["ftp_save_root"],
        "ava1_port": cfg["ava1_port"],
        "helper_identity": inspect_local_identity(),
        "capabilities": caps,
    }


@app.put("/api/connection")
def update_connection(body: ConnectionReq, request: Request) -> dict:
    require_admin(request)
    addr = body.console_addr.strip()
    if not addr:
        raise HTTPException(400, "请输入 PS5 IP 地址")
    try:
        save_root = normalize_save_root(body.ftp_save_root) if body.ftp_save_root is not None else None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    ftp_port = max(1, min(65535, int(body.ftp_port or 2121)))
    ftp_user = body.ftp_user.strip() or "anonymous"
    cfg = get_connection_config({"provider": body.provider, "ava1_port": body.ava1_port})
    if cfg["provider"] == "ava1" and not cfg["ava1_port"]:
        raise HTTPException(400, "AVA1 同步需要有效的助手端口")
    with db_session(write=True) as conn:
        set_setting("console_addr", addr, conn=conn)
        if body.provider is not None:
            set_setting("sync_provider", body.provider, conn=conn)
        set_setting("ftp_port", ftp_port, conn=conn)
        set_setting("ftp_user", ftp_user, conn=conn)
        if body.clear_ftp_pass:
            set_setting("ftp_pass", "", conn=conn)
        elif body.ftp_pass is not None:
            set_setting("ftp_pass", body.ftp_pass, conn=conn)
        if save_root is not None:
            set_setting("ftp_save_root", save_root, conn=conn)
        if body.ava1_port is not None:
            ava1_port = max(0, min(65535, int(body.ava1_port)))
            set_setting("ava1_port", ava1_port, conn=conn)
        bump_data_rev(conn)

    threading.Thread(
        target=lambda: (probe_console(poll_helper=True), run_sync(trigger="manual")),
        daemon=True,
    ).start()
    return get_connection()


@app.post("/api/helper/check")
def helper_check_endpoint(body: HelperCheckReq, request: Request) -> dict:
    if get_connection_config()["configured"]:
        require_admin(request)
    addr = body.console_addr.strip()
    if not addr:
        raise HTTPException(400, "请输入 PS5 IP 地址")
    port = max(0, min(65535, int(body.ava1_port or 0)))
    if port <= 0:
        return {"state": "disabled", "reason": "disabled"}
    res = check_helper(addr, port)
    cfg = get_connection_config()
    if cfg["console_addr"] == addr and cfg["ava1_port"] == port and res.get("state") != "disabled":
        refresh_helper_status()
    return res


@app.post("/api/helper/pair/start")
def helper_pair_start_endpoint(body: HelperPairStartReq, request: Request) -> dict:
    require_admin(request)
    addr = body.console_addr.strip()
    if not addr:
        raise HTTPException(400, "请输入 PS5 IP 地址")
    port = max(0, min(65535, int(body.ava1_port or 0)))
    if port <= 0:
        raise HTTPException(400, "请输入有效的 AVA1 助手端口（通常为 9120）")
    res = start_pairing(addr, port, console_key=body.console_key)
    if res.get("state") == "paired":
        cfg = get_connection_config()
        if cfg["console_addr"] == addr and cfg["ava1_port"] == port:
            res["helper"] = refresh_helper_status()
    return res


@app.post("/api/helper/pair/confirm")
def helper_pair_confirm_endpoint(body: HelperPairConfirmReq, request: Request) -> dict:
    require_admin(request)
    res = confirm_pairing(body.session_id, body.code)
    if res.get("state") == "paired":
        cfg = get_connection_config()
        if cfg["console_addr"] and cfg["ava1_port"] > 0:
            res["helper"] = refresh_helper_status()
    return res


@app.post("/api/helper/pair/cancel")
def helper_pair_cancel_endpoint(body: HelperPairCancelReq, request: Request) -> dict:
    require_admin(request)
    return cancel_pairing(body.session_id)


@app.post("/api/helper/forget")
def helper_forget_endpoint(request: Request) -> dict:
    require_admin(request)
    res = forget_paired_console()
    refresh_helper_status()
    return res


@app.post("/api/connection/test")
def test_connection(body: ConnectionReq, request: Request) -> dict:
    if get_connection_config()["configured"]:
        require_admin(request)
    override = {
        "provider": body.provider,
        "ava1_port": body.ava1_port,
        "console_addr": body.console_addr.strip(),
        "ftp_port": body.ftp_port,
        "ftp_user": body.ftp_user.strip() or "anonymous",
        "ftp_pass": "" if body.clear_ftp_pass else (body.ftp_pass if body.ftp_pass is not None else None),
    }
    if body.ftp_save_root is not None:
        try:
            override["ftp_save_root"] = normalize_save_root(body.ftp_save_root)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    cli = create_provider(override)
    try:
        return cli.test_connection()
    finally:
        cli.close()


@app.get("/api/status")
def status(uid: int | None = Query(None)) -> dict:
    live = get_live_state()
    cfg = get_connection_config()
    settings = get_settings()
    cli = create_provider()
    try:
        caps = cli.capabilities()
    finally:
        cli.close()

    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT * FROM profile ORDER BY uid ASC").fetchall()]
        effective_uid = resolve_uid(uid, settings, prof_rows)
        last_run = conn.execute(
            "SELECT id, started_at, finished_at, trigger, status, summary_json, error FROM sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        last_ok_run = conn.execute(
            "SELECT id, finished_at FROM sync_runs WHERE status = 'ok' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        game_rows = conn.execute(
            """
            SELECT g.title_id, g.name, g.is_installed,
                   COALESCE(ug.playtime_seconds, g.playtime_seconds, 0) AS playtime_seconds
            FROM games g
            LEFT JOIN user_games ug ON ug.title_id = g.title_id AND ug.uid = ?
            WHERE g.is_game = 1
            """,
            (effective_uid,),
        ).fetchall()
        user_sets = conn.execute(
            "SELECT * FROM user_trophy_sets WHERE uid = ?", (effective_uid,)
        ).fetchall()
        sets = user_sets if user_sets else conn.execute("SELECT * FROM trophy_sets").fetchall()
        media_counts = conn.execute(
            "SELECT kind, COUNT(*) AS c FROM media WHERE deleted_from_nas = 0 GROUP BY kind"
        ).fetchall()

    active_prof = next((p for p in prof_rows if int(p["uid"]) == effective_uid), None)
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
    helper = (
        live["helper_status"]
        if cfg["ava1_port"] > 0
        and live["helper_status_host"] == cfg["console_addr"]
        and int(live.get("helper_status_port") or 0) == cfg["ava1_port"]
        else None
    )
    last_ok_ts = int(last_ok_run["finished_at"]) if last_ok_run and last_ok_run["finished_at"] else int(live["last_sync_at"] or 0)

    return {
        "configured": cfg["configured"],
        "auth_required": bool(ADMIN_PIN),
        "ui_theme": settings.get("ui_theme", "ps-blue"),
        "data_rev": int(settings.get("data_rev") or 1),
        "capabilities": caps,
        "online": live["online"],
        "console_online": live["online"] or bool(helper and helper["state"] == "reachable"),
        "helper": helper,
        "syncing": live["syncing"],
        "sync_stage": live.get("sync_stage", ""),
        "current_title": cur_tid,
        "current_game_name": names.get(cur_tid, cur_tid) if cur_tid else "",
        "last_probe_at": live["last_probe_at"],
        "last_sync_at": last_ok_ts,
        "last_success_sync_at": last_ok_ts,
        "last_sync": dict(last_run) if last_run else None,
        "last_error": live["last_error"],
        "profile": (
            {
                "uid": active_prof["uid"],
                "uid_hex": active_prof["uid_hex"],
                "username": active_prof["username"],
                "avatar_url": asset_url(active_prof["avatar_path"]),
            }
            if active_prof
            else {"uid": None, "uid_hex": "", "username": "Player", "avatar_url": ""}
        ),
        "profiles": [
            {
                "uid": p["uid"],
                "uid_hex": p["uid_hex"],
                "username": p["username"],
                "avatar_url": asset_url(p["avatar_path"]),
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
    bump_data_rev()
    live = get_live_state()
    if live["syncing"]:
        request_follow_up_sync()
        return {"ok": True, "uid": body.uid, "queued_sync": True}
    threading.Thread(target=run_sync, kwargs={"trigger": "profile_switch"}, daemon=True).start()
    return {"ok": True, "uid": body.uid, "queued_sync": False}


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
        bump_data_rev(conn)
    return {"ok": True, "uid": body.uid, "username": name[:48]}


@app.post("/api/sync")
def trigger_sync(request: Request) -> dict:
    require_admin(request)
    if not get_connection_config()["configured"]:
        raise HTTPException(400, "请先配置 PS5 主机连接")
    live = get_live_state()
    if live["syncing"]:
        return {"started": False, "reason": "sync_already_running"}
    probe = probe_console()
    if not probe["online"]:
        rid = None
        try:
            from .db import finish_sync_run, start_sync_run

            rid = start_sync_run("manual")
            finish_sync_run(rid, "skipped", summary={}, error="PS5 当前离线")
        except Exception:
            pass
        return {"started": False, "reason": "console_offline"}
    threading.Thread(target=run_sync, kwargs={"trigger": "manual"}, daemon=True).start()
    return {"started": True}


@app.get("/api/games")
def list_games(uid: int | None = Query(None)) -> dict:
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    effective_uid = resolve_uid(uid, settings, prof_rows)
    return query_games(effective_uid)


@app.get("/api/games/{title_id}")
def get_game(title_id: str, uid: int | None = Query(None)) -> dict:
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    effective_uid = resolve_uid(uid, settings, prof_rows)
    res = query_single_game(title_id, effective_uid)
    if not res:
        raise HTTPException(404, "game not found")
    return res


@app.get("/api/games/{title_id}/progress")
def get_game_progress(title_id: str, uid: int | None = Query(None)) -> dict:
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    effective_uid = resolve_uid(uid, settings, prof_rows)
    res = query_game_progress(title_id, effective_uid)
    if not res:
        raise HTTPException(404, "game not found")
    cli = create_provider()
    try:
        res["capabilities"] = cli.capabilities()
    finally:
        cli.close()
    has_profile = any(p["uid"] == effective_uid for p in prof_rows)
    res["capabilities"]["save_import"] = title_id == GTA6_TITLE_ID and has_profile
    cfg = get_connection_config()
    res["capabilities"]["save_scan"] = res["capabilities"]["save_import"] and _save_scan_available(cfg)
    return res


@app.get("/api/games/{title_id}/wiki")
def get_game_wiki(title_id: str) -> Response:
    if title_id != GTA6_TITLE_ID:
        return JSONResponse({"source": "", "source_url": "", "buckets": {}})
    from .parsers.gta6save.wiki import load_gta6_wiki

    return JSONResponse(
        load_gta6_wiki(),
        headers={"Cache-Control": "public, max-age=3600"},
    )


def _save_scan_available(cfg: dict) -> bool:
    return bool(save_scan_source(cfg))


@app.post("/api/games/{title_id}/saves/import")
async def import_saves_endpoint(title_id: str, request: Request, uid: int = Query(...)) -> dict:
    require_admin(request)
    if title_id != GTA6_TITLE_ID:
        raise HTTPException(404, "Save import is not supported for this game.")
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Choose a supported GTA VI save file.")
    with db_session() as conn:
        if not conn.execute("SELECT 1 FROM games WHERE title_id = ?", (title_id,)).fetchone():
            raise HTTPException(404, "Game not found.")
        if not conn.execute("SELECT 1 FROM profile WHERE uid = ?", (uid,)).fetchone():
            raise HTTPException(404, "Profile not found.")
    if not _SAVE_IMPORT_LOCK.acquire(blocking=False):
        raise HTTPException(409, "A save import is already in progress.")
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_IMPORT_BYTES:
                raise HTTPException(413, "Save import is limited to 16 MiB.")
            raw.extend(chunk)
        try:
            slots = await run_in_threadpool(parse_import, bytes(raw))
        except ValueError as exc:
            raise HTTPException(422, "No valid GTA VI story save could be imported.") from exc
        changed = await run_in_threadpool(store_save_snapshots, uid, title_id, slots)
        return {"slots_found": len(slots), "slots_updated": changed}
    finally:
        _SAVE_IMPORT_LOCK.release()


@app.post("/api/games/{title_id}/saves/scan")
def scan_saves_endpoint(title_id: str, request: Request, uid: int | None = Query(None)) -> dict:
    require_admin(request)
    cfg = get_connection_config()
    if title_id != GTA6_TITLE_ID or not _save_scan_available(cfg):
        raise HTTPException(400, "当前游戏或连接尚未配置存档同步")
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    if not prof_rows or (uid is not None and not any(p["uid"] == uid for p in prof_rows)):
        raise HTTPException(404, "PS5 档案不存在")
    effective_uid = resolve_uid(uid, settings, prof_rows)
    try:
        return scan_game_saves(title_id, effective_uid)
    except ProviderError as exc:
        msg = str(exc)
        if "关闭 GTA VI" in msg:
            raise HTTPException(409, msg) from exc
        if "离线" in msg:
            raise HTTPException(503, msg) from exc
        raise HTTPException(502, msg) from exc


@app.post("/api/games/{title_id}/pin")
def pin_game(title_id: str, body: PinToggleReq, request: Request, uid: int | None = Query(None)) -> dict:
    require_admin(request)
    settings = get_settings()
    with db_session(write=True) as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
        effective_uid = resolve_uid(uid, settings, prof_rows)
        row = conn.execute("SELECT title_id FROM games WHERE title_id = ?", (title_id,)).fetchone()
        if not row:
            raise HTTPException(404, "game not found")
        val = 1 if body.pinned else 0
        conn.execute("UPDATE games SET pinned = ? WHERE title_id = ?", (val, title_id))
        conn.execute(
            """
            INSERT INTO user_games(uid, title_id, pinned, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(uid, title_id) DO UPDATE SET pinned = excluded.pinned, updated_at = excluded.updated_at
            """,
            (effective_uid, title_id, val, int(time.time())),
        )
        bump_data_rev(conn)
    return {"title_id": title_id, "pinned": body.pinned}


@app.get("/api/trophies")
def list_trophies(
    uid: int | None = Query(None),
    recent_limit: int = Query(30, ge=1, le=60),
) -> dict:
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    effective_uid = resolve_uid(uid, settings, prof_rows)
    return query_trophies_overview(effective_uid, recent_limit=recent_limit)


class Ps4TrophyKeyReq(BaseModel):
    key: str | None = None
    loader_port: int | None = None
    verify: bool = True


def _ps4_trophy_setup_payload(verified: dict | None = None, verify_error: str = "") -> dict:
    cfg = get_connection_config()
    host = str(cfg.get("console_addr") or "")
    data = describe(host=host)
    data["provider"] = cfg.get("provider") or ""
    data["configured"] = bool(cfg.get("configured"))
    if verified is not None:
        data["verified"] = verified
    if verify_error:
        data["verify_error"] = verify_error
    return data


@app.get("/api/trophies/ps4/setup")
def ps4_trophy_setup() -> dict:
    """Report PS4 trophy readiness: key presence/source and loader reachability."""
    return _ps4_trophy_setup_payload()


@app.put("/api/trophies/ps4/key")
def set_ps4_trophy_key(body: Ps4TrophyKeyReq, request: Request) -> dict:
    require_admin(request)
    port = body.loader_port
    if body.key is None and port is None:
        raise HTTPException(400, "请提供密钥或载荷端口")
    try:
        if body.key is not None:
            save_key(body.key, port)
        elif port is not None:
            save_loader_port(port)
    except (EsfmKeyError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc

    verified = None
    verify_error = ""
    key, _source, _error = resolve_ps4_trophy_key()
    if body.verify and key is not None:
        cli = create_provider()
        try:
            if not cli.probe_online():
                verify_error = "console offline"
            else:
                verified = verify_ps4_key(cli, key)
        except Exception as exc:  # provider errors are surfaced as text, not 500s
            verify_error = str(exc)
        finally:
            cli.close()
    if verified is not None and verified.get("ok"):
        threading.Thread(target=run_sync, kwargs={"trigger": "manual"}, daemon=True).start()
    return _ps4_trophy_setup_payload(verified, verify_error)


@app.delete("/api/trophies/ps4/key")
def delete_ps4_trophy_key(request: Request) -> dict:
    require_admin(request)
    clear_ps4_key()
    return _ps4_trophy_setup_payload({"ok": False, "reason": "cleared", "checked": 0, "titles": [], "trophy_count": 0})


@app.post("/api/trophies/ps4/verify")
def verify_ps4_trophy_key(request: Request) -> dict:
    require_admin(request)
    key, _source, error = resolve_ps4_trophy_key()
    if key is None:
        raise HTTPException(400, error or "尚未配置 PS4 奖杯密钥")
    cli = create_provider()
    try:
        if not cli.probe_online():
            raise HTTPException(409, "PS5 当前离线")
        result = verify_ps4_key(cli, key)
    finally:
        cli.close()
    return _ps4_trophy_setup_payload(result)


@app.get("/api/trophies/{np_comm_id}")
def get_trophy_set(
    np_comm_id: str,
    filter: Literal["all", "earned", "locked", "hidden", "pinned"] = Query("all"),
    sort: Literal["default", "earned", "grade", "locked_first"] = Query("default"),
    group: str = Query("all"),
    uid: int | None = Query(None),
) -> dict:
    settings = get_settings()
    with db_session() as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
    effective_uid = resolve_uid(uid, settings, prof_rows)
    res = query_trophy_set_detail(np_comm_id, effective_uid, filter_mode=filter, sort_mode=sort, group_id=group)
    if not res:
        raise HTTPException(404, "trophy set not found")
    return res


@app.post("/api/trophies/{np_comm_id}/{trophy_id}/pin")
def pin_trophy(
    np_comm_id: str,
    trophy_id: int,
    body: PinToggleReq,
    request: Request,
    uid: int | None = Query(None),
) -> dict:
    require_admin(request)
    settings = get_settings()
    with db_session(write=True) as conn:
        prof_rows = [dict(r) for r in conn.execute("SELECT uid FROM profile ORDER BY uid ASC").fetchall()]
        effective_uid = resolve_uid(uid, settings, prof_rows)
        exists = conn.execute(
            "SELECT 1 FROM trophies WHERE np_comm_id = ? AND trophy_id = ?", (np_comm_id, trophy_id)
        ).fetchone()
        if not exists:
            raise HTTPException(404, "trophy not found")
        val = 1 if body.pinned else 0
        conn.execute(
            """
            INSERT INTO user_trophies(uid, np_comm_id, trophy_id, pinned)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(uid, np_comm_id, trophy_id) DO UPDATE SET pinned = excluded.pinned
            """,
            (effective_uid, np_comm_id, trophy_id, val),
        )
        bump_data_rev(conn)
    return {"np_comm_id": np_comm_id, "trophy_id": trophy_id, "pinned": body.pinned}


@app.get("/api/media")
def list_media(
    kind: Literal["all", "screenshot", "video"] = Query("all"),
    title_id: str = Query(""),
    favorited: int | None = Query(None),
    archived: int | None = Query(None),
    q: str = Query(""),
    sort: Literal["newest", "oldest", "size"] = Query("newest"),
    limit: int = Query(0, ge=0, le=500),
    offset: int = Query(0, ge=0),
) -> dict:
    return query_media_list(
        kind=kind,
        title_id=title_id,
        favorited=favorited,
        archived=archived,
        search_q=q,
        sort_mode=sort,
        limit=limit,
        offset=offset,
    )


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
        bump_data_rev(conn)
    return {"id": media_id, "favorited": body.favorited}


@app.post("/api/media/batch/favorite")
def batch_favorite(body: BatchFavoriteReq, request: Request) -> dict:
    require_admin(request)
    ids = [str(x).strip() for x in body.ids if str(x).strip()]
    if not ids:
        return {"updated": 0, "favorited": body.favorited}
    now = int(time.time())
    val = 1 if body.favorited else 0
    with db_session(write=True) as conn:
        ph = ",".join("?" for _ in ids)
        res = conn.execute(
            f"UPDATE media SET favorited = ?, updated_at = ? WHERE id IN ({ph})",
            [val, now, *ids],
        )
        bump_data_rev(conn)
    return {"updated": int(res.rowcount or 0), "favorited": body.favorited}


def _delete_console_capture(cli, row) -> None:
    if isinstance(cli, Ava1Provider):
        cli.delete_file(row["ps5_path"], expected_size=int(row["ps5_size"] or 0))
    else:
        cli.delete_file(row["ps5_path"])


def _delete_single_media_item(media_id: str, scope: str, cli=None) -> tuple[bool, str]:
    """Delete one media item under per-media lock; return (deleted_ok, error_msg)."""
    with media_item_lock(media_id):
        with db_session() as conn:
            row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
        if not row:
            return False, "media not found"
        item = dict(row)

        if scope in ("ps5", "both") and item["ps5_exists"]:
            own_cli = cli is None
            pcli = cli or create_provider()
            try:
                if not pcli.probe_online():
                    return False, "PS5 当前离线，无法删除主机上的原文件"
                _delete_console_capture(pcli, item)
            except ProviderError as exc:
                return False, str(exc)
            finally:
                if own_cli:
                    pcli.close()

        if scope in ("nas", "both"):
            for col in ("local_path", "thumb_path"):
                rel = item.get(col)
                if rel:
                    (DATA_DIR / rel).unlink(missing_ok=True)

        now = int(time.time())
        has_local = bool(item.get("local_path")) and (DATA_DIR / item["local_path"]).exists()
        with db_session(write=True) as conn:
            if scope == "both":
                conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
            elif scope == "ps5":
                if not has_local or item.get("deleted_from_nas"):
                    conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
                else:
                    conn.execute(
                        "UPDATE media SET ps5_exists = 0, updated_at = ? WHERE id = ?",
                        (now, media_id),
                    )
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
            bump_data_rev(conn)
        return True, ""


@app.post("/api/media/batch/delete")
def batch_delete(body: BatchDeleteReq, request: Request) -> dict:
    require_admin(request)
    ids = [str(x).strip() for x in body.ids if str(x).strip()]
    if not ids:
        return {"deleted": 0, "errors": []}

    cli = create_provider() if body.scope in ("ps5", "both") else None
    deleted = 0
    errors: list[str] = []
    try:
        if cli is not None and not cli.probe_online():
            raise HTTPException(503, "PS5 当前离线，无法批量删除主机文件")
        for mid in ids:
            ok, err = _delete_single_media_item(mid, body.scope, cli=cli)
            if ok:
                deleted += 1
            elif err:
                errors.append(f"{mid}: {err}")
    finally:
        if cli is not None:
            cli.close()
    return {"deleted": deleted, "errors": errors}


@app.delete("/api/media/{media_id}")
def delete_media(
    media_id: str,
    request: Request,
    scope: Literal["nas", "ps5", "both"] = Query("nas"),
) -> dict:
    require_admin(request)
    with db_session() as conn:
        row = conn.execute("SELECT id FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(404, "media not found")
    ok, err = _delete_single_media_item(media_id, scope)
    if not ok:
        status_code = 503 if "离线" in err else 502
        raise HTTPException(status_code, err)
    return {"ok": True, "id": media_id, "scope": scope}


_GAME_ASSET_BUCKETS = {"characters", "weapons", "vehicles", "animals", "collectibles"}
_GAME_ASSET_EXT_MIME = {
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
}


@app.get("/api/game-assets/{title_id}/{bucket}/{filename}")
def get_game_asset(title_id: str, bucket: str, filename: str) -> Response:
    """Serve a local override or a bundled compendium image."""
    tid = title_id.strip().upper()
    if not re.match(r"^(PPSA|CUSA)\d{5}$", tid):
        raise HTTPException(400, "invalid title_id")
    if bucket not in _GAME_ASSET_BUCKETS:
        raise HTTPException(404, "asset bucket not found")
    if not re.match(r"^[A-Za-z0-9._-]+$", filename) or ".." in filename:
        raise HTTPException(400, "invalid filename")
    ext = Path(filename).suffix.lower()
    mime = _GAME_ASSET_EXT_MIME.get(ext)
    if not mime:
        raise HTTPException(404, "unsupported asset type")
    for directory in game_asset_dirs(tid, bucket):
        root = directory.resolve()
        fp = (root / filename).resolve()
        if _is_under_dir(fp, root) and fp.is_file():
            return FileResponse(fp, media_type=mime, headers={"Cache-Control": "public, max-age=604800"})
    raise HTTPException(404, "asset not found")


@app.get("/api/media/{media_id}/thumb")
def get_media_thumb(media_id: str) -> Response:
    with db_session() as conn:
        row = conn.execute("SELECT thumb_path, deleted_from_nas FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row or int(row["deleted_from_nas"]) == 1 or not row["thumb_path"]:
        raise HTTPException(404, "thumbnail not found")
    fp = (DATA_DIR / row["thumb_path"]).resolve()
    if not _is_under_dir(fp, THUMBS_DIR) or not fp.is_file():
        raise HTTPException(404, "thumbnail missing")
    return FileResponse(fp, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


def _resolve_media_file(media_id: str) -> tuple[dict, Path]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not row:
        raise HTTPException(404, "media not found")
    item = dict(row)
    if int(item.get("deleted_from_nas") or 0) == 1:
        raise HTTPException(404, "archived copy was deleted")

    local_rel = item.get("local_path")
    if local_rel:
        cand = (DATA_DIR / local_rel).resolve()
        allowed_root = SCREENSHOTS_DIR if item["kind"] == "screenshot" else VIDEOS_DIR
        if _is_under_dir(cand, allowed_root) and cand.is_file():
            return item, cand

    if item["kind"] == "video" and item["ps5_exists"]:
        try:
            fp = fetch_video_on_demand(item)
            return item, fp.resolve()
        except ProviderError as exc:
            raise HTTPException(503, str(exc)) from exc
    raise HTTPException(404, "media file not available locally")


def _stream_range(fp: Path, media_type: str, range_header: str | None) -> Response:
    file_size = fp.stat().st_size
    if file_size <= 0:
        raise HTTPException(404, "media file is empty")
    start = 0
    end = file_size - 1
    status_code = 200

    if range_header:
        m = _RANGE_RE.match(range_header.strip())
        if not m:
            raise HTTPException(416, "Invalid Range header")
        g1, g2 = m.group(1), m.group(2)
        if g1 == "" and g2 == "":
            raise HTTPException(416, "Invalid Range header")
        try:
            if g1 == "":
                suffix = int(g2)
                if suffix <= 0:
                    return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
                start = max(0, file_size - suffix)
            else:
                start = int(g1)
                if g2:
                    end = min(int(g2), file_size - 1)
        except ValueError as exc:
            raise HTTPException(416, "Invalid Range header") from exc
        if start >= file_size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        status_code = 206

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
        "Cache-Control": "private, max-age=3600",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
    return StreamingResponse(iter_chunks(), status_code=status_code, media_type=media_type, headers=headers)


@app.get("/api/media/{media_id}/file")
def get_media_file(media_id: str, request: Request) -> Response:
    item, fp = _resolve_media_file(media_id)
    with db_session(write=True) as conn:
        conn.execute("UPDATE media SET last_accessed_at = ? WHERE id = ?", (int(time.time()), media_id))
    if item["kind"] == "screenshot":
        return FileResponse(fp, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    return _stream_range(fp, _video_media_type(fp), request.headers.get("range"))


@app.get("/api/media/{media_id}/download")
def download_media_file(media_id: str) -> Response:
    item, fp = _resolve_media_file(media_id)
    ext = ".jpg" if item["kind"] == "screenshot" else (fp.suffix.lower() or ".mp4")
    stem = Path(item["filename"]).stem
    dl_name = f"{stem}{ext}"
    ctype = "image/jpeg" if item["kind"] == "screenshot" else _video_media_type(fp)
    return FileResponse(fp, media_type=ctype, filename=dl_name, headers={"Cache-Control": "private, no-cache"})


@app.get("/api/assets/{subpath:path}")
def get_asset(subpath: str) -> Response:
    target = (ASSETS_DIR / subpath).resolve()
    if not _is_under_dir(target, ASSETS_DIR) or not target.is_file():
        raise HTTPException(404, "asset not found")
    ctype, _ = mimetypes.guess_type(str(target))
    return FileResponse(
        target,
        media_type=ctype or "application/octet-stream",
        headers={"Cache-Control": "public, max-age=604800"},
    )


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
        candidates, excluded_lite = cleanup_candidates(conn, "all", 0)
        ss_cnt = conn.execute("SELECT COUNT(*) FROM media WHERE kind='screenshot' AND archived=1").fetchone()[0]
        vid_cnt = conn.execute("SELECT COUNT(*) FROM media WHERE kind='video' AND archived=1").fetchone()[0]
        evicted_cnt = conn.execute(
            "SELECT COUNT(*) FROM media WHERE kind='video' AND archived=0 AND ps5_exists=1 AND deleted_from_nas=0"
        ).fetchone()[0]
        protected_vid_cnt = conn.execute(
            "SELECT COUNT(*) FROM media WHERE kind='video' AND archived=1 AND ps5_exists=0 AND deleted_from_nas=0"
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
            "protected_videos": int(protected_vid_cnt),
        },
        "ps5_reclaimable": {
            "count": len(candidates),
            "bytes": sum(int(c["ps5_size"] or 0) for c in candidates),
            "excluded_lite": excluded_lite,
        },
        "settings": _serialize_settings(settings),
        "sync_runs": runs,
    }


@app.get("/api/settings/preview-impact")
def preview_settings_impact(
    video_cache_limit_mb: int | None = Query(None),
    storage_profile: Literal["lite", "balanced", "archive"] | None = Query(None),
) -> dict:
    limit_mb = video_cache_limit_mb
    if storage_profile is not None:
        limit_mb = int(STORAGE_PROFILES[storage_profile]["video_cache_limit_mb"])
    if limit_mb is None:
        return {"would_evict": 0, "would_free_bytes": 0, "protected_remaining": 0}
    return preview_video_cache_eviction(limit_mb, active_leases=active_media_lease_ids())


@app.patch("/api/settings")
def update_settings(body: SettingsReq, request: Request) -> dict:
    require_admin(request)
    if body.video_cache_limit_mb is not None:
        if body.video_cache_limit_mb != 0 and body.video_cache_limit_mb < 512:
            raise HTTPException(400, "视频缓存上限须为 0（不限）或至少 512 MB")
    if body.sync_interval_sec is not None:
        if body.sync_interval_sec != 0 and body.sync_interval_sec < 300:
            raise HTTPException(400, "同步周期须为 0（仅事件/手动）或至少 300 秒")

    run_evict = False
    with db_session(write=True) as conn:
        if body.storage_profile is not None:
            preset = STORAGE_PROFILES[body.storage_profile]
            set_setting("storage_profile", body.storage_profile, conn=conn)
            set_setting("screenshot_max_width", preset["screenshot_max_width"], conn=conn)
            set_setting("auto_archive_videos", "1" if preset["auto_archive_videos"] else "0", conn=conn)
            set_setting("video_cache_limit_mb", preset["video_cache_limit_mb"], conn=conn)
            run_evict = True
        if body.video_cache_limit_mb is not None:
            set_setting("video_cache_limit_mb", body.video_cache_limit_mb, conn=conn)
            run_evict = True
        if body.sync_interval_sec is not None:
            set_setting("sync_interval_sec", body.sync_interval_sec, conn=conn)
        if body.preferred_lang is not None and body.preferred_lang.strip():
            set_setting("preferred_lang", body.preferred_lang.strip(), conn=conn)
        if body.ui_lang is not None:
            set_setting("ui_lang", body.ui_lang, conn=conn)
        if body.ui_theme is not None:
            set_setting("ui_theme", body.ui_theme, conn=conn)
        bump_data_rev(conn)

    evict_res = enforce_video_cache_limit(active_leases=active_media_lease_ids()) if run_evict else None
    return {"ok": True, "settings": _serialize_settings(get_settings()), "eviction": evict_res}


@app.get("/api/storage/ps5-cleanup/preview")
def preview_ps5_cleanup(
    kind: Literal["all", "screenshot", "video"] = Query("all"),
    older_than_days: int = Query(0, ge=0),
) -> dict:
    with db_session() as conn:
        candidates, excluded_lite = cleanup_candidates(conn, kind, older_than_days)
    manifest_id = uuid.uuid4().hex[:16]
    now = time.time()
    with _MANIFEST_LOCK:
        for k in [mid for mid, entry in _CLEANUP_MANIFESTS.items() if now - entry[0] > 900]:
            _CLEANUP_MANIFESTS.pop(k, None)
        _CLEANUP_MANIFESTS[manifest_id] = (now, kind, older_than_days, {
            c["id"]: (c["ps5_path"], c["ps5_size"], c["captured_at"]) for c in candidates
        })

    return {
        "manifest_id": manifest_id,
        "kind": kind,
        "older_than_days": older_than_days,
        "count": len(candidates),
        "bytes": sum(int(c["ps5_size"] or 0) for c in candidates),
        "screenshots": sum(1 for c in candidates if c["kind"] == "screenshot"),
        "videos": sum(1 for c in candidates if c["kind"] == "video"),
        "excluded_lite": excluded_lite,
        "sample_names": [c["filename"] for c in candidates[:6]],
    }


@app.post("/api/storage/ps5-cleanup")
def execute_ps5_cleanup(body: CleanupReq, request: Request) -> dict:
    require_admin(request)
    if not body.confirm:
        raise HTTPException(400, "请先确认后再删除 PS5 上的已归档文件")

    with _MANIFEST_LOCK:
        entry = _CLEANUP_MANIFESTS.pop(body.manifest_id, None)
    if not entry or (time.time() - entry[0]) > 900 or entry[1:3] != (body.kind, body.older_than_days):
        raise HTTPException(409, "清理预览清单已过期或条件不同，请重新预览")
    manifest = entry[3]

    with db_session() as conn:
        candidates, _ = cleanup_candidates(conn, body.kind, body.older_than_days)
    candidates = [c for c in candidates if c["id"] in manifest]
    if not candidates:
        return {"deleted": 0, "freed_bytes": 0, "errors": [], "skipped": 0}

    cli = create_provider()
    deleted = 0
    freed = 0
    skipped = 0
    errors = []
    try:
        if not cli.probe_online():
            raise HTTPException(503, "PS5 当前离线，无法清理主机空间")
        now = int(time.time())
        for item in candidates:
            mid = item["id"]
            with media_item_lock(mid):
                with db_session() as conn:
                    latest = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
                local = (DATA_DIR / latest["local_path"]) if latest and latest["local_path"] else None
                if (
                    not latest
                    or not latest["ps5_exists"]
                    or not latest["archived"]
                    or latest["deleted_from_nas"]
                    or (latest["archive_quality"] or "full") != "full"
                    or (latest["ps5_path"], latest["ps5_size"], latest["captured_at"]) != manifest[mid]
                    or local is None
                    or not local.is_file()
                ):
                    skipped += 1
                    continue
                try:
                    if local.stat().st_size != int(latest["local_size"] or 0):
                        skipped += 1
                        continue
                    _delete_console_capture(cli, latest)
                    with db_session(write=True) as conn:
                        conn.execute(
                            "UPDATE media SET ps5_exists = 0, updated_at = ? WHERE id = ?",
                            (now, mid),
                        )
                    deleted += 1
                    freed += int(latest["ps5_size"] or 0)
                except ProviderError as exc:
                    errors.append(f"{latest['filename']}: {exc}")
        if deleted > 0:
            bump_data_rev()
    finally:
        cli.close()

    return {"deleted": deleted, "freed_bytes": freed, "errors": errors, "skipped": skipped}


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
