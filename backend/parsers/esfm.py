"""Decryption of Sony PS4 trophy pack metadata (``*.ESFM``).

Retail TROPHY.TRP archives store trophy names and descriptions as ``.ESFM``
entries instead of plaintext ``.SFM`` XML. The layout is::

    iv (16 bytes) || AES-128-CBC(ciphertext)

where the per-title key is ``AES-128-ECB(ReleaseTrophyKey, NP_COMM_ID)`` with
``NP_COMM_ID`` zero padded to 16 bytes (``NPWR09071_00\\x00\\x00\\x00\\x00``).

``ReleaseTrophyKey`` is Sony's console side constant. It is not part of this
repository; the operator supplies it through the ``PS4_TROPHY_KEY``
environment variable (same value shadPS4 keeps in ``keys.json`` under
``TrophyKeySet.ReleaseTrophyKey``). Without it, PS4 trophy definitions stay
encrypted and PlayVault only reports that PS4 trophies need the key.
"""

from __future__ import annotations

import re

try:  # pragma: no cover - exercised through the failure branch in tests
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:  # pragma: no cover
    Cipher = None  # type: ignore[assignment]

_MAX_ESFM_BYTES = 4 * 1024 * 1024
_KEY_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_SIGNATURE_RE = re.compile(rb"^\s*<!--.*?-->", re.S)


class EsfmKeyError(ValueError):
    """Raised when the configured trophy key cannot be used."""


def parse_trophy_key(raw: str | bytes | None) -> bytes | None:
    """Normalize a configured release trophy key into 16 raw bytes."""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        if len(raw) == 16:
            return raw
        try:
            text = raw.decode("ascii", errors="strict")
        except UnicodeDecodeError as exc:
            raise EsfmKeyError("PS4 trophy key must be 16 raw bytes or 32 hex characters") from exc
    else:
        text = str(raw)
    compact = text.strip().replace(" ", "").replace("-", "").removeprefix("0x").removeprefix("0X")
    if not compact:
        return None
    if not _KEY_RE.match(compact):
        raise EsfmKeyError("PS4 trophy key must be exactly 32 hex characters")
    return bytes.fromhex(compact)


def _require_cipher() -> None:
    if Cipher is None:
        raise EsfmKeyError("Python 'cryptography' package is required to decrypt PS4 trophy packs")


def _aes_ecb_encrypt_block(key: bytes, block: bytes) -> bytes:
    _require_cipher()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(block) + encryptor.finalize()


def _aes_cbc_decrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    _require_cipher()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def derive_title_key(trophy_key: bytes, np_comm_id: str) -> bytes:
    """Derive the per-title ESFM key from the release key and NP comm id."""
    if len(trophy_key) != 16:
        raise EsfmKeyError("PS4 trophy key must be 16 bytes")
    np_id = str(np_comm_id or "").strip().upper()
    if not np_id:
        raise EsfmKeyError("Cannot derive an ESFM key without the NP comm id")
    padded = np_id.encode("ascii", errors="strict").ljust(16, b"\x00")[:16]
    return _aes_ecb_encrypt_block(trophy_key, padded)


def _unpad(payload: bytes) -> bytes:
    """Return the XML body: strip PKCS#7 padding, falling back to the last tag."""
    if payload:
        pad = payload[-1]
        if 1 <= pad <= 16 and payload.endswith(bytes([pad]) * pad):
            body = payload[:-pad]
            if body.rstrip().endswith(b">"):
                return body.strip()
    cut = payload.rfind(b">")
    if cut >= 0:
        return payload[: cut + 1].strip()
    return payload.strip()


def _strip_signature(payload: bytes) -> bytes:
    text = payload.lstrip(b"\xef\xbb\xbf").lstrip()
    match = _SIGNATURE_RE.match(text)
    if match:
        text = text[match.end():].lstrip()
    return text


def decrypt_esfm(trophy_key: bytes, np_comm_id: str, blob: bytes) -> bytes | None:
    """Decrypt one ``.ESFM`` entry into its XML body, or ``None`` when unusable."""
    if not blob or len(blob) > _MAX_ESFM_BYTES:
        return None
    if len(blob) < 32 or (len(blob) - 16) % 16 != 0:
        return None
    title_key = derive_title_key(trophy_key, np_comm_id)
    plain = _aes_cbc_decrypt(title_key, blob[:16], blob[16:])
    xml = _strip_signature(_unpad(plain))
    if not xml.startswith(b"<") or b"<" not in xml:
        return None
    if b"trophyconf" not in xml[:256].lower():
        return None
    return xml
