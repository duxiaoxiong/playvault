"""Parser and icon extractor for Sony PS4 TROPHY.TRP container files."""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .esfm import decrypt_esfm
from .ucp import choose_language_candidates

_TRP_MAGIC = 0xDCA24D00
_ENTRY_SIZE = 64
_MAX_ENTRIES = 4096
_MAX_ENTRY_BYTES = 8 * 1024 * 1024
_MAX_XML_BYTES = 2 * 1024 * 1024
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_NPWR_RE = re.compile(r"^NPWR\d{5}_\d{2}$")

_TROP_PNG_RE = re.compile(r"^TROP(\d{3,4})\.PNG$", re.IGNORECASE)
_GROUP_PNG_RE = re.compile(r"^GR(\d{3,4})(?:_([0-9]{2}))?\.PNG$", re.IGNORECASE)
_ICON0_LANG_RE = re.compile(r"^ICON0_([0-9]{2})\.PNG$", re.IGNORECASE)
_SFM_LANG_RE = re.compile(r"^TROP_([0-9]{2})\.E?SFM$", re.IGNORECASE)

_GRADE_MAP = {
    "P": "platinum",
    "G": "gold",
    "S": "silver",
    "B": "bronze",
    "PLATINUM": "platinum",
    "GOLD": "gold",
    "SILVER": "silver",
    "BRONZE": "bronze",
}

_SFM_LANG_CODES = {
    "00": "ja-JP",
    "01": "en-US",
    "02": "fr-FR",
    "03": "es-ES",
    "04": "de-DE",
    "05": "it-IT",
    "06": "nl-NL",
    "07": "pt-PT",
    "08": "ru-RU",
    "09": "ko-KR",
    "10": "zh-Hant",
    "11": "zh-Hans",
    "12": "fi-FI",
    "13": "sv-SE",
    "14": "da-DK",
    "15": "nb-NO",
    "16": "pl-PL",
    "17": "pt-BR",
    "18": "en-GB",
    "19": "tr-TR",
    "20": "es-419",
    "21": "ar-AE",
    "22": "fr-CA",
    "23": "cs-CZ",
    "24": "hu-HU",
    "25": "el-GR",
    "26": "ro-RO",
    "27": "th-TH",
    "28": "vi-VN",
    "29": "id-ID",
    "30": "uk-UA",
}


@dataclass(frozen=True)
class TrpEntry:
    name: str
    offset: int
    size: int
    flags: int


class TrpArchive:
    """Bounded random-access reader over a Sony TROPHY.TRP archive."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.file_size = path.stat().st_size
        self.version = 0
        self.entries: dict[str, TrpEntry] = {}
        self._parse_table()

    def _parse_table(self) -> None:
        with self.path.open("rb") as f:
            head = f.read(0x40)
            if len(head) < 0x20:
                raise ValueError(f"{self.path}: truncated TRP header")
            magic, version, declared_size, count, entry_size = struct.unpack_from(">IIQII", head, 0)
            if magic != _TRP_MAGIC:
                raise ValueError(f"{self.path}: invalid TRP magic 0x{magic:08x}")
            if entry_size != _ENTRY_SIZE or count == 0 or count > _MAX_ENTRIES:
                raise ValueError(f"{self.path}: TRP header out of range (count={count}, size={entry_size})")
            if declared_size > self.file_size:
                raise ValueError(f"{self.path}: truncated TRP payload ({self.file_size} < {declared_size})")
            self.version = version
            table_off = 0x40 if version <= 2 else 0x60
            if table_off > 0x40:
                extra = f.read(table_off - len(head))
                if len(head) + len(extra) < table_off:
                    raise ValueError(f"{self.path}: truncated TRP extended header")
            table = f.read(count * _ENTRY_SIZE)
            if len(table) < count * _ENTRY_SIZE:
                raise ValueError(f"{self.path}: truncated TRP entry table")

        for i in range(count):
            off = i * _ENTRY_SIZE
            raw_name = table[off : off + 32].split(b"\x00", 1)[0]
            try:
                name = raw_name.decode("ascii", errors="strict")
            except UnicodeDecodeError as exc:
                raise ValueError(f"{self.path}: invalid non-ASCII entry name at index {i}") from exc
            if not name or any(ord(c) <= 0x20 or ord(c) >= 0x7F or c in "/\\" for c in name):
                raise ValueError(f"{self.path}: invalid entry name at index {i}")
            entry_off, entry_sz = struct.unpack_from(">QQ", table, off + 32)
            flags = struct.unpack_from(">I", table, off + 48)[0]
            if entry_off > self.file_size or entry_sz > self.file_size - entry_off:
                raise ValueError(f"{self.path}: entry {name} out of bounds")
            self.entries[name] = TrpEntry(name=name, offset=entry_off, size=entry_sz, flags=flags)

    def read_entry(self, name: str, max_bytes: int = _MAX_ENTRY_BYTES) -> bytes | None:
        entry = self.entries.get(name)
        if not entry or entry.size > max_bytes:
            return None
        with self.path.open("rb") as f:
            f.seek(entry.offset)
            return f.read(entry.size)


def _normalize_group_id(raw: object) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return "0000"
    if txt.lstrip("-").isdigit():
        val = int(txt)
        return "0000" if val <= 0 else f"{val:04d}"
    return txt


def _parse_sfm_xml(raw: bytes) -> ET.Element | None:
    if not raw or len(raw) > _MAX_XML_BYTES:
        return None
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return None
    try:
        return ET.fromstring(raw.decode("utf-8", errors="replace").lstrip("\ufeff"))
    except ET.ParseError:
        return None


def _entry_is_encrypted(entry: TrpEntry) -> bool:
    return entry.flags != 0 or entry.name.upper().endswith(".ESFM")


def _read_entry_xml(
    archive: TrpArchive,
    entry: TrpEntry,
    trophy_key: bytes | None,
    np_comm_id: str,
) -> ET.Element | None:
    raw = archive.read_entry(entry.name, max_bytes=_MAX_ENTRY_BYTES)
    if raw is None:
        return None
    if _entry_is_encrypted(entry):
        if not trophy_key or not np_comm_id:
            return None
        raw = decrypt_esfm(trophy_key, np_comm_id, raw)
        if raw is None:
            return None
    return _parse_sfm_xml(raw)


def _pick_ordered_entry(
    entries_by_lang: dict[str, str],
    fallback_names: list[str],
    lang_order: list[str],
    available_names: set[str],
) -> str | None:
    for lang in lang_order:
        if lang in entries_by_lang:
            return entries_by_lang[lang]
    for fb in fallback_names:
        if fb in available_names:
            return fb
    return next(iter(entries_by_lang.values()), None)


def peek_trp_np_comm_id(trp_path: Path) -> str:
    """Return NPWR ID from plaintext SFM metadata inside TROPHY.TRP if present."""
    archive = TrpArchive(trp_path)
    for name, entry in archive.entries.items():
        if entry.flags != 0 or not name.upper().endswith(".SFM"):
            continue
        root = _parse_sfm_xml(archive.read_entry(name, max_bytes=_MAX_XML_BYTES) or b"")
        if root is None:
            continue
        np_id = (root.findtext("npcommid") or "").strip().upper()
        if _NPWR_RE.match(np_id):
            return np_id
    return ""


def _parse_sfm_metadata(
    archive: TrpArchive,
    lang_order: list[str],
    np_comm_id: str,
    trophy_key: bytes | None,
) -> dict:
    """Extract trophy metadata from SFM (plaintext) or ESFM (encrypted) entries."""
    conf_entry = next(
        (e for n, e in archive.entries.items() if n.upper() in {"TROPCONF.SFM", "TROPCONF.ESFM"}),
        None,
    )
    sfm_by_lang: dict[str, str] = {}
    meta_names: list[str] = []
    encrypted_entries = 0
    for name, entry in archive.entries.items():
        upper = name.upper()
        m_lang = _SFM_LANG_RE.match(upper)
        if not m_lang and upper not in {"TROP.SFM", "TROP.ESFM"}:
            continue
        if _entry_is_encrypted(entry):
            encrypted_entries += 1
            if not trophy_key:
                continue
        if m_lang:
            tag = _SFM_LANG_CODES.get(m_lang.group(1), m_lang.group(1))
            sfm_by_lang[tag] = name
        meta_names.append(name)

    empty = {"set_name": "", "alt_names": [], "groups": [], "trophies": [], "encrypted_entries": encrypted_entries}
    if not conf_entry and not meta_names:
        return empty

    conf_root = (
        _read_entry_xml(archive, conf_entry, trophy_key, np_comm_id) if conf_entry else None
    )
    chosen_sfm_name = _pick_ordered_entry(sfm_by_lang, ["TROP.SFM", "TROP.ESFM"], lang_order, set(meta_names))
    meta_root = None
    if chosen_sfm_name:
        meta_root = _read_entry_xml(archive, archive.entries[chosen_sfm_name], trophy_key, np_comm_id)
    if meta_root is None:
        meta_root = conf_root
    if meta_root is None:
        return empty

    alt_names: list[str] = []
    for name in meta_names:
        root = _read_entry_xml(archive, archive.entries[name], trophy_key, np_comm_id)
        if root is None:
            continue
        nm = (root.findtext("title-name") or "").strip()
        if nm and nm not in alt_names:
            alt_names.append(nm)

    set_name = (meta_root.findtext("title-name") or "").strip()

    conf_trophies: dict[int, dict] = {}
    if conf_root is not None:
        for el in conf_root.findall("trophy"):
            try:
                tid = int(str(el.get("id") or "").strip())
            except ValueError:
                continue
            conf_trophies[tid] = {
                "grade": _GRADE_MAP.get(str(el.get("ttype") or "").strip().upper(), "unknown"),
                "hidden": str(el.get("hidden") or "").strip().lower() in {"yes", "true", "1"},
                "group_id": _normalize_group_id(el.get("gid")),
            }

    group_names: dict[str, str] = {}
    seen_groups: list[str] = []
    for source_root in (conf_root, meta_root):
        if source_root is None:
            continue
        for grp in source_root.findall("group"):
            gid = _normalize_group_id(grp.get("id"))
            if gid not in seen_groups:
                seen_groups.append(gid)
            gname = (grp.findtext("name") or "").strip()
            if gname:
                group_names[gid] = gname

    trophies_by_id: dict[int, dict] = {}
    for source_root in (conf_root, meta_root):
        if source_root is None:
            continue
        for el in source_root.findall("trophy"):
            try:
                tid = int(str(el.get("id") or "").strip())
            except ValueError:
                continue
            cfg = conf_trophies.get(tid, {})
            grade_raw = str(el.get("ttype") or "").strip().upper()
            grade = _GRADE_MAP.get(grade_raw, cfg.get("grade", "unknown"))
            hidden_attr = el.get("hidden")
            hidden = (
                str(hidden_attr).strip().lower() in {"yes", "true", "1"}
                if hidden_attr is not None
                else bool(cfg.get("hidden", False))
            )
            gid = _normalize_group_id(el.get("gid")) if el.get("gid") is not None else cfg.get("group_id", "0000")
            if gid not in seen_groups:
                seen_groups.append(gid)
            prev = trophies_by_id.get(tid, {})
            t_name = (el.findtext("name") or "").strip() or prev.get("name", "")
            t_detail = (el.findtext("detail") or "").strip() or prev.get("detail", "")
            trophies_by_id[tid] = {
                "trophy_id": tid,
                "group_id": gid,
                "grade": grade,
                "hidden": hidden,
                "name": t_name,
                "detail": t_detail,
            }

    trophies = [trophies_by_id[k] for k in sorted(trophies_by_id)]
    if not seen_groups and trophies:
        seen_groups = sorted({t["group_id"] for t in trophies}, key=lambda g: (0 if g == "0000" else 1, g))
    else:
        seen_groups.sort(key=lambda g: (0 if g == "0000" else 1, g))
    groups = [
        {"id": gid, "name": group_names.get(gid, ""), "is_base": gid == "0000", "icon_path": ""}
        for gid in seen_groups
    ]
    return {
        "set_name": set_name,
        "alt_names": alt_names,
        "groups": groups,
        "trophies": trophies,
        "encrypted_entries": encrypted_entries,
    }


def probe_trp_key(trp_path: Path, np_comm_id: str, trophy_key: bytes) -> dict:
    """Check whether ``trophy_key`` decrypts a pack, without writing any asset.

    Returns ``{"ok", "name", "trophy_count"}``; used by the setup screen to tell
    "wrong key" apart from "this console has no PS4 trophy packs".
    """
    archive = TrpArchive(trp_path)
    meta = _parse_sfm_metadata(archive, ["en-US"], np_comm_id, trophy_key)
    trophies = meta["trophies"]
    return {
        "ok": bool(trophies),
        "name": meta["set_name"],
        "trophy_count": len(trophies),
    }


def extract_trp_assets_and_metadata(
    trp_path: Path,
    np_comm_id: str,
    assets_out_dir: Path,
    preferred_lang: str = "zh-Hans",
    trophy_key: bytes | None = None,
) -> dict:
    """Extract PNG icons and trophy metadata (plaintext SFM or ESFM with a key) from TROPHY.TRP."""
    archive = TrpArchive(trp_path)

    avail_langs: list[str] = []
    for name in archive.entries:
        m = _SFM_LANG_RE.match(name) or _ICON0_LANG_RE.match(name)
        if m:
            tag = _SFM_LANG_CODES.get(m.group(1), "")
            if tag and tag not in avail_langs:
                avail_langs.append(tag)
    lang_order = choose_language_candidates(preferred_lang, avail_langs, "en-US")

    assets_out_dir.mkdir(parents=True, exist_ok=True)
    icon0_by_lang: dict[str, str] = {}
    plain_icon0: list[str] = []
    group_by_gid: dict[str, tuple[dict[str, str], list[str]]] = {}
    trophy_pngs: dict[int, str] = {}

    for name, entry in archive.entries.items():
        if entry.flags != 0:
            continue
        upper = name.upper()
        if upper == "ICON0.PNG":
            plain_icon0.append(name)
            continue
        m_i0 = _ICON0_LANG_RE.match(upper)
        if m_i0:
            tag = _SFM_LANG_CODES.get(m_i0.group(1), m_i0.group(1))
            icon0_by_lang[tag] = name
            continue
        m_grp = _GROUP_PNG_RE.match(upper)
        if m_grp:
            gid4 = _normalize_group_id(m_grp.group(1))
            by_lang, bare = group_by_gid.setdefault(gid4, ({}, []))
            if m_grp.group(2):
                tag = _SFM_LANG_CODES.get(m_grp.group(2), m_grp.group(2))
                by_lang[tag] = name
            else:
                bare.append(name)
            continue
        m_trp = _TROP_PNG_RE.match(upper)
        if m_trp:
            trophy_pngs[int(m_trp.group(1))] = name

    def _extract_png(entry_name: str, out_filename: str) -> str:
        raw = archive.read_entry(entry_name, max_bytes=_MAX_ENTRY_BYTES)
        if raw and raw.startswith(_PNG_SIG):
            (assets_out_dir / out_filename).write_bytes(raw)
            return f"trophies/{np_comm_id}/{out_filename}"
        return ""

    set_icon_rel = ""
    chosen_icon0 = _pick_ordered_entry(icon0_by_lang, plain_icon0, lang_order, set(archive.entries))
    if chosen_icon0:
        set_icon_rel = _extract_png(chosen_icon0, "icon0.png")

    group_icon_map: dict[str, str] = {}
    for gid4, (by_lang, bare) in sorted(group_by_gid.items()):
        chosen_grp = _pick_ordered_entry(by_lang, bare, lang_order, set(archive.entries))
        if chosen_grp:
            rel = _extract_png(chosen_grp, f"gr{gid4}.png")
            if rel:
                group_icon_map[gid4] = rel

    icon_map: dict[int, str] = {}
    for tid, entry_name in sorted(trophy_pngs.items()):
        rel = _extract_png(entry_name, f"trop{tid:04d}.png")
        if rel:
            icon_map[tid] = rel

    meta = _parse_sfm_metadata(archive, lang_order, np_comm_id, trophy_key)
    set_name = meta["set_name"]
    alt_names = meta["alt_names"]
    groups = meta["groups"]
    trophies = meta["trophies"]
    has_metadata = bool(trophies)
    for grp in groups:
        gid4 = grp["id"]
        grp["icon_path"] = group_icon_map.get(gid4) or set_icon_rel
    for t in trophies:
        t["icon_path"] = icon_map.get(t["trophy_id"], "")

    return {
        "np_comm_id": np_comm_id,
        "has_metadata": has_metadata,
        "encrypted_metadata": bool(meta["encrypted_entries"]),
        "metadata_locked": bool(meta["encrypted_entries"]) and not trophy_key,
        "name": set_name or np_comm_id,
        "alt_names": alt_names,
        "groups": groups,
        "icon_path": set_icon_rel,
        "trophies": trophies,
        "icon_map": icon_map,
        "group_icon_map": group_icon_map,
    }
