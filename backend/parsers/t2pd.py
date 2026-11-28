"""Parser for Sony PS5 TRPTITLE.DAT (T2PD paged SHA-256 stream -> T2TD records)."""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

_HEADER_SIZE = 64
_PAGE_DATA_SIZE = 1024
_PAGE_STRIDE = _PAGE_DATA_SIZE + 32
_VERSION = 0x10000
_STREAM_HEADER_SIZE = 48
_DIR_ENTRY_SIZE = 32
_STATE_TAG = 0x800
_EARNED_FLAGS = 0x11
_EPOCH_OFFSET_SECONDS = 62135596800
_ZERO_PAGE = b"\x00" * _PAGE_DATA_SIZE
_ZERO_DIGEST = b"\x00" * 32


@dataclass(frozen=True)
class TrophyState:
    trophy_id: int
    earned: bool
    earned_at: int


def trophy_time_to_unix(ticks: int) -> int:
    """Convert PS5 microsecond epoch ticks (0001-01-01 base) to Unix seconds."""
    if not ticks:
        return 0
    return max(0, (ticks // 1_000_000) - _EPOCH_OFFSET_SECONDS)


def _read_t2td_stream(file_bytes: bytes) -> bytes:
    if len(file_bytes) < _HEADER_SIZE or file_bytes[:4] != b"T2PD":
        raise ValueError("not a T2PD file")
    version = struct.unpack_from(">I", file_bytes, 4)[0]
    page_stride = struct.unpack_from(">Q", file_bytes, 8)[0]
    pages = struct.unpack_from(">Q", file_bytes, 32)[0]
    if version != _VERSION or page_stride != _PAGE_STRIDE:
        raise ValueError(f"unsupported T2PD header version=0x{version:x} stride={page_stride}")
    if pages == 0 or pages > (16 << 20) // _PAGE_STRIDE or len(file_bytes) != _HEADER_SIZE + pages * _PAGE_STRIDE:
        raise ValueError("T2PD page count does not match file size")

    chunks: list[bytes] = []
    for p in range(pages):
        base = _HEADER_SIZE + p * _PAGE_STRIDE
        page_data = file_bytes[base : base + _PAGE_DATA_SIZE]
        digest = file_bytes[base + _PAGE_DATA_SIZE : base + _PAGE_STRIDE]
        if hashlib.sha256(page_data).digest() != digest and not (
            page_data == _ZERO_PAGE and digest == _ZERO_DIGEST
        ):
            raise ValueError(f"T2PD page {p} failed SHA-256 verification")
        chunks.append(page_data)

    stream = b"".join(chunks)
    if len(stream) < _STREAM_HEADER_SIZE or stream[:4] != b"T2TD":
        raise ValueError("missing T2TD stream header")
    stream_ver = struct.unpack_from(">I", stream, 4)[0]
    if stream_ver != _VERSION:
        raise ValueError(f"unsupported T2TD stream version 0x{stream_ver:x}")
    return stream


def parse_trophy_states(file_bytes: bytes) -> list[TrophyState]:
    """Decode trophy unlock flags and timestamps from TRPTITLE.DAT bytes."""
    stream = _read_t2td_stream(file_bytes)
    dir_count = struct.unpack_from(">I", stream, 8)[0]
    if dir_count == 0 or dir_count > 64 or _STREAM_HEADER_SIZE + dir_count * _DIR_ENTRY_SIZE > len(stream):
        raise ValueError("T2TD directory table out of range")

    target_table = None
    for i in range(dir_count):
        d = _STREAM_HEADER_SIZE + i * _DIR_ENTRY_SIZE
        tag, payload, version, repeat, offset = struct.unpack_from(">IIIIQ", stream, d)
        if tag != _STATE_TAG:
            continue
        stride = 16 + payload
        if version != 1 or payload < 0x30 or repeat == 0 or repeat > 4096 or offset > len(stream):
            raise ValueError("T2TD state table header out of range")
        if repeat * stride > len(stream) - offset:
            raise ValueError("T2TD state table extends past stream end")
        target_table = (repeat, offset, stride)
        break

    if target_table is None:
        raise ValueError("T2TD has no 0x800 state table")

    repeat, offset, stride = target_table
    states: list[TrophyState] = []
    for r in range(repeat):
        rec = offset + r * stride
        rec_tag = struct.unpack_from(">I", stream, rec)[0]
        if rec_tag != _STATE_TAG:
            raise ValueError(f"T2TD record {r} has unexpected tag 0x{rec_tag:x}")
        trophy_id, flags = struct.unpack_from(">II", stream, rec + 0x10)
        earned_time = struct.unpack_from(">Q", stream, rec + 0x20)[0]
        second_time = struct.unpack_from(">Q", stream, rec + 0x30)[0]
        earned = flags == _EARNED_FLAGS and earned_time != 0 and second_time != 0
        earned_at = trophy_time_to_unix(earned_time) if earned else 0
        states.append(TrophyState(trophy_id=trophy_id, earned=earned, earned_at=earned_at))
    return states
