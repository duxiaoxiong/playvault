"""Abstract base class and shared helpers for PS5 console providers."""

from __future__ import annotations

import urllib.parse
from abc import ABC, abstractmethod
from pathlib import Path


class ProviderError(RuntimeError):
    """Raised when communicating with the PS5 fails or the circuit breaker opens."""


def lookup_public_title_name(title_id: str) -> str:
    """Resolve an uninstalled PPSA/CUSA title name via public Prospero/Orbis patches API."""
    if not title_id or not title_id.startswith(("PPSA", "CUSA")):
        return ""
    import httpx

    api_root = (
        "https://prosperopatches.com/api/internal/search?term="
        if title_id.startswith("PPSA")
        else "https://orbispatches.com/api/internal/search?term="
    )
    try:
        r = httpx.get(
            api_root + urllib.parse.quote(title_id),
            headers={"User-Agent": "PlayVault/2.0"},
            timeout=8.0,
        )
        if r.status_code == 200:
            results = (r.json() or {}).get("results") or []
            if results and results[0].get("name"):
                return str(results[0]["name"]).strip()
    except Exception:
        pass
    return ""


class ConsoleProvider(ABC):
    """Interface for direct console connections."""

    provider_name: str = "base"

    def list_appdb_files(self) -> list[dict]:
        return self.list_dir("/system_data/priv/mms")

    @abstractmethod
    def capabilities(self) -> dict:
        """Return supported feature flags: provider, launch, activity, delete."""

    @abstractmethod
    def probe_online(self) -> bool:
        """Fast lightweight check returning True when console endpoint is reachable."""

    @abstractmethod
    def get_profiles(self) -> list[dict]:
        """Return console local users: [{'uid': int, 'uid_hex': str, 'username': str}]."""

    @abstractmethod
    def get_avatar_bytes(self, uid: int) -> bytes | None:
        """Return raw PNG bytes for the given user's avatar if present."""

    @abstractmethod
    def get_installed_apps(self) -> list[dict]:
        """Return installed game entries: [{'title_id': str, 'title_name': str}]."""

    def scan_installed_apps(self) -> tuple[list[dict], bool]:
        """Return (apps, scan_complete)."""
        return self.get_installed_apps(), True

    @abstractmethod
    def get_activity(self) -> dict:
        """Return live/helper activity: {'titles': list[dict], 'current_title': str}."""

    @abstractmethod
    def get_app_icon(self, title_id: str) -> bytes | None:
        """Return icon0.png bytes for an installed title, or None."""

    @abstractmethod
    def list_dir(self, path: str) -> list[dict]:
        """List directory entries: [{'name': str, 'kind': 'dir'|'file', 'size': int, 'mtime': int}]."""

    @abstractmethod
    def read_bytes(self, path: str, max_bytes: int = 4 * 1024 * 1024) -> bytes | None:
        """Read a small remote file directly into memory, or None if missing."""

    @abstractmethod
    def download_file(
        self,
        src_path: str,
        dest_file: Path,
        unsafe_read: bool = False,
        timeout_sec: float = 300.0,
    ) -> Path:
        """Download a remote file atomically to dest_file."""

    @abstractmethod
    def list_screenshots(self) -> list[dict]:
        """List console screenshots: [{'path': str, 'size': int, 'mtime': int}]."""

    def scan_screenshots(self) -> tuple[list[dict], bool]:
        """Return (screenshots, scan_complete)."""
        return self.list_screenshots(), True

    @abstractmethod
    def list_videos(self) -> list[dict]:
        """List console video clips: [{'path': str, 'size': int, 'mtime': int}]."""

    def scan_videos(self) -> tuple[list[dict], bool]:
        """Return (videos, scan_complete)."""
        return self.list_videos(), True

    @abstractmethod
    def launch_app(self, title_id: str) -> dict:
        """Launch an installed title on the console (if supported)."""

    @abstractmethod
    def delete_file(self, ps5_path: str) -> dict:
        """Delete a file from the console."""

    def lookup_title_name(self, title_id: str) -> str:
        return lookup_public_title_name(title_id)

    @abstractmethod
    def test_connection(self) -> dict:
        """Actively test connectivity and return {ok, latency_ms, detail, capabilities, profiles}."""

    def close(self) -> None:
        """Release any held sockets or HTTP clients."""
