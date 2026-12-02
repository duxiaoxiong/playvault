"""Shared PS5 library discovery for filesystem-backed providers."""

from __future__ import annotations

import re
from pathlib import Path

from .base import ConsoleProvider, ProviderError

_HEX_UID_RE = re.compile(r"^[0-9a-fA-F]{8}$")
_TITLE_DIR_RE = re.compile(r"^(PPSA|CUSA)\d{5}$")
_SCREENSHOT_EXTS = {".jxr", ".jpg", ".jpeg", ".png"}
_VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov"}


class FilesystemConsoleProvider(ConsoleProvider):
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
