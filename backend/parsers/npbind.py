"""Parser for Sony npbind.dat mapping a title to its NPWR trophy communication ID."""

from __future__ import annotations

import re
import struct

_NPBIND_MAGIC = 0xD294A018
_RECORDS_OFFSET = 0x80
_TAG_NP_COMM_ID = 0x0010
_NPWR_RE = re.compile(r"^NPWR\d{5}_\d{2}$")


def parse_npbind(data: bytes) -> str:
    """Return NPWRxxxxx_00 string from npbind.dat bytes, or empty string if absent."""
    if len(data) < _RECORDS_OFFSET + 4:
        return ""
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic != _NPBIND_MAGIC:
        return ""

    pos = _RECORDS_OFFSET
    while pos + 4 <= len(data):
        tag, length = struct.unpack_from(">HH", data, pos)
        if pos + 4 + length > len(data):
            break
        if tag == _TAG_NP_COMM_ID:
            raw = data[pos + 4 : pos + 4 + length].split(b"\x00", 1)[0]
            try:
                value = raw.decode("ascii")
            except UnicodeDecodeError:
                return ""
            return value if _NPWR_RE.match(value) else ""
        pos += 4 + length
    return ""
