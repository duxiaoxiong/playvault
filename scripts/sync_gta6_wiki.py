#!/usr/bin/env python3
"""Sync compact GTA VI community wiki bundle from xpbeats00-sudo/gta6-hq.

Outputs `backend/parsers/gta6save/wiki_bundle.json` with structured English
entries (characters, weapons, vehicles, animals, missions) merged with curated
Chinese translations (`wiki_zh.json`, aligned with official GTA VI Chinese
terminology).
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

UA = {"User-Agent": "PlayVault-WikiSync/1.0"}
BASE = "https://raw.githubusercontent.com/xpbeats00-sudo/gta6-hq/main/data/"
OUT_DIR = Path(__file__).resolve().parents[1] / "backend" / "parsers" / "gta6save"
BUNDLE_PATH = OUT_DIR / "wiki_bundle.json"
ZH_PATH = OUT_DIR / "wiki_zh.json"


def _fetch_json(rel_path: str):
    req = urllib.request.Request(BASE + rel_path, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _compact_entry(raw: dict) -> dict | None:
    name = str(raw.get("name") or "").strip()
    summary = str(raw.get("summary") or "").strip()
    if not name or not summary:
        return None
    slug = str(raw.get("slug") or _norm(name).replace(" ", "-")).strip()
    body = raw.get("body")
    detail = ""
    if isinstance(body, list) and body:
        # Keep first paragraph only to keep bundle compact and scannable
        first_p = str(body[0] or "").strip()
        if first_p and first_p != summary:
            detail = first_p[:360]
    facts_raw = raw.get("facts")
    facts: list[dict] = []
    if isinstance(facts_raw, list):
        for f in facts_raw[:5]:
            if isinstance(f, dict) and f.get("label") and f.get("value"):
                facts.append({"k": str(f["label"])[:40], "v": str(f["value"])[:90]})
    return {
        "slug": slug,
        "name": name,
        "role": str(raw.get("role") or raw.get("group") or "").strip(),
        "summary": summary[:280],
        "detail": detail,
        "facts": facts,
    }


def _dedupe(entries: list[dict]) -> list[dict]:
    by_norm: dict[str, dict] = {}
    for raw in entries:
        ent = _compact_entry(raw)
        if not ent:
            continue
        k = _norm(ent["name"])
        if not k:
            continue
        # Prefer richer entry (longer summary/facts) if duplicate
        prev = by_norm.get(k)
        if prev is None or (len(ent["summary"]) + len(ent["detail"])) > (len(prev["summary"]) + len(prev["detail"])):
            by_norm[k] = ent
    return sorted(by_norm.values(), key=lambda x: x["name"].lower())


def main() -> int:
    w = _fetch_json("wiki.json")
    buckets_raw = {
        "characters": list(w.get("characters", []))
        + [
            x
            for fn in (
                "wiki/characters.01-official-extras.json",
                "wiki/characters.02-cast.json",
                "wiki/characters.03-supporting-and-minor-characters.json",
            )
            for x in _fetch_json(fn)
        ],
        "weapons": list(w.get("weapons", []))
        + [
            x
            for fn in (
                "wiki/weapons.01-fan-identified.json",
                "wiki/weapons.02-first-three-handguns.json",
                "wiki/weapons.03-arsenal.json",
                "wiki/weapons.04-firearms-by-class.json",
                "wiki/weapons.05-knives-explosives-variants-and-pd-90.json",
            )
            for x in _fetch_json(fn)
        ],
        "vehicles": list(w.get("vehicles", []))
        + [
            x
            for fn in (
                "wiki/vehicles.01-fan-identified.json",
                "wiki/vehicles.02-catalogue.json",
                "wiki/vehicles.03-marthas-vamos-and-standout-groups.json",
            )
            for x in _fetch_json(fn)
        ],
        "animals": list(w.get("wildlife", []))
        + [
            x
            for fn in (
                "wiki/wildlife.01-fan-identified.json",
                "wiki/wildlife.02-animals-day-one.json",
                "wiki/wildlife.03-compendium-and-animals.json",
                "wiki/wildlife.04-dog-breeds-and-more.json",
                "wiki/wildlife.05-fish-and-gary.json",
                "wiki/wildlife.06-more-animals.json",
            )
            for x in _fetch_json(fn)
        ],
        "missions": list(w.get("missions", []))
        + [
            x
            for fn in (
                "wiki/missions.01-more-strangers-and-freaks.json",
                "wiki/missions.03-every-mission.json",
                "wiki/missions.04-more-missions.json",
            )
            for x in _fetch_json(fn)
        ],
    }

    zh_overrides: dict = {}
    if ZH_PATH.is_file():
        zh_overrides = json.loads(ZH_PATH.read_text("utf-8"))

    out = {
        "source": "xpbeats00-sudo/gta6-hq",
        "source_url": "https://github.com/xpbeats00-sudo/gta6-hq",
        "buckets": {},
    }
    for bname, items in buckets_raw.items():
        deduped = _dedupe(items)
        zh_map = zh_overrides.get(bname) or {}
        for ent in deduped:
            zh = zh_map.get(_norm(ent["name"])) or zh_map.get(ent["slug"])
            if isinstance(zh, dict):
                if zh.get("name_zh"):
                    ent["name_zh"] = zh["name_zh"]
                if zh.get("role_zh"):
                    ent["role_zh"] = zh["role_zh"]
                if zh.get("summary_zh"):
                    ent["summary_zh"] = zh["summary_zh"]
        out["buckets"][bname] = deduped
        print(f"  {bname:12s}: {len(deduped):4d} entries")

    BUNDLE_PATH.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {BUNDLE_PATH} ({BUNDLE_PATH.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
