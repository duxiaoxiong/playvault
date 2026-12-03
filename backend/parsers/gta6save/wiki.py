"""Lazy loader for the bundled GTA VI community wiki (xpbeats00-sudo/gta6-hq)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_BUNDLE_PATH = Path(__file__).resolve().parent / "wiki_bundle.json"


@lru_cache(maxsize=1)
def load_gta6_wiki() -> dict:
    if not _BUNDLE_PATH.is_file():
        return {"source": "", "source_url": "", "buckets": {}}
    try:
        return json.loads(_BUNDLE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"source": "", "source_url": "", "buckets": {}}
