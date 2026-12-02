"""Console side extraction of PS4 trophy unlock states.

PS4 unlock data lives in a sealed PFS container (``trophy.img``) per title, so
it cannot be read over the file transport alone. This module drives the small
read-only helper payload in ``tools/ps4-trophy-dump``: the ELF is streamed to
the console payload loader, the payload unseals each ``trophy.img``, copies the
plaintext ``TRPTITLE.DAT`` into ``/data/playvault_trophy/<NPWR>/`` and records
what it did in ``manifest.json``. The results are then read back over AVA1 and
cached locally, keyed by the source image mtime/size so a sync only touches the
container when the state actually changed.
"""

from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import PS4_TROPHY_CACHE_DIR, PS4_TROPHY_DUMP_DIR, PS4_TROPHY_PAYLOAD
from .parsers.ps4_trophy import MAX_TRPTITLE_BYTES, looks_like_trptitle_v1, parse_ps4_trptitle_v1
from .parsers.t2pd import TrophyState
from .providers.base import ConsoleProvider, ProviderError
from .ps4_trophy_setup import loader_port, loader_reachable

_REMOTE_ROOT = PS4_TROPHY_DUMP_DIR
_REMOTE_MANIFEST = f"{_REMOTE_ROOT}/manifest.json"
_MAX_MANIFEST_BYTES = 256 * 1024
_CACHE_INDEX = "index.json"
_MAX_SEND_BYTES = 4 * 1024 * 1024


class Ps4TrophyDumpError(RuntimeError):
    """Raised when the console helper cannot be driven."""


@dataclass
class DumpStatus:
    available: bool = False
    reason: str = ""
    dump_id: int = 0
    titles: dict[str, dict] = field(default_factory=dict)


def _read_remote_manifest(cli: ConsoleProvider) -> dict | None:
    try:
        raw = cli.read_bytes(_REMOTE_MANIFEST, max_bytes=_MAX_MANIFEST_BYTES)
    except ProviderError:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("titles"), list):
        return None
    return data


class Ps4TrophyDumper:
    """Pushes the unseal payload and returns parsed per-title trophy states."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        payload_path: Path = PS4_TROPHY_PAYLOAD,
        cache_dir: Path = PS4_TROPHY_CACHE_DIR,
    ) -> None:
        self.host = host
        self.port = port or loader_port()
        self.payload_path = Path(payload_path)
        self.cache_dir = Path(cache_dir)

    # ------------------------------------------------------------------ cache

    def _index_path(self) -> Path:
        return self.cache_dir / _CACHE_INDEX

    def _load_index(self) -> dict:
        try:
            data = json.loads(self._index_path().read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _store_index(self, index: dict) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._index_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False), "utf-8")
        tmp.replace(self._index_path())

    def _cached_state(self, index: dict, uid_hex: str, np_id: str, mtime: int, size: int) -> list[TrophyState] | None:
        entry = index.get(np_id)
        if not isinstance(entry, dict):
            return None
        if entry.get("uid") != uid_hex or entry.get("mtime") != mtime or entry.get("size") != size:
            return None
        path = self.cache_dir / f"{np_id}.dat"
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if not looks_like_trptitle_v1(raw):
            return None
        try:
            return parse_ps4_trptitle_v1(raw)
        except ValueError:
            return None

    def _store_state(self, index: dict, uid_hex: str, np_id: str, mtime: int, size: int, raw: bytes) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / f"{np_id}.dat").write_bytes(raw)
        index[np_id] = {"uid": uid_hex, "mtime": mtime, "size": size, "dumped_at": int(time.time())}

    # ----------------------------------------------------------------- loader

    def loader_reachable(self, timeout: float = 2.0) -> bool:
        return loader_reachable(self.host, self.port, timeout=timeout)

    def _payload_bytes(self) -> bytes:
        try:
            raw = self.payload_path.read_bytes()
        except OSError as exc:
            raise Ps4TrophyDumpError(f"PS4 trophy helper payload is missing: {self.payload_path}") from exc
        if not raw.startswith(b"\x7fELF") or len(raw) > _MAX_SEND_BYTES:
            raise Ps4TrophyDumpError("PS4 trophy helper payload is not a valid ELF")
        return raw

    def _send_payload(self, payload: bytes) -> None:
        try:
            with socket.create_connection((self.host, self.port), timeout=10.0) as sock:
                sock.sendall(payload)
        except OSError as exc:
            raise Ps4TrophyDumpError(f"payload loader {self.host}:{self.port} unreachable: {exc}") from exc

    def _wait_manifest(
        self,
        cli: ConsoleProvider,
        previous_id: int,
        titles: dict[str, dict],
        timeout_sec: float,
    ) -> dict | None:
        deadline = time.monotonic() + max(5.0, timeout_sec)
        seen = None
        while time.monotonic() < deadline:
            manifest = _read_remote_manifest(cli)
            if manifest:
                seen = manifest
                finished = int(manifest.get("finished_at") or 0)
                by_np = {
                    str(t.get("np_comm_id") or ""): t
                    for t in manifest.get("titles", [])
                    if isinstance(t, dict)
                }
                if finished and finished != previous_id:
                    complete = all(np_id in by_np for np_id in titles)
                    if complete:
                        return manifest
            time.sleep(0.6)
        return seen

    # ------------------------------------------------------------------- main

    def load_states(
        self,
        cli: ConsoleProvider,
        *,
        uid_hex: str,
        titles: dict[str, dict],
        timeout_sec: float = 30.0,
    ) -> tuple[dict[str, list[TrophyState]], list[str]]:
        """Return ``{np_comm_id: states}`` for ``titles`` (``{np_id: {mtime,size}}``)."""
        warnings: list[str] = []
        if not titles:
            return {}, warnings

        index = self._load_index()
        states: dict[str, list[TrophyState]] = {}
        pending: dict[str, dict] = {}
        for np_id, meta in titles.items():
            cached = self._cached_state(index, uid_hex, np_id, int(meta.get("mtime") or 0), int(meta.get("size") or 0))
            if cached is not None:
                states[np_id] = cached
            else:
                pending[np_id] = meta

        if not pending:
            return states, warnings

        if not self.payload_path.is_file():
            warnings.append(f"PS4 trophy helper payload missing ({self.payload_path.name}); unlock states skipped")
            return states, warnings
        if not self.loader_reachable():
            warnings.append(
                f"PS4 payload loader port {self.port} is not reachable; unlock states skipped "
                f"({len(pending)} title(s) pending)"
            )
            return states, warnings

        manifest_before = _read_remote_manifest(cli) or {}
        previous_id = int(manifest_before.get("finished_at") or 0)

        try:
            self._send_payload(self._payload_bytes())
        except Ps4TrophyDumpError as exc:
            warnings.append(str(exc))
            return states, warnings

        manifest = self._wait_manifest(cli, previous_id, pending, timeout_sec)
        if not manifest:
            warnings.append("PS4 trophy helper returned no manifest; unlock states skipped")
            return states, warnings

        by_np = {
            str(entry.get("np_comm_id") or ""): entry
            for entry in manifest.get("titles", [])
            if isinstance(entry, dict)
        }
        for np_id, meta in pending.items():
            entry = by_np.get(np_id)
            if not entry:
                warnings.append(f"PS4 trophy {np_id}: helper did not report this title")
                continue
            if not entry.get("ok"):
                error = str(entry.get("error") or "unknown")
                if error == "no_trophy_img":
                    continue
                warnings.append(f"PS4 trophy {np_id}: {error}")
                continue
            try:
                raw = cli.read_bytes(f"{_REMOTE_ROOT}/{np_id}/TRPTITLE.DAT", max_bytes=MAX_TRPTITLE_BYTES)
            except ProviderError as exc:
                warnings.append(f"PS4 trophy {np_id}: read failed ({exc})")
                continue
            if not raw or not looks_like_trptitle_v1(raw):
                warnings.append(f"PS4 trophy {np_id}: TRPTITLE.DAT missing or malformed")
                continue
            try:
                parsed = parse_ps4_trptitle_v1(raw)
            except ValueError as exc:
                warnings.append(f"PS4 trophy {np_id}: {exc}")
                continue
            states[np_id] = parsed
            self._store_state(
                index,
                uid_hex,
                np_id,
                int(meta.get("mtime") or 0),
                int(meta.get("size") or 0),
                raw,
            )

        self._store_index(index)
        return states, warnings
