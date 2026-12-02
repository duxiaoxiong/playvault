"""Parsers for Sony PS5 Universal Data System (UDS) files: stats.dat (USPD/USTD) & events.dat (EVDP/RMSP)."""

from __future__ import annotations

import datetime
import hashlib
import struct
from typing import Any

from .t2pd import trophy_time_to_unix

_USPD_HEADER_SIZE = 64
_USPD_PAGE_DATA_SIZE = 1024
_USPD_PAGE_STRIDE = _USPD_PAGE_DATA_SIZE + 32
_USPD_VERSION = 0x10000
_ZERO_PAGE = b"\x00" * _USPD_PAGE_DATA_SIZE
_ZERO_DIGEST = b"\x00" * 32
_INDX_RECORD_SIZE = 0x50
_MAX_USPD_PAGES = (16 << 20) // _USPD_PAGE_STRIDE
_MAX_RMSP_EVENTS = 20000


def _read_ustd_stream(file_bytes: bytes) -> bytes:
    if len(file_bytes) < _USPD_HEADER_SIZE or file_bytes[:4] != b"USPD":
        raise ValueError("not a USPD file")
    version = struct.unpack_from(">I", file_bytes, 4)[0]
    page_stride = struct.unpack_from(">Q", file_bytes, 8)[0]
    pages = struct.unpack_from(">Q", file_bytes, 32)[0]
    if version != _USPD_VERSION or page_stride != _USPD_PAGE_STRIDE:
        raise ValueError(f"unsupported USPD header version=0x{version:x} stride={page_stride}")
    if (
        pages == 0
        or pages > _MAX_USPD_PAGES
        or len(file_bytes) != _USPD_HEADER_SIZE + pages * _USPD_PAGE_STRIDE
    ):
        raise ValueError("USPD page count does not match file size")

    chunks: list[bytes] = []
    for p in range(pages):
        base = _USPD_HEADER_SIZE + p * _USPD_PAGE_STRIDE
        page_data = file_bytes[base : base + _USPD_PAGE_DATA_SIZE]
        digest = file_bytes[base + _USPD_PAGE_DATA_SIZE : base + _USPD_PAGE_STRIDE]
        if hashlib.sha256(page_data).digest() != digest and not (
            page_data == _ZERO_PAGE and digest == _ZERO_DIGEST
        ):
            raise ValueError(f"USPD page {p} failed SHA-256 verification")
        chunks.append(page_data)

    stream = b"".join(chunks)
    if len(stream) < 64 or stream[:4] != b"USTD":
        raise ValueError("missing USTD inner stream header")
    return stream


def parse_uds_stats(file_bytes: bytes) -> dict[str, Any]:
    """Decode local UDS stat values (VLOC) and timestamps from PS5 stats.dat."""
    stream = _read_ustd_stream(file_bytes)
    np_comm_id = ""
    raw_np = stream[0x30:0x40].split(b"\x00", 1)[0]
    if raw_np.startswith(b"NPWR"):
        np_comm_id = raw_np.decode("ascii", errors="ignore")

    indx_pos = stream.find(b"INDX")
    sdef_pos = stream.find(b"SDEF")
    vloc_pos = stream.find(b"VLOC")
    if indx_pos < 0 or sdef_pos < 0 or vloc_pos < 0 or sdef_pos <= indx_pos + 16:
        raise ValueError("USTD stream missing INDX/SDEF/VLOC sections")

    count = (sdef_pos - (indx_pos + 16)) // _INDX_RECORD_SIZE
    stats: dict[int, dict[str, Any]] = {}

    for i in range(count):
        off = indx_pos + 16 + i * _INDX_RECORD_SIZE
        stat_id = struct.unpack_from(">I", stream, off)[0]
        vloc_rel = struct.unpack_from(">Q", stream, off + 0x20)[0]
        if stat_id == 0 or vloc_rel == 0:
            continue
        voff = vloc_pos + vloc_rel
        if voff + 0x28 > len(stream):
            continue
        type_byte = stream[voff]
        if not (32 <= type_byte < 127):
            continue
        vtype = chr(type_byte)
        vlen = struct.unpack_from(">I", stream, voff + 4)[0]
        val: int | float | None = None
        if vtype == "i" and vlen == 4:
            val = struct.unpack_from(">i", stream, voff + 8)[0]
        elif vtype == "u" and vlen == 4:
            val = struct.unpack_from(">I", stream, voff + 8)[0]
        elif vtype == "f" and vlen == 4:
            val = round(float(struct.unpack_from(">f", stream, voff + 8)[0]), 6)
        elif vtype == "I" and vlen == 8:
            val = struct.unpack_from(">q", stream, voff + 8)[0]
        elif vtype == "U" and vlen == 8:
            val = struct.unpack_from(">Q", stream, voff + 8)[0]
        elif vtype == "d" and vlen == 8:
            val = round(float(struct.unpack_from(">d", stream, voff + 8)[0]), 6)
        else:
            continue

        ts_ticks = struct.unpack_from(">Q", stream, voff + 0x20)[0]
        updated_at = trophy_time_to_unix(ts_ticks) if ts_ticks else 0
        stats[stat_id] = {
            "type": vtype,
            "value": val,
            "updated_at": updated_at,
        }

    return {
        "np_comm_id": np_comm_id,
        "stats": stats,
    }


def _decode_msgpack(buf: bytes, idx: int, depth: int = 0) -> tuple[Any, int]:
    if depth > 12 or idx >= len(buf):
        raise ValueError("msgpack depth/bounds exceeded")
    b = buf[idx]
    idx += 1
    if b <= 0x7F:
        return b, idx
    if b >= 0xE0:
        return b - 256, idx
    if 0xA0 <= b <= 0xBF:
        n = b & 0x1F
        if idx + n > len(buf):
            raise ValueError("truncated fixstr")
        return buf[idx : idx + n].decode("utf-8", "replace"), idx + n
    if 0x80 <= b <= 0x8F:
        n = b & 0x0F
        out_d: dict[Any, Any] = {}
        for _ in range(n):
            k, idx = _decode_msgpack(buf, idx, depth + 1)
            v, idx = _decode_msgpack(buf, idx, depth + 1)
            out_d[k] = v
        return out_d, idx
    if 0x90 <= b <= 0x9F:
        n = b & 0x0F
        out_a: list[Any] = []
        for _ in range(n):
            v, idx = _decode_msgpack(buf, idx, depth + 1)
            out_a.append(v)
        return out_a, idx
    if b == 0xC0:
        return None, idx
    if b == 0xC2:
        return False, idx
    if b == 0xC3:
        return True, idx
    if b == 0xCC:
        return buf[idx], idx + 1
    if b == 0xCD:
        return struct.unpack_from(">H", buf, idx)[0], idx + 2
    if b == 0xCE:
        return struct.unpack_from(">I", buf, idx)[0], idx + 4
    if b == 0xCF:
        return struct.unpack_from(">Q", buf, idx)[0], idx + 8
    if b == 0xD0:
        return struct.unpack_from(">b", buf, idx)[0], idx + 1
    if b == 0xD1:
        return struct.unpack_from(">h", buf, idx)[0], idx + 2
    if b == 0xD2:
        return struct.unpack_from(">i", buf, idx)[0], idx + 4
    if b == 0xD3:
        return struct.unpack_from(">q", buf, idx)[0], idx + 8
    if b == 0xCA:
        return struct.unpack_from(">f", buf, idx)[0], idx + 4
    if b == 0xCB:
        return struct.unpack_from(">d", buf, idx)[0], idx + 8
    if b == 0xD9:
        n = buf[idx]
        idx += 1
        return buf[idx : idx + n].decode("utf-8", "replace"), idx + n
    if b == 0xDA:
        n = struct.unpack_from(">H", buf, idx)[0]
        idx += 2
        return buf[idx : idx + n].decode("utf-8", "replace"), idx + n
    if b == 0xC4:
        n = buf[idx]
        idx += 1
        return buf[idx : idx + n], idx + n
    if b == 0xC5:
        n = struct.unpack_from(">H", buf, idx)[0]
        idx += 2
        return buf[idx : idx + n], idx + n
    if b == 0xDC:
        n = struct.unpack_from(">H", buf, idx)[0]
        idx += 2
        arr: list[Any] = []
        for _ in range(n):
            v, idx = _decode_msgpack(buf, idx, depth + 1)
            arr.append(v)
        return arr, idx
    if b == 0xDE:
        n = struct.unpack_from(">H", buf, idx)[0]
        idx += 2
        mp: dict[Any, Any] = {}
        for _ in range(n):
            k, idx = _decode_msgpack(buf, idx, depth + 1)
            v, idx = _decode_msgpack(buf, idx, depth + 1)
            mp[k] = v
        return mp, idx
    raise ValueError(f"unsupported msgpack tag 0x{b:02x}")


def _parse_iso_ts(val: Any) -> int:
    if not isinstance(val, str) or not val:
        return 0
    s = val.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if "." in s:
        head, rest = s.split(".", 1)
        tz_idx = max(rest.find("+"), rest.find("-"))
        if tz_idx >= 0:
            frac = rest[:tz_idx][:6].ljust(6, "0")
            s = f"{head}.{frac}{rest[tz_idx:]}"
        else:
            s = f"{head}.{rest[:6].ljust(6, '0')}"
    try:
        return int(datetime.datetime.fromisoformat(s).timestamp())
    except ValueError:
        return 0


def parse_uds_events(file_bytes: bytes) -> dict[str, Any]:
    """Decode EVDP/RMSP MsgPack events from PS5 np_uds events.dat."""
    if len(file_bytes) < 64 or file_bytes[:4] != b"EVDP":
        raise ValueError("not an EVDP events.dat file")

    main_stats: dict[str, dict[str, Any]] = {}
    trophy_progress: dict[int, dict[str, Any]] = {}
    unlocked_trophies: dict[int, int] = {}
    activities: list[dict[str, Any]] = []
    event_count = 0

    pos = 0
    while event_count < _MAX_RMSP_EVENTS:
        idx = file_bytes.find(b"RMSP", pos)
        if idx < 0:
            break
        pos = idx + 4
        if idx + 25 > len(file_bytes):
            break
        try:
            obj, _ = _decode_msgpack(file_bytes, idx + 24)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        ed = obj.get("eventData")
        if not isinstance(ed, dict):
            continue
        event_count += 1
        name = str(ed.get("eventName") or "")
        props = ed.get("properties") if isinstance(ed.get("properties"), dict) else {}
        ts = _parse_iso_ts(obj.get("dateTime"))

        if name == "_UpdateTrophyProgress":
            tid = props.get("_trophy_id")
            pval = props.get("_trophy_progress")
            if isinstance(tid, int) and isinstance(pval, (int, float)):
                prev = trophy_progress.get(tid)
                val_int = int(pval)
                if prev is None or ts > prev["updated_at"] or (ts == prev["updated_at"] and val_int >= prev["value"]):
                    trophy_progress[tid] = {"value": val_int, "updated_at": ts}
        elif name == "_UnlockTrophy":
            tid = props.get("_trophy_id")
            if isinstance(tid, int):
                if tid not in unlocked_trophies or (ts and ts < unlocked_trophies[tid]):
                    unlocked_trophies[tid] = ts
        elif name == "ActivityStart":
            act_id = str(props.get("activityId") or "")
            if act_id:
                activities.append({"activity_id": act_id, "started_at": ts})
        elif name and "statVal" in props and isinstance(props["statVal"], (int, float)):
            val_f = round(float(props["statVal"]), 6)
            entry = main_stats.setdefault(name, {"value": val_f, "updated_at": ts, "updates": 0})
            entry["updates"] += 1
            if ts >= entry["updated_at"]:
                entry["value"] = val_f
                entry["updated_at"] = ts

    return {
        "event_count": event_count,
        "main_stats": main_stats,
        "trophy_progress": trophy_progress,
        "unlocked_trophies": unlocked_trophies,
        "activities": activities[-20:],
    }
