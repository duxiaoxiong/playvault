"""Player-facing structured extractor for decoded Grand Theft Auto VI (PS5) story saves.

Consumes either raw ASAV v1 / mode 3 bytes or a :class:`DecodedSave` and
produces a compact, human-meaningful dict ready for SQLite storage and direct
frontend rendering (zero raw hashes or engineering jargon leaked to the UI).
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .cheats_catalog import (
    CHALLENGE_ITEMS,
    CHALLENGE_SETS,
    CHEAT_CATALOG,
    CHEAT_CHALLENGE_SET_HASH,
    KNOWN_CHALLENGES,
    STORY_CHEATS_MARKER_HASH,
    UNLOCK_LIST_SECTIONS,
)
from .container import AsavError, DecodedSave, decode
from .hashdb import HashDb, get_default_hashdb, joaat_hex, normalize_hash
from .report import CODE_BLOCK_KEY, SCRIPT_BLOCK_KEY, _block_bodies

# Known stat item hash for total vehicle compendium discovered counter in GTA VI
_VEHICLE_DISCOVERED_TOTAL_HASH = "74b31be3"
_ANIMAL_DISCOVERED_TOTAL_HASH = "4fa68fa3"
_GTA6_FOG_REGIONS_TOTAL = 889
GTA6_SAVE_SCHEMA_VER = 9

# Confirmed totalprogressmade qualifier hashes (section 0635cbd9, scope story000)
_PROGRESS_BREAKDOWN_KEYS = (
    ("ae6e9c22", "story"),
    ("7fdaf325", "vehicles"),
    ("7f85cc27", "weapons"),
    ("e759c3f0", "animals"),
    ("a1a4b648", "challenges"),
    ("336165a1", "gangs"),
    ("0a1a8fe7", "stunts"),
    ("e07dddc2", "meditations"),
    ("a224761e", "magazines"),
    ("45d2d4c4", "fenced_vehicles"),
    ("986f9d9b", "fenced_drugs"),
    ("e92206e3", "arcade"),
)

# Friendly fallback labels for weapons whose items.tsv row has no game_label yet
_WEAPON_FALLBACK_NAMES = {
    "weaponspec_melee_bat_default": "Baseball Bat",
    "weaponspec_melee_knife_default": "Hunting Knife",
    "weaponspec_sports_fishingrod_default": "Fishing Rod",
    "weaponspec_tool_binoculars_hightech": "Hi-Tech Binoculars",
    "weaponspec_unarmed_default": "Unarmed",
}

_SKIP_WEAPONS = {"weaponspec_unarmed_default"}

_ANIMAL_PET_PREFIXES = {"cat", "dog", "hamster", "guineapig", "ferret", "goldfish"}
_ANIMAL_FISH_AQUATIC_PREFIXES = {
    "shark", "bass", "eel", "grouper", "barracuda", "bluegill", "catfish", "gar",
    "mahi", "marlin", "perch", "pike", "pompano", "redfish", "sailfish", "snapper", "snook",
    "sturgeon", "tarpon", "tilapia", "trout", "tuna", "wahoo", "walleye", "carp", "crappie",
    "flounder", "drum", "mullet", "sheepshead", "cobia", "amberjack", "mackerel", "bonefish",
    "permit", "triggerfish", "lionfish", "pufferfish", "stingray", "ray", "manta", "dolphin",
    "manatee", "whale", "orca", "crab", "lobster", "shrimp", "octopus", "squid", "jellyfish",
    "starfish", "clam", "oyster", "seahorse", "barracuda", "fish", "bowfin", "peacock",
}
_ANIMAL_REPTILE_PREFIXES = {
    "alligator", "crocodile", "caiman", "snake", "turtle", "tortoise", "iguana", "lizard",
    "gecko", "anole", "skink", "frog", "toad", "salamander", "newt", "python", "viper", "cobra",
}
_ANIMAL_BIRD_PREFIXES = {
    "anhinga", "bird", "bluejay", "cardinal", "chicken", "cormorant", "crane", "crow", "dove",
    "duck", "eagle", "egret", "falcon", "finch", "flamingo", "goose", "grackle", "gull",
    "hawk", "heron", "hummingbird", "ibis", "jay", "killdeer", "kingfisher", "kite", "loon", "macaw",
    "mockingbird", "oriole", "osprey", "owl", "parakeet", "parrot", "pelican", "pigeon",
    "plover", "quail", "raven", "robin", "rooster", "sandpiper", "seagull", "sparrow",
    "spoonbill", "starling", "stork", "swallow", "swan", "tern", "thrush", "toucan", "turkey",
    "vulture", "warbler", "woodpecker", "wren",
}


def _infer_animal_category(slug: str) -> str:
    body = slug.lower().removeprefix("discoverable_name_").removeprefix("group_")
    first = body.split("_", 1)[0]
    if first in _ANIMAL_PET_PREFIXES:
        return "pets"
    if first in _ANIMAL_REPTILE_PREFIXES:
        return "reptiles"
    if first in _ANIMAL_BIRD_PREFIXES or "bird" in body or "owl" in body or "hawk" in body or "heron" in body or "duck" in body:
        return "birds"
    if first in _ANIMAL_FISH_AQUATIC_PREFIXES or "fish" in body or "shark" in body or "bass" in body or "ray" in body or "crab" in body:
        return "aquatic"
    return "mammals"


def _is_rare_animal(slug: str, label: str) -> bool:
    s = f"{slug} {label}".lower()
    return any(k in s for k in ("legendary", "rare", "albino", "twoheaded", "two-headed", "unique "))


def _lookup_weapon_specs(spec_name: str, db: HashDb) -> dict:
    s = spec_name.lower()
    core = s.removeprefix("weaponspec_")
    candidates = [
        f"weapon_{core}",
        f"weapon_{re.sub(r'_(default|short|long|compact|01a?|02a?)$', '', core)}",
        core,
    ]
    parts = core.split("_")
    if len(parts) >= 2:
        candidates.append(f"weapon_{parts[0]}_{parts[1]}")
    for c in candidates:
        sp = db.weapon_specs.get(c)
        if sp:
            return sp
    return {}


def _format_vehicle_name(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return s
    if any(ch.isupper() for ch in s):
        return s
    return re.sub(r"[_\-]+", " ", s).title()


def _infer_weapon_category(spec_name: str) -> str:
    s = spec_name.lower()
    if "_pistol_" in s:
        return "pistol"
    if "_revolver_" in s:
        return "revolver"
    if "_shotgun_" in s:
        return "shotgun"
    if "_smg_" in s:
        return "smg"
    if "_autorifle_" in s or "_tacrifle_" in s or "_rifle_" in s:
        return "rifle"
    if "_sniper_" in s or "_marksman_" in s:
        return "sniper"
    if "_heavy_" in s or "_launched_" in s:
        return "heavy"
    if "_thrown_" in s:
        return "thrown"
    if "_melee_" in s:
        return "melee"
    if "_sports_" in s:
        return "gear"
    return "other"


def _humanize_slug(raw: str, strip_prefix: str = "") -> str:
    s = raw
    if strip_prefix and s.lower().startswith(strip_prefix.lower()):
        s = s[len(strip_prefix):]
    s = re.sub(r"_default$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[_\-]+", " ", s).strip()
    return s.title() if s else raw


def _resolve_keys_shallow(obj: Any, db: HashDb, depth: int = 0) -> Any:
    if depth > 6:
        return obj
    if isinstance(obj, dict):
        return {(db.lookup("keys", k) or k): _resolve_keys_shallow(v, db, depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve_keys_shallow(x, db, depth + 1) for x in obj]
    return obj


def _extract_hash_value(val: Any) -> str | None:
    if isinstance(val, dict):
        return normalize_hash(val.get("$data"))
    return normalize_hash(val)


def _read_collectible_catalog(block: dict, db: HashDb, cards_collected: int | None) -> dict:
    by_hash: dict[str, bool] = {}
    for table_name in ("UniqueCollectibles", "InfiniteCollectibles"):
        table = block.get(table_name) or {}
        if not isinstance(table, dict):
            continue
        keys = (table.get("keys") or {}).get("$data", [])
        flags = (table.get("stateFlags") or {}).get("$data", [])
        counts = [(table.get(k) or {}).get("$data", []) for k in
                  ("timestampsSec", "foundCounts", "turnedInCounts")]
        for i, key in enumerate(keys):
            h = normalize_hash(key)
            if h and h != "00000000":
                # stateFlags: 5 = found, 7 = returned (e.g. Kenton treasures)
                found = (i < len(flags) and flags[i] in (5, 7)) or any(
                    i < len(values) and values[i] > 0 for values in counts
                )
                by_hash[h] = by_hash.get(h, False) or found

    groups: dict[str, list[dict]] = defaultdict(list)
    for h, item in db.tables["collectibles"].items():
        category = item.meta.get("category")
        if h not in by_hash or not category or category == "collectible cards":
            continue
        # Preserve the game's location / style numbering, including letter suffixes.
        match = re.search(r"(\d+[a-z]?)$", item.name)
        groups[category].append({
            "name": item.name,
            "number": match[1] if match else "",
            "found": by_hash[h],
        })
    categories = []
    for category, items in groups.items():
        items.sort(key=lambda item: (int(re.match(r"\d+", item["number"])[0]) if item["number"] else -1, item["name"]))
        categories.append({"category": category, "found": sum(item["found"] for item in items),
                           "total": len(items), "items": items})
    if cards_collected is not None:
        categories.append({"category": "collectible cards", "found": cards_collected, "total": None})
    categories.sort(key=lambda item: (-item["found"], item["category"]))
    mapped_found = sum(int(c["found"] or 0) for c in categories)
    mapped_total = sum(int(c["total"]) for c in categories if c["total"] is not None)
    return {
        "found_count": mapped_found,
        "total_count": mapped_total,
        "raw_found_count": sum(by_hash.values()),
        "raw_total_count": len(by_hash),
        "categories": categories,
    }


def extract_gta6_save_summary(raw_or_decoded: bytes | DecodedSave, db: HashDb | None = None) -> dict:
    """Decode (if raw bytes) and extract compact player-facing GTA VI save insights."""
    db = db or get_default_hashdb()
    decoded = raw_or_decoded if isinstance(raw_or_decoded, DecodedSave) else decode(raw_or_decoded)
    doc = decoded.json

    # Collect code & script blocks (preserving duplicates as lists per section hash)
    code_by_hash: dict[str, list[Any]] = defaultdict(list)
    for sh, body in _block_bodies(doc.get("CodeSaveBlocks", []), CODE_BLOCK_KEY):
        code_by_hash[sh].append(_resolve_keys_shallow(body, db))

    script_by_hash: dict[str, list[Any]] = defaultdict(list)
    for sh, body in _block_bodies(doc.get("ScriptSaveBlocks", []), SCRIPT_BLOCK_KEY):
        script_by_hash[sh].append(_resolve_keys_shallow(body, db))

    def first_code(sh: str) -> dict:
        lst = code_by_hash.get(sh)
        return lst[0] if lst and isinstance(lst[0], dict) else {}

    def first_script(sh: str) -> dict:
        lst = script_by_hash.get(sh)
        if not lst or not isinstance(lst[0], dict):
            return {}
        blk = lst[0]
        # Script blocks are wrapped in {"$0x45a134ec": {...}}
        if len(blk) == 1:
            inner = next(iter(blk.values()))
            if isinstance(inner, dict):
                return inner
        return blk

    # 1. Game Clock (SimpleVariables 0x765fb4e3)
    sv = first_code("765fb4e3")
    game_clock = None
    if sv.get("GameClockYear"):
        game_clock = {
            "year": int(sv.get("GameClockYear") or 0),
            "month": int(sv.get("GameClockMonth") or 0),
            "day": int(sv.get("GameClockDay") or 0),
            "hour": int(sv.get("GameClockHour") or 0),
            "minute": int(sv.get("GameClockMinute") or 0),
        }

    # 2. Decode indexed Stats Engine (0x0635cbd9)
    st = first_code("0635cbd9")
    u_bases = [normalize_hash(h) or "" for h in (st.get("UniqueBaseIds") or {}).get("$data", [])]
    u_items = [normalize_hash(h) or "" for h in (st.get("UniqueItemIds") or {}).get("$data", [])]
    u_scopes = [normalize_hash(h) or "" for h in (st.get("UniqueScopes") or {}).get("$data", [])]

    # stats_by_base[base_name] -> list of (item_hash, scope_hash, scope_name, value)
    stats_by_base: dict[str, list[tuple[str, str, str, Any]]] = defaultdict(list)
    for bucket in ("IntData", "FloatData", "BoolData", "UInt8Data", "UInt16Data", "UInt32Data", "UInt64Data"):
        b = st.get(bucket)
        if not isinstance(b, dict):
            continue
        bids = (b.get("baseIds") or {}).get("$data", [])
        iids = (b.get("itemIds") or {}).get("$data", [])
        scps = (b.get("scopes") or {}).get("$data", [])
        vals = b.get("DataValues")
        if isinstance(vals, dict):
            vals = vals.get("$data", [])
        if not isinstance(vals, list):
            continue
        n = min(len(bids), len(iids), len(scps), len(vals))
        for idx in range(n):
            bi, ii, si = bids[idx], iids[idx], scps[idx]
            if bi >= len(u_bases) or ii >= len(u_items) or si >= len(u_scopes):
                continue
            bh = u_bases[bi]
            ih = u_items[ii] if ii != 0 else ""
            sh = u_scopes[si]
            bn = db.lookup("stat_bases", bh) or bh
            sn = db.lookup("stat_owners", sh) or sh
            stats_by_base[bn].append((ih, sh, sn, vals[idx]))

    def general_stat(base: str, scope: str = "story000", default: Any = 0) -> Any:
        for ih, _sh, sn, val in stats_by_base.get(base, ()):
            if ih == "" and sn == scope:
                return val
        return default

    def qualified_stat(base: str, qh: str, scope: str = "story000", default: Any = 0) -> Any:
        target = (qh or "").lower()
        for ih, _sh, sn, val in stats_by_base.get(base, ()):
            if ih == target and sn == scope:
                return val
        return default

    def _to_sec(val: Any) -> int:
        v = float(val or 0)
        if v <= 0:
            return 0
        # GTA VI stores most timers in milliseconds (*timems), guard against seconds
        return int(round(v / 1000.0)) if v >= 1000 else int(round(v))

    veh_by_hash: dict[str, str] = {}
    veh_model_by_name: dict[str, str] = {}
    for vc in db.vehicle_catalog:
        vname = _format_vehicle_name(vc["name"])
        if vname and vc.get("model"):
            veh_model_by_name[vname.lower()] = vc["model"]
            veh_model_by_name[vc["name"].lower()] = vc["model"]
        if vc.get("model_hash"):
            veh_by_hash[vc["model_hash"]] = vname
        if vc.get("compendium_key"):
            veh_by_hash[vc["compendium_key"]] = vname

    # Verified favoriteid consumable hashes confirmed against PS5 in-game My Favorites screen
    _FAV_CONSUMABLE_VERIFIED: dict[str, str] = {
        "4406fed0": "Apple",
        "65136655": "Sprunk Soda",
        "82fd0b7d": "Patriot Beer",
    }

    def _resolve_hash_label(hv: str, is_vehicle: bool = False) -> tuple[str, str]:
        if not hv or hv == "00000000":
            return "", ""
        name = ""
        model = ""
        if is_vehicle:
            name = veh_by_hash.get(hv) or ""
            if not name:
                vent = db.entry("vehicle_display_names", hv)
                if vent:
                    name = _format_vehicle_name(vent.label or vent.name)
        if not name:
            ent = db.entry("items", hv)
            if ent:
                name = ent.label or _WEAPON_FALLBACK_NAMES.get(ent.name) or _humanize_slug(ent.name, "weaponspec_")
        if not name:
            for tbl in ("text_ids", "robberies", "game_data", "suffix_text_ids"):
                ent = db.entry(tbl, hv)
                if ent:
                    raw_n = ent.label or ent.name
                    if raw_n and not raw_n.startswith("0x"):
                        name = raw_n if ent.label else _humanize_slug(raw_n)
                        break
        if not name:
            name = _FAV_CONSUMABLE_VERIFIED.get(hv, "")
        if name and is_vehicle:
            model = veh_model_by_name.get(name.lower(), "")
        return name, model

    def resolve_favorite(qh: str, scope: str = "story000", is_vehicle: bool = False) -> dict | None:
        # GTA VI stores display text hash in favoritelabel (text_ids/items) and internal id in favoriteid
        for base_name in ("favoritelabel", "favoriteid"):
            raw_v = qualified_stat(base_name, qh, scope, 0)
            if raw_v in (None, 0, "", False):
                continue
            hv = f"{raw_v & 0xFFFFFFFF:08x}" if isinstance(raw_v, int) else (normalize_hash(raw_v) or "")
            name, model = _resolve_hash_label(hv, is_vehicle=is_vehicle)
            if name:
                out = {"name": name, "hash": hv}
                if model:
                    out["model"] = model
                return out
        return None

    def resolve_station(base_name: str, scope: str = "story000") -> dict | None:
        raw_v = general_stat(base_name, scope, 0)
        if raw_v in (None, 0, "", False):
            return None
        hv = f"{raw_v & 0xFFFFFFFF:08x}" if isinstance(raw_v, int) else (normalize_hash(raw_v) or "")
        name, _ = _resolve_hash_label(hv, is_vehicle=False)
        return {"name": name, "hash": hv} if name else None

    # 3. Owned weapons history per character container (Inventories 0xd3f59a5e)
    inv_blk = first_code("d3f59a5e")
    inv_list = inv_blk.get("Inventories") if isinstance(inv_blk.get("Inventories"), list) else []
    owned_by_char: list[set[str]] = [set(), set()]
    for char_idx in (0, 1):
        if char_idx < len(inv_list) and isinstance(inv_list[char_idx], dict):
            owh = inv_list[char_idx].get("OwnedWeaponsHistory") or []
            for entry in owh:
                h = _extract_hash_value(entry)
                if h:
                    owned_by_char[char_idx].add(h)

    # Map Container[0]/Container[1] -> Jason/Lucia using heldduration stat correlation
    char_weapon_held = {"charjason": 0, "charlucia": 0}
    c0_scores = {"charjason": 0, "charlucia": 0}
    c1_scores = {"charjason": 0, "charlucia": 0}
    for ih, _sh, sn, val in stats_by_base.get("heldduration", ()):
        if sn in char_weapon_held and isinstance(val, (int, float)) and val > 0:
            if ih in owned_by_char[0]:
                c0_scores[sn] += 1
            if ih in owned_by_char[1]:
                c1_scores[sn] += 1
    # Default container 0 = Jason, container 1 = Lucia unless inverted strongly
    jason_owned_hashes, lucia_owned_hashes = owned_by_char[0], owned_by_char[1]
    if c0_scores["charlucia"] > c0_scores["charjason"] and c1_scores["charjason"] >= c1_scores["charlucia"]:
        jason_owned_hashes, lucia_owned_hashes = owned_by_char[1], owned_by_char[0]

    # 3b. Compendium DiscoverableMemoryData (0xdbf71c51):
    # Type 0 = People met, Type 1 = Animals/Wildlife, Type 3 = Vehicles, Type 5 = Weapons, Type 6 = Equipment
    dmd_blk = first_code("dbf71c51")
    discovered_people_hashes: set[str] = set()
    discovered_animal_hashes: set[str] = set()
    discovered_vehicle_hashes: set[str] = set()
    discovered_weapon_hashes: set[str] = set()
    discovered_equipment_hashes: set[str] = set()
    for bucket_entry in dmd_blk.get("DiscoverableMemoryData") or []:
        if not isinstance(bucket_entry, dict):
            continue
        dtype = bucket_entry.get("DiscoverableType")
        nh_list = (bucket_entry.get("NameHashes") or {}).get("$data", [])
        fl_list = (bucket_entry.get("Flags") or {}).get("$data", [])
        for i, raw_h in enumerate(nh_list):
            flag = fl_list[i] if i < len(fl_list) else 1
            if not flag:
                continue
            hh = normalize_hash(raw_h)
            if not hh:
                continue
            if dtype == 0:
                discovered_people_hashes.add(hh)
            elif dtype == 1:
                discovered_animal_hashes.add(hh)
            elif dtype == 3:
                discovered_vehicle_hashes.add(hh)
            elif dtype == 5:
                discovered_weapon_hashes.add(hh)
            elif dtype == 6:
                discovered_equipment_hashes.add(hh)

    # 4. Weapons breakdown (full catalog: owned/discovered + unowned)
    wep_stats: dict[str, dict[str, Any]] = defaultdict(dict)
    for bn in ("kills", "headshots", "shots", "hits", "furthestkill", "heldduration", "ownednow", "pickedup", "loadoutduration"):
        for ih, _sh, sn, val in stats_by_base.get(bn, ()):
            if not ih or sn != "story000":
                continue
            item_ent = db.entry("items", ih)
            if not item_ent or not item_ent.name.startswith("weaponspec_"):
                continue
            wep_stats[ih][bn] = val

    weapons: list[dict] = []
    seen_weapon_names: set[str] = set()
    for ih, item_ent in db.tables["items"].items():
        if not item_ent.name.startswith("weaponspec_") or item_ent.name in _SKIP_WEAPONS or item_ent.name in seen_weapon_names:
            continue
        seen_weapon_names.add(item_ent.name)
        d = wep_stats.get(ih, {})
        kills = int(d.get("kills") or 0)
        headshots = int(d.get("headshots") or 0)
        shots = int(d.get("shots") or 0)
        furthest = round(float(d.get("furthestkill") or 0.0), 1)
        held_sec = int(round(float(d.get("heldduration") or 0) / 1000.0))
        loadout_sec = int(round(float(d.get("loadoutduration") or 0) / 1000.0))
        owned_now = bool(d.get("ownednow"))
        owned_j = ih in jason_owned_hashes
        owned_l = ih in lucia_owned_hashes
        discovered = bool(
            kills or shots or held_sec or owned_now or owned_j or owned_l or (ih in discovered_weapon_hashes)
        )
        display_name = item_ent.label or _WEAPON_FALLBACK_NAMES.get(item_ent.name) or _humanize_slug(item_ent.name, "weaponspec_")
        w_specs = _lookup_weapon_specs(item_ent.name, db)
        weapons.append(
            {
                "id": item_ent.name,
                "asset_key": item_ent.name.removeprefix("weaponspec_"),
                "name": display_name,
                "category": _infer_weapon_category(item_ent.name),
                "discovered": discovered,
                "kills": kills,
                "headshots": headshots,
                "headshot_pct": round((headshots / kills) * 100.0, 1) if kills > 0 else 0.0,
                "shots": shots,
                "furthest_kill_m": furthest,
                "held_sec": held_sec,
                "loadout_sec": loadout_sec,
                "owned_now": owned_now,
                "owned_jason": owned_j,
                "owned_lucia": owned_l,
                "specs": w_specs,
            }
        )
    weapons.sort(
        key=lambda w: (
            0 if w["discovered"] else 1,
            -w["kills"],
            -w["shots"],
            -(1 if (w["owned_jason"] or w["owned_lucia"]) else 0),
            -w["held_sec"],
            w["category"],
            w["name"],
        )
    )
    # Named presets only: ordinary component IDs and unlabeled default kits aren't
    # separate compendium entries. Discovery is recorded separately from the base gun.
    weapon_variants = sorted(
        ({
            "id": item.name,
            "asset_key": item.name.removeprefix("weaponkit_"),
            "name": item.label,
            "category": _infer_weapon_category(item.name.replace("weaponkit_", "weaponspec_", 1)),
            "variant": True,
            "discovered": h in discovered_weapon_hashes,
        } for h, item in db.tables["items"].items()
         if item.name.startswith("weaponkit_") and item.label),
        key=lambda item: (not item["discovered"], item["name"]),
    ) if isinstance(dmd_blk.get("DiscoverableMemoryData"), list) else []

    # 5. Dual Protagonists (Jason & Lucia) + Relationship (PlayerCharacter 0x22a87829)
    pc = first_code("22a87829")
    raw_rel_lv = pc.get("relationshipLevel")
    rel_score = int(pc.get("relationship") or 0)
    # GTA VI stores relationshipLevel 0-based (0..3 -> display 1/4..4/4)
    rel_display_lv = min(4, max(1, int(raw_rel_lv) + 1)) if raw_rel_lv is not None else (4 if rel_score >= 100 else 1)
    relationship = {
        "score": rel_score,
        "level": rel_display_lv,
        "cap": int(pc.get("relationshipScriptCap") or 100),
    }

    _SPEND_VEHICLES_QHS = ("09235861", "eaa1daf8", "da9f6448", "eef65fe1", "f29e8ad2", "e6657b17")
    _SPEND_WEAPONS_QHS = ("803e392c", "6c6d502c", "125b4637", "72e6ef74", "b6ac7163", "c52b5a8b")
    _SPEND_APPEARANCE_QHS = ("d244e9cb", "864b03ae", "cbaaacff", "53a1ec2c", "0980b953", "1b2ae76c", "f7df3bd4")
    _SPEND_RETAIL_QHS = ("a34b1939", "a3855b81", "543652ce", "7d6ba517", "dbdb757b", "12e74b83", "e7c56e9c")
    _SPEND_SERVICES_QHS = ("0787d01e", "3c364b57", "8d127bce", "08dcb100", "57c2e5f7", "1a10b2a1", "07b3c2bf", "a9698a9f", "7a51a424", "82463c37")
    _SPEND_ALL_QHS = _SPEND_VEHICLES_QHS + _SPEND_WEAPONS_QHS + _SPEND_APPEARANCE_QHS + _SPEND_RETAIL_QHS + _SPEND_SERVICES_QHS

    def _sum_spend(scope: str, qhs: tuple[str, ...] = _SPEND_ALL_QHS) -> int:
        total = 0
        for ih, _sh, sn, val in stats_by_base.get("lifetimemoneyspent", ()):
            if sn != scope or not isinstance(val, (int, float)) or val <= 0:
                continue
            if ih in qhs:
                total += int(val)
        return total

    def build_char(scope: str, owned_hashes: set[str]) -> dict:
        cash_total = int(general_stat("moneyownednow", scope, 0) or 0)
        bank_val = int(general_stat("moneyownednowbank", scope, 0) or 0)
        kills = int(general_stat("kills", scope, 0) or 0)
        hs = int(general_stat("headshots", scope, 0) or 0)
        owned_names = []
        for ih in sorted(owned_hashes):
            ent = db.entry("items", ih)
            if ent and ent.name not in _SKIP_WEAPONS and ent.name.startswith("weaponspec_"):
                owned_names.append(ent.label or _WEAPON_FALLBACK_NAMES.get(ent.name) or _humanize_slug(ent.name, "weaponspec_"))
        str_ups = int(qualified_stat("numlevelups", "ba36579a", scope, 0) or 0)
        car_ups = int(qualified_stat("numlevelups", "151fa137", scope, 0) or 0)
        foc_ups = int(qualified_stat("numlevelups", "e391e9e5", scope, 0) or 0)
        fav_wep = resolve_favorite("e68a4a98", scope, is_vehicle=False)
        fav_veh = resolve_favorite("dd245b9c", scope, is_vehicle=True)
        health_ent = resolve_favorite("8870468e", scope, is_vehicle=False)
        return {
            "money": cash_total,
            "bank": bank_val,
            "earned": int(general_stat("lifetimemoneyearned", scope, 0) or 0),
            "spent": _sum_spend(scope),
            "playtime_sec": _to_sec(general_stat("totalplayingtimems", scope, 0)),
            "kills": kills,
            "headshots": hs,
            "headshot_pct": round((hs / kills) * 100.0, 1) if kills > 0 else 0.0,
            "deaths": int(general_stat("deaths", scope, 0) or 0),
            "furthest_kill_m": round(float(general_stat("furthestkill", scope, 0.0) or 0.0), 1),
            "workouts": int(general_stat("numworkoutscompleted", scope, 0) or 0),
            "strength_lv": min(4, max(1, 1 + str_ups)),
            "cardio_lv": min(4, max(1, 1 + car_ups)),
            "focus_lv": min(4, max(1, 1 + foc_ups)),
            "health_state": health_ent["name"] if health_ent else "",
            "robberies": int(qualified_stat("robbed", "dbe4bf79", scope, 0) or 0),
            "clean_robberies": int(qualified_stat("robbed", "61cf93d6", scope, 0) or 0),
            "wanted_times": int(qualified_stat("reachedwantedlevel", "d52465d7", scope, 0) or 0),
            "wanted_longest_sec": _to_sec(qualified_stat("longesttimeinwantedlevel", "df3407b5", scope, 0)),
            "favorite_weapon": fav_wep,
            "favorite_vehicle": fav_veh,
            "owned_weapons": sorted(set(owned_names)),
        }

    characters = {
        "jason": build_char("charjason", jason_owned_hashes),
        "lucia": build_char("charlucia", lucia_owned_hashes),
        "relationship": relationship,
    }

    couple = {
        "total_time_sec": _to_sec(general_stat("totalplayingtimems", "story000", 0)),
        "jason_time_sec": characters["jason"]["playtime_sec"],
        "lucia_time_sec": characters["lucia"]["playtime_sec"],
        "together_time_sec": _to_sec(general_stat("totalplayingtimems", "withpartnerfreeroam", 0)),
        "holding_hands_sec": _to_sec(qualified_stat("totalplayingtimems", "1c857fcb", "story000", 0)),
        "joint_robberies": int(qualified_stat("robbed", "dbe4bf79", "withpartner", 0) or 0),
        "joint_gang_ops": int(qualified_stat("successfulhits", "336165a1", "withpartner", 0) or 0),
        "gym_memberships": int(general_stat("gymmembershipowned", "story000", 0) or 0),
    }

    favorites = {
        "radio": resolve_station("mostfavoritestation", "story000"),
        "weapon": resolve_favorite("e68a4a98", "story000", is_vehicle=False),
        "vehicle": resolve_favorite("dd245b9c", "story000", is_vehicle=True),
        "land": resolve_favorite("8b00064c", "story000", is_vehicle=True),
        "water": resolve_favorite("001db47a", "story000", is_vehicle=True),
        "air": resolve_favorite("4538c3b2", "story000", is_vehicle=True),
        "exercise": resolve_favorite("45ee0036", "story000", is_vehicle=False),
        "food": resolve_favorite("a34b1939", "story000", is_vehicle=False),
        "drink": resolve_favorite("543652ce", "story000", is_vehicle=False),
        "alcohol": resolve_favorite("003bdf3c", "story000", is_vehicle=False),
    }

    lifestyle = {
        "zombix": int(qualified_stat("numused", "12e74b83", "story000", 0) or 0),
        "adrenaline": int(qualified_stat("numused", "dc517de9", "story000", 0) or 0),
        "armor": int(qualified_stat("numtimesused", "72e6ef74", "story000", 0) or 0),
        "food": int(qualified_stat("numconsumed", "a34b1939", "story000", 0) or 0),
        "drink": int(qualified_stat("numconsumed", "543652ce", "story000", 0) or 0),
        "alcohol": int(qualified_stat("numconsumed", "003bdf3c", "story000", 0) or 0),
        "cigarettes": int(qualified_stat("numused", "35884494", "story000", 0) or 0),
        "cigars": int(qualified_stat("numused", "cf7bbf34", "story000", 0) or 0),
        "weed": int(qualified_stat("numused", "d93d54af", "story000", 0) or 0),
        "vape": int(qualified_stat("numused", "57bdaca7", "story000", 0) or 0),
        "shots_fired": int(qualified_stat("numused", "125b4637", "story000", 0) or 0),
    }

    spending = {
        "vehicles": _sum_spend("story000", _SPEND_VEHICLES_QHS),
        "weapons": _sum_spend("story000", _SPEND_WEAPONS_QHS),
        "appearance": _sum_spend("story000", _SPEND_APPEARANCE_QHS),
        "food_retail": _sum_spend("story000", _SPEND_RETAIL_QHS),
        "services": _sum_spend("story000", _SPEND_SERVICES_QHS),
    }
    spending["total"] = sum(spending.values())

    evaded_by_star = [
        int(qualified_stat("evadedwantedlevel", qh, "story000", 0) or 0)
        for qh in ("d52465d7", "0655c839", "b87eac8c", "7e12b7b1", "66a188cf")
    ]
    wanted = {
        "times_wanted": int(qualified_stat("reachedwantedlevel", "d52465d7", "story000", 0) or 0),
        "stars_gained": int(qualified_stat("reachedwantedlevel", "df3407b5", "story000", 0) or 0),
        "stars_evaded": int(qualified_stat("evadedwantedlevel", "df3407b5", "story000", 0) or 0),
        "evaded_by_star": evaded_by_star,
        "max_star_evaded": max((i + 1 for i, c in enumerate(evaded_by_star) if c > 0), default=0),
        "longest_chase_sec": _to_sec(qualified_stat("longesttimeinwantedlevel", "df3407b5", "story000", 0)),
        "busted": int(general_stat("busted", "story000", 0) or 0),
        "lost_on_death": int(qualified_stat("lifetimemoneylost", "37a41bb6", "story000", 0) or 0),
        "lost_on_arrest": int(qualified_stat("lifetimemoneylost", "91f9a755", "story000", 0) or 0),
    }

    # 6. Vehicle Compendium by Class + Individual Discovered/Undiscovered Vehicles
    veh_class_counts: dict[str, int] = {}
    veh_discovered_total = 0
    for ih, _sh, sn, val in stats_by_base.get("studied", ()):
        if sn != "story000" or not isinstance(val, (int, float)) or val <= 0:
            continue
        if ih == _VEHICLE_DISCOVERED_TOTAL_HASH:
            veh_discovered_total = int(val)
        page = db.vehicle_page_counters.get(ih)
        if page:
            veh_class_counts[page] = max(veh_class_counts.get(page, 0), int(val))

    veh_items: list[dict] = []
    veh_page_matched: dict[str, int] = defaultdict(int)
    for vc in db.vehicle_catalog:
        disc = bool(
            (vc["compendium_key"] and vc["compendium_key"] in discovered_vehicle_hashes)
            or (vc["model_hash"] and vc["model_hash"] in discovered_vehicle_hashes)
        )
        if disc:
            veh_page_matched[vc["page"]] += 1
        model_key = vc["model"]
        raw_vsp = db.vehicle_specs.get(model_key) or {}
        vsp = dict(raw_vsp)
        if vsp.get("make") and str(vsp["make"]).islower():
            vsp["make"] = str(vsp["make"]).title()
        veh_items.append(
            {
                "model": model_key,
                "compendium_key": vc["compendium_key"],
                "name": _format_vehicle_name(vc["name"]),
                "page": vc["page"],
                "discovered": disc,
                "specs": vsp,
            }
        )
    veh_items.sort(key=lambda x: (0 if x["discovered"] else 1, x["page"], x["name"]))

    veh_classes: list[dict] = []
    for page, total in sorted(db.vehicle_page_totals.items()):
        disc = min(max(veh_class_counts.get(page, 0), veh_page_matched.get(page, 0)), total)
        veh_classes.append(
            {
                "page": page,
                "discovered": disc,
                "total": total,
                "pct": round((disc / total) * 100.0, 1) if total > 0 else 0.0,
            }
        )
    veh_classes.sort(key=lambda x: (-x["discovered"], -x["pct"], x["page"]))
    compendium_total = sum(db.vehicle_page_totals.values())
    if veh_discovered_total == 0:
        veh_discovered_total = max(len(discovered_vehicle_hashes), sum(x["discovered"] for x in veh_classes))

    vehicles = {
        "discovered_total": veh_discovered_total,
        "compendium_total": compendium_total,
        "classes": veh_classes,
        "items": veh_items,
    }

    # 7. Completed Missions (highestmedal / bestcompletiontime)
    mission_map: dict[str, dict] = {}
    for ih, sh, sn, val in stats_by_base.get("highestmedal", ()):
        if ih == "" and isinstance(val, (int, float)) and val > 0:
            owner_ent = db.entry("stat_owners", sh)
            mis_ent = db.entry("missions", sh)
            title = (owner_ent.label if owner_ent else "") or (mis_ent.display_name if mis_ent else "") or ""
            if not title:
                continue
            mission_map[sh] = {"id": sn, "title": title, "medal": int(val), "best_time_sec": 0}
    for ih, sh, sn, val in stats_by_base.get("bestcompletiontime", ()):
        if ih == "" and isinstance(val, (int, float)) and val > 0:
            if sh not in mission_map:
                owner_ent = db.entry("stat_owners", sh)
                mis_ent = db.entry("missions", sh)
                title = (owner_ent.label if owner_ent else "") or (mis_ent.display_name if mis_ent else "") or ""
                if not title:
                    continue
                mission_map[sh] = {"id": sn, "title": title, "medal": 0, "best_time_sec": 0}
            mission_map[sh]["best_time_sec"] = int(round(float(val) / 1000.0))
    missions_list = sorted(mission_map.values(), key=lambda m: (-m["medal"], -m["best_time_sec"], m["title"]))

    # 8. Gang Operations (full catalog: raided + unraided)
    gang_ops_map: dict[str, dict] = {}
    for gcat in db.gang_catalog:
        gang_ops_map[gcat["owner_hash"]] = {
            "name": gcat["name"],
            "gang": gcat["gang"],
            "kind": gcat["kind"],
            "counts_for_100": gcat["counts_for_100"],
            "raided": False,
            "hits": 0,
            "items_found": 0,
        }
    for bn in ("successfulhits", "robbed", "uniqueitemsfound"):
        for ih, sh, _sn, val in stats_by_base.get(bn, ()):
            if not val:
                continue
            gent = db.entry("gang_operations", sh)
            if not gent:
                continue
            rec = gang_ops_map.setdefault(
                sh,
                {
                    "name": gent.display_name,
                    "gang": gent.meta.get("gang", ""),
                    "kind": gent.meta.get("kind", ""),
                    "counts_for_100": True,
                    "raided": False,
                    "hits": 0,
                    "items_found": 0,
                },
            )
            if bn in ("successfulhits", "robbed"):
                rec["hits"] = max(rec["hits"], int(val))
                rec["raided"] = True
            elif bn == "uniqueitemsfound":
                rec["items_found"] = max(rec["items_found"], int(val))
                rec["raided"] = True
    gang_operations = sorted(gang_ops_map.values(), key=lambda x: (0 if x["raided"] else 1, -x["hits"], x["name"]))

    # 9. Cards have a story counter, but their dictionary IDs do not line up
    # with the two collectible location tables.
    card_stat = joaat_hex("collectiblecards")
    cards_collected = next((int(value) for ih, _, scope, value in stats_by_base.get("numcollected", ())
                            if ih == card_stat and scope == "story000"), None)
    collectibles = _read_collectible_catalog(first_code("e4fcc5fa"), db, cards_collected)

    # 9b. Wildlife & Animals Compendium (DiscoverableType 1 + animals.tsv)
    animal_studied_stat = 0
    for ih, _sh, sn, val in stats_by_base.get("studied", ()):
        if sn == "story000" and ih == _ANIMAL_DISCOVERED_TOTAL_HASH and isinstance(val, (int, float)):
            animal_studied_stat = int(val)
            break

    animal_items: list[dict] = []
    animal_cat_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"discovered": 0, "total": 0})
    for ac in db.animal_catalog:
        disc = ac["hash"] in discovered_animal_hashes
        label = ac["label"] or _humanize_slug(ac["name"], "discoverable_name_")
        if label.isupper():
            label = label.title()
        cat = _infer_animal_category(ac["name"])
        rare = _is_rare_animal(ac["name"], label)
        animal_cat_counts[cat]["total"] += 1
        if disc:
            animal_cat_counts[cat]["discovered"] += 1
        animal_items.append(
            {
                "id": ac["name"],
                "name": label,
                "category": cat,
                "rare": rare,
                "discovered": disc,
            }
        )
    animal_items.sort(key=lambda a: (0 if a["discovered"] else 1, 0 if a["rare"] else 1, a["category"], a["name"]))
    animals_discovered_matched = sum(1 for a in animal_items if a["discovered"])
    animals = {
        "discovered_total": max(animals_discovered_matched, animal_studied_stat, len(discovered_animal_hashes)),
        "catalog_total": len(animal_items),
        "by_category": [
            {"category": k, "discovered": v["discovered"], "total": v["total"]}
            for k, v in sorted(animal_cat_counts.items(), key=lambda kv: (-kv[1]["discovered"], -kv[1]["total"], kv[0]))
        ],
        "items": animal_items,
    }

    # 10. Bank Ledger (ScriptBankLedger 0x6296c122)
    ledger_blk = first_script("6296c122")
    raw_entries = ledger_blk.get("BankLedgerHistoryEntrySaveData") if isinstance(ledger_blk.get("BankLedgerHistoryEntrySaveData"), list) else []
    bank_ledger: list[dict] = []
    for e in raw_entries:
        if not isinstance(e, dict):
            continue
        delta = int(e.get("Delta") or 0)
        bal = int(e.get("Balance") or 0)
        if delta == 0 and bal == 0:
            continue
        party = ""
        for field_name in ("TransactionInitiator", "BusinessLabel"):
            fh = _extract_hash_value(e.get(field_name))
            if fh and fh != "00000000":
                ent = db.entry("stat_owners", fh) or db.entry("text_ids", fh)
                if ent and ent.display_name:
                    party = ent.display_name.title() if ent.display_name.islower() else ent.display_name
                    break
        bank_ledger.append(
            {
                "entry_id": int(e.get("EntryId") or 0),
                "delta": delta,
                "balance": bal,
                "party": party,
            }
        )
    bank_ledger.sort(key=lambda x: -x["entry_id"])
    bank_ledger = bank_ledger[:20]

    # 11. World, Challenges, Completion & Career Highlights
    fow_blk = first_code("6ac593ca")
    fow_regions = 0
    for v in fow_blk.values():
        if isinstance(v, list):
            fow_regions = len(v)
            break

    # Real user-taken photos live in ScriptUGCPhotos (0xe239d1ec), not the fixed 128-slot Photos.photoIds array
    ugc_photos_blk = first_script("e239d1ec")
    ugc_photo_entries = ugc_photos_blk.get("UGCPhotoSaveData") if isinstance(ugc_photos_blk.get("UGCPhotoSaveData"), list) else []
    photos_count = sum(
        1 for entry in ugc_photo_entries
        if isinstance(entry, dict) and int(entry.get("PhotoId") or 0) != 0
    )

    disc_blk = first_code("940e954d")
    discoveries_count = len(disc_blk.get("Discovered") or []) if isinstance(disc_blk.get("Discovered"), list) else 0

    rob_blk = first_code("3a4cbf5d")
    rob_hist = rob_blk.get("History") if isinstance(rob_blk.get("History"), dict) else {}
    robberies_count = 0
    for v in rob_hist.values():
        if isinstance(v, list):
            robberies_count = len(v)
            break

    # 11b. People & Equipment discovered (DMD type 0 & type 6)
    def _resolve_dmd_names(hashes: set[str], tables: tuple[str, ...]) -> list[str]:
        names: list[str] = []
        for hh in sorted(hashes):
            label = ""
            for tbl in tables:
                ent = db.entry(tbl, hh)
                if ent and ent.display_name:
                    label = ent.display_name
                    break
            if label:
                names.append(label)
        return sorted(set(names))

    people_names = _resolve_dmd_names(discovered_people_hashes, ("text_ids", "stat_owners", "items"))
    equipment_names = _resolve_dmd_names(discovered_equipment_hashes, ("text_ids", "items"))

    # 11c. 8-category menu challenges (80) + 62 story cheats from Challenges (0x3000010d) & UnlockLists
    ch_blk = first_code("3000010d")
    ch_sets_by_hash: dict[str, list[dict]] = {}
    for s_ent in ch_blk.get("savedChallengeSets") or []:
        if not isinstance(s_ent, dict):
            continue
        sh = _extract_hash_value(s_ent.get("challengeSetId"))
        sc = s_ent.get("savedChallenges")
        if sh and isinstance(sc, list):
            ch_sets_by_hash[sh] = sc

    challenge_cats: list[dict] = []
    ch_done_total = 0
    ch_total = 0
    for cfg in CHALLENGE_SETS:
        sc = ch_sets_by_hash.get(cfg["hash"], [])
        cat_items: list[dict] = []
        cat_done = 0
        slot_defs = CHALLENGE_ITEMS.get(cfg["id"], ())
        for idx, item in enumerate(sc, 1):
            if not isinstance(item, dict):
                continue
            cid = _extract_hash_value(item.get("challengeId")) or ""
            done = bool(item.get("isComplete"))
            if done:
                cat_done += 1
            known = KNOWN_CHALLENGES.get(cid) or (slot_defs[idx - 1] if idx - 1 < len(slot_defs) else None)
            cat_items.append(
                {
                    "slot": idx,
                    "done": done,
                    "title": known[0] if known else "",
                    "detail": known[1] if known else "",
                    "title_zh": known[2] if known else "",
                    "detail_zh": known[3] if known else "",
                }
            )
        cat_total = len(cat_items)
        ch_done_total += cat_done
        ch_total += cat_total
        challenge_cats.append(
            {
                "id": cfg["id"],
                "completed": cat_done,
                "total": cat_total,
                "reward_5": cfg["reward_5"],
                "reward_10": cfg["reward_10"],
                "items": cat_items,
            }
        )

    # Cross-check 62 cheats across challenge tracker set (d6d53427) and unlock bit arrays
    cheat_tracker_done: dict[str, bool] = {}
    for item in ch_sets_by_hash.get(CHEAT_CHALLENGE_SET_HASH, []):
        if isinstance(item, dict):
            tid = _extract_hash_value(item.get("challengeId"))
            if tid:
                cheat_tracker_done[tid] = bool(item.get("isComplete"))

    unlock_states: dict[str, int] = {}
    for sec_h in UNLOCK_LIST_SECTIONS:
        ublk = first_code(sec_h)
        u_ids = (ublk.get("UnlockItemHashArray") or {}).get("$data", [])
        u_st = (ublk.get("UnlockItemPackedDataArray") or {}).get("$data", [])
        for i in range(min(len(u_ids), len(u_st))):
            uh = normalize_hash(u_ids[i])
            if uh:
                unlock_states[uh] = int(u_st[i] or 0)

    story_cheats_enabled = bool(unlock_states.get(STORY_CHEATS_MARKER_HASH, 0) & 2)
    cheats_list: list[dict] = []
    for name_en, name_zh, u_hash, t_hash, cat, buttons, eff_en, eff_zh, unl_en, unl_zh in CHEAT_CATALOG:
        is_unlocked = bool(cheat_tracker_done.get(t_hash)) or bool(unlock_states.get(u_hash, 0) & 2)
        cheats_list.append(
            {
                "name": name_en,
                "name_zh": name_zh,
                "category": cat,
                "effect": eff_en,
                "effect_zh": eff_zh,
                "unlock": unl_en,
                "unlock_zh": unl_zh,
                "buttons": list(buttons),
                "unlocked": is_unlocked,
            }
        )
    cheats_unlocked = sum(1 for c in cheats_list if c["unlocked"])
    challenges_save = {
        "completed": ch_done_total,
        "total": ch_total,
        "pct": round((ch_done_total / ch_total) * 100.0, 1) if ch_total > 0 else 0.0,
        "categories": challenge_cats,
        "story_cheats_enabled": story_cheats_enabled,
        "cheats_unlocked": cheats_unlocked,
        "cheats_total": len(cheats_list),
        "cheats": cheats_list,
    }

    # 11d. Official 100% completion & breakdown from totalprogressmade (0635cbd9)
    tpm_by_item: dict[str, float] = {}
    for ih, _sh, sn, val in stats_by_base.get("totalprogressmade", ()):
        if sn == "story000" and isinstance(val, (int, float)):
            tpm_by_item[ih] = round(float(val), 2)
    overall_completion_pct = tpm_by_item.get("")
    completion_breakdown = {
        key: tpm_by_item[qh]
        for qh, key in _PROGRESS_BREAKDOWN_KEYS
        if qh in tpm_by_item
    }
    completion = {
        "overall_pct": overall_completion_pct,
        "breakdown": completion_breakdown,
    }

    # 11e. Accurate save-based compendium roll-up (avoids corrupted UDS EventMainStat2)
    wep_disc = sum(1 for w in weapons if w["discovered"])
    var_disc = sum(1 for v in weapon_variants if v["discovered"])
    comp_disc = wep_disc + var_disc + vehicles["discovered_total"] + animals["discovered_total"]
    comp_tot = len(weapons) + len(weapon_variants) + vehicles["compendium_total"] + animals["catalog_total"]
    compendium_summary = {
        "discovered": comp_disc,
        "total": comp_tot,
        "pct": round((comp_disc / comp_tot) * 100.0, 1) if comp_tot > 0 else 0.0,
        "weapons": {"discovered": wep_disc, "total": len(weapons)},
        "weapon_variants": {"discovered": var_disc, "total": len(weapon_variants)},
        "vehicles": {"discovered": vehicles["discovered_total"], "total": vehicles["compendium_total"]},
        "animals": {"discovered": animals["discovered_total"], "total": animals["catalog_total"]},
        "people": {"discovered": len(discovered_people_hashes), "names": people_names},
        "equipment": {"discovered": len(discovered_equipment_hashes), "names": equipment_names},
    }

    total_kills = int(general_stat("kills", "story000", 0) or 0)
    total_hs = int(general_stat("headshots", "story000", 0) or 0)
    total_hits = int(general_stat("hits", "story000", 0) or 0)
    total_misses = int(general_stat("misses", "story000", 0) or 0)
    total_shots = total_hits + total_misses

    career = {
        "kills": total_kills,
        "headshots": total_hs,
        "headshot_pct": round((total_hs / total_kills) * 100.0, 1) if total_kills > 0 else 0.0,
        "deaths": int(general_stat("deaths", "story000", 0) or 0),
        "hits": total_hits,
        "accuracy_pct": round((total_hits / total_shots) * 100.0, 1) if total_shots > 0 else 0.0,
        "furthest_kill_m": round(float(general_stat("furthestkill", "story000", 0.0) or 0.0), 1),
        "fastest_speed_kmh": round(float(general_stat("fastestspeed", "story000", 0.0) or 0.0), 1),
        "total_earned": int(general_stat("lifetimemoneyearned", "story000", 0) or 0),
        "carjackings": int(general_stat("carjackings", "story000", 0) or 0),
        "busted": int(general_stat("busted", "story000", 0) or 0),
        "robberies_count": robberies_count,
        "fog_regions": fow_regions,
        "fog_regions_total": _GTA6_FOG_REGIONS_TOTAL,
        "fog_pct": round((fow_regions / _GTA6_FOG_REGIONS_TOTAL) * 100.0, 1) if fow_regions > 0 else 0.0,
        "photos_count": photos_count,
        "discoveries_count": discoveries_count,
        "collectibles_found": collectibles["found_count"],
        "collectibles_total": collectibles["total_count"],
    }

    return {
        "schema_ver": GTA6_SAVE_SCHEMA_VER,
        "valid": bool(decoded.ok),
        "game_clock": game_clock,
        "characters": characters,
        "couple": couple,
        "favorites": favorites,
        "lifestyle": lifestyle,
        "spending": spending,
        "wanted": wanted,
        "career": career,
        "completion": completion,
        "compendium_summary": compendium_summary,
        "challenges": challenges_save,
        "weapons": weapons,
        "weapon_variants": weapon_variants,
        "vehicles": vehicles,
        "animals": animals,
        "missions": {
            "completed_count": len(missions_list),
            "items": missions_list,
        },
        "gang_operations": gang_operations,
        "collectibles": collectibles,
        "bank_ledger": bank_ledger,
    }


def try_extract_gta6_save_summary(raw: bytes, db: HashDb | None = None) -> dict | None:
    """Best-effort read-only decode; returns None for non-mode-3 or corrupt files."""
    try:
        return extract_gta6_save_summary(raw, db=db)
    except (AsavError, ValueError, KeyError, TypeError):
        return None
