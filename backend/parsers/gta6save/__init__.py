"""Read-only parser for Grand Theft Auto VI (PS5) story saves.

    from backend.parsers.gta6save import decode

    decoded = decode(open("SARC0003", "rb").read())
    print(decoded.header.title)

See ``docs/GTA6-SAVE-FORMAT.md`` for the format and the provenance of the
container/key material.
"""
from .container import AsavError, AsavHeader, DecodedSave, JsavInfo, decode, parse_header
from .extractor import GTA6_SAVE_SCHEMA_VER, extract_gta6_save_summary, try_extract_gta6_save_summary
from .hashdb import Entry, HashDb, get_default_hashdb

__all__ = [
    "AsavError",
    "AsavHeader",
    "DecodedSave",
    "JsavInfo",
    "decode",
    "parse_header",
    "HashDb",
    "Entry",
    "get_default_hashdb",
    "GTA6_SAVE_SCHEMA_VER",
    "extract_gta6_save_summary",
    "try_extract_gta6_save_summary",
    "build_report",
    "format_report",
]
__version__ = "0.1.0"


def build_report(*args, **kwargs):  # lazy import keeps the container import light
    from .report import build_report as _b
    return _b(*args, **kwargs)


def format_report(*args, **kwargs):
    from .report import format_report as _f
    return _f(*args, **kwargs)
