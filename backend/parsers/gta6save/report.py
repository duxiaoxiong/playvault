"""Turn a decoded save into a name-resolved, JSON-serialisable report.

The report is deliberately generic: it walks the ``CodeSaveBlocks`` /
``ScriptSaveBlocks`` tree, resolves every hash through :class:`HashDb` and
describes each value (scalar, array, record list) without assuming what the
field means.  Product code (PlayVault) can build on top of it.
"""
from __future__ import annotations

import datetime as _dt
import json
from typing import Any

from .container import DecodedSave
from .hashdb import HashDb, normalize_hash

CODE_BLOCK_KEY = "7a47cb05"      # joaat("CodeSaveBlock")
SCRIPT_BLOCK_KEY = "24d043f2"    # joaat("ScriptSaveBlock")

#: fields whose name suggests a plain numeric metric worth surfacing
METRIC_HINTS = ("Money", "Cash", "Balance", "Progress", "Completion", "Percent",
                "Count", "Total", "Score", "Value", "Amount")


def _block_bodies(entries: list[Any], wrapper: str) -> list[tuple[str, Any]]:
    """Yield (section_hash, body) from a Code/ScriptSaveBlocks array."""
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        wrapped = None
        for k, v in entry.items():
            if normalize_hash(k) == wrapper and isinstance(v, dict):
                wrapped = v
                break
        if wrapped is None:
            wrapped = entry
        for k, v in wrapped.items():
            h = normalize_hash(k)
            if h:
                out.append((h, v))
    return out


def _describe(value: Any, db: HashDb, depth: int = 0) -> dict:
    """A compact, JSON-safe description of one field value."""
    if isinstance(value, bool) or value is None:
        return {"type": "bool" if isinstance(value, bool) else "null", "value": value}
    if isinstance(value, (int, float)):
        return {"type": "float" if isinstance(value, float) else "int", "value": value}
    if isinstance(value, str):
        return {"type": "string", "value": value if len(value) <= 120 else value[:120] + "…"}
    if isinstance(value, list):
        desc: dict = {"type": "array", "count": len(value)}
        if value and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
            desc["numbers"] = value[:8]
        elif value and all(isinstance(v, dict) for v in value):
            names, unresolved = [], 0
            for item in value[:64]:
                hit = None
                for k, v in item.items():
                    if isinstance(v, int) and not isinstance(v, bool):
                        hit = db.resolve_any(v)
                        if hit:
                            break
                if hit:
                    names.append(hit)
                else:
                    unresolved += 1
            desc["records"] = len(value)
            if names:
                desc["sample"] = names[:8]
            if unresolved:
                desc["unresolved"] = unresolved
        else:
            desc["head"] = value[:6]
        return desc
    if isinstance(value, dict):
        desc = {"type": "object", "fields": len(value)}
        named = []
        for k, v in list(value.items())[:16]:
            n = db.lookup("keys", k)
            if n:
                named.append(n)
        if named:
            desc["keys"] = named
        if depth < 2:
            for k, v in list(value.items())[:4]:
                n = db.lookup("keys", k) or (normalize_hash(k) or "?")
                desc.setdefault("preview", {})[n] = _describe(v, db, depth + 1)
        return desc
    return {"type": type(value).__name__}


def build_report(decoded: DecodedSave, db: HashDb, source: str = "") -> dict:
    doc = decoded.json
    hdr = decoded.header
    sections = []
    for kind, entries, wrapper in (("code", doc.get("CodeSaveBlocks", []), CODE_BLOCK_KEY),
                                   ("script", doc.get("ScriptSaveBlocks", []), SCRIPT_BLOCK_KEY)):
        for shash, body in _block_bodies(entries, wrapper):
            entry = db.entry("sections", shash)
            fields = []
            if isinstance(body, dict):
                for k, v in body.items():
                    kn = db.lookup("keys", k)
                    fields.append({"hash": "$0x" + (normalize_hash(k) or "?"),
                                   "name": kn or "",
                                   "value": _describe(v, db)})
            else:
                fields.append({"hash": "", "name": "", "value": _describe(body, db)})
            sections.append({
                "hash": "$0x" + shash,
                "name": entry.name if entry else "",
                "confidence": entry.confidence if entry else "",
                "block": kind,
                "fields": fields,
            })
    sections.sort(key=lambda s: (s["name"] == "", s["name"] or s["hash"]))

    metrics = []
    for sec in sections:
        for f in sec["fields"]:
            if f["name"] and any(h.lower() in f["name"].lower() for h in METRIC_HINTS):
                v = f["value"]
                if v.get("type") in ("int", "float"):
                    metrics.append({"section": sec["name"] or sec["hash"], "field": f["name"], "value": v["value"]})

    known_sec = sum(1 for s in sections if s["name"])
    stats = db.stats()
    return {
        "source": source,
        "slot": hdr.slot,
        "title": hdr.title,
        "percent": round(hdr.extra.get("percent", 0.0), 2),
        "slot_index": hdr.extra.get("slot_index", 0),
        "saved_at": _dt.datetime.utcfromtimestamp(hdr.timestamp).strftime("%Y-%m-%d %H:%M:%SZ") if hdr.timestamp else "",
        "container": {
            "version": hdr.version, "kind": hdr.kind, "mode": hdr.mode, "flags": hex(hdr.flags),
            "encrypted": hdr.encrypted, "checksum_ok": hdr.checksum_ok, "tag_ok": decoded.tag_ok,
            "padding_ok": decoded.pad_ok,
            "lz4_bytes": decoded.lz4_size, "json_bytes": decoded.info.body_size,
        },
        "jsav": {"version": decoded.info.version, "code_blocks": decoded.info.code_blocks,
                 "script_blocks": decoded.info.script_blocks, "index_bad": decoded.info.index_bad},
        "valid": decoded.ok,
        "sections": sections,
        "metrics": metrics[:40],
        "coverage": {"sections_known": known_sec, "sections_total": len(sections),
                     "hashdb": stats},
    }


def format_report(rep: dict, max_sections: int = 60) -> str:
    c = rep["container"]
    lines = [
        f"{rep['source']}",
        f"  slot {rep['slot']}  index {rep['slot_index']}  title {rep['title']!r}  progress {rep['percent']:.2f}%  saved {rep['saved_at']}",
        f"  ASAV v{c['version']} kind={c['kind']} mode={c['mode']} flags={c['flags']}  encrypted={c['encrypted']}",
        f"  checksum {'OK' if c['checksum_ok'] else 'BAD'}  trailer {'OK' if c['tag_ok'] else ('-' if c['tag_ok'] is None else 'BAD')}"
        f"  padding {'OK' if c['padding_ok'] else 'BAD'}  lz4 {c['lz4_bytes']} -> json {c['json_bytes']}",
        f"  JSAV v{rep['jsav']['version']}: {rep['jsav']['code_blocks']} code + {rep['jsav']['script_blocks']} script blocks"
        f" (index errors {rep['jsav']['index_bad']})  valid={rep['valid']}",
        f"  sections named: {rep['coverage']['sections_known']}/{rep['coverage']['sections_total']}",
        "",
    ]
    if rep["metrics"]:
        lines.append("  metrics:")
        for m in rep["metrics"][:12]:
            lines.append(f"    {m['section']:28s} {m['field']:24s} {m['value']}")
        lines.append("")
    lines.append("  sections:")
    for s in rep["sections"][:max_sections]:
        nm = s["name"] or "(unknown)"
        lines.append(f"    {s['hash']}  {nm:34s} {s['block']:6s} {len(s['fields'])} fields")
        for f in s["fields"][:6]:
            v = f["value"]
            if v["type"] == "array":
                extra = f"count={v['count']}" + (f" sample={v['sample'][:3]}" if v.get("sample") else "")
            elif v["type"] == "object":
                extra = f"fields={v['fields']}" + (f" keys={v['keys'][:4]}" if v.get("keys") else "")
            else:
                extra = f"{v.get('value')}"
            lines.append(f"        {(f['name'] or f['hash']):26s} {v['type']:7s} {extra}")
    return "\n".join(lines)
