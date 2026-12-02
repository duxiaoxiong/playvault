"""Setup state for PS4 trophies: the release key and the payload loader.

Two pieces are involved:

* Sony's PS4 release trophy key, used to decrypt the ``*.ESFM`` metadata in
  ``TROPHY.TRP``. It is a single constant shared by every console and every PS4
  title, so it is built in here and PS4 trophy text works out of the box.
  Operators can still override it, in this order: a key saved from the UI, then
  the ``PS4_TROPHY_KEY`` environment variable, then the built-in default.
* A reachable console payload loader (``elfldr`` on TCP 9021 by default) to
  unseal the per-title ``trophy.img`` containers. That one is per console and
  cannot be defaulted.

Everything here is written so the failure modes can be explained in the UI:
"no key", "key is malformed", "key does not decrypt this console's packs",
"loader unreachable".
"""

from __future__ import annotations

import re
import socket
import tempfile
from pathlib import Path

from .config import ELFLOADER_PORT, PS4_TROPHY_KEY
from .db import db_session, get_settings, set_setting
from .parsers.esfm import EsfmKeyError, parse_trophy_key

# Sony's PS4 release trophy key. One constant for every console and every PS4
# title; it only ever encrypts trophy-pack metadata, nothing console specific.
BUILTIN_TROPHY_KEY_HEX = "21f41a6bad8a1d3eca7ad586c101b7a9"

KEY_SETTING = "ps4_trophy_key"
PORT_SETTING = "ps4_trophy_loader_port"

# Cached per-set TRP signatures must be dropped when the key changes, otherwise
# a previously locked pack would never be re-extracted with the new key.
_CACHE_PREFIXES = ("ps4_trp_sig_", "ps4_trp_locked_")

_NPWR_RE = re.compile(r"^NPWR\d{5}_\d{2}$")
_CONF_ROOT = "/user/trophy/conf"


def saved_key() -> str:
    return str(get_settings().get(KEY_SETTING, "") or "").strip()


def resolve_key() -> tuple[bytes | None, str, str]:
    """Return ``(key_bytes, source, error)``, settings over env over the built-in default."""
    raw = saved_key()
    source = "settings" if raw else ""
    if not raw:
        raw = (PS4_TROPHY_KEY or "").strip()
        source = "env" if raw else ""
    if not raw:
        raw = BUILTIN_TROPHY_KEY_HEX
        source = "builtin" if raw else ""
    if not raw:
        return None, "", ""
    try:
        return parse_trophy_key(raw), source, ""
    except EsfmKeyError as exc:
        return None, source, str(exc)


def key_status() -> dict:
    key, source, error = resolve_key()
    return {
        "key_configured": key is not None,
        "key_source": source,
        "key_error": error,
        "key_overridden": source in {"settings", "env"},
        "builtin_available": bool(BUILTIN_TROPHY_KEY_HEX),
    }


def loader_port() -> int:
    raw = get_settings().get(PORT_SETTING, "")
    try:
        port = int(str(raw).strip() or ELFLOADER_PORT)
    except (TypeError, ValueError):
        port = ELFLOADER_PORT
    return port if 1 <= port <= 65535 else ELFLOADER_PORT


def loader_reachable(host: str, port: int | None = None, timeout: float = 1.5) -> bool:
    """True when the console itself accepts the payload loader connection.

    The peer address is compared with the configured console address: networks
    with a transparent proxy accept any TCP connect, which would otherwise
    report a loader that cannot receive a payload.
    """
    address = str(host or "").strip()
    if not address:
        return False
    try:
        with socket.create_connection((address, port or loader_port()), timeout=timeout) as sock:
            peer = sock.getpeername()
    except OSError:
        return False
    return str(peer[0]) == address


def _drop_cached_packs() -> None:
    with db_session(write=True) as conn:
        for prefix in _CACHE_PREFIXES:
            conn.execute("DELETE FROM settings WHERE key LIKE ?", (f"{prefix}%",))


def save_key(raw: str, port: int | None = None) -> dict:
    """Validate and store a trophy key (and/or the loader port)."""
    key = parse_trophy_key(raw)  # raises EsfmKeyError on a malformed value
    if key is None:
        raise EsfmKeyError("PS4 trophy key is empty")
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError("payload loader port must be 1-65535")
    with db_session(write=True) as conn:
        set_setting(KEY_SETTING, key.hex(), conn=conn)
        if port is not None:
            set_setting(PORT_SETTING, int(port), conn=conn)
    _drop_cached_packs()
    return key_status()


def save_loader_port(port: int) -> int:
    value = int(port)
    if not 1 <= value <= 65535:
        raise ValueError("payload loader port must be 1-65535")
    with db_session(write=True) as conn:
        set_setting(PORT_SETTING, value, conn=conn)
    return value


def clear_key() -> dict:
    with db_session(write=True) as conn:
        set_setting(KEY_SETTING, "", conn=conn)
    _drop_cached_packs()
    return key_status()


def verify_key(cli, key: bytes, limit: int = 3) -> dict:
    """Try the key against this console's own trophy packs.

    Returns ``{ok, reason, checked, titles, trophy_count}``. ``reason`` is one of
    ``no_console_sets`` (console has no PS4 trophy packs), ``decrypt_failed``
    (the key is wrong or the packs are unreadable) or ``""`` on success.
    """
    try:
        entries = cli.list_dir(_CONF_ROOT)
    except Exception as exc:  # provider specific, surfaced as text
        return {"ok": False, "reason": "console_unreadable", "detail": str(exc), "checked": 0, "titles": [], "trophy_count": 0}

    np_ids = [str(e.get("name") or "") for e in entries if e.get("kind") == "dir" and _NPWR_RE.match(str(e.get("name") or ""))]
    if not np_ids:
        return {"ok": False, "reason": "no_console_sets", "checked": 0, "titles": [], "trophy_count": 0}

    from .parsers.trp import probe_trp_key  # local import keeps module import cheap

    checked = 0
    titles: list[str] = []
    trophies = 0
    with tempfile.TemporaryDirectory(prefix="ps4-trophy-verify-") as tmp:
        target = Path(tmp) / "TROPHY.TRP"
        for np_id in sorted(np_ids)[:limit]:
            try:
                listing = {str(e.get("name") or ""): e for e in cli.list_dir(f"{_CONF_ROOT}/{np_id}")}
            except Exception:
                continue
            meta = listing.get("TROPHY.TRP")
            if not meta or int(meta.get("size") or 0) <= 0:
                continue
            try:
                cli.download_file(f"{_CONF_ROOT}/{np_id}/TROPHY.TRP", target, timeout_sec=120.0)
                probe = probe_trp_key(target, np_id, key)
            except Exception:
                probe = {"ok": False, "name": "", "trophy_count": 0}
            finally:
                target.unlink(missing_ok=True)
            checked += 1
            if probe.get("ok"):
                trophies += int(probe.get("trophy_count") or 0)
                if probe.get("name"):
                    titles.append(str(probe["name"]))
    if trophies:
        return {"ok": True, "reason": "", "checked": checked, "titles": titles, "trophy_count": trophies}
    return {"ok": False, "reason": "decrypt_failed", "checked": checked, "titles": [], "trophy_count": 0}


def describe(cli=None, host: str = "") -> dict:
    """Everything the setup UI shows, without ever returning the key itself."""
    status = key_status()
    port = loader_port()
    address = str(host or "").strip()
    return {
        **status,
        "loader": {
            "port": port,
            "host": address,
            "reachable": loader_reachable(address, port) if address else False,
        },
    }
