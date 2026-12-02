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


def _build_trp_v3(entries: list[tuple[str, bytes, int]]) -> bytes:
    header_size = 0x60
    table_size = len(entries) * 64
    buf = bytearray(header_size + table_size)
    for i, (name, payload, flags) in enumerate(entries):
        entry_off = header_size + i * 64
        raw_name = name.encode("ascii")[:31]
        buf[entry_off : entry_off + len(raw_name)] = raw_name
        data_off = len(buf)
        struct.pack_into(">QQI", buf, entry_off + 32, data_off, len(payload), flags)
        buf.extend(payload)
    struct.pack_into(">IIQII", buf, 0, 0xDCA24D00, 3, len(buf), len(entries), 64)
    return bytes(buf)


def _encrypt_esfm(trophy_key_hex: str, np_comm_id: str, xml: bytes) -> bytes:
    """Build a PS4 ESFM blob the way Sony does: iv || AES-128-CBC(per-title key)."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = bytes.fromhex(trophy_key_hex)
    padded_id = np_comm_id.encode("ascii").ljust(16, b"\x00")[:16]
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    title_key = enc.update(padded_id) + enc.finalize()
    pad = 16 - (len(xml) % 16)
    body = xml + bytes([pad]) * pad
    iv = hashlib.sha256(padded_id).digest()[:16]
    enc2 = Cipher(algorithms.AES(title_key), modes.CBC(iv)).encryptor()
    return iv + enc2.update(body) + enc2.finalize()


class Ps4TrophyParserTests(unittest.TestCase):
    def test_trp_v3_icon_extraction_encrypted_skip_and_sfm_parse(self) -> None:
        from backend.parsers.trp import extract_trp_assets_and_metadata, peek_trp_np_comm_id

        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trp_enc = root / "enc.trp"
            trp_enc.write_bytes(
                _build_trp_v3(
                    [
                        ("TROPCONF.ESFM", b"encrypted", 3),
                        ("TROP_01.ESFM", b"encrypted", 3),
                        ("ICON0.PNG", fake_png, 0),
                        ("GR001.PNG", fake_png, 0),
                        ("TROP000.PNG", fake_png, 0),
                        ("TROP001.PNG", fake_png, 0),
                    ]
                )
            )
            out1 = root / "assets1" / "NPWR09071_00"
            res1 = extract_trp_assets_and_metadata(trp_enc, "NPWR09071_00", out1, preferred_lang="zh-Hans")
            self.assertFalse(res1["has_metadata"])
            self.assertEqual(res1["icon_path"], "trophies/NPWR09071_00/icon0.png")
            self.assertTrue((out1 / "icon0.png").is_file())
            self.assertEqual(res1["group_icon_map"]["0001"], "trophies/NPWR09071_00/gr0001.png")
            self.assertEqual(res1["icon_map"][0], "trophies/NPWR09071_00/trop0000.png")
            self.assertEqual(res1["icon_map"][1], "trophies/NPWR09071_00/trop0001.png")

            tropconf_sfm = (
                b'<?xml version="1.0" encoding="utf-8"?>'
                b"<trophyconf><npcommid>NPWR09071_00</npcommid><title-name>Base Game</title-name>"
                b'<group id="001"><name>DLC Pack</name></group>'
                b'<trophy id="0" ttype="P" hidden="no" gid="000"><name>Plat</name><detail>All</detail></trophy>'
                b'<trophy id="1" ttype="B" hidden="yes" gid="001"><name>Hidden</name><detail>Sec</detail></trophy>'
                b"</trophyconf>"
            )
            trop_11_sfm = (
                '<?xml version="1.0" encoding="utf-8"?>'
                "<trophyconf><title-name>重力异想世界2</title-name>"
                '<trophy id="1"><name>隐藏铜杯</name><detail>中文描述</detail></trophy>'
                "</trophyconf>"
            ).encode("utf-8")
            trp_sfm = root / "sfm.trp"
            trp_sfm.write_bytes(
                _build_trp_v3(
                    [
                        ("TROPCONF.SFM", tropconf_sfm, 0),
                        ("TROP_11.SFM", trop_11_sfm, 0),
                        ("ICON0.PNG", fake_png, 0),
                        ("TROP001.PNG", fake_png, 0),
                    ]
                )
            )
            self.assertEqual(peek_trp_np_comm_id(trp_sfm), "NPWR09071_00")
            out2 = root / "assets2" / "NPWR09071_00"
            res2 = extract_trp_assets_and_metadata(trp_sfm, "NPWR09071_00", out2, preferred_lang="zh-Hans")
            self.assertTrue(res2["has_metadata"])
            self.assertEqual(res2["name"], "重力异想世界2")
            self.assertEqual([g["id"] for g in res2["groups"]], ["0000", "0001"])
            self.assertEqual(res2["trophies"][0]["grade"], "platinum")
            self.assertEqual(res2["trophies"][1]["grade"], "bronze")
            self.assertTrue(res2["trophies"][1]["hidden"])
            self.assertEqual(res2["trophies"][1]["group_id"], "0001")
            self.assertEqual(res2["trophies"][1]["name"], "隐藏铜杯")
            self.assertEqual(res2["trophies"][1]["detail"], "中文描述")
            self.assertEqual(res2["trophies"][1]["icon_path"], "trophies/NPWR09071_00/trop0001.png")

            bad_trp = bytearray(trp_enc.read_bytes())
            struct.pack_into(">Q", bad_trp, 0x60 + 32, 0x7FFFFFFF)
            bad_path = root / "bad.trp"
            bad_path.write_bytes(bytes(bad_trp))
            with self.assertRaises(ValueError):
                extract_trp_assets_and_metadata(bad_path, "NPWR09071_00", out2)

    def test_ps4_trptitle_v1_states(self) -> None:
        from backend.parsers.ps4_trophy import looks_like_trptitle_v1, parse_ps4_trptitle_v1

        dat = bytearray(0x50 + 2 * 0x60)
        struct.pack_into(">III", dat, 0, 0x8D1F8D08, 0x10000, 1)
        struct.pack_into(">IIIIQ", dat, 0x30, 0x800, 0x50, 1, 2, 0x50)
        earned_unix = 1_750_000_123
        ticks = (earned_unix + 62135596800) * 1_000_000
        struct.pack_into(">I", dat, 0x50, 0x800)
        struct.pack_into(">II", dat, 0x50 + 0x10, 7, 0x1)
        struct.pack_into(">QQ", dat, 0x50 + 0x20, ticks, ticks)
        struct.pack_into(">I", dat, 0xB0, 0x800)
        struct.pack_into(">II", dat, 0xB0 + 0x10, 8, 0x0)
        states = parse_ps4_trptitle_v1(bytes(dat))
        self.assertTrue(looks_like_trptitle_v1(bytes(dat)))
        self.assertEqual([s.trophy_id for s in states], [7, 8])
        self.assertTrue(states[0].earned)
        self.assertEqual(states[0].earned_at, earned_unix)
        self.assertFalse(states[1].earned)
        self.assertEqual(states[1].earned_at, 0)

        with self.assertRaises(ValueError):
            parse_ps4_trptitle_v1(b"BAD!" + bytes(dat[4:]))
        truncated = bytearray(dat)
        struct.pack_into(">Q", truncated, 0x30 + 16, len(truncated) + 4096)
        with self.assertRaises(ValueError):
            parse_ps4_trptitle_v1(bytes(truncated))
        self.assertFalse(looks_like_trptitle_v1(b"nope"))

    def test_esfm_key_derivation_and_decryption(self) -> None:
        from backend.parsers.esfm import (
            EsfmKeyError,
            decrypt_esfm,
            derive_title_key,
            parse_trophy_key,
        )

        self.assertIsNone(parse_trophy_key(""))
        self.assertIsNone(parse_trophy_key(None))
        self.assertEqual(parse_trophy_key("00112233445566778899aabbccddeeff"), bytes.fromhex("00112233445566778899aabbccddeeff"))
        self.assertEqual(
            parse_trophy_key("0x00112233-4455-6677-8899AABBCCDDEEFF"),
            bytes.fromhex("00112233445566778899aabbccddeeff"),
        )
        for bad in ("abcd", "zz" * 16, "00" * 15):
            with self.assertRaises(EsfmKeyError):
                parse_trophy_key(bad)

        # Known answer taken from the console: release trophy key -> NPWR09071_00 title key.
        self.assertEqual(
            derive_title_key(bytes.fromhex("21F41A6BAD8A1D3ECA7AD586C101B7A9"), "NPWR09071_00").hex(),
            "5778da04775554f28134bb55652b9091",
        )

        xml = (
            '<trophyconf version="1.1" platform="ps4">'
            "<npcommid>NPWR09071_00</npcommid><title-name>Fixture</title-name>"
            '<trophy id="000" hidden="no" ttype="P" pid="-1"><name>Plat</name><detail>All</detail></trophy>'
            "</trophyconf>"
        ).encode()
        blob = _encrypt_esfm("21F41A6BAD8A1D3ECA7AD586C101B7A9", "NPWR09071_00", xml)
        self.assertEqual(decrypt_esfm(bytes.fromhex("21F41A6BAD8A1D3ECA7AD586C101B7A9"), "NPWR09071_00", blob), xml)
        self.assertIsNone(decrypt_esfm(bytes(range(16)), "NPWR09071_00", blob))
        self.assertIsNone(decrypt_esfm(bytes.fromhex("21F41A6BAD8A1D3ECA7AD586C101B7A9"), "NPWR09071_00", b"short"))
        self.assertIsNone(
            decrypt_esfm(bytes.fromhex("21F41A6BAD8A1D3ECA7AD586C101B7A9"), "NPWR09071_00", b"\x00" * 48)
        )

    def test_trp_esfm_metadata_needs_key_and_extracts_names(self) -> None:
        from backend.parsers.trp import extract_trp_assets_and_metadata

        key_hex = "21F41A6BAD8A1D3ECA7AD586C101B7A9"
        key = bytes.fromhex(key_hex)
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
        conf = (
            '<trophyconf version="1.1" platform="ps4">'
            "<npcommid>NPWR09071_00</npcommid>"
            '<group id="001"/>'
            '<trophy id="000" hidden="no" ttype="P" pid="-1"/>'
            '<trophy id="001" hidden="yes" ttype="B" pid="000"/>'
            '<trophy id="002" hidden="no" ttype="S" pid="-1" gid="001"/>'
            "</trophyconf>"
        ).encode()
        meta = (
            '<trophyconf version="1.1" platform="ps4">'
            "<title-name>重力异想世界2</title-name>"
            '<group id="001"><name>瑞雯的选择</name></group>'
            '<trophy id="000" hidden="no" ttype="P" pid="-1"><name>终极操控使</name><detail>收集全部奖杯</detail></trophy>'
            '<trophy id="001" hidden="yes" ttype="B" pid="000"><name>凯特升起</name><detail>返回班加</detail></trophy>'
            '<trophy id="002" hidden="no" ttype="S" pid="-1" gid="001"><name>DLC 银杯</name><detail>完成番外</detail></trophy>'
            "</trophyconf>"
        ).encode()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            trp = root / "ps4.trp"
            trp.write_bytes(
                _build_trp_v3(
                    [
                        ("TROPCONF.ESFM", _encrypt_esfm(key_hex, "NPWR09071_00", conf), 3),
                        ("TROP_11.ESFM", _encrypt_esfm(key_hex, "NPWR09071_00", meta), 3),
                        ("ICON0.PNG", fake_png, 0),
                        ("GR001.PNG", fake_png, 0),
                        ("TROP000.PNG", fake_png, 0),
                        ("TROP001.PNG", fake_png, 0),
                        ("TROP002.PNG", fake_png, 0),
                    ]
                )
            )

            locked = extract_trp_assets_and_metadata(trp, "NPWR09071_00", root / "a1", preferred_lang="zh-Hans")
            self.assertFalse(locked["has_metadata"])
            self.assertTrue(locked["metadata_locked"])
            self.assertEqual(locked["icon_path"], "trophies/NPWR09071_00/icon0.png")

            out = extract_trp_assets_and_metadata(
                trp, "NPWR09071_00", root / "a2", preferred_lang="zh-Hans", trophy_key=key
            )
            self.assertTrue(out["has_metadata"])
            self.assertFalse(out["metadata_locked"])
            self.assertEqual(out["name"], "重力异想世界2")
            self.assertEqual([g["id"] for g in out["groups"]], ["0000", "0001"])
            self.assertEqual(out["groups"][1]["name"], "瑞雯的选择")
            self.assertEqual(len(out["trophies"]), 3)
            self.assertEqual(out["trophies"][0]["grade"], "platinum")
            self.assertEqual(out["trophies"][1]["name"], "凯特升起")
            self.assertTrue(out["trophies"][1]["hidden"])
            self.assertEqual(out["trophies"][2]["group_id"], "0001")
            self.assertEqual(out["trophies"][2]["icon_path"], "trophies/NPWR09071_00/trop0002.png")
            self.assertTrue((root / "a2" / "gr0001.png").is_file())
