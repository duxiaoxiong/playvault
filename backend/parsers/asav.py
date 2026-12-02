"""Read-only header parser for Rockstar RAGE9 ASAV save files (e.g., GTA VI SARC0000..SARC0015)."""

from __future__ import annotations

import io
import json
import struct
import zipfile
from typing import Any

from .gta6save import try_extract_gta6_save_summary

_ASAV_MAGIC = b"ASAV"
_ASAV_MIN_HEADER = 0x170
_MAX_ZIP_BYTES = 64 * 1024 * 1024
_MAX_ZIP_ENTRIES = 128
_MAX_SINGLE_SAVE_BYTES = 16 * 1024 * 1024


def parse_asav_header(raw: bytes, source_file: str = "") -> dict[str, Any] | None:
    """Parse the unencrypted 0x170-byte ASAV header (title, completion %, slot, timestamp)."""
    if len(raw) < _ASAV_MIN_HEADER or raw[:4] != _ASAV_MAGIC:
        return None
    try:
        version, kind, flags, pad_hdr, data_off, comp_end, uncomp_sz, saved_at = struct.unpack_from(
            "<7IQ", raw, 4
        )
        title = raw[0x28:0x128].decode("utf-16le", errors="ignore").split("\x00", 1)[0].strip()
        slot_name = raw[0x128:0x154].decode("ascii", errors="ignore").split("\x00", 1)[0].strip()
        completion_pct = float(struct.unpack_from("<f", raw, 0x158)[0])
        slot_index = int(struct.unpack_from("<I", raw, 0x15C)[0])
        _, _, total_size = struct.unpack_from("<IIQ", raw, 0x160)
    except struct.error:
        return None

    if not slot_name:
        slot_name = source_file.rsplit("/", 1)[-1] or f"slot_{slot_index}"
    if not (0.0 <= completion_pct <= 100.5):
        completion_pct = 0.0

    is_autosave = (
        slot_index == 15
        or slot_name.upper() == "SARC0015"
        or source_file.lower().endswith("memory.dat")
        or "(自动保存)" in title
        or "(autosave)" in title.lower()
    )

    return {
        "version": int(version),
        "kind": int(kind),
        "flags": int(flags),
        "header_size": int(data_off),
        "compressed_end": int(comp_end),
        "uncompressed_size": int(uncomp_sz),
        "total_size": int(total_size),
        "saved_at": int(saved_at),
        "title": title,
        "slot_name": slot_name,
        "slot_index": slot_index,
        "completion_pct": round(completion_pct, 4),
        "is_autosave": is_autosave,
        "source_file": source_file,
    }


def parse_asav_zip(
    zip_bytes: bytes,
    *,
    decode_gta6_body: bool = False,
    existing_cache: dict[tuple[str, int, int], str] | None = None,
) -> list[dict[str, Any]]:
    """Extract ASAV headers (and optionally decoded GTA VI story JSON) from an exported save ZIP."""
    if not zip_bytes or len(zip_bytes) > _MAX_ZIP_BYTES:
        raise ValueError("save archive size out of allowed bounds")
    slots: list[dict[str, Any]] = []
    cache = existing_cache or {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        infos = zf.infolist()[:_MAX_ZIP_ENTRIES]
        for info in infos:
            if info.is_dir() or info.file_size < _ASAV_MIN_HEADER:
                continue
            name = info.filename
            if name.startswith("/") or ".." in name.split("/"):
                continue
            with zf.open(info, "r") as fp:
                head = fp.read(_ASAV_MIN_HEADER)
                parsed = parse_asav_header(head, source_file=name)
                if not parsed:
                    continue
                decoded_json = ""
                if decode_gta6_body and parsed["kind"] == 1 and info.file_size <= _MAX_SINGLE_SAVE_BYTES:
                    ckey = (parsed["slot_name"], parsed["saved_at"], parsed["uncompressed_size"])
                    if cache.get(ckey):
                        decoded_json = cache[ckey]
                    else:
                        full_raw = head + fp.read(_MAX_SINGLE_SAVE_BYTES - _ASAV_MIN_HEADER)
                        summary = try_extract_gta6_save_summary(full_raw)
                        if summary:
                            decoded_json = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
                parsed["decoded_json"] = decoded_json
                slots.append(parsed)

    slots.sort(key=lambda s: (0 if s["kind"] == 1 else 1, s["saved_at"], s["slot_index"]))
    return slots
