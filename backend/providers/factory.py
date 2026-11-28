"""Provider configuration resolution and factory."""

from __future__ import annotations

from ..config import CONSOLE_ADDR, ENGINE_URL, FTP_PASS, FTP_PORT, FTP_USER, PROVIDER
from ..db import get_settings
from .base import ConsoleProvider
from .ftp_provider import FtpProvider


def get_connection_config(override: dict | None = None) -> dict:
    """Resolve active console connection config from SQLite settings + env defaults."""
    s = get_settings()
    ov = override or {}

    console_addr = str(
        ov.get("console_addr")
        if ov.get("console_addr") is not None
        else (s.get("console_addr") or CONSOLE_ADDR)
    ).strip()

    engine_url = str(
        ov.get("engine_url")
        if ov.get("engine_url") is not None
        else (s.get("engine_url") or ENGINE_URL)
    ).strip().rstrip("/")

    raw_provider = str(
        ov.get("provider")
        if ov.get("provider") is not None
        else (s.get("provider") or PROVIDER)
    ).strip().lower()

    if raw_provider not in ("ftp", "ps5upload"):
        raw_provider = "ps5upload" if engine_url else "ftp"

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

    configured = bool(console_addr) and (raw_provider == "ftp" or bool(engine_url))
    return {
        "configured": configured,
        "provider": raw_provider,
        "console_addr": console_addr,
        "ftp_port": ftp_port,
        "ftp_user": ftp_user,
        "ftp_pass": ftp_pass,
        "engine_url": engine_url,
    }


def create_provider(override: dict | None = None) -> ConsoleProvider:
    """Instantiate the configured ConsoleProvider."""
    cfg = get_connection_config(override)
    if cfg["provider"] == "ps5upload":
        from .ps5upload_provider import PS5UploadProvider

        return PS5UploadProvider(engine_url=cfg["engine_url"], console_addr=cfg["console_addr"])
    return FtpProvider(
        host=cfg["console_addr"],
        port=cfg["ftp_port"],
        user=cfg["ftp_user"],
        password=cfg["ftp_pass"],
    )
