"""Name tables for RAGE 32-bit hashes (JOAAT / ``atStringHash``).

Loads all 15 community-maintained GTA VI hash database TSVs bundled in
``hashdb/`` — handling per-table column schemas (``hash``, ``key_hash``,
``content_id``, ``owner_hash``, ``compendium_key``, ``id``) and preserving
rich in-game display labels (``game_label``, ``game_name``, ``title``,
``map_name``, ``category``, ``page``, ``page_counter``).
"""
from __future__ import annotations

import csv
import functools
import json
import pathlib
from dataclasses import dataclass, field

#: file -> (label, role)
TABLES = {
    "sections.tsv": ("sections", "CodeSaveBlock / ScriptSaveBlock section names"),
    "json_keys.tsv": ("keys", "JSON field names inside a section"),
    "items.tsv": ("items", "item / object ids (weapons, pickups, props)"),
    "slots.tsv": ("slots", "slot ids used by several sections"),
    "vehicle_compendium.tsv": ("vehicles", "vehicle compendium ids"),
    "collectibles.tsv": ("collectibles", "collectible ids"),
    "missions_and_tasks.tsv": ("missions", "mission / task ids"),
    "stat_screen_labels.tsv": ("stat_labels", "stat screen labels"),
    "stat_bases.tsv": ("stat_bases", "stat base names"),
    "stat_owners.tsv": ("stat_owners", "stat owners"),
    "text_ids.tsv": ("text_ids", "localised text ids"),
    "suffix_text_ids.tsv": ("suffix_text_ids", "localised text id suffixes"),
    "gang_operations.tsv": ("gang_operations", "gang operation ids"),
    "robbery_locations.tsv": ("robberies", "robbery location ids"),
    "game_data.tsv": ("game_data", "misc game data ids"),
}

_HASH_COLUMNS = ("hash", "key_hash", "owner_hash", "content_id", "compendium_key", "id")
_NAME_COLUMNS = ("name", "game_name", "title", "owner", "label", "game_text", "text_start")
_LABEL_COLUMNS = ("game_label", "game_name", "title", "map_name", "label", "game_text")


def joaat_hex(text: str) -> str:
    """Standard unsigned JOAAT hash as 8-char lowercase hex."""
    h = 0
    for c in text.encode("utf-8"):
        h = (h + c) & 0xFFFFFFFF
        h = (h + ((h << 10) & 0xFFFFFFFF)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + ((h << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    h ^= h >> 11
    h = (h + ((h << 15) & 0xFFFFFFFF)) & 0xFFFFFFFF
    return f"{h:08x}"


@dataclass(frozen=True)
class Entry:
    name: str
    confidence: str = ""
    source: str = ""
    label: str = ""
    meta: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.name or self.label)

    @property
    def display_name(self) -> str:
        return self.label or self.name


class HashDb:
    """Lookup tables keyed by the 8-hex-digit hash (lower case)."""

    def __init__(self, root: str | pathlib.Path | None = None):
        self.root = pathlib.Path(root) if root is not None else (pathlib.Path(__file__).resolve().parent / "hashdb")
        self.tables: dict[str, dict[str, Entry]] = {}
        self.vehicle_catalog: list[dict[str, str]] = []
        self.vehicle_display_names: dict[str, str] = {}
        self.vehicle_page_counters: dict[str, str] = {}
        self.vehicle_page_totals: dict[str, int] = {}
        self.gang_catalog: list[dict[str, str]] = []
        self.animal_catalog: list[dict[str, str]] = []
        self.vehicle_specs: dict[str, dict] = {}
        self.weapon_specs: dict[str, dict] = {}

        self._load_aux_files()
        for fname, (label, _role) in TABLES.items():
            path = self.root / fname
            self.tables[label] = self._read(path, label) if path.exists() else {}

    def _load_aux_files(self) -> None:
        vdisp = self.root / "vehicle_display_names.tsv"
        if vdisp.exists():
            with vdisp.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    m = (row.get("model") or "").strip().lower()
                    d = (row.get("display") or "").strip()
                    if m and d:
                        self.vehicle_display_names[m] = d

        anim = self.root / "animals.tsv"
        if anim.exists():
            with anim.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    h = normalize_hash(row.get("hash"))
                    nm = (row.get("name") or "").strip()
                    lb = (row.get("game_label") or "").strip()
                    if h and (nm or lb):
                        self.animal_catalog.append({"hash": h, "name": nm, "label": lb})

        specs_fp = self.root / "specs.json"
        if specs_fp.exists():
            try:
                sp = json.loads(specs_fp.read_text(encoding="utf-8"))
                if isinstance(sp, dict):
                    self.vehicle_specs = sp.get("vehicles") or {}
                    self.weapon_specs = sp.get("weapons") or {}
            except (json.JSONDecodeError, OSError):
                pass

    def _read(self, path: pathlib.Path, label: str) -> dict[str, Entry]:
        out: dict[str, Entry] = {}
        with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh, delimiter="\t")
            if not reader.fieldnames:
                return out
            fields = [f.strip() for f in reader.fieldnames if f]
            hash_col = next((c for c in _HASH_COLUMNS if c in fields), None)
            if not hash_col:
                return out

            for row in reader:
                h_raw = (row.get(hash_col) or "").strip().lower()
                h = normalize_hash(h_raw)
                name = ""
                for nc in _NAME_COLUMNS:
                    v = (row.get(nc) or "").strip()
                    if v:
                        name = v
                        break
                disp = ""
                for lc in _LABEL_COLUMNS:
                    v = (row.get(lc) or "").strip()
                    if v:
                        disp = v
                        break

                if label == "vehicles":
                    page = (row.get("page") or "").strip()
                    pc = normalize_hash((row.get("page_counter") or "").strip())
                    model = (row.get("model") or "").strip().lower()
                    gname = self.vehicle_display_names.get(model) or (row.get("game_name") or model).strip()
                    if page:
                        self.vehicle_page_totals[page] = self.vehicle_page_totals.get(page, 0) + 1
                        if pc:
                            self.vehicle_page_counters.setdefault(pc, page)
                    if gname and page:
                        self.vehicle_catalog.append(
                            {
                                "compendium_key": h or "",
                                "model_hash": joaat_hex(model) if model else "",
                                "model": model,
                                "name": gname,
                                "page": page,
                            }
                        )
                elif label == "gang_operations":
                    map_name = (row.get("map_name") or row.get("owner") or "").strip()
                    if h and map_name:
                        self.gang_catalog.append(
                            {
                                "owner_hash": h,
                                "name": map_name,
                                "gang": (row.get("gang") or "").strip(),
                                "kind": (row.get("kind") or "").strip(),
                                "counts_for_100": (row.get("counts_for_100") or "").strip().lower() == "yes",
                            }
                        )
                if not h or (not name and not disp):
                    continue

                meta = {
                    k: (row.get(k) or "").strip()
                    for k in ("category", "page", "page_counter", "model", "gang", "kind", "type", "map_name", "mission_id", "vehicle_model")
                    if k in row and (row.get(k) or "").strip()
                }
                entry = Entry(
                    name=name or disp,
                    confidence=(row.get("confidence") or "").strip(),
                    source=(row.get("source") or "").strip(),
                    label=disp,
                    meta=meta,
                )
                out.setdefault(h, entry)

                # Secondary JOAAT aliases for missions (mission_id) and vehicles (model)
                if label == "missions" and meta.get("mission_id"):
                    out.setdefault(joaat_hex(meta["mission_id"].lower()), entry)
                elif label == "vehicles" and meta.get("model"):
                    out.setdefault(joaat_hex(meta["model"].lower()), entry)
        return out

    # -- helpers ---------------------------------------------------------
    def stats(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.tables.items()}

    def lookup(self, kind: str, value) -> str | None:
        """``value`` may be ``"$0x1a2b3c4d"``, ``"1a2b3c4d"`` or an int."""
        h = normalize_hash(value)
        if h is None:
            return None
        e = self.tables.get(kind, {}).get(h)
        return e.name if e else None

    def label(self, kind: str, value) -> str | None:
        h = normalize_hash(value)
        if h is None:
            return None
        e = self.tables.get(kind, {}).get(h)
        return e.display_name if e else None

    def entry(self, kind: str, value) -> Entry | None:
        h = normalize_hash(value)
        return self.tables.get(kind, {}).get(h) if h else None

    def resolve_any(
        self,
        value,
        prefer=("items", "vehicles", "collectibles", "missions", "gang_operations", "robberies", "slots"),
    ) -> str | None:
        for kind in prefer:
            n = self.lookup(kind, value)
            if n:
                return n
        return None

    def reverse(self, name: str) -> dict[str, list[str]]:
        """Every table row whose name matches ``name`` (case-insensitive)."""
        want = name.strip().lower()
        return {
            kind: [h for h, e in table.items() if e.name.lower() == want]
            for kind, table in self.tables.items()
        }


def normalize_hash(value) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return "%08x" % (value & 0xFFFFFFFF)
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if s.startswith("$0x"):
        s = s[3:]
    elif s.startswith("0x"):
        s = s[2:]
    return s if len(s) == 8 and all(c in "0123456789abcdef" for c in s) else None


@functools.lru_cache(maxsize=1)
def get_default_hashdb() -> HashDb:
    return HashDb()
