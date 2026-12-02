"""Provider configuration resolution and factory."""

from __future__ import annotations

from ..config import AVA1_PORT, CONSOLE_ADDR, FTP_PASS, FTP_PORT, FTP_SAVE_ROOT, FTP_USER, SYNC_PROVIDER
from ..db import get_settings
from .ava1_provider import Ava1Provider
from .base import ConsoleProvider
from .ftp_provider import FtpProvider


def normalize_save_root(value: str) -> str:
    """Normalize a configured absolute FTP export directory."""
    path = value.strip().rstrip("/")
    if not value.strip():
        return ""
    if (
        not path.startswith("/")
        or len(path) > 512
        or "\\" in path
        or any(ord(char) < 32 or ord(char) == 127 for char in path)
        or any(part in {"", ".", ".."} for part in path[1:].split("/"))
    ):
        raise ValueError("Use an absolute FTP directory path, for example /data/playvault-saves.")
    return path


def get_connection_config(override: dict | None = None) -> dict:
    """Resolve active console connection config from SQLite settings + env defaults."""
    s = get_settings()
    ov = override or {}

    console_addr = str(
        ov.get("console_addr")
        if ov.get("console_addr") is not None
        else (s.get("console_addr") or CONSOLE_ADDR)
    ).strip()

    root = ov.get("ftp_save_root")
    if root is None:
        root = s.get("ftp_save_root", FTP_SAVE_ROOT)
    try:
        save_root = normalize_save_root(str(root))
    except ValueError:
        save_root = ""

    raw_port = ov.get("ftp_port") if ov.get("ftp_port") is not None else (s.get("ftp_port") or FTP_PORT)
    try:
        ftp_port = max(1, min(65535, int(raw_port)))
    except (TypeError, ValueError):
        ftp_port = FTP_PORT

    ftp_user = str(
        ov.get("ftp_user") if ov.get("ftp_user") is not None else (s.get("ftp_user") or FTP_USER)
    ).strip() or "anonymous"

    ftp_pass = str(
        ov.get("ftp_pass") if ov.get("ftp_pass") is not None else (s.get("ftp_pass") or FTP_PASS)
    )

    raw_ava1 = (
        ov.get("ava1_port")
        if ov.get("ava1_port") is not None
        else (s.get("ava1_port") if s.get("ava1_port") not in (None, "") else AVA1_PORT)
    )
    try:
        ava1_port = max(0, min(65535, int(raw_ava1)))
    except (TypeError, ValueError):
        ava1_port = max(0, min(65535, int(AVA1_PORT or 0)))

    provider = ov.get("provider") or s.get("sync_provider") or SYNC_PROVIDER
    return {
        "configured": bool(console_addr),
        "provider": "ava1" if provider == "ava1" else "ftp",
        "console_addr": console_addr,
        "ftp_port": ftp_port,
        "ftp_user": ftp_user,
        "ftp_pass": ftp_pass,
        "ftp_save_root": save_root,
        "ava1_port": ava1_port,
    }


def create_provider(override: dict | None = None) -> ConsoleProvider:
    """Instantiate the configured ConsoleProvider."""
    cfg = get_connection_config(override)
    if cfg["provider"] == "ava1":
        return Ava1Provider(host=cfg["console_addr"], port=cfg["ava1_port"])
    return FtpProvider(
        host=cfg["console_addr"],
        port=cfg["ftp_port"],
        user=cfg["ftp_user"],
        password=cfg["ftp_pass"],
    )
