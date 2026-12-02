"""Parser and icon extractor for Sony PS5 TROPHY.UCP archive files."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from ..config import LANG_PRIORITY

_UCP_MAGIC = 0xB228C60A
_TABLE_OFFSET = 0x60
_ENTRY_SIZE = 64
_MAX_ENTRIES = 4096

_GRADE_MAP = {
    "P": "platinum",
    "G": "gold",
    "S": "silver",
    "B": "bronze",
}


@dataclass(frozen=True)
class UcpEntry:
    name: str
    offset: int
    size: int


class UcpArchive:
    """Random-access reader over a Sony TROPHY.UCP container."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.file_size = path.stat().st_size
        self.entries: dict[str, UcpEntry] = {}
        self._parse_table()

    def _parse_table(self) -> None:
        with self.path.open("rb") as f:
            head = f.read(_TABLE_OFFSET)
            if len(head) < _TABLE_OFFSET:
                raise ValueError(f"{self.path}: truncated UCP header")
            magic = struct.unpack_from(">I", head, 0)[0]
            if magic != _UCP_MAGIC:
                raise ValueError(f"{self.path}: invalid UCP magic 0x{magic:08x}")
            count = struct.unpack_from(">I", head, 0x10)[0]
            entry_size = struct.unpack_from(">I", head, 0x14)[0]
            if entry_size != _ENTRY_SIZE or count == 0 or count > _MAX_ENTRIES:
                raise ValueError(f"{self.path}: UCP header out of range (count={count}, size={entry_size})")
            table = f.read(count * _ENTRY_SIZE)
            if len(table) < count * _ENTRY_SIZE:
                raise ValueError(f"{self.path}: truncated UCP entry table")

        for i in range(count):
            off = i * _ENTRY_SIZE
            raw_name = table[off : off + 32].split(b"\x00", 1)[0]
            name = raw_name.decode("ascii", errors="strict")
            if not name or any(ord(c) <= 0x20 or ord(c) >= 0x7F or c in "/\\" for c in name):
                raise ValueError(f"{self.path}: invalid entry name at index {i}")
            entry_off, entry_sz = struct.unpack_from(">QQ", table, off + 32)
            if entry_off > self.file_size or entry_sz > self.file_size - entry_off:
                raise ValueError(f"{self.path}: entry {name} out of bounds")
            self.entries[name] = UcpEntry(name=name, offset=entry_off, size=entry_sz)

    def read_entry(self, name: str, max_bytes: int = 8 * 1024 * 1024) -> bytes | None:
        entry = self.entries.get(name)
        if not entry or entry.size > max_bytes:
            return None
        with self.path.open("rb") as f:
            f.seek(entry.offset)
            return f.read(entry.size)


def choose_language_candidates(
    preferred: str,
    available: Iterable[str],
    default_lang: str = "",
) -> list[str]:
    """Build ordered list of language tags matching OpenPSApp's fallback rules."""
    avail_list = list(available)

    def primary(tag: str) -> str:
        return tag.split("-", 1)[0]

    def has_script(tag: str) -> bool:
        parts = tag.split("-", 1)
        return len(parts) == 2 and len(parts[1]) == 4

    order: list[str] = []

    def add(tag: str) -> None:
        if tag and tag not in order:
            order.append(tag)

    for cand in [preferred, *LANG_PRIORITY]:
        if not cand:
            continue
        add(cand)
        if not has_script(cand):
            for tag in avail_list:
                if primary(tag) == primary(cand) and not has_script(tag):
                    add(tag)

    add(default_lang)
    add("en-US")
    for tag in avail_list:
        add(tag)
    return order


def _normalize_group_id(raw: object) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return "0000"
    if txt.isdigit():
        return txt.zfill(4)
    return txt


def parse_ucp_and_extract_icons(
    ucp_path: Path,
    np_comm_id: str,
    assets_out_dir: Path,
    preferred_lang: str = "zh-Hans",
) -> dict:
    """Parse trophy definitions, DLC groups, and icons from TROPHY.UCP."""
    archive = UcpArchive(ucp_path)
    conf_raw = archive.read_entry("tropconf.json")
    if not conf_raw:
        raise ValueError(f"{np_comm_id}: missing tropconf.json")
    conf = json.loads(conf_raw.decode("utf-8"))
    trophy_confs = conf.get("trophies")
    if not isinstance(trophy_confs, list):
        raise ValueError(f"{np_comm_id}: tropconf.json has no trophies array")

    tropmeta_langs = [
        name[len("tropmeta_") : -len(".json")]
        for name in archive.entries
        if name.startswith("tropmeta_") and name.endswith(".json")
    ]
    langs = choose_language_candidates(
        preferred_lang, tropmeta_langs, str(conf.get("defaultLanguage") or "")
    )

    meta_json = None
    chosen_lang = ""
    for lang in langs:
        raw = archive.read_entry(f"tropmeta_{lang}.json")
        if raw:
            meta_json = json.loads(raw.decode("utf-8"))
            chosen_lang = lang
            break
    if meta_json is None:
        for name in sorted(archive.entries):
            if name.startswith("tropmeta_") and name.endswith(".json"):
                raw = archive.read_entry(name)
                if raw:
                    meta_json = json.loads(raw.decode("utf-8"))
                    chosen_lang = name[len("tropmeta_") : -len(".json")]
                    break

    metadata = (meta_json or {}).get("metadata") or {}
    set_name = str((metadata.get("titleMetadata") or {}).get("name") or "").strip() or np_comm_id
    alt_names: list[str] = []
    for lang_name in archive.entries:
        if lang_name.startswith("tropmeta_") and lang_name.endswith(".json"):
            raw_alt = archive.read_entry(lang_name)
            if raw_alt:
                try:
                    alt_meta = json.loads(raw_alt.decode("utf-8")).get("metadata") or {}
                    nm = str((alt_meta.get("titleMetadata") or {}).get("name") or "").strip()
                    if nm and nm not in alt_names:
                        alt_names.append(nm)
                except Exception:
                    pass

    group_names: dict[str, str] = {}
    for gm in metadata.get("groupMetadata") or []:
        gid = _normalize_group_id(gm.get("id"))
        gname = str(gm.get("name") or "").strip()
        if gname:
            group_names[gid] = gname

    meta_by_id: dict[int, tuple[str, str]] = {}
    for item in metadata.get("trophyMetadata") or []:
        try:
            tid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        meta_by_id[tid] = (str(item.get("name") or ""), str(item.get("detail") or ""))

    assets_out_dir.mkdir(parents=True, exist_ok=True)
    set_icon_rel = ""
    for lang in langs:
        icon_bytes = archive.read_entry(f"icon0_{lang}.png")
        if icon_bytes:
            (assets_out_dir / "icon0.png").write_bytes(icon_bytes)
            set_icon_rel = f"trophies/{np_comm_id}/icon0.png"
            break
    if not set_icon_rel:
        for name in sorted(archive.entries):
            if name.startswith("icon0") and name.endswith(".png"):
                icon_bytes = archive.read_entry(name)
                if icon_bytes:
                    (assets_out_dir / "icon0.png").write_bytes(icon_bytes)
                    set_icon_rel = f"trophies/{np_comm_id}/icon0.png"
                    break

    trophies: list[dict] = []
    seen_group_ids: list[str] = []
    for item in trophy_confs:
        try:
            tid = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        grade_code = str(item.get("grade") or "")[:1].upper()
        grade = _GRADE_MAP.get(grade_code, "unknown")
        hidden = bool(item.get("hidden"))
        gid = _normalize_group_id(item.get("groupId"))
        if gid not in seen_group_ids:
            seen_group_ids.append(gid)
        t_name, t_detail = meta_by_id.get(tid, ("", ""))

        target_value = ""
        uds_stat_id = ""
        uc = item.get("unlockCondition")
        if isinstance(uc, dict):
            if uc.get("progressive") and uc.get("targetValue") is not None:
                target_value = str(uc.get("targetValue"))
            if uc.get("udsStatId") is not None:
                uds_stat_id = str(uc.get("udsStatId")).strip()

        icon_name = f"trop{tid:04d}.png"
        icon_rel = ""
        icon_bytes = archive.read_entry(icon_name)
        if icon_bytes:
            (assets_out_dir / icon_name).write_bytes(icon_bytes)
            icon_rel = f"trophies/{np_comm_id}/{icon_name}"

        trophies.append(
            {
                "trophy_id": tid,
                "group_id": gid,
                "grade": grade,
                "hidden": hidden,
                "name": t_name,
                "detail": t_detail,
                "target_value": target_value,
                "uds_stat_id": uds_stat_id,
                "icon_path": icon_rel,
            }
        )

    for grp in conf.get("groups") or []:
        if isinstance(grp, dict):
            gid = _normalize_group_id(grp.get("id"))
            if gid not in seen_group_ids:
                seen_group_ids.append(gid)

    seen_group_ids.sort(key=lambda g: (0 if g == "0000" else 1, g))
    groups_out: list[dict] = []
    for gid in seen_group_ids:
        g_icon_rel = ""
        if gid != "0000":
            for lang in langs:
                gbytes = archive.read_entry(f"gr{gid}_{lang}.png")
                if gbytes:
                    (assets_out_dir / f"gr{gid}.png").write_bytes(gbytes)
                    g_icon_rel = f"trophies/{np_comm_id}/gr{gid}.png"
                    break
            if not g_icon_rel:
                for name in sorted(archive.entries):
                    if name.startswith(f"gr{gid}") and name.endswith(".png"):
                        gbytes = archive.read_entry(name)
                        if gbytes:
                            (assets_out_dir / f"gr{gid}.png").write_bytes(gbytes)
                            g_icon_rel = f"trophies/{np_comm_id}/gr{gid}.png"
                            break
        groups_out.append(
            {
                "id": gid,
                "name": group_names.get(gid, ""),
                "is_base": gid == "0000",
                "icon_path": g_icon_rel or set_icon_rel,
            }
        )

    return {
        "np_comm_id": np_comm_id,
        "name": set_name,
        "alt_names": alt_names,
        "ucp_lang": chosen_lang,
        "groups": groups_out,
        "icon_path": set_icon_rel,
        "trophies": trophies,
    }
