"""Read GTA VI backups without contacting a console or external service."""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
import zlib

from .db import bump_data_rev, db_session
from .parsers.asav import parse_asav_header
from .parsers.gta6save import extract_gta6_save_summary
from .parsers.gta6save.container import AsavError, decode

GTA6_TITLE_ID = "PPSA38500"
MAX_IMPORT_BYTES = 16 * 1024 * 1024
_MAX_ARCHIVE_ENTRIES = 128
_MAX_DECODED_TOTAL = 32 * 1024 * 1024
_STORY_SLOT = re.compile(r"SARC\d{4}")


def parse_import(raw: bytes, *, helper_snapshot: bool = False) -> list[dict]:
    """Read ASAV exports without extracting files to disk."""
    slots: dict[str, dict] = {}
    work_bytes = 0

    def read_slot(name, fp, size):
        nonlocal work_bytes
        slot = parse_asav_header(fp.read(0x170), source_file=name)
        if not slot or slot["kind"] != 1:
            if helper_snapshot:
                raise ValueError("invalid story save in helper snapshot")
            return
        if (
            not _STORY_SLOT.fullmatch(slot["slot_name"])
            or not 0 < slot["uncompressed_size"] <= MAX_IMPORT_BYTES
            or not 0 < slot["saved_at"] < 253402300800  # end of year 9999
        ):
            raise ValueError("unsupported story save")
        work_bytes += slot["uncompressed_size"]
        if size > MAX_IMPORT_BYTES or work_bytes > _MAX_DECODED_TOTAL:
            raise ValueError("save import exceeds processing limit")
        fp.seek(0)
        decoded = decode(fp.read(size))
        if not decoded.ok:
            raise ValueError("save integrity check failed")
        slot["decoded_json"] = json.dumps(extract_gta6_save_summary(decoded), ensure_ascii=False, separators=(",", ":"))
        # No local path or ZIP entry name needs to be exposed or persisted.
        slot["source_file"] = "import"
        prior = slots.get(slot["slot_name"])
        if prior is None or prior["saved_at"] < slot["saved_at"]:
            slots[slot["slot_name"]] = slot

    if len(raw) > MAX_IMPORT_BYTES:
        raise ValueError("save import exceeds upload limit")
    try:
        if helper_snapshot:
            if not raw.startswith(b"PVS1"):
                raise ValueError("invalid helper save snapshot")
            offset = 4
            for _ in range(17):  # sixteen manual slots and the autosave image
                if offset == len(raw):
                    break
                if len(raw) - offset < 4:
                    raise ValueError("incomplete helper save snapshot")
                size = int.from_bytes(raw[offset:offset + 4], "big")
                offset += 4
                if size < 0x170 or size > len(raw) - offset:
                    raise ValueError("invalid helper save size")
                read_slot("", io.BytesIO(raw[offset:offset + size]), size)
                offset += size
            if offset != len(raw):
                raise ValueError("too many files in helper save snapshot")
        elif raw.startswith(b"ASAV"):
            read_slot("", io.BytesIO(raw), len(raw))
        else:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > _MAX_ARCHIVE_ENTRIES:
                    raise ValueError("too many files in save backup")
                for info in entries:
                    if info.is_dir() or info.file_size < 0x170:
                        continue
                    with archive.open(info) as fp:
                        read_slot(info.filename.rsplit("/", 1)[-1], fp, info.file_size)
    except (AsavError, IndexError, KeyError, TypeError, OverflowError, RecursionError,
            zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
        raise ValueError("invalid or unsupported GTA VI save") from exc
    if not slots:
        raise ValueError("no supported GTA VI story saves")
    return list(slots.values())


def store_save_snapshots(uid: int, title_id: str, slots: list[dict], *, observed_at: int | None = None) -> int:
    """Merge newest known versions by profile and slot; partial imports preserve other slots."""
    now = int(time.time()) if observed_at is None else observed_at
    with db_session(write=True) as conn:
        cur = conn.executemany(
            """
            INSERT INTO user_game_saves(
                uid, title_id, slot_name, slot_index, kind, title,
                completion_pct, saved_at, is_autosave, uncompressed_size,
                source_file, decoded_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(uid, title_id, slot_name) DO UPDATE SET
                slot_index = excluded.slot_index, kind = excluded.kind, title = excluded.title,
                completion_pct = excluded.completion_pct, saved_at = excluded.saved_at,
                is_autosave = excluded.is_autosave, uncompressed_size = excluded.uncompressed_size,
                source_file = excluded.source_file, decoded_json = excluded.decoded_json,
                updated_at = excluded.updated_at
            WHERE (excluded.saved_at > user_game_saves.saved_at
                AND (excluded.decoded_json <> '' OR user_game_saves.decoded_json = ''))
                OR (excluded.saved_at = user_game_saves.saved_at
                AND (excluded.decoded_json <> '' OR user_game_saves.decoded_json = '')
                AND (excluded.decoded_json <> user_game_saves.decoded_json OR ?))
            """,
            (
                (uid, title_id, s["slot_name"], s["slot_index"], s["kind"], s["title"],
                 s["completion_pct"], s["saved_at"], int(s["is_autosave"]), s["uncompressed_size"],
                 s["source_file"], s.get("decoded_json") or "", now, observed_at is not None)
                for s in slots
            ),
        )
        if cur.rowcount:
            bump_data_rev(conn)
        return cur.rowcount
