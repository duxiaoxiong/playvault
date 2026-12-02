"""AES-256-CTR and a resumable SHA-256 for the ASAV integrity trailer.

Self-contained (no third-party dependency). If the optional ``cryptography``
package is installed its AES is used for speed; behaviour is identical.

The SHA-256 part exists because the trailer is not a plain hash: it is SHA-256
*continued from an already-absorbed 64-byte block*, i.e. the game starts the
digest from a fixed mid-state instead of the standard IV.
"""
from __future__ import annotations

import hashlib
import struct

M32 = 0xFFFFFFFF

# --------------------------------------------------------------------------- AES-256


def _xtime(a: int) -> int:
    a <<= 1
    return (a ^ 0x11B) if a & 0x100 else a


def _build_tables():
    sbox = [0] * 256
    p = q = 1
    while True:
        p = (p ^ (p << 1) ^ (0x1B if p & 0x80 else 0)) & 0xFF
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ (((q << 1) | (q >> 7)) & 0xFF) ^ (((q << 2) | (q >> 6)) & 0xFF) \
            ^ (((q << 3) | (q >> 5)) & 0xFF) ^ (((q << 4) | (q >> 4)) & 0xFF)
        sbox[p] = x ^ 0x63
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


SBOX, INV_SBOX = _build_tables()


def _expand_key(key: bytes) -> bytes:
    """AES-256 key schedule -> 15 round keys of 16 bytes (240 bytes)."""
    nk, nr = 8, 14
    if len(key) != 4 * nk:
        raise ValueError("AES-256 needs a 32-byte key")
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [SBOX[b] for b in t]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        elif i % nk == 4:
            t = [SBOX[b] for b in t]
        w.append([a ^ b for a, b in zip(w[i - nk], t)])
    return bytes(b for word in w for b in word)


def _encrypt_block(block: bytes, rk: bytes) -> bytes:
    s = [b ^ k for b, k in zip(block, rk[:16])]
    for rnd in range(1, 15):
        s = [SBOX[b] for b in s]                       # SubBytes
        s = [s[r + 4 * ((c + r) % 4)] for c in range(4) for r in range(4)]  # ShiftRows (column major)
        if rnd != 14:
            out = [0] * 16
            for c in range(4):
                a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                out[4 * c + 0] = _xtime(a0) ^ (_xtime(a1) ^ a1) ^ a2 ^ a3
                out[4 * c + 1] = a0 ^ _xtime(a1) ^ (_xtime(a2) ^ a2) ^ a3
                out[4 * c + 2] = a0 ^ a1 ^ _xtime(a2) ^ (_xtime(a3) ^ a3)
                out[4 * c + 3] = (_xtime(a0) ^ a0) ^ a1 ^ a2 ^ _xtime(a3)
            s = out
        s = [b ^ k for b, k in zip(s, rk[16 * rnd:16 * rnd + 16])]  # AddRoundKey
    return bytes(s)


def ctr_crypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-256-CTR, 128-bit big-endian counter starting at ``iv`` (encrypt == decrypt)."""
    try:  # optional fast path
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        return Cipher(algorithms.AES(key), modes.CTR(iv)).encryptor().update(data)
    except Exception:
        pass
    rk = _expand_key(key)
    counter = int.from_bytes(iv, "big")
    out = bytearray(len(data))
    for off in range(0, len(data), 16):
        ks = _encrypt_block(counter.to_bytes(16, "big"), rk)
        chunk = data[off:off + 16]
        out[off:off + len(chunk)] = bytes(a ^ b for a, b in zip(chunk, ks))
        counter = (counter + 1) & ((1 << 128) - 1)
    return bytes(out)


# --------------------------------------------------------------------------- SHA-256

_K = [
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
    0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
    0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
    0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
    0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
    0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
    0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
    0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
]


def _rotr(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & M32


def _compress(state, block: bytes):
    w = list(struct.unpack(">16I", block)) + [0] * 48
    for i in range(16, 64):
        s0 = _rotr(w[i - 15], 7) ^ _rotr(w[i - 15], 18) ^ (w[i - 15] >> 3)
        s1 = _rotr(w[i - 2], 17) ^ _rotr(w[i - 2], 19) ^ (w[i - 2] >> 10)
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) & M32
    a, b, c, d, e, f, g, h = state
    for i in range(64):
        t1 = (h + (_rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)) + ((e & f) ^ (~e & g)) + _K[i] + w[i]) & M32
        t2 = ((_rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) & M32
        h, g, f, e, d, c, b, a = g, f, e, (d + t1) & M32, c, b, a, (t1 + t2) & M32
    return [(x + y) & M32 for x, y in zip(state, (a, b, c, d, e, f, g, h))]


def sha256_resumed(state, message: bytes) -> bytes:
    """SHA-256 of ``message`` as if one 64-byte block had already been absorbed."""
    st = list(state)
    total = 64 + len(message)
    pad = b"\x80" + b"\0" * ((56 - (total + 1) % 64) % 64) + ((total * 8) & ((1 << 64) - 1)).to_bytes(8, "big")
    data = bytes(message) + pad
    for i in range(0, len(data), 64):
        st = _compress(st, data[i:i + 64])
    return b"".join(x.to_bytes(4, "big") for x in st)


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()
