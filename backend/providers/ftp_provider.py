"""Standalone ultra-stable FTP provider for jailbroken PS5 (ftpsrv / etaHEN)."""

from __future__ import annotations

import ftplib
import io
import re
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, TypeVar

from .base import ConsoleProvider, ProviderError

_T = TypeVar("_T")
_HEX_UID_RE = re.compile(r"^[0-9a-fA-F]{8}$")
_TITLE_DIR_RE = re.compile(r"^(PPSA|CUSA)\d{5}$")
_SCREENSHOT_EXTS = {".jxr", ".jpg", ".jpeg", ".png"}
_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov"}
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_unix_list_time(mon_s: str, day_s: str, tail_s: str) -> int:
    mon = _MONTHS.get(mon_s.lower())
    if not mon:
        return 0
    try:
        day = int(day_s)
        now = datetime.now(timezone.utc)
        if ":" in tail_s:
            hh, mm = map(int, tail_s.split(":", 1))
            dt = datetime(now.year, mon, day, hh, mm, tzinfo=timezone.utc)
            if (dt - now).total_seconds() > 2 * 86400:
                dt = datetime(now.year - 1, mon, day, hh, mm, tzinfo=timezone.utc)
            return max(0, int(dt.timestamp()))
        year = int(tail_s)
        return max(0, int(datetime(year, mon, day, tzinfo=timezone.utc).timestamp()))
    except (ValueError, TypeError):
        return 0


def parse_unix_list_lines(lines: list[str]) -> list[dict]:
    """Parse POSIX `LIST` output returned by ftpsrv / etaHEN FTP."""
    entries: list[dict] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("total "):
            continue
        parts = line.split(None, 8)
        if len(parts) < 9:
            continue
        perms = parts[0]
        if perms[0] not in ("d", "-", "l"):
            continue
        name = parts[8]
        if perms[0] == "l" and " -> " in name:
            name = name.split(" -> ", 1)[0]
        if name in (".", ".."):
            continue
        try:
            size = int(parts[4])
        except ValueError:
            size = 0
        mtime = _parse_unix_list_time(parts[5], parts[6], parts[7])
        kind = "dir" if perms[0] == "d" else "file"
        entries.append({"name": name, "kind": kind, "size": size, "mtime": mtime})
    return entries


def _parse_mlsd_time(val: str) -> int:
    if not val:
        return 0
    core = val.split(".", 1)[0]
    try:
        dt = datetime.strptime(core, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        return max(0, int(dt.timestamp()))
    except ValueError:
        return 0


class FtpProvider(ConsoleProvider):
    """Single-connection serialized FTP client with circuit breaker & gentle pacing."""

    provider_name = "ftp"

    def __init__(
        self,
        host: str,
        port: int = 2121,
        user: str = "anonymous",
        password: str = "",
        timeout: float = 15.0,
    ) -> None:
        self.host = host.strip()
        self.port = int(port or 2121)
        self.user = user or "anonymous"
        self.password = password or ""
        self.timeout = timeout
        self._lock = threading.RLock()
        self._ftp: ftplib.FTP | None = None
        self._consecutive_failures = 0

    def capabilities(self) -> dict:
        return {"provider": "ftp", "launch": False, "activity": False, "delete": True}

    def probe_online(self) -> bool:
        """Raw TCP handshake probe (zero FTP login churn when console is off)."""
        if not self.host:
            return False
        try:
            with socket.create_connection((self.host, self.port), timeout=2.5):
                return True
        except OSError:
            return False

    def close(self) -> None:
        with self._lock:
            self._drop_conn()

    def _drop_conn(self) -> None:
        if self._ftp is not None:
            try:
                self._ftp.close()
            except Exception:
                pass
            self._ftp = None

    def _connect(self) -> ftplib.FTP:
        if not self.host:
            raise ProviderError("未配置 PS5 IP 地址")
        ftp = ftplib.FTP()
        ftp.connect(self.host, self.port, timeout=self.timeout)
        ftp.login(self.user, self.password)
        ftp.set_pasv(True)
        try:
            ftp.voidcmd("TYPE I")
        except Exception:
            pass
        self._ftp = ftp
        self._consecutive_failures = 0
        return ftp

    def _ensure_conn(self) -> ftplib.FTP:
        if self._consecutive_failures >= 2:
            raise ProviderError("circuit_open: 主机 FTP 连续失败，已熔断本次同步")
        if self._ftp is None:
            return self._connect()
        return self._ftp

    def _run_ftp(self, fn: Callable[[ftplib.FTP], _T], missing_ok: bool = False) -> _T | None:
        with self._lock:
            for attempt in range(2):
                had_conn = self._ftp is not None
                try:
                    ftp = self._ensure_conn()
                    res = fn(ftp)
                    self._consecutive_failures = 0
                    return res
                except ProviderError:
                    raise
                except ValueError:
                    # Aborted mid-stream (e.g. max_bytes exceeded): drop stale control stream
                    self._drop_conn()
                    raise
                except ftplib.error_perm as exc:
                    msg = str(exc)
                    # Only treat 550 as non-fatal missing file when explicitly requested
                    if missing_ok and msg.startswith("550"):
                        self._consecutive_failures = 0
                        return None
                    if msg.startswith("550"):
                        self._consecutive_failures = 0
                    raise ProviderError(f"FTP 错误: {msg}") from exc
                except (OSError, EOFError, ftplib.error_temp, ftplib.error_proto, ftplib.error_reply) as exc:
                    self._drop_conn()
                    if attempt == 0 and had_conn:
                        continue
                    self._consecutive_failures += 1
                    raise ProviderError(f"FTP 连接失败: {exc}") from exc
            raise ProviderError("FTP 请求失败")

    def list_dir(self, path: str) -> list[dict]:
        def _op(ftp: ftplib.FTP) -> list[dict]:
            try:
                entries: list[dict] = []
                for name, facts in ftp.mlsd(path):
                    if name in (".", ".."):
                        continue
                    ftype = str(facts.get("type") or "").lower()
                    if ftype in ("cdir", "pdir"):
                        continue
                    kind = "dir" if ftype == "dir" else "file"
                    size = int(facts.get("size") or 0) if str(facts.get("size") or "").isdigit() else 0
                    mtime = _parse_mlsd_time(str(facts.get("modify") or ""))
                    entries.append({"name": name, "kind": kind, "size": size, "mtime": mtime})
                return entries
            except ftplib.error_perm as exc:
                # 500/502/504 mean MLSD unsupported -> fall back to LIST; 550 should propagate
                code = str(exc)[:3]
                if code == "550":
                    raise
                lines: list[str] = []
                ftp.retrlines(f"LIST {path}", lines.append)
                return parse_unix_list_lines(lines)

        res = self._run_ftp(_op, missing_ok=False)
        if res is None:
            raise ProviderError(f"目录不存在或无法访问: {path}")
        return res

    def read_bytes(self, path: str, max_bytes: int = 4 * 1024 * 1024) -> bytes | None:
        def _op(ftp: ftplib.FTP) -> bytes:
            buf = io.BytesIO()
            total = 0

            def _write(chunk: bytes) -> None:
                nonlocal total
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("file exceeds max_bytes")
                buf.write(chunk)

            ftp.retrbinary(f"RETR {path}", _write, blocksize=65536)
            return buf.getvalue()

        try:
            return self._run_ftp(_op, missing_ok=True)
        except ValueError:
            return None

    def download_file(
        self,
        src_path: str,
        dest_file: Path,
        unsafe_read: bool = False,
        timeout_sec: float = 300.0,
    ) -> Path:
        del unsafe_read
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        part = dest_file.with_name(f".{dest_file.name}.{uuid.uuid4().hex[:8]}.part")

        def _op(ftp: ftplib.FTP) -> int:
            written = 0
            old_timeout = ftp.sock.gettimeout() if ftp.sock else self.timeout
            if ftp.sock and timeout_sec > 0:
                ftp.sock.settimeout(timeout_sec)
            try:
                with part.open("wb") as f:
                    def _write(chunk: bytes) -> None:
                        nonlocal written
                        f.write(chunk)
                        written += len(chunk)

                    ftp.retrbinary(f"RETR {src_path}", _write, blocksize=65536)
            finally:
                if ftp.sock:
                    try:
                        ftp.sock.settimeout(old_timeout)
                    except OSError:
                        pass
            return written

        try:
            written = self._run_ftp(_op, missing_ok=False) or 0
            if written <= 0:
                part.unlink(missing_ok=True)
                raise ProviderError(f"FTP 下载为空文件: {src_path}")
            part.replace(dest_file)
            if written > 1_048_576:
                time.sleep(0.05)
            return dest_file
        except Exception:
            part.unlink(missing_ok=True)
            raise

    def get_profiles(self) -> list[dict]:
        profiles: list[dict] = []
        try:
            entries = self.list_dir("/user/home")
        except ProviderError:
            return profiles

        for e in entries:
            if e["kind"] != "dir" or not _HEX_UID_RE.match(e["name"]):
                continue
            uid_hex = e["name"].lower()
            uid = int(uid_hex, 16)
            username = ""
            raw_name = self.read_bytes(f"/user/home/{uid_hex}/username.dat", max_bytes=256)
            if raw_name:
                username = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
            profiles.append({
                "uid": uid,
                "uid_hex": uid_hex,
                "username": username or f"User ({uid_hex})",
            })
        return profiles

    def get_avatar_bytes(self, uid: int) -> bytes | None:
        uid_upper = f"{int(uid):08X}"
        for fname in ("avatar.png", "picture.png"):
            raw = self.read_bytes(
                f"/system_data/priv/cache/profile/0x{uid_upper}/{fname}",
                max_bytes=2 * 1024 * 1024,
            )
            if raw:
                return raw
        return None

    def scan_installed_apps(self) -> tuple[list[dict], bool]:
        """Return (apps, scan_complete). scan_complete is False if primary /user/appmeta failed unexpectedly."""
        apps: dict[str, dict] = {}
        primary_ok = False
        for idx, root in enumerate(("/user/appmeta", "/user/appmeta/external")):
            try:
                entries = self.list_dir(root)
                if idx == 0:
                    primary_ok = True
            except ProviderError:
                continue
            for e in entries:
                if e["kind"] == "dir" and _TITLE_DIR_RE.match(e["name"]):
                    apps.setdefault(e["name"], {"title_id": e["name"], "title_name": ""})
        return list(apps.values()), primary_ok

    def get_installed_apps(self) -> list[dict]:
        apps, _ = self.scan_installed_apps()
        return apps

    def get_activity(self) -> dict:
        return {"titles": [], "current_title": ""}

    def get_app_icon(self, title_id: str) -> bytes | None:
        for root in (f"/user/appmeta/{title_id}", f"/user/appmeta/external/{title_id}"):
            raw = self.read_bytes(f"{root}/icon0.png", max_bytes=4 * 1024 * 1024)
            if raw:
                return raw
        return None

    def _walk_media(self, root: str, exts: set[str]) -> tuple[list[dict], bool]:
        items: list[dict] = []
        stack = [root]
        complete = True
        while stack:
            cur = stack.pop()
            try:
                entries = self.list_dir(cur)
            except ProviderError:
                complete = False
                continue
            for e in entries:
                name = e["name"]
                full = f"{cur.rstrip('/')}/{name}"
                if e["kind"] == "dir":
                    if name.lower() != "thumbnails":
                        stack.append(full)
                elif Path(name).suffix.lower() in exts:
                    items.append({"path": full, "size": int(e["size"] or 0), "mtime": int(e["mtime"] or 0)})
        return items, complete

    def scan_screenshots(self) -> tuple[list[dict], bool]:
        return self._walk_media("/user/av_contents/photo", _SCREENSHOT_EXTS)

    def scan_videos(self) -> tuple[list[dict], bool]:
        return self._walk_media("/user/av_contents/video", _VIDEO_EXTS)

    def list_screenshots(self) -> list[dict]:
        items, _ = self.scan_screenshots()
        return items

    def list_videos(self) -> list[dict]:
        items, _ = self.scan_videos()
        return items

    def launch_app(self, title_id: str) -> dict:
        del title_id
        raise ProviderError("当前为纯 FTP 模式，不支持远程启动游戏（需配合 ps5upload-engine）")

    def delete_file(self, ps5_path: str) -> dict:
        def _op(ftp: ftplib.FTP) -> dict:
            ftp.delete(ps5_path)
            return {"ok": True}

        res = self._run_ftp(_op, missing_ok=False)
        return res or {"ok": True}

    def test_connection(self) -> dict:
        t0 = time.time()
        try:
            with self._lock:
                self._consecutive_failures = 0
                self._drop_conn()
                self._connect()
            profiles = self.get_profiles()
            appmeta_ok = False
            media_ok = False
            try:
                self.list_dir("/user/appmeta")
                appmeta_ok = True
            except ProviderError:
                pass
            try:
                self.list_dir("/user/av_contents")
                media_ok = True
            except ProviderError:
                pass
            ms = int((time.time() - t0) * 1000)
            ok = bool(profiles or appmeta_ok)
            detail = (
                f"FTP 连接成功（{self.host}:{self.port}）"
                if ok
                else f"已登录 {self.host}:{self.port}，但未能读取 /user/home 与 /user/appmeta，请检查 FTP 根目录权限"
            )
            return {
                "ok": ok,
                "latency_ms": ms,
                "detail": detail,
                "capabilities": self.capabilities(),
                "profiles": profiles,
                "checks": {"tcp_auth": True, "profiles": bool(profiles), "appmeta": appmeta_ok, "media": media_ok},
            }
        except Exception as exc:
            ms = int((time.time() - t0) * 1000)
            return {
                "ok": False,
                "latency_ms": ms,
                "detail": str(exc),
                "capabilities": self.capabilities(),
                "profiles": [],
                "checks": {"tcp_auth": False, "profiles": False, "appmeta": False, "media": False},
            }
