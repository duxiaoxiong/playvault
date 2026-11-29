"""Optional enhanced provider wrapping ps5upload-engine HTTP API (:19113)."""

from __future__ import annotations

import time
import urllib.parse
from pathlib import Path

from ..ps5_client import EngineError, PS5Client
from .base import ConsoleProvider, ProviderError, lookup_public_title_name


class PS5UploadProvider(ConsoleProvider):
    """Uses an existing ps5upload-engine container for PS5 access + live launch/activity."""

    provider_name = "ps5upload"

    def __init__(self, engine_url: str, console_addr: str) -> None:
        self.engine_url = engine_url.rstrip("/")
        self.console_addr = console_addr.strip()
        self._cli = PS5Client(engine_url=self.engine_url, console_addr=self.console_addr)

    def capabilities(self) -> dict:
        return {"provider": "ps5upload", "launch": True, "activity": True, "delete": True}

    def close(self) -> None:
        self._cli.close()

    def probe_online(self) -> bool:
        if not self.engine_url or not self.console_addr:
            return False
        return bool(self._cli.probe_status())

    def get_profiles(self) -> list[dict]:
        try:
            info = self._cli.get_profile_info()
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc
        users = info.get("users") or []
        profiles: list[dict] = []
        for u in users:
            uid = u.get("uid")
            if uid is None:
                continue
            profiles.append({
                "uid": int(uid),
                "uid_hex": f"{int(uid):08x}",
                "username": str(u.get("username") or "Player"),
            })
        if not profiles and info.get("uid") is not None:
            uid = int(info["uid"])
            profiles.append({
                "uid": uid,
                "uid_hex": f"{uid:08x}",
                "username": str(info.get("username") or "Player"),
            })
        return profiles

    def get_avatar_bytes(self, uid: int) -> bytes | None:
        return self._cli.get_avatar_bytes(uid)

    def scan_installed_apps(self) -> tuple[list[dict], bool]:
        try:
            apps = self._cli.get_installed_apps()
            return apps, True
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def get_installed_apps(self) -> list[dict]:
        apps, _ = self.scan_installed_apps()
        return apps

    def get_activity(self) -> dict:
        try:
            return self._cli.get_activity()
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def get_app_icon(self, title_id: str) -> bytes | None:
        return self._cli.get_app_icon(title_id)

    def list_dir(self, path: str) -> list[dict]:
        try:
            return self._cli.list_dir(path)
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def read_bytes(self, path: str, max_bytes: int = 4 * 1024 * 1024) -> bytes | None:
        return self._cli.read_preview(path, max_bytes=max_bytes)

    def download_file(
        self,
        src_path: str,
        dest_file: Path,
        unsafe_read: bool = False,
        timeout_sec: float = 300.0,
    ) -> Path:
        try:
            return self._cli.download_file(
                src_path, dest_file, unsafe_read=unsafe_read, timeout_sec=timeout_sec
            )
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def scan_screenshots(self) -> tuple[list[dict], bool]:
        try:
            return self._cli.list_screenshots(), True
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def scan_videos(self) -> tuple[list[dict], bool]:
        try:
            return self._cli.list_videos(), True
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def list_screenshots(self) -> list[dict]:
        items, _ = self.scan_screenshots()
        return items

    def list_videos(self) -> list[dict]:
        items, _ = self.scan_videos()
        return items

    def launch_app(self, title_id: str) -> dict:
        try:
            return self._cli.launch_app(title_id)
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def delete_file(self, ps5_path: str) -> dict:
        try:
            return self._cli.delete_file(ps5_path)
        except EngineError as exc:
            raise ProviderError(str(exc)) from exc

    def lookup_title_name(self, title_id: str) -> str:
        try:
            data = self._cli._get_json(f"/api/games/{urllib.parse.quote(title_id)}", timeout=6.0)
            raw = str(data.get("title") or "").strip()
            if raw and raw.upper() != title_id.upper():
                return raw.split("-2468c.com")[0].strip()
        except Exception:
            pass
        return lookup_public_title_name(title_id)

    def test_connection(self) -> dict:
        t0 = time.time()
        try:
            st = self._cli.probe_status()
            if not st:
                ms = int((time.time() - t0) * 1000)
                return {
                    "ok": False,
                    "latency_ms": ms,
                    "detail": f"PS5Upload helper 不可达 ({self.engine_url} -> {self.console_addr})",
                    "capabilities": self.capabilities(),
                    "profiles": [],
                    "checks": {"engine_reachable": False, "profiles": False},
                }
            profiles = self.get_profiles()
            ms = int((time.time() - t0) * 1000)
            return {
                "ok": True,
                "latency_ms": ms,
                "detail": f"PS5Upload 连接成功（{self.console_addr} · {st.get('ps5_kernel', '')[:24]}）",
                "capabilities": self.capabilities(),
                "profiles": profiles,
                "checks": {"engine_reachable": True, "profiles": bool(profiles)},
            }
        except Exception as exc:
            ms = int((time.time() - t0) * 1000)
            return {
                "ok": False,
                "latency_ms": ms,
                "detail": str(exc),
                "capabilities": self.capabilities(),
                "profiles": [],
                "checks": {"engine_reachable": False, "profiles": False},
            }
