"""Read GTA VI save exports from a configured source and retain newer snapshots."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from urllib.parse import urlsplit

import httpx

from .ava1_status import HelperReadError, read_helper_save_snapshot
from .config import SAVE_EXPORT_ENGINE
from .db import get_settings, set_setting
from .parsers.gta6save import GTA6_SAVE_SCHEMA_VER
from .providers import ConsoleProvider, ProviderError
from .save_import import GTA6_TITLE_ID, MAX_IMPORT_BYTES, parse_import, store_save_snapshots

_MAX_EXPORT_FILES = 16
_SCAN_LOCK = threading.Lock()
_EXPORT_NAME = re.compile(r"(?:SARC\d{4}|memory\.dat|[^/\\\x00-\x1f\x7f]{1,120}\.(?:asav|zip))", re.IGNORECASE)


def engine_save_export_enabled() -> bool:
    return bool(SAVE_EXPORT_ENGINE)


def scan_helper_saves(cfg: dict, uid: int, uid_hex: str) -> dict:
    """Consume a complete discard-only snapshot. Failures keep all prior slots."""
    if not re.fullmatch(r"[0-9a-f]{8}", uid_hex) or int(uid_hex, 16) != uid:
        raise ProviderError("无法确认存档所属的 PS5 档案")
    if not _SCAN_LOCK.acquire(blocking=False):
        raise ProviderError("正在读取存档，请稍后重试")
    try:
        try:
            raw = read_helper_save_snapshot(cfg["console_addr"], cfg["ava1_port"], uid_hex)
        except HelperReadError as exc:
            if exc.reason == "no_saves":
                return {"slots_found": 0, "slots_updated": 0, "warnings": []}
            if exc.reason == "game_running":
                raise ProviderError("请先在 PS5 上关闭 GTA VI，再更新存档") from exc
            raise ProviderError(f"PS5 存档快照读取失败：{exc}") from exc
        try:
            slots = parse_import(raw, helper_snapshot=True)
        except ValueError as exc:
            raise ProviderError("PS5 存档快照不完整或未通过校验") from exc
        return {"slots_found": len(slots), "slots_updated": store_save_snapshots(uid, GTA6_TITLE_ID, slots), "warnings": []}
    finally:
        _SCAN_LOCK.release()


def scan_engine_saves(cli: ConsoleProvider, uid: int, uid_hex: str, host: str) -> dict:
    """Reuse the existing engine's guarded GTA VI share workflow during migration."""
    if not re.fullmatch(r"[0-9a-f]{8}", uid_hex) or int(uid_hex, 16) != uid:
        raise ProviderError("无法确认存档所属的 PS5 档案")
    try:
        origin = urlsplit(SAVE_EXPORT_ENGINE)
        if origin.scheme not in {"http", "https"} or not origin.hostname or origin.username is not None:
            raise ValueError()
        if origin.path not in ("", "/") or origin.query or origin.fragment:
            raise ValueError()
    except ValueError as exc:
        raise ProviderError("存档导出服务地址必须是 HTTP 或 HTTPS 根地址") from exc

    if not _SCAN_LOCK.acquire(blocking=False):
        raise ProviderError("正在读取存档，请稍后重试")
    try:
        # The installed engine also checks that the game is closed and no other
        # save is open before sharing. Never substitute its generic close API.
        activity = cli.get_activity()
        if activity.get("current_title") == GTA6_TITLE_ID or any(
            row.get("title_id") == GTA6_TITLE_ID and row.get("session_active") is True
            for row in activity.get("titles", [])
        ):
            raise ProviderError("请先在 PS5 上关闭 GTA VI，再更新存档")
        base_url = SAVE_EXPORT_ENGINE.rstrip("/")
        folder = f"/user/home/{uid_hex}/savedata_prospero/{GTA6_TITLE_ID}"
        try:
            with httpx.Client(trust_env=False, timeout=httpx.Timeout(120, connect=5)) as client:
                with client.stream(
                    "POST", base_url + "/api/save-backup/share",
                    headers={"Origin": base_url},
                    json={"addr": host, "folder": folder},
                ) as response:
                    response.raise_for_status()
                    raw = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        if len(raw) + len(chunk) > MAX_IMPORT_BYTES:
                            raise ProviderError("存档导出超过读取上限")
                        raw.extend(chunk)
        except httpx.HTTPStatusError as exc:
            raise ProviderError(f"存档导出服务未返回副本（HTTP {exc.response.status_code}）") from exc
        except httpx.RequestError as exc:
            raise ProviderError("无法连接存档导出服务") from exc
        try:
            slots = parse_import(bytes(raw))
        except ValueError as exc:
            raise ProviderError("导出文件中未找到可解析的 GTA VI 剧情存档") from exc
        updated = store_save_snapshots(uid, GTA6_TITLE_ID, slots)
        return {"slots_found": len(slots), "slots_updated": updated, "warnings": []}
    finally:
        _SCAN_LOCK.release()


def scan_ftp_saves(cli: ConsoleProvider, cfg: dict, uid: int, uid_hex: str) -> dict:
    """Read an explicit per-profile FTP export directory. Never writes to the PS5."""
    root = cfg["ftp_save_root"]
    if not root:
        raise ProviderError("请先在连接设置中填写 FTP 存档导出目录")
    if not re.fullmatch(r"[0-9a-f]{8}", uid_hex) or int(uid_hex, 16) != uid:
        raise ProviderError("无法确认存档所属的 PS5 档案")
    if not _SCAN_LOCK.acquire(blocking=False):
        raise ProviderError("正在读取 FTP 存档，请稍后重试")
    try:
        folder = f"{root}/{uid_hex}/{GTA6_TITLE_ID}"
        source = f'{cfg["console_addr"]}:{cfg["ftp_port"]}:{folder}'
        key = f"ftp_save_index_{uid}_{hashlib.sha256(source.encode()).hexdigest()[:16]}"
        try:
            old_index = json.loads(get_settings().get(key, "{}"))
        except ValueError:
            old_index = {}
        if not isinstance(old_index, dict):
            old_index = {}

        files = [
            (int(row["mtime"]), str(row["name"]), int(row["size"]))
            for row in cli.list_dir(folder)
            if row["kind"] == "file" and _EXPORT_NAME.fullmatch(str(row["name"]))
        ]
        files = sorted(files, reverse=True)[:_MAX_EXPORT_FILES]
        index = {name: old_index[name] for _, name, _ in files if name in old_index}
        seen_slots: set[str] = set()
        warnings: list[str] = []
        updated = 0
        transfer_bytes = 0
        for stamp, name, size in files:
            if not 0 < size <= MAX_IMPORT_BYTES:
                warnings.append(f"{name}: 文件大小超出支持范围")
                continue
            signature = [stamp, size, GTA6_SAVE_SCHEMA_VER]
            if stamp > 0 and index.get(name) == signature:
                continue
            if transfer_bytes + size > MAX_IMPORT_BYTES:
                continue
            transfer_bytes += size
            try:
                raw = cli.read_bytes(f"{folder}/{name}", max_bytes=size)
                if raw is None or len(raw) != size:
                    warnings.append(f"{name}: 文件尚未完整，稍后重试")
                    continue
                slots = parse_import(raw)
            except (ValueError, ProviderError):
                warnings.append(f"{name}: 未能读取为有效的 GTA VI 剧情存档")
                continue
            updated += store_save_snapshots(uid, GTA6_TITLE_ID, slots)
            seen_slots.update(slot["slot_name"] for slot in slots)
            if stamp > 0:
                index[name] = signature
        if index != old_index:
            set_setting(key, json.dumps(index, ensure_ascii=False, separators=(",", ":")))
        return {"slots_found": len(seen_slots), "slots_updated": updated, "warnings": warnings}
    finally:
        _SCAN_LOCK.release()
