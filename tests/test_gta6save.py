"""Unit tests for the bundled read-only GTA VI save parser & structured extractor."""

from __future__ import annotations

import io
import json
import struct
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from backend import db
from backend.parsers.gta6save.container import (
    HEADER_SIZE,
    INITIAL_COUNTER,
    SAVE_KEY,
    decode,
    header_checksum,
    integrity_tag,
    lz4_block_decompress,
    pkcs7_unpad,
)
from backend.parsers.gta6save.crypto import _encrypt_block, _expand_key, ctr_crypt
from backend.parsers.gta6save.extractor import extract_gta6_save_summary
from backend.parsers.gta6save.hashdb import get_default_hashdb, joaat_hex
from backend.save_import import GTA6_TITLE_ID, parse_import, store_save_snapshots


def _lz4_literal_only_block(raw: bytes) -> bytes:
    """Build a valid raw LZ4 block containing a single literal run (no matches)."""
    n = len(raw)
    if n < 15:
        return bytes([n << 4]) + raw
    out = bytearray([0xF0])
    rem = n - 15
    while rem >= 255:
        out.append(255)
        rem -= 255
    out.append(rem)
    out.extend(raw)
    return bytes(out)


def _build_synthetic_gta6_save() -> bytes:
    """Synthesize a valid encrypted ASAV v1 (mode 3) + JSAV v3 save for extractor tests."""
    db = get_default_hashdb()
    # Build minimal CodeSaveBlocks (SimpleVariables + PlayerCharacter + Stats + FogOfWar)
    # and ScriptSaveBlocks (ScriptBankLedger)
    sv_body = {
        "$0x765fb4e3": {
            f"$0x{joaat_hex('GameClockYear')}": 2019,
            f"$0x{joaat_hex('GameClockMonth')}": 6,
            f"$0x{joaat_hex('GameClockDay')}": 29,
            f"$0x{joaat_hex('GameClockHour')}": 16,
            f"$0x{joaat_hex('GameClockMinute')}": 6,
        }
    }
    pc_body = {
        "$0x22a87829": {
            f"$0x{joaat_hex('relationship')}": 69,
            f"$0x{joaat_hex('relationshipLevel')}": 2,
            f"$0x{joaat_hex('relationshipScriptCap')}": 100,
        }
    }
    # Stats block with 1 weapon kill + Jason money
    h_kills = int(joaat_hex("kills"), 16)
    h_money = int(joaat_hex("moneyownednow"), 16)
    h_story = int(joaat_hex("story000"), 16)
    h_jason = int(joaat_hex("charjason"), 16)
    h_pistol = int(joaat_hex("weaponspec_pistol_polymer_default"), 16)
    stats_body = {
        "$0x0635cbd9": {
            f"$0x{joaat_hex('UniqueBaseIds')}": {"$data": [h_kills, h_money]},
            f"$0x{joaat_hex('UniqueItemIds')}": {"$data": [0, h_pistol]},
            f"$0x{joaat_hex('UniqueScopes')}": {"$data": [h_story, h_jason]},
            f"$0x{joaat_hex('IntData')}": {
                f"$0x{joaat_hex('baseIds')}": {"$data": [0, 0, 1]},
                f"$0x{joaat_hex('itemIds')}": {"$data": [0, 1, 0]},
                f"$0x{joaat_hex('scopes')}": {"$data": [0, 0, 1]},
                f"$0x{joaat_hex('DataValues')}": {"$data": [12, 7, 4500]},
            },
        }
    }
    ledger_body = {
        "$0x6296c122": {
            "$0x45a134ec": {
                f"$0x{joaat_hex('BankLedgerHistoryEntrySaveData')}": [
                    {
                        f"$0x{joaat_hex('EntryId')}": 10,
                        f"$0x{joaat_hex('Delta')}": 1500,
                        f"$0x{joaat_hex('Balance')}": 4500,
                    }
                ]
            }
        }
    }

    code_blocks = [
        {"$0x7a47cb05": sv_body},
        {"$0x7a47cb05": pc_body},
        {"$0x7a47cb05": stats_body},
    ]
    script_blocks = [
        {"$0x24d043f2": ledger_body},
    ]
    body_bytes = json.dumps(
        {"CodeSaveBlocks": code_blocks, "ScriptSaveBlocks": script_blocks},
        separators=(",", ":"),
    ).encode("utf-8")

    # Build JSAV v3 header + 4 index entries pointing to individual JSON snippets + body
    snippets = [
        (0x765FB4E3, json.dumps(code_blocks[0], separators=(",", ":")).encode("utf-8")),
        (0x22A87829, json.dumps(code_blocks[1], separators=(",", ":")).encode("utf-8")),
        (0x0635CBD9, json.dumps(code_blocks[2], separators=(",", ":")).encode("utf-8")),
        (0x6296C122, json.dumps(script_blocks[0], separators=(",", ":")).encode("utf-8")),
    ]
    index_end = 16 + 20 * len(snippets)
    cur_off = index_end
    index_blob = bytearray()
    snip_blob = bytearray()
    for h_val, sb in snippets:
        index_blob.extend(struct.pack("<5I", h_val, 0, 0, cur_off, len(sb)))
        snip_blob.extend(sb)
        cur_off += len(sb)

    jsav = bytearray()
    jsav.extend(struct.pack("<4sIII", b"JSAV", 3, len(code_blocks), len(script_blocks)))
    jsav.extend(index_blob)
    jsav.extend(snip_blob)
    jsav.extend(body_bytes)
    jsav.extend(b"\x00" * 16)
    jsav_bytes = bytes(jsav)

    # Compress (literal-only raw LZ4 block), PKCS#7 pad, AES-256-CTR encrypt
    comp = _lz4_literal_only_block(jsav_bytes)
    pad_len = 16 - (len(comp) % 16)
    padded = comp + bytes([pad_len]) * pad_len
    cipher = ctr_crypt(padded, SAVE_KEY, INITIAL_COUNTER)

    # Assemble 0x170 ASAV header
    hdr = bytearray(HEADER_SIZE)
    hdr[0:4] = b"ASAV"
    struct.pack_into(
        "<7I",
        hdr,
        4,
        1,                       # version
        1,                       # kind (story)
        3,                       # mode
        0x180,                   # flags (encrypted + integrity)
        HEADER_SIZE,
        HEADER_SIZE + len(comp),
        HEADER_SIZE + len(jsav_bytes),
    )
    struct.pack_into("<Q", hdr, 0x20, 1796041184)
    title_u16 = "Test Mission".encode("utf-16-le")
    hdr[0x28 : 0x28 + len(title_u16)] = title_u16
    hdr[0x128 : 0x128 + 8] = b"SARC0003"
    struct.pack_into("<f", hdr, 0x158, 32.67)
    struct.pack_into("<I", hdr, 0x15C, 3)
    stored_end = HEADER_SIZE + len(cipher) + 32
    struct.pack_into("<I", hdr, 0x168, stored_end)
    struct.pack_into("<I", hdr, 0x160, header_checksum(bytes(hdr)))

    covered = bytes(hdr) + cipher
    tag = integrity_tag(covered)
    assert db.stats()["items"] > 500
    return covered + tag


class TestGta6SaveParser(unittest.TestCase):
    def test_ava1_snapshot_refresh_needs_no_engine_and_preserves_slots_on_failure(self):
        from fastapi.testclient import TestClient
        from backend import main, save_sync, sync
        from backend.ava1_status import HelperReadError

        raw = _build_synthetic_gta6_save()
        snapshot = b"PVS1" + len(raw).to_bytes(4, "big") + raw
        newest, = parse_import(raw)
        cli = Mock(**{"probe_online.return_value": True})
        cfg = {"provider": "ava1", "console_addr": "192.0.2.10", "ava1_port": 9120, "configured": True}
        live = {**sync._live_state, "helper_status_host": cfg["console_addr"], "helper_status_port": 9120,
                "helper_status": {"state": "reachable", "save_snapshot_v1": True}}
        client = TestClient(main.app)
        url = f"/api/games/{GTA6_TITLE_ID}/saves/scan?uid=7"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(db, "DB_PATH", Path(tmp) / "test.db"),
            patch.object(sync, "DATA_DIR", Path(tmp)),
            patch.multiple(main, ADMIN_PIN="4242", get_connection_config=Mock(return_value=cfg)),
            patch.multiple(sync, create_provider=Mock(return_value=cli), get_connection_config=Mock(return_value=cfg),
                           _sync_profiles=Mock(return_value=(7, "00000007")), _sync_games_and_assets=Mock(return_value={}),
                           _sync_trophies=Mock(), _sync_uds_progress=Mock(), _sync_media=Mock(), _live_state=live,
                           scan_engine_saves=Mock(side_effect=AssertionError("legacy engine called"))),
            patch.object(save_sync, "SAVE_EXPORT_ENGINE", ""),
            patch.object(save_sync, "read_helper_save_snapshot", return_value=snapshot) as export,
        ):
            db.init_db()
            with db.db_session(write=True) as conn:
                conn.execute("INSERT INTO profile(uid,uid_hex,username) VALUES(7,'00000007','Test')")
                conn.execute("INSERT INTO games(title_id) VALUES(?)", (GTA6_TITLE_ID,))
            store_save_snapshots(7, GTA6_TITLE_ID, [{**newest, "saved_at": newest["saved_at"] - 60}])
            self.assertEqual(client.post(url).status_code, 401)
            self.assertEqual(sync.run_sync("game_exit")["summary"]["saves_synced"], 1)
            self.assertEqual(sync.run_sync("auto")["summary"]["saves_synced"], 0)
            export.assert_called_once_with("192.0.2.10", 9120, "00000007")
            headers = {"X-Admin-Pin": "4242"}
            self.assertEqual(client.post(url, headers=headers).json()["slots_updated"], 0)
            save_sync.SAVE_EXPORT_ENGINE = "http://engine.test"
            export.return_value = snapshot[:-1]
            self.assertEqual(client.post(url, headers=headers).status_code, 502)
            export.side_effect = HelperReadError("game_running", "busy")
            self.assertEqual(client.post(url, headers=headers).status_code, 409)
            live["helper_status"]["save_snapshot_v1"] = None
            self.assertEqual(client.post(url, headers=headers).status_code, 400)
            sync.scan_engine_saves.assert_not_called()
            with db.db_session() as conn:
                self.assertEqual(conn.execute("SELECT uid,saved_at FROM user_game_saves").fetchone()[:], (7, newest["saved_at"]))

    def test_engine_export_refresh_keeps_latest_snapshot_on_failure(self):
        import httpx
        from fastapi.testclient import TestClient
        from backend import main, save_sync, sync

        output = io.BytesIO()
        raw = _build_synthetic_gta6_save()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("backup/SARC0003", raw)
        backup = output.getvalue()
        newest, = parse_import(raw)
        cli = Mock(**{"probe_online.return_value": True, "get_activity.return_value": {"titles": []}})
        cfg = {"provider": "ava1", "console_addr": "192.0.2.10", "configured": True}
        requests = []
        reply = (200, backup)

        def serve(request):
            requests.append(request)
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.url.path, "/api/save-backup/share")
            self.assertEqual(request.headers["Origin"], "http://engine.test")
            self.assertEqual(json.loads(request.content), {
                "addr": "192.0.2.10", "folder": f"/user/home/00000007/savedata_prospero/{GTA6_TITLE_ID}",
            })
            code, body = reply
            return httpx.Response(code, content=body)

        real_client = httpx.Client
        client = TestClient(main.app)
        url = f"/api/games/{GTA6_TITLE_ID}/saves/scan?uid=7"
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(db, "DB_PATH", Path(tmp) / "test.db"),
            patch.object(sync, "DATA_DIR", Path(tmp)),
            patch.multiple(main, ADMIN_PIN="4242", get_connection_config=Mock(return_value=cfg)),
            patch.multiple(sync, create_provider=Mock(return_value=cli), get_connection_config=Mock(return_value=cfg),
                           _sync_profiles=Mock(return_value=(7, "00000007")), _sync_games_and_assets=Mock(return_value={}),
                           _sync_trophies=Mock(), _sync_uds_progress=Mock(), _sync_media=Mock(),
                           _live_state=dict(sync._live_state)),
            patch.object(save_sync, "SAVE_EXPORT_ENGINE", ""),
            patch.object(save_sync.httpx, "Client", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(serve), **kw)),
        ):
            db.init_db()
            with db.db_session(write=True) as conn:
                conn.execute("INSERT INTO profile(uid,uid_hex,username) VALUES(7,'00000007','Test')")
                conn.execute("INSERT INTO games(title_id) VALUES(?)", (GTA6_TITLE_ID,))
            store_save_snapshots(7, GTA6_TITLE_ID, [{**newest, "saved_at": newest["saved_at"] - 60}])
            headers = {"X-Admin-Pin": "4242"}
            self.assertEqual(client.post(url, headers=headers).status_code, 400)
            self.assertEqual(sync.run_sync("startup")["status"], "ok")
            self.assertEqual(requests, [])
            save_sync.SAVE_EXPORT_ENGINE = "http://engine.test"
            self.assertEqual(client.post(url).status_code, 401)
            self.assertEqual(sync.run_sync("startup")["summary"]["saves_synced"], 1)
            self.assertEqual(sync.run_sync("auto")["summary"]["saves_synced"], 0)
            self.assertEqual(len(requests), 1)
            self.assertEqual(sync.run_sync("online")["summary"]["saves_synced"], 0)
            self.assertEqual(sync.run_sync("game_exit")["summary"]["saves_synced"], 0)
            self.assertEqual(len(requests), 3)
            self.assertEqual(client.post(url, headers=headers).json()["slots_updated"], 0)

            cli.get_activity.return_value = {"current_title": "", "titles": [
                {"title_id": GTA6_TITLE_ID, "session_active": True},
            ]}
            self.assertEqual(client.post(url, headers=headers).status_code, 409)
            self.assertEqual(len(requests), 4)
            cli.get_activity.return_value = {"titles": []}

            for reply in ((409, b"Save open"), (200, b"Corrupt save"), (200, b"\x00" * (len(backup) + 1))):
                with patch.object(save_sync, "MAX_IMPORT_BYTES", len(backup)):
                    self.assertEqual(client.post(url, headers=headers).status_code, 502)
            with db.db_session() as conn:
                self.assertEqual(conn.execute("SELECT uid,saved_at FROM user_game_saves").fetchone()[:], (7, newest["saved_at"]))

    def test_import_reads_backup_and_merges_only_newer_slots(self):
        raw = _build_synthetic_gta6_save()
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("backup/SARC0003", raw)
            archive.writestr("backup/metadata.json", "{}")
        slots = parse_import(output.getvalue())
        self.assertEqual(slots, parse_import(raw))
        self.assertEqual([slot["slot_name"] for slot in slots], ["SARC0003"])
        self.assertTrue(json.loads(slots[0]["decoded_json"])["valid"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", Path(tmp) / "test.db"):
            db.init_db()
            older = {**slots[0], "saved_at": slots[0]["saved_at"] - 60}
            other = {**slots[0], "slot_name": "SARC0004"}
            self.assertEqual(store_save_snapshots(20, GTA6_TITLE_ID, [older, other]), 2)
            self.assertEqual(store_save_snapshots(10, GTA6_TITLE_ID, [older]), 1)
            self.assertEqual(store_save_snapshots(20, GTA6_TITLE_ID, slots), 1)
            self.assertEqual(store_save_snapshots(20, GTA6_TITLE_ID, [older]), 0)
            self.assertEqual(store_save_snapshots(20, GTA6_TITLE_ID, slots), 0)
            self.assertEqual(store_save_snapshots(20, GTA6_TITLE_ID, [older], observed_at=123), 0)
            with db.db_session() as conn:
                records = conn.execute(
                    "SELECT uid, slot_name, saved_at FROM user_game_saves ORDER BY uid, slot_name"
                ).fetchall()
            self.assertEqual(list(map(tuple, records)), [
                (10, "SARC0003", older["saved_at"]),
                (20, "SARC0003", slots[0]["saved_at"]),
                (20, "SARC0004", other["saved_at"]),
            ])

    def test_import_rejects_damaged_save_and_invalid_archive(self):
        raw = _build_synthetic_gta6_save()
        for data in (b"not a backup", raw[:-1], raw[:-1] + bytes([raw[-1] ^ 0x80])):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                parse_import(data)

    def test_import_endpoint_requires_pin_and_works_without_any_provider(self):
        try:
            from fastapi.testclient import TestClient
            from backend import main
        except ModuleNotFoundError:
            self.skipTest("FastAPI test dependencies not available")
        url = f"/api/games/{GTA6_TITLE_ID}/saves/import"
        headers = {"Content-Type": "application/octet-stream"}
        raw = _build_synthetic_gta6_save()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(db, "DB_PATH", Path(tmp) / "test.db"),
            patch.object(main, "ADMIN_PIN", "4242"),
            patch.object(main, "create_provider", side_effect=AssertionError("import contacted a provider")),
        ):
            db.init_db()
            with db.db_session(write=True) as conn:
                conn.execute("INSERT INTO profile(uid,uid_hex,username) VALUES(7,'00000007','Test')")
                conn.execute("INSERT INTO games(title_id) VALUES(?)", (GTA6_TITLE_ID,))
            client = TestClient(main.app)
            self.assertEqual(client.post(url, params={"uid": 7}, content=raw, headers=headers).status_code, 401)
            headers["X-Admin-Pin"] = "4242"
            self.assertEqual(client.post(url, params={"uid": 99}, content=raw, headers=headers).status_code, 404)
            result = client.post(url, params={"uid": 7}, content=raw, headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json(), {"slots_found": 1, "slots_updated": 1})
            invalid = client.post(url, params={"uid": 7}, content=b"invalid", headers=headers)
            self.assertEqual(invalid.status_code, 422)
            with db.db_session() as conn:
                self.assertEqual(conn.execute("SELECT uid, slot_name FROM user_game_saves").fetchone()[:], (7, "SARC0003"))

    def test_aes256_fips197_vector(self):
        # FIPS-197 Appendix C.3 AES-256 test vector
        key = bytes(range(32))
        pt = bytes.fromhex("00112233445566778899aabbccddeeff")
        want = bytes.fromhex("8ea2b7ca516745bfeafc49904b496089")
        self.assertEqual(_encrypt_block(pt, _expand_key(key)), want)

    def test_hashdb_loads_rich_tables(self):
        db = get_default_hashdb()
        st = db.stats()
        self.assertGreater(st["items"], 900)
        self.assertGreater(st["vehicles"], 200)
        self.assertGreater(st["collectibles"], 500)
        self.assertGreater(st["missions"], 50)
        self.assertGreater(st["gang_operations"], 30)
        self.assertGreater(len(db.vehicle_page_totals), 8)
        self.assertEqual(db.label("items", joaat_hex("weaponspec_pistol_polymer_default")), "Klose K17")

    def test_synthetic_save_roundtrip_and_extractor(self):
        raw = _build_synthetic_gta6_save()
        dec = decode(raw)
        self.assertTrue(dec.ok)
        self.assertEqual(dec.header.title, "Test Mission")
        self.assertAlmostEqual(dec.header.extra["percent"], 32.67, places=2)

        summary = extract_gta6_save_summary(dec)
        self.assertTrue(summary["valid"])
        self.assertGreaterEqual(summary["schema_ver"], 3)
        self.assertEqual(summary["game_clock"]["year"], 2019)
        self.assertEqual(summary["characters"]["jason"]["money"], 4500)
        self.assertEqual(summary["characters"]["relationship"]["score"], 69)
        self.assertEqual(summary["career"]["kills"], 12)
        discovered_weps = [w for w in summary["weapons"] if w["discovered"]]
        undiscovered_weps = [w for w in summary["weapons"] if not w["discovered"]]
        self.assertEqual(len(discovered_weps), 1)
        self.assertGreater(len(undiscovered_weps), 30)
        self.assertEqual(discovered_weps[0]["name"], "Klose K17")
        self.assertEqual(discovered_weps[0]["kills"], 7)
        self.assertGreater(discovered_weps[0]["specs"].get("clip_size", 0), 0)
        self.assertGreater(len(summary["vehicles"]["items"]), 200)
        self.assertGreater(summary["animals"]["catalog_total"], 200)
        self.assertEqual(summary["collectibles"]["categories"], [])
        self.assertGreater(len(summary["gang_operations"]), 30)
        self.assertEqual(len(summary["bank_ledger"]), 1)
        self.assertEqual(summary["bank_ledger"][0]["delta"], 1500)

    def test_only_discovered_named_kits_and_matched_collectibles_are_counted(self):
        decoded = decode(_build_synthetic_gta6_save())
        doc = decoded.json
        unknown_collectible = "f151be10"
        magazine = "4b05caad"
        coin = "7bdb3000"
        other_coin = "6ea9959d"
        doc["CodeSaveBlocks"].extend([
            {"$0x7a47cb05": {"$0xdbf71c51": {"DiscoverableMemoryData": [{
                "DiscoverableType": 5,
                "NameHashes": {"$data": ["0cb1ac53", "d6587a06"]},
                "Flags": {"$data": [1, 0]},
            }]}}},
            {"$0x7a47cb05": {"$0xe4fcc5fa": {
                "UniqueCollectibles": {
                    "keys": {"$data": [magazine, unknown_collectible, coin]},
                    "stateFlags": {"$data": [5, 5, 0]},
                },
                "InfiniteCollectibles": {
                    "keys": {"$data": [coin, other_coin]},
                    "foundCounts": {"$data": [3, 0]},
                },
            }}},
        ])
        stats = doc["CodeSaveBlocks"][2]["$0x7a47cb05"]["$0x0635cbd9"]
        stat_key = lambda name: f"$0x{joaat_hex(name)}"
        stats[stat_key("UniqueBaseIds")]["$data"].append(int(joaat_hex("numcollected"), 16))
        stats[stat_key("UniqueItemIds")]["$data"].append(int(joaat_hex("collectiblecards"), 16))
        bucket = stats[stat_key("IntData")]
        for key, value in (("baseIds", 2), ("itemIds", 2), ("scopes", 0), ("DataValues", 7)):
            bucket[stat_key(key)]["$data"].append(value)

        summary = extract_gta6_save_summary(replace(decoded, body=json.dumps(doc).encode()))
        variants = summary["weapon_variants"]
        self.assertEqual(len(variants), 16)
        self.assertEqual([item["name"] for item in variants if item["discovered"]], ["Kingfishers W-22"])
        categories = {item["category"]: item for item in summary["collectibles"]["categories"]}
        self.assertEqual(set(categories), {"magazines", "gold doubloons", "collectible cards"})
        self.assertEqual(summary["collectibles"]["total_count"], 3)
        self.assertEqual(summary["collectibles"]["raw_total_count"], 4)
        self.assertEqual(categories["gold doubloons"]["total"], 2)
        self.assertEqual(categories["gold doubloons"]["found"], 1)
        self.assertEqual([item["found"] for item in categories["gold doubloons"]["items"]], [True, False])
        self.assertEqual(categories["collectible cards"], {"category": "collectible cards", "found": 7, "total": None})

    def test_pkcs7_and_lz4_helpers(self):
        self.assertEqual(pkcs7_unpad(b"abc\x01"), b"abc")
        self.assertIsNone(pkcs7_unpad(b"abc\x00"))
        self.assertEqual(lz4_block_decompress(_lz4_literal_only_block(b"hello gta6")), b"hello gta6")


if __name__ == "__main__":
    unittest.main()
