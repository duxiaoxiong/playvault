"""HTTP client wrapping ps5upload-engine (:19113) for PS5 access."""

from __future__ import annotations

import base64
import shutil
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx

from .config import CONSOLE_ADDR, ENGINE_URL, TMP_LOCAL_ROOT, TMP_REMOTE_ROOT


class EngineError(RuntimeError):
    """Raised when ps5upload-engine or the PS5 returns an unexpected failure."""


class PS5Client:
    """Thin wrapper over ps5upload-engine HTTP routes."""

    def __init__(self, engine_url: str = ENGINE_URL, console_addr: str = CONSOLE_ADDR) -> None:
        self.engine_url = engine_url.rstrip("/")
        self.console_addr = console_addr
        self._client = httpx.Client(base_url=self.engine_url, timeout=20.0)

    def close(self) -> None:
        self._client.close()

    def _get_json(self, path: str, timeout: float = 20.0) -> Any:
        try:
            r = self._client.get(path, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            raise EngineError(f"GET {path}: {exc}") from exc

    def _post_json(self, path: str, body: dict, timeout: float = 30.0) -> Any:
        try:
            r = self._client.post(path, json=body, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:300]
            raise EngineError(f"POST {path} -> {exc.response.status_code}: {detail}") from exc
        except Exception as exc:
            raise EngineError(f"POST {path}: {exc}") from exc

    def probe_status(self) -> dict | None:
        """Fast probe: return status dict when PS5 helper is reachable, else None."""
        try:
            r = self._client.get(f"/api/ps5/status?addr={self.console_addr}", timeout=4.0)
            if r.status_code != 200:
                return None
            data = r.json()
            return data if isinstance(data, dict) and "ps5_kernel" in data else None
        except Exception:
            return None

    def get_profile_info(self) -> dict:
        return self._get_json(f"/api/profile/info?addr={self.console_addr}", timeout=12.0)

    def get_avatar_bytes(self, uid: int) -> bytes | None:
        try:
            data = self._get_json(
                f"/api/profile/avatar/current?addr={self.console_addr}&uid={uid}", timeout=12.0
            )
            url = data.get("data_url") if isinstance(data, dict) else None
            if not url or "," not in url:
                return None
            return base64.b64decode(url.split(",", 1)[1])
        except Exception:
            return None

    def get_installed_apps(self) -> list[dict]:
        data = self._get_json(f"/api/ps5/apps/installed?addr={self.console_addr}", timeout=20.0)
        return data.get("titles") or []

    def get_activity(self) -> dict:
        return self._get_json(f"/api/ps5/activity/get?addr={self.console_addr}", timeout=12.0)

    def get_app_icon(self, title_id: str) -> bytes | None:
        try:
            r = self._client.get(
                f"/api/ps5/app-icon?addr={self.console_addr}&title_id={urllib.parse.quote(title_id)}",
                timeout=15.0,
            )
            if r.status_code == 200 and r.content:
                return r.content
            return None
        except Exception:
            return None

    def list_dir(self, path: str) -> list[dict]:
        q = urllib.parse.quote(path, safe="")
        data = self._get_json(f"/api/ps5/list-dir?addr={self.console_addr}&path={q}", timeout=20.0)
        return data.get("entries") or []

    def read_preview(self, path: str, max_bytes: int = 1048576) -> bytes | None:
        """Fast base64 read for /user/* and /data/* files (never use for /system_data/*)."""
        try:
            data = self._post_json(
                "/api/ps5/fs/read-preview",
                {"addr": self.console_addr, "path": path, "max_bytes": max_bytes, "offset": 0},
                timeout=20.0,
            )
            b64 = data.get("base64")
            return base64.b64decode(b64) if b64 else None
        except EngineError:
            return None

    def download_file(
        self,
        src_path: str,
        dest_file: Path,
        unsafe_read: bool = False,
        timeout_sec: float = 300.0,
    ) -> Path:
        """Pull a console file via /api/transfer/download into an isolated temp folder, then move to dest_file."""
        tag = uuid.uuid4().hex[:12]
        remote_dir = f"{TMP_REMOTE_ROOT}/{tag}"
        local_dir = TMP_LOCAL_ROOT / tag
        local_dir.mkdir(parents=True, exist_ok=True)
        basename = Path(src_path).name
        local_tmp = local_dir / basename

        try:
            job = self._post_json(
                "/api/transfer/download",
                {
                    "addr": self.console_addr,
                    "kind": "file",
                    "src_path": src_path,
                    "dest_dir": remote_dir,
                    "unsafe_read": unsafe_read,
                },
                timeout=30.0,
            )
            jid = job.get("job_id")
            if not jid:
                raise EngineError(f"download refused for {src_path}: {job}")

            deadline = time.time() + timeout_sec
            while time.time() < deadline:
                try:
                    st = self._get_json(f"/api/jobs/{jid}", timeout=10.0)
                except EngineError:
                    time.sleep(0.3)
                    continue
                status = st.get("status")
                if status == "done" and local_tmp.exists() and local_tmp.stat().st_size > 0:
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(local_tmp), str(dest_file))
                    return dest_file
                if status in ("failed", "cancelled", "done"):
                    raise EngineError(f"download {status} for {src_path}: {st.get('error') or st}")
                time.sleep(0.25)
            raise EngineError(f"download timed out for {src_path}")
        finally:
            shutil.rmtree(local_dir, ignore_errors=True)

    def list_screenshots(self) -> list[dict]:
        data = self._get_json(f"/api/ps5/screenshots/list?addr={self.console_addr}", timeout=30.0)
        return data.get("items") or []

    def list_videos(self) -> list[dict]:
        data = self._get_json(f"/api/ps5/videos/list?addr={self.console_addr}", timeout=30.0)
        return data.get("items") or []

    def launch_app(self, title_id: str) -> dict:
        return self._post_json(
            "/api/ps5/app/launch",
            {"addr": self.console_addr, "title_id": title_id},
            timeout=25.0,
        )

    def delete_file(self, ps5_path: str) -> dict:
        return self._post_json(
            "/api/ps5/fs/delete",
            {"addr": self.console_addr, "path": ps5_path},
            timeout=25.0,
        )

    def lookup_title_name(self, title_id: str) -> str:
        """Resolve an uninstalled title_id name via ps5upload roster, then public patches API."""
        try:
            data = self._get_json(f"/api/games/{urllib.parse.quote(title_id)}", timeout=6.0)
            raw = str(data.get("title") or "").strip()
            if raw and raw.upper() != title_id.upper():
                return raw.split("-2468c.com")[0].strip()
        except Exception:
            pass

        api_root = (
            "https://prosperopatches.com/api/internal/search?term="
            if title_id.startswith("PPSA")
            else "https://orbispatches.com/api/internal/search?term="
        )
        try:
            r = httpx.get(
                api_root + urllib.parse.quote(title_id),
                headers={"User-Agent": "PlayVault/1.0"},
                timeout=8.0,
            )
            if r.status_code == 200:
                results = (r.json() or {}).get("results") or []
                if results and results[0].get("name"):
                    return str(results[0]["name"]).strip()
        except Exception:
            pass
        return ""
