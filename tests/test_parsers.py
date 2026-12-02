"""Unit tests for PlayVault Sony binary & SQLite parsers and trophy level math."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path

from backend.parsers.appdb import parse_appdb, parse_appdb_timestamp, verify_sqlite_integrity
from backend.parsers.npbind import parse_npbind
from backend.parsers.t2pd import parse_trophy_states, trophy_time_to_unix
from backend.parsers.trophy_level import compute_trophy_level, game_progress_pct
from backend.parsers.ucp import parse_ucp_and_extract_icons


class TestParsers(unittest.TestCase):
    def test_trophy_level_and_game_progress(self) -> None:
        lv1 = compute_trophy_level(0, 0, 0, 0)
        self.assertEqual(lv1["level"], 1)
        self.assertEqual(lv1["tier"], "bronze")

        # 4 bronze = 60 pts -> exact Lv.2 at 0%
        lv2 = compute_trophy_level(4, 0, 0, 0)
        self.assertEqual(lv2["level"], 2)
        self.assertEqual(lv2["points"], 60)
        self.assertEqual(lv2["progress_pct"], 0)

        # 99 * 60 = 5940 pts -> Lv.100
        lv100 = compute_trophy_level(5940 // 15, 0, 0, 0)
        self.assertEqual(lv100["level"], 100)

        pct = game_progress_pct(
            [
                {"grade": "platinum", "earned": False},
                {"grade": "gold", "earned": False},    # 90
                {"grade": "silver", "earned": True},   # 30
                {"grade": "bronze", "earned": True},   # 15
            ]
        )
        # (30 + 15) / (90 + 30 + 15) = 45 / 135 = 33%
        self.assertEqual(pct, 33)

    def test_npbind_parser(self) -> None:
        buf = bytearray(0xA0)
        struct.pack_into(">I", buf, 0, 0xD294A018)
        struct.pack_into(">HH", buf, 0x80, 0x0010, 16)
        buf[0x84 : 0x84 + 12] = b"NPWR21085_00"
        self.assertEqual(parse_npbind(bytes(buf)), "NPWR21085_00")
        self.assertEqual(parse_npbind(b"BAD!"), "")

    def test_t2pd_parser(self) -> None:
        # Build minimal T2TD stream inside a 1024-byte page wrapped in T2PD
        stream = bytearray(1024)
        stream[0:4] = b"T2TD"
        struct.pack_into(">II", stream, 4, 0x10000, 1)  # version, dir_count=1
        # Directory entry at offset 48: tag=0x800, payload=0x30 (stride=0x40), ver=1, repeat=2, offset=96
        struct.pack_into(">IIIIQ", stream, 48, 0x800, 0x30, 1, 2, 96)

        unix_target = 1795265849
        ticks = (unix_target + 62135596800) * 1_000_000
        self.assertEqual(trophy_time_to_unix(ticks), unix_target)

        # Record 0: earned
        r0 = 96
        struct.pack_into(">I", stream, r0, 0x800)
        struct.pack_into(">II", stream, r0 + 0x10, 3, 0x11)
        struct.pack_into(">Q", stream, r0 + 0x20, ticks)
        struct.pack_into(">Q", stream, r0 + 0x30, ticks)

        # Record 1: locked
        r1 = r0 + 0x40
        struct.pack_into(">I", stream, r1, 0x800)
        struct.pack_into(">II", stream, r1 + 0x10, 4, 0x00)

        digest = hashlib.sha256(stream).digest()
        header = bytearray(64)
        header[0:4] = b"T2PD"
        struct.pack_into(">I", header, 4, 0x10000)
        struct.pack_into(">Q", header, 8, 1056)
        struct.pack_into(">Q", header, 32, 1)

        states = parse_trophy_states(bytes(header) + bytes(stream) + digest)
        self.assertEqual(len(states), 2)
        self.assertTrue(states[0].earned)
        self.assertEqual(states[0].trophy_id, 3)
        self.assertEqual(states[0].earned_at, unix_target)
        self.assertFalse(states[1].earned)
        self.assertEqual(states[1].trophy_id, 4)

    def test_ucp_parser_and_icon_extract(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            files = {
                "tropconf.json": json.dumps(
                    {
                        "defaultLanguage": "en-US",
                        "trophies": [
                            {"id": "0", "grade": "P", "hidden": False},
                            {"id": "1", "grade": "B", "hidden": True},
                        ],
                    }
                ).encode(),
                "tropmeta_zh-Hans.json": json.dumps(
                    {
                        "metadata": {
                            "titleMetadata": {"name": "测试游戏"},
                            "trophyMetadata": [
                                {"id": "0", "name": "白金", "detail": "全收集"},
                                {"id": "1", "name": "秘密", "detail": "完成章节"},
                            ],
                        }
                    }
                ).encode(),
                "icon0_zh-Hans.png": b"\x89PNG\r\n\x1a\nSET",
                "trop0000.png": b"\x89PNG\r\n\x1a\nT0",
                "trop0001.png": b"\x89PNG\r\n\x1a\nT1",
            }
            count = len(files)
            table_off = 0x60
            data_off = table_off + count * 64
            header = bytearray(table_off)
            header[0:4] = struct.pack(">I", 0xB228C60A)
            struct.pack_into(">II", header, 0x10, count, 64)

            table = bytearray()
            blobs = bytearray()
            cur = data_off
            for name, payload in files.items():
                entry = bytearray(64)
                nb = name.encode("ascii")
                entry[: len(nb)] = nb
                struct.pack_into(">QQ", entry, 32, cur, len(payload))
                table += entry
                blobs += payload
                cur += len(payload)

            ucp_path = tmp / "TROPHY.UCP"
            ucp_path.write_bytes(bytes(header) + bytes(table) + bytes(blobs))
            out_dir = tmp / "assets" / "trophies" / "NPWR12345_00"
            parsed = parse_ucp_and_extract_icons(ucp_path, "NPWR12345_00", out_dir, "zh-Hans")

            self.assertEqual(parsed["name"], "测试游戏")
            self.assertEqual(parsed["icon_path"], "trophies/NPWR12345_00/icon0.png")
            self.assertEqual(len(parsed["trophies"]), 2)
            self.assertEqual(parsed["trophies"][0]["grade"], "platinum")
            self.assertTrue(parsed["trophies"][1]["hidden"])
            self.assertTrue((out_dir / "icon0.png").is_file())
            self.assertTrue((out_dir / "trop0000.png").is_file())

    def test_appdb_parser(self) -> None:
        self.assertEqual(parse_appdb_timestamp("2026-11-27 13:34:17.812"), 1795786457)
        with tempfile.TemporaryDirectory() as td:
            dbp = Path(td) / "app.db"
            con = sqlite3.connect(dbp)
            con.execute(
                "CREATE TABLE tbl_contentinfo (titleId TEXT, titleName TEXT, is3rdPartyVideoApp INT, categoryType INT, metaDataPath TEXT)"
            )
            con.execute(
                "CREATE TABLE tbl_appbrowse (titleId TEXT, titleName TEXT)"
            )
            con.execute(
                "CREATE TABLE tbl_iconinfo_0290597007 (titleId TEXT, playedTimeOnConsole INT, lastPlayedDateOnConsole TEXT)"
            )
            con.execute(
                "INSERT INTO tbl_contentinfo VALUES ('PPSA38500', 'Grand Theft Auto VI', 0, 0, '/user/appmeta/PPSA38500')"
            )
            con.execute(
                "INSERT INTO tbl_iconinfo_0290597007 VALUES ('PPSA38500', 11686, '2026-11-27 13:34:17.812')"
            )
            con.execute(
                "INSERT INTO tbl_iconinfo_0290597007 VALUES ('NPXS40075', 500, '2026-11-27 13:34:17.812')"
            )
            con.commit()
            con.close()

            rows = parse_appdb(dbp, uid=290597007)
            self.assertIn("PPSA38500", rows)
            self.assertNotIn("NPXS40075", rows)
            self.assertEqual(rows["PPSA38500"]["playtime_seconds"], 11686)
            self.assertEqual(rows["PPSA38500"]["last_played_at"], 1795786457)
            self.assertEqual(parse_appdb(dbp, uid=290597008), {})
            self.assertTrue(verify_sqlite_integrity(dbp))

    def test_appdb_integrity_rejects_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            garbage = tmp / "garbage.db"
            garbage.write_bytes(b"not a sqlite file at all" * 20)
            self.assertFalse(verify_sqlite_integrity(garbage))

            corrupt = tmp / "corrupt.db"
            con = sqlite3.connect(corrupt)
            con.execute("CREATE TABLE t (x TEXT)")
            for i in range(40):
                con.execute("INSERT INTO t VALUES (?)", (f"row-{i}-" + ("x" * 120),))
            con.commit()
            con.close()

            raw = bytearray(corrupt.read_bytes())
            self.assertGreater(len(raw), 4096)
            for idx in range(4096, min(len(raw), 4600)):
                raw[idx] ^= 0xFF
            corrupt.write_bytes(bytes(raw))
            self.assertFalse(verify_sqlite_integrity(corrupt))

    def test_ucp_dlc_groups_and_target_value(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            files = {
                "tropconf.json": json.dumps(
                    {
                        "defaultLanguage": "en-US",
                        "groups": [{"id": "0001"}],
                        "trophies": [
                            {"id": "0", "grade": "P", "hidden": False},
                            {
                                "id": "1",
                                "grade": "G",
                                "hidden": False,
                                "groupId": "0001",
                                "unlockCondition": {"progressive": True, "targetValue": "50"},
                            },
                        ],
                    }
                ).encode(),
                "tropmeta_zh-Hans.json": json.dumps(
                    {
                        "metadata": {
                            "titleMetadata": {"name": "诸神黄昏"},
                            "groupMetadata": [{"id": "0001", "name": "英灵殿 DLC"}],
                            "trophyMetadata": [
                                {"id": "0", "name": "白金", "detail": "主线全收集"},
                                {"id": "1", "name": "勇者", "detail": "击败敌人"},
                            ],
                        }
                    }
                ).encode(),
                "icon0_zh-Hans.png": b"\x89PNG\r\n\x1a\nSET",
                "gr0001_zh-Hans.png": b"\x89PNG\r\n\x1a\nDLC",
                "trop0000.png": b"\x89PNG\r\n\x1a\nT0",
                "trop0001.png": b"\x89PNG\r\n\x1a\nT1",
            }
            count = len(files)
            table_off = 0x60
            data_off = table_off + count * 64
            header = bytearray(table_off)
            header[0:4] = struct.pack(">I", 0xB228C60A)
            struct.pack_into(">II", header, 0x10, count, 64)

            table = bytearray()
            blobs = bytearray()
            cur = data_off
            for name, payload in files.items():
                entry = bytearray(64)
                nb = name.encode("ascii")
                entry[: len(nb)] = nb
                struct.pack_into(">QQ", entry, 32, cur, len(payload))
                table += entry
                blobs += payload
                cur += len(payload)

            ucp_path = tmp / "TROPHY.UCP"
            ucp_path.write_bytes(bytes(header) + bytes(table) + bytes(blobs))
            out_dir = tmp / "assets" / "trophies" / "NPWR22392_00"
            parsed = parse_ucp_and_extract_icons(ucp_path, "NPWR22392_00", out_dir, "zh-Hans")

            self.assertEqual(parsed["ucp_lang"], "zh-Hans")
            self.assertEqual([g["id"] for g in parsed["groups"]], ["0000", "0001"])
            self.assertEqual(parsed["groups"][1]["name"], "英灵殿 DLC")
            self.assertEqual(parsed["groups"][1]["icon_path"], "trophies/NPWR22392_00/gr0001.png")
            self.assertTrue((out_dir / "gr0001.png").is_file())
            self.assertEqual(parsed["trophies"][0]["group_id"], "0000")
            self.assertEqual(parsed["trophies"][1]["group_id"], "0001")
            self.assertEqual(parsed["trophies"][1]["target_value"], "50")


class UdsAndAsavParserTests(unittest.TestCase):
    def test_parse_uds_stats_sha256_verified_and_corrupt_rejected(self) -> None:
        from backend.parsers.uds import parse_uds_stats

        # Build a minimal valid USTD inner stream (2 pages = 2048 bytes)
        stream = bytearray(2048)
        stream[0:4] = b"USTD"
        stream[0x30:0x39] = b"NPWR21085"
        indx_off = 0x100
        sdef_off = indx_off + 16 + 2 * 0x50
        vloc_off = sdef_off + 0x40
        stream[indx_off : indx_off + 4] = b"INDX"
        # Entry 0: stat_id=176 float 32.67 at vloc+0x10
        struct.pack_into(">I", stream, indx_off + 16, 176)
        struct.pack_into(">Q", stream, indx_off + 16 + 0x20, 0x10)
        # Entry 1: stat_id=577 int32 59 at vloc+0x40
        struct.pack_into(">I", stream, indx_off + 16 + 0x50, 577)
        struct.pack_into(">Q", stream, indx_off + 16 + 0x50 + 0x20, 0x40)
        stream[sdef_off : sdef_off + 4] = b"SDEF"
        stream[vloc_off : vloc_off + 4] = b"VLOC"
        # VLOC entry 0 (float 32.67)
        v0 = vloc_off + 0x10
        stream[v0] = ord("f")
        struct.pack_into(">I", stream, v0 + 4, 4)
        struct.pack_into(">f", stream, v0 + 8, 32.67)
        struct.pack_into(">Q", stream, v0 + 0x20, (1795966102 + 62135596800) * 1_000_000)
        # VLOC entry 1 (int32 59)
        v1 = vloc_off + 0x40
        stream[v1] = ord("i")
        struct.pack_into(">I", stream, v1 + 4, 4)
        struct.pack_into(">i", stream, v1 + 8, 59)
        struct.pack_into(">Q", stream, v1 + 0x20, (1795966102 + 62135596800) * 1_000_000)

        header = bytearray(64)
        header[0:4] = b"USPD"
        struct.pack_into(">I", header, 4, 0x10000)
        struct.pack_into(">Q", header, 8, 1056)
        struct.pack_into(">Q", header, 32, 2)
        paged = bytearray(header)
        for p in range(2):
            chunk = bytes(stream[p * 1024 : (p + 1) * 1024])
            paged.extend(chunk)
            paged.extend(hashlib.sha256(chunk).digest())

        parsed = parse_uds_stats(bytes(paged))
        self.assertEqual(parsed["np_comm_id"], "NPWR21085")
        self.assertAlmostEqual(parsed["stats"][176]["value"], 32.67, places=2)
        self.assertEqual(parsed["stats"][577]["value"], 59)
        self.assertEqual(parsed["stats"][577]["updated_at"], 1795966102)

        bad = bytearray(paged)
        bad[80] ^= 0xFF
        with self.assertRaises(ValueError):
            parse_uds_stats(bytes(bad))

    def test_parse_asav_header_and_zip(self) -> None:
        import io
        import zipfile
        from backend.parsers.asav import parse_asav_header, parse_asav_zip

        hdr = bytearray(0x180)
        hdr[0:4] = b"ASAV"
        struct.pack_into("<7IQ", hdr, 4, 1, 1, 3, 0x180, 0x170, 0x61186, 0x149D40, 1795965980)
        title_bytes = "稳操“邓”券".encode("utf-16le")
        hdr[0x28 : 0x28 + len(title_bytes)] = title_bytes
        hdr[0x128 : 0x130] = b"SARC0002"
        struct.pack_into("<fI", hdr, 0x158, 32.67, 2)
        struct.pack_into("<IIQ", hdr, 0x160, 0xC63ABF8B, 0, 0x611B0)

        parsed = parse_asav_header(bytes(hdr), "PPSA38500/sdimg_SAVEDATASARC0002/SARC0002")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["title"], "稳操“邓”券")
        self.assertEqual(parsed["slot_name"], "SARC0002")
        self.assertAlmostEqual(parsed["completion_pct"], 32.67, places=2)
        self.assertFalse(parsed["is_autosave"])

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("PPSA38500/sdimg_SAVEDATASARC0002/SARC0002", bytes(hdr))
            zf.writestr("../evil/SARC0000", bytes(hdr))
        slots = parse_asav_zip(buf.getvalue())
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0]["slot_name"], "SARC0002")


if __name__ == "__main__":
    unittest.main()
