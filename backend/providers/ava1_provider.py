"""Library sync and capture cleanup through an already paired PS5 helper."""

from __future__ import annotations

import re
import shutil
import time
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image

from ..ava1_status import (
    HelperReadError, delete_helper_capture, read_helper_fs_bytes, read_helper_fs_list, read_helper_status, stream_helper_file,
)
from .base import ProviderError
from .filesystem import FilesystemConsoleProvider

_MAX_BYTES = 32 * 1024 * 1024  # Matches the probe's bounded fs-read limit.
_USER_PATH = re.compile(
    r"/user/home/[0-9a-fA-F]{8}(?:/username\.dat|/trophy2/nobackup/data(?:/NPWR[0-9]{5}_[0-9]{2}(?:/TRPTITLE\.DAT)?)?)?"
)
_TROPHY_PATH = re.compile(r"/user/trophy2/nobackup/conf/NPWR[0-9]{5}_[0-9]{2}(?:/TROPHY\.UCP)?")
_APP_PATH = re.compile(r"/user/appmeta(?:/external)?(?:/(?:PPSA|CUSA)[0-9]{5}(?:/(?:param\.json|icon0\.png|pic[01]\.png))?)?")
_UDS_PATH = re.compile(
    r"/user/home/[0-9a-fA-F]{8}/np_uds/nobackup/(?:events(?:/(?:PPSA|CUSA)[0-9]{5}_[0-9]{2}(?:/events\.dat)?)?|stats(?:/NPWR[0-9]{5}_[0-9]{2}(?:/stats\.dat)?)?)"
)
_NPBIND_SYS_PATH = re.compile(
    r"/system_data/priv/appmeta(?:/external)?/(?:PPSA[0-9]{5}/trophy2|CUSA[0-9]{5})/npbind\.dat"
)
_NPBIND_USER_PATH = re.compile(r"/user/app/PPSA[0-9]{5}/sce_sys/trophy2/npbind\.dat")
_PS4_TROPHY_CONF_PATH = re.compile(
    r"/user/trophy/conf(?:/NPWR[0-9]{5}_[0-9]{2}(?:/(?:TROPHY\.TRP|TRPPARAM\.INI))?)?"
)
_PS4_TROPHY_DATA_PATH = re.compile(
    r"/user/home/[0-9a-fA-F]{8}/trophy/data(?:/NPWR[0-9]{5}_[0-9]{2})?"
)
_PS4_TROPHY_DUMP_PATH = re.compile(
    r"/data/playvault_trophy(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*"
)
_MAX_VIDEO_BYTES = 16 * 1024**3
_OPTIONAL_READ = {"path_error", "file_too_large"}
_APPDB_DIR = "/system_data/priv/mms"
_APPDB_FILES = frozenset({"app.db", "app.db-wal", "app.db-shm"})
_AVATAR_PATH = re.compile(r"/system_data/priv/cache/profile/0x[0-9A-F]{8}/(?:avatar|picture)\.png")


def _avatar_png(raw: bytes) -> bytes | None:
    # Sony may cache a JPEG under a .png filename. PlayVault stores PNG so the
    # URL and served content type agree.
    try:
        with Image.open(BytesIO(raw)) as image:
            if max(image.size) > 4096:
                return None
            if image.format == "PNG":
                image.verify()
                return raw
            if image.format == "JPEG":
                image.thumbnail((512, 512))
                out = BytesIO()
                image.convert("RGB").save(out, format="PNG")
                return out.getvalue()
    except (ValueError, OSError, Image.DecompressionBombError):
        pass
    return None


class Ava1Provider(FilesystemConsoleProvider):
    provider_name = "ava1"

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port

    def capabilities(self) -> dict:
        return {
            "provider": self.provider_name,
            "activity": True,
            "delete": True,
            "videos": True,
            "appdb": True,
            "ps4_trophy_definitions": True,
            "ps4_trophy_states": True,
        }

    def probe_online(self) -> bool:
        return (read_helper_status(self.host, self.port) or {}).get("state") == "reachable"

    def get_activity(self) -> dict:
        return self.activity_from_status(read_helper_status(self.host, self.port, include_titles=True) or {})

    @staticmethod
    def activity_from_status(status: dict) -> dict:
        current = status.get("activity") or {}
        titles = status.get("titles")
        return {
            "current_title": current.get("title_id", ""),
            "current_known": current.get("state") in {"game", "no_reported_title"},
            "titles": titles if isinstance(titles, list) else [],
        }

    @staticmethod
    def _validate_path(path: str) -> None:
        if any(not part or part in {".", ".."} for part in path[1:].split("/")):
            raise ProviderError("Invalid PS5 path")
        if not (
            path in {"/user/home", "/user/av_contents/photo"}
            or path == "/user/av_contents/video"
            or path.startswith(("/user/av_contents/photo/", "/user/av_contents/video/"))
            or _USER_PATH.fullmatch(path)
            or _TROPHY_PATH.fullmatch(path)
            or _APP_PATH.fullmatch(path)
            or _UDS_PATH.fullmatch(path)
            or _AVATAR_PATH.fullmatch(path)
            or _NPBIND_USER_PATH.fullmatch(path)
            or _PS4_TROPHY_CONF_PATH.fullmatch(path)
            or _PS4_TROPHY_DATA_PATH.fullmatch(path)
            or _PS4_TROPHY_DUMP_PATH.fullmatch(path)
        ):
            raise ProviderError("This path is outside the AVA1 preview's sync scope")

    def list_dir(self, path: str) -> list[dict]:
        self._validate_path(path)
        return self._list(path)

    def list_appdb_files(self) -> list[dict]:
        return [row for row in self._list(_APPDB_DIR) if row["kind"] == "file" and row["name"] in _APPDB_FILES]

    def _list(self, path: str) -> list[dict]:
        result = read_helper_fs_list(self.host, self.port, path)
        if not result.get("ok"):
            err = result.get("error") or {}
            raise ProviderError(f"AVA1 list: {err.get('reason', 'unknown_error')}")
        entries = result["entries"]
        seen = set()
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if (not isinstance(name, str) or not name or "/" in name or "\\" in name
                or name in {".", ".."} or name in seen or not isinstance(entry.get("kind"), str)):
                raise ProviderError("Invalid entry in AVA1 directory listing")
            seen.add(name)
            if any(type(entry.get(k)) is not int or entry[k] < 0 for k in ("size", "mtime")):
                raise ProviderError("Invalid metadata in AVA1 directory listing")
        return [entry for entry in entries if entry.get("kind") in {"file", "dir"}]

    def _read(self, path: str, limit: int, timeout_sec: float) -> bytes:
        self._validate_path(path)
        return read_helper_fs_bytes(self.host, self.port, path, min(limit, _MAX_BYTES), timeout_sec=timeout_sec)

    def read_bytes(self, path: str, max_bytes: int = 4 * 1024 * 1024) -> bytes | None:
        try:
            return self._read(path, max_bytes, 30.0)
        except HelperReadError as exc:
            if exc.reason in _OPTIONAL_READ:
                return None
            raise ProviderError(str(exc)) from exc
        except (OSError, RuntimeError) as exc:
            raise ProviderError(str(exc)) from exc

    def download_file(
        self, src_path: str, dest_file: Path, unsafe_read: bool = False, timeout_sec: float = 300.0
    ) -> Path:
        if not unsafe_read:
            self._validate_path(src_path)
        elif not (
            (src_path.rpartition("/")[0] == _APPDB_DIR and src_path.rpartition("/")[2] in _APPDB_FILES)
            or _NPBIND_SYS_PATH.fullmatch(src_path)
        ):
            raise ProviderError("Only the official playtime database or npbind metadata can be read through this scope")
        video = src_path.startswith("/user/av_contents/video/")
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=dest_file.parent, prefix=".ava1-", delete=False) as f:
            temp = Path(f.name)
            try:
                if video:
                    expected = self._video_info(src_path)
                    size = expected["size"]
                    if not 0 < size <= _MAX_VIDEO_BYTES or size > shutil.disk_usage(dest_file.parent).free:
                        raise ProviderError("Video exceeds the AVA1 size limit or available space")
                    stream_helper_file(self.host, self.port, src_path, f, size, timeout_sec)
                    if f.tell() != size or self._video_info(src_path) != expected:
                        raise ProviderError("The PS5 video changed during transfer")
                elif unsafe_read:
                    f.write(read_helper_fs_bytes(self.host, self.port, src_path, _MAX_BYTES,
                                                  unsafe_read=True, timeout_sec=timeout_sec))
                else:
                    f.write(self._read(src_path, _MAX_BYTES, timeout_sec))
                f.close()
                temp.replace(dest_file)
            except (OSError, RuntimeError) as exc:
                raise ProviderError(str(exc)) from exc
            finally:
                temp.unlink(missing_ok=True)
        return dest_file

    def _video_info(self, path: str) -> dict:
        parent, _, filename = path.rpartition("/")
        for entry in self.list_dir(parent):
            if entry["name"] == filename and entry["kind"] == "file":
                return entry
        raise ProviderError("Video is no longer available on PS5")

    def get_avatar_bytes(self, uid: int) -> bytes | None:
        if not 0 < uid <= 0xFFFFFFFF:
            return None
        for filename in ("avatar.png", "picture.png"):
            path = f"/system_data/priv/cache/profile/0x{uid:08X}/{filename}"
            try:
                image = self._read(path, 2 * 1024 * 1024, 8.0)
            except HelperReadError as exc:
                if exc.reason in {"path_error", "file_too_large", "io_error"}:
                    continue
                break
            except (OSError, RuntimeError):
                break
            if png := _avatar_png(image):
                return png
        return None

    def delete_file(self, ps5_path: str, *, expected_size: int = 0) -> dict:
        try:
            return delete_helper_capture(self.host, self.port, ps5_path, expected_size)
        except HelperReadError as exc:
            if exc.reason == "capture_changed":
                raise ProviderError("PS5 上的原文件与归档记录不一致，请同步后重试") from exc
            raise ProviderError(f"PS5 媒体清理失败：{exc}") from exc

    def test_connection(self) -> dict:
        start = time.monotonic()
        status = read_helper_status(self.host, self.port) or {}
        profiles = []
        ok = False
        detail = status.get("reason") or status.get("state") or "disabled"
        if status.get("state") == "reachable":
            try:
                profiles = self.get_profiles()
                ok = bool(profiles)
                detail = "AVA1" if ok else "No PS5 user profiles found"
            except ProviderError as exc:
                detail = str(exc)
        return {
            "ok": ok,
            "latency_ms": int((time.monotonic() - start) * 1000),
            "detail": detail,
            "capabilities": self.capabilities(),
            "profiles": profiles,
        }
