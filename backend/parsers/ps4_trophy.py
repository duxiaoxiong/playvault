"""Decoder for the PS4 per-title trophy state table (v1 ``TRPTITLE.DAT``).

The file lives inside the sealed per-title ``trophy.img`` PFS container, so it
has to be pulled from the console by the read-only helper payload
(``tools/ps4-trophy-dump``). Once unsealed the layout is::

    header     0x30 bytes: magic 0x8D1F8D08, version 0x10000, dir count, ...
    dir table  count * 0x20 bytes: tag, payload size, version, repeat, offset

The ``0x800`` table holds one 0x50-byte payload record per trophy::

    +0x00 tag 0x800   +0x04 payload size   +0x10 trophy id
    +0x14 state (bit 0 set when unlocked)  +0x20 / +0x28 PS trophy timestamps
"""

from __future__ import annotations

import struct

from .t2pd import TrophyState, trophy_time_to_unix

TRPTITLE_V1_MAGIC = 0x8D1F8D08
TRPTITLE_V1_VERSION = 0x10000
MAX_TRPTITLE_BYTES = 4 * 1024 * 1024

_HEADER_SIZE = 0x30
_DIR_ENTRY_SIZE = 32
_STATE_TAG = 0x800
_MAX_DIR_ENTRIES = 64
_MAX_STATE_RECORDS = 4096


def looks_like_trptitle_v1(file_bytes: bytes) -> bool:
    return len(file_bytes) >= _HEADER_SIZE and struct.unpack_from(">I", file_bytes, 0)[0] == TRPTITLE_V1_MAGIC


def parse_ps4_trptitle_v1(file_bytes: bytes) -> list[TrophyState]:
    """Decode trophy unlock flags and timestamps from an unsealed PS4 v1 TRPTITLE.DAT."""
    if not file_bytes or len(file_bytes) > MAX_TRPTITLE_BYTES:
        raise ValueError("PS4 TRPTITLE.DAT size out of allowed bounds")
    if len(file_bytes) < _HEADER_SIZE:
        raise ValueError("truncated PS4 TRPTITLE.DAT")
    magic, version, dir_count = struct.unpack_from(">III", file_bytes, 0)
    if magic != TRPTITLE_V1_MAGIC:
        raise ValueError(f"not a PS4 v1 TRPTITLE.DAT (magic=0x{magic:08x})")
    if version != TRPTITLE_V1_VERSION:
        raise ValueError(f"unsupported PS4 TRPTITLE.DAT version 0x{version:x}")
    if dir_count == 0 or dir_count > _MAX_DIR_ENTRIES:
        raise ValueError("PS4 TRPTITLE.DAT directory table out of range")
    if _HEADER_SIZE + dir_count * _DIR_ENTRY_SIZE > len(file_bytes):
        raise ValueError("PS4 TRPTITLE.DAT directory table out of range")

    target_table: tuple[int, int, int] | None = None
    for i in range(dir_count):
        entry = _HEADER_SIZE + i * _DIR_ENTRY_SIZE
        tag, payload, _ver, repeat, offset = struct.unpack_from(">IIIIQ", file_bytes, entry)
        if tag != _STATE_TAG:
            continue
        stride = 16 + payload
        if payload < 0x30 or repeat == 0 or repeat > _MAX_STATE_RECORDS or offset > len(file_bytes):
            raise ValueError("PS4 TRPTITLE.DAT state table header out of range")
        if repeat * stride > len(file_bytes) - offset:
            raise ValueError("PS4 TRPTITLE.DAT state table extends past end")
        target_table = (repeat, offset, stride)
        break

    if target_table is None:
        raise ValueError("PS4 TRPTITLE.DAT has no 0x800 state table")

    repeat, offset, stride = target_table
    states: list[TrophyState] = []
    for record in range(repeat):
        rec = offset + record * stride
        rec_tag = struct.unpack_from(">I", file_bytes, rec)[0]
        if rec_tag != _STATE_TAG:
            raise ValueError(f"PS4 TRPTITLE.DAT record {record} has unexpected tag 0x{rec_tag:x}")
        trophy_id, state = struct.unpack_from(">II", file_bytes, rec + 0x10)
        ts1, ts2 = struct.unpack_from(">QQ", file_bytes, rec + 0x20)
        earned = bool(state & 0x1)
        earned_at = trophy_time_to_unix(ts1 or ts2) if earned and (ts1 or ts2) else 0
        states.append(TrophyState(trophy_id=trophy_id, earned=earned, earned_at=earned_at))
    return states
