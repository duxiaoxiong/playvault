"""Rockstar ASAV v1 (PS5 story save) reader: header, integrity, AES-CTR, LZ4, JSAV v3.

Format notes live in ``docs/GTA6-SAVE-FORMAT.md``. Everything here is read-only:
the module never writes a save.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field

from .crypto import ctr_crypt, sha256_resumed

HEADER_SIZE = 0x170
TAG_SIZE = 32
MAGIC = b"ASAV"

FLAG_ENCRYPTED = 0x80
FLAG_INTEGRITY = 0x100

#: Jenkins seed the game uses for the header checksum.
CHECKSUM_SEED = 0x4BF672ED
#: Fixed AES-256 key / initial counter for storage mode 3 (PS5 story saves).
SAVE_KEY = bytes.fromhex("76a15074d1daeea87a1d19efac61e8bab3cce5a19658c5f5cb998d2261919eb2")
INITIAL_COUNTER = bytes.fromhex("6370edc3c58aa56eaac4550b68556e06")
#: Prefix states of the two SHA-256 passes that produce the 32-byte trailer.
INNER_STATE = (0x4710EAAA, 0x037CCC2C, 0x6F0951E4, 0xF47E5CAB,
               0x4336B48A, 0xD406CCBD, 0xFFB06142, 0x3AB12B69)
OUTER_STATE = (0x249F1D72, 0x38AF7FB4, 0xFB751A8B, 0x18CC9974,
               0x1983CA88, 0x9600194A, 0x1F423665, 0x81B17751)

BODY_MAGIC = b'{"CodeSaveBlocks":['

M32 = 0xFFFFFFFF


class AsavError(ValueError):
    """Raised when a file is not a save this module understands."""


# --------------------------------------------------------------------------- header


def joaat_signed(data: bytes, seed: int = CHECKSUM_SEED) -> int:
    """Jenkins one-at-a-time over *signed* bytes, with a seed."""
    x = seed
    for c in data:
        if c > 127:
            c -= 256
        x = (x + c) & M32
        x = (x + ((x << 10) & M32)) & M32
        x ^= x >> 6
    x = (x + ((x << 3) & M32)) & M32
    x ^= x >> 11
    x = (x + ((x << 15) & M32)) & M32
    return x


def header_checksum(header: bytes) -> int:
    h = bytearray(header[:HEADER_SIZE])
    h[0x160:0x164] = b"\0\0\0\0"
    return joaat_signed(bytes(h))


@dataclass
class AsavHeader:
    version: int
    kind: int
    mode: int
    flags: int
    clear_size: int          # 0x170 + encrypted payload length (before padding)
    decoded_size: int        # 0x170 + decompressed JSAV length
    timestamp: int
    title: str
    slot: str
    checksum: int
    stored_end: int
    checksum_ok: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def encrypted(self) -> bool:
        return bool(self.flags & FLAG_ENCRYPTED)

    @property
    def has_trailer(self) -> bool:
        return bool(self.flags & (FLAG_ENCRYPTED | FLAG_INTEGRITY))


def parse_header(raw: bytes) -> AsavHeader:
    if len(raw) < HEADER_SIZE or raw[:4] != MAGIC:
        raise AsavError("not an ASAV save (bad magic)")
    version, kind, mode, flags, hdr_size, clear, decoded = struct.unpack_from("<7I", raw, 4)
    if hdr_size != HEADER_SIZE:
        raise AsavError("unexpected header size 0x%X" % hdr_size)
    return AsavHeader(
        version=version, kind=kind, mode=mode, flags=flags,
        clear_size=clear, decoded_size=decoded,
        timestamp=struct.unpack_from("<Q", raw, 0x20)[0],
        title=raw[0x28:0x128].decode("utf-16-le", "replace").split("\0")[0],
        slot=raw[0x128:0x160].split(b"\0")[0].decode("ascii", "replace"),
        checksum=struct.unpack_from("<I", raw, 0x160)[0],
        stored_end=struct.unpack_from("<I", raw, 0x168)[0],
        checksum_ok=(struct.unpack_from("<I", raw, 0x160)[0] == header_checksum(raw)),
        extra={"percent": struct.unpack_from("<f", raw, 0x158)[0],
               "slot_index": struct.unpack_from("<I", raw, 0x15c)[0]},
    )


def integrity_tag(covered: bytes) -> bytes:
    """32-byte trailer over ``header + padded ciphertext``."""
    return sha256_resumed(OUTER_STATE, sha256_resumed(INNER_STATE, covered))


# --------------------------------------------------------------------------- checksums


def pkcs7_unpad(data: bytes) -> bytes | None:
    if not data:
        return None
    n = data[-1]
    if n == 0 or n > 16 or data[-n:] != bytes([n]) * n:
        return None
    return data[:-n]


# --------------------------------------------------------------------------- LZ4 block


def lz4_block_decompress(src: bytes, limit: int | None = None) -> bytes:
    """Decode a raw LZ4 block (no frame header, no size prefix)."""
    try:
        import lz4.block as _b  # optional fast path
        if limit:
            return _b.decompress(src, uncompressed_size=limit)
    except Exception:
        pass
    out = bytearray()
    i, n = 0, len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if lit:
            if i + lit > n or (limit is not None and len(out) + lit > limit):
                raise AsavError("LZ4 literal exceeds input or output bounds")
            out += src[i:i + lit]
            i += lit
        if i >= n:
            break
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise AsavError("bad LZ4 match offset %d at 0x%X" % (off, i))
        ml = token & 0x0F
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        if limit is not None and len(out) + ml > limit:
            raise AsavError("LZ4 match exceeds output bounds")
        start = len(out) - off
        if ml <= off:
            out += out[start:start + ml]
        else:
            for k in range(ml):
                out.append(out[start + k])
    return bytes(out)


# --------------------------------------------------------------------------- JSAV v3


@dataclass
class JsavInfo:
    version: int
    code_blocks: int
    script_blocks: int
    index_bad: int
    body_offset: int
    body_size: int
    body_code: int = 0
    body_script: int = 0


def parse_jsav(jsav: bytes) -> tuple[JsavInfo, bytes]:
    """Split a JSAV v3 blob into (info, JSON body)."""
    if len(jsav) < 16 or jsav[:4] != b"JSAV":
        raise AsavError("decompressed payload is not JSAV")
    magic, version, n_code, n_script = struct.unpack_from("<4sIII", jsav, 0)
    if version != 3:
        raise AsavError("unsupported JSAV version %d" % version)
    bad = 0
    for k in range(n_code + n_script):
        h, _flags, _unk, off, size = struct.unpack_from("<5I", jsav, 16 + 20 * k)
        try:
            blk = json.loads(jsav[off:off + size])
            inner = next(iter(blk.values()))
            if next(iter(inner)) != "$0x%08x" % h:
                bad += 1
        except Exception:
            bad += 1
    body_at = jsav.find(BODY_MAGIC)
    if body_at < 0:
        raise AsavError("no CodeSaveBlocks body inside the JSAV")
    body = jsav[body_at:].rstrip(b"\0")
    doc = json.loads(body)
    info = JsavInfo(version=version, code_blocks=n_code, script_blocks=n_script, index_bad=bad,
                    body_offset=body_at, body_size=len(body),
                    body_code=len(doc.get("CodeSaveBlocks", [])),
                    body_script=len(doc.get("ScriptSaveBlocks", [])))
    return info, body


# --------------------------------------------------------------------------- pipeline


@dataclass
class DecodedSave:
    header: AsavHeader
    info: JsavInfo
    body: bytes
    lz4_size: int
    tag_ok: bool | None
    pad_ok: bool
    sizes_ok: bool

    @property
    def json(self) -> dict:
        return json.loads(self.body)

    @property
    def ok(self) -> bool:
        return bool(self.header.checksum_ok and self.pad_ok and self.tag_ok is not False and self.sizes_ok
                    and self.info.index_bad == 0
                    and self.info.body_code == self.info.code_blocks
                    and self.info.body_script == self.info.script_blocks)


def decode(raw: bytes) -> DecodedSave:
    """Read one ASAV v1 (storage mode 3) file end to end."""
    hdr = parse_header(raw)
    if hdr.mode != 3:
        raise AsavError("storage mode %d is not supported (only mode 3)" % hdr.mode)
    if not HEADER_SIZE < hdr.decoded_size <= 16 * 1024 * 1024:
        raise AsavError("decoded save size is out of bounds")
    end = hdr.stored_end
    trailer = TAG_SIZE if hdr.has_trailer else 0
    if end > len(raw) or end < HEADER_SIZE + trailer:
        raise AsavError("stored end 0x%X does not fit a %d-byte file" % (end, len(raw)))

    tag_ok = None
    if hdr.flags & FLAG_INTEGRITY:
        tag_ok = integrity_tag(raw[:end - TAG_SIZE]) == raw[end - TAG_SIZE:end]

    payload = raw[HEADER_SIZE:end - trailer]
    if hdr.encrypted:
        if not payload or len(payload) % 16:
            raise AsavError("encrypted payload length 0x%X is not a multiple of 16" % len(payload))
        plain = ctr_crypt(payload, SAVE_KEY, INITIAL_COUNTER)
        comp = pkcs7_unpad(plain)
        pad_ok = comp is not None
        if comp is None:
            comp = plain
    else:
        comp, pad_ok = payload, True

    clear_ok = HEADER_SIZE + len(comp) == hdr.clear_size
    jsav = lz4_block_decompress(comp, limit=hdr.decoded_size - HEADER_SIZE)
    size_ok = HEADER_SIZE + len(jsav) == hdr.decoded_size
    info, body = parse_jsav(jsav)
    return DecodedSave(header=hdr, info=info, body=body, lz4_size=len(comp),
                       tag_ok=tag_ok, pad_ok=pad_ok, sizes_ok=clear_ok and size_ok)
