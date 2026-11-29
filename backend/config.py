"""Configuration and directory layout for PlayVault."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "playvault"
APP_VERSION = "2.3.0"

PORT = int(os.environ.get("PORT", "19120"))
ENGINE_URL = os.environ.get("ENGINE", "").rstrip("/")
CONSOLE_ADDR = os.environ.get("CONSOLE", "").strip()
PROVIDER = os.environ.get("PROVIDER", "").strip().lower()
FTP_PORT = int(os.environ.get("FTP_PORT", "2121"))
FTP_USER = os.environ.get("FTP_USER", "anonymous")
FTP_PASS = os.environ.get("FTP_PASS", "")
ADMIN_PIN = os.environ.get("ADMIN_PIN", "").strip()

VALID_UI_THEMES = (
    "ps-blue",
    "ps5-white",
    "cosmic-red",
    "galactic-purple",
    "emerald-cyber",
    "amber-gold",
    "graphite-oled",
)

STORAGE_PROFILES = {
    "lite": {
        "screenshot_max_width": 1920,
        "auto_archive_videos": False,
        "video_cache_limit_mb": 2048,
    },
    "balanced": {
        "screenshot_max_width": 0,
        "auto_archive_videos": True,
        "video_cache_limit_mb": 10240,
    },
    "archive": {
        "screenshot_max_width": 0,
        "auto_archive_videos": True,
        "video_cache_limit_mb": 0,
    },
}

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
ENGINE_DATA_DIR = Path(os.environ.get("ENGINE_DATA", "/engine-data"))
FRONTEND_DIR = Path(os.environ.get("FRONTEND_DIR", str(Path(__file__).resolve().parent.parent / "frontend")))

DB_PATH = DATA_DIR / "playvault.db"
ASSETS_DIR = DATA_DIR / "assets"
GAMES_ASSETS_DIR = ASSETS_DIR / "games"
TROPHY_ASSETS_DIR = ASSETS_DIR / "trophies"
PROFILE_ASSETS_DIR = ASSETS_DIR / "profile"

MEDIA_DIR = DATA_DIR / "media"
SCREENSHOTS_DIR = MEDIA_DIR / "screenshots"
VIDEOS_DIR = MEDIA_DIR / "videos"
THUMBS_DIR = MEDIA_DIR / "thumbs"

TMP_ENGINE_SUBDIR = "playvault_tmp"
TMP_REMOTE_ROOT = f"/data/{TMP_ENGINE_SUBDIR}"
TMP_LOCAL_ROOT = ENGINE_DATA_DIR / TMP_ENGINE_SUBDIR

STATUS_POLL_SEC = int(os.environ.get("STATUS_POLL_SEC", "60"))
DEFAULT_SYNC_INTERVAL_SEC = int(os.environ.get("SYNC_INTERVAL_SEC", "1800"))
DEFAULT_VIDEO_CACHE_LIMIT_MB = int(os.environ.get("VIDEO_CACHE_LIMIT_MB", "10240"))
DEFAULT_PREFERRED_LANG = os.environ.get("PREFERRED_LANG", "zh-Hans")

LANG_PRIORITY = ("zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "en-US")


def ensure_directories() -> None:
    """Create persistent storage directories if they do not exist."""
    for d in (
        DATA_DIR,
        ASSETS_DIR,
        GAMES_ASSETS_DIR,
        TROPHY_ASSETS_DIR,
        PROFILE_ASSETS_DIR,
        MEDIA_DIR,
        SCREENSHOTS_DIR,
        VIDEOS_DIR,
        THUMBS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)
