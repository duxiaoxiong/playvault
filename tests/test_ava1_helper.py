"""Tests for AVA1 helper status classification, web pairing flow, secret safety, FTP compat, and read-only reads."""

from __future__ import annotations

import hashlib
import io
import json
import os
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend import ava1_status as ava1_mod
from backend import db as db_mod
from backend import ps4_trophy_setup as setup_mod
from backend import sync as sync_mod
from backend.parsers.t2pd import parse_trophy_states
from backend.providers.factory import get_connection_config

try:
    from PIL import Image
    from backend import media as media_mod
    from fastapi.testclient import TestClient
    import backend.main as main_mod

    HAS_FULL_STACK = True
except Exception:
    HAS_FULL_STACK = False


_DEBUG_PROBE = Path(__file__).resolve().parent.parent / "tools" / "ava1-probe" / "target" / "debug" / "playvault-ava1-probe"


def _make_fake_probe_script(script_path: Path, body: str) -> str:
    script_path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    os.chmod(script_path, 0o755)
    return str(script_path)


def _build_minimal_t2pd_bytes(trophy_id: int = 5, earned_unix: int = 1_750_000_123) -> bytes:
    """Build a valid Sony T2PD/T2TD TRPTITLE.DAT fixture with one earned trophy record."""
    stream = bytearray(1024)
    stream[0:4] = b"T2TD"
    struct.pack_into(">II", stream, 4, 0x10000, 1)
    struct.pack_into(">IIIIQ", stream, 48, 0x800, 0x30, 1, 1, 96)
    ticks = (earned_unix + 62135596800) * 1_000_000
    struct.pack_into(">I", stream, 96, 0x800)
    struct.pack_into(">II", stream, 96 + 0x10, trophy_id, 0x11)
    struct.pack_into(">Q", stream, 96 + 0x20, ticks)
    struct.pack_into(">Q", stream, 96 + 0x30, ticks)
    digest = hashlib.sha256(stream).digest()
    header = bytearray(64)
    header[0:4] = b"T2PD"
    struct.pack_into(">I", header, 4, 0x10000)
    struct.pack_into(">Q", header, 8, 1056)
    struct.pack_into(">Q", header, 32, 1)
    return bytes(header) + bytes(stream) + digest


class TestAva1StatusAndPairing(unittest.TestCase):
    def test_status_distinguishes_all_helper_states(self) -> None:
        cases = [
            ("unreachable", "connection_refused", "PS5 helper is not listening"),
            ("unreachable", "timeout", "timed out waiting for PS5 helper"),
            ("pairing_required", "pairing_closed", "console pairing is closed"),
            ("identity_mismatch", "wrong_peer", "a different console identity answered"),
            ("protocol_incompatible", "version_mismatch", "no AVA1 protocol version in common"),
        ]
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ava1_dir = tmp / "ava1"
            ava1_dir.mkdir(parents=True)
            (ava1_dir / "playvault-identity").write_bytes(b"\x11" * 32)
            (ava1_dir / "playvault-peers").write_text("00" * 32 + " 100 PS5\n", encoding="utf-8")

            with patch.object(ava1_mod, "DATA_DIR", tmp):
                # Missing peers -> not_paired
                (ava1_dir / "playvault-peers").unlink()
                st_np = ava1_mod.read_helper_status("192.0.2.10", port=9120)
                self.assertEqual(st_np["state"], "not_paired")

                # Missing identity while peers exists -> identity_mismatch
                (ava1_dir / "playvault-peers").write_text("00" * 32 + " 100 PS5\n", encoding="utf-8")
                (ava1_dir / "playvault-identity").unlink()
                st_im = ava1_mod.read_helper_status("192.0.2.10", port=9120)
                self.assertEqual(st_im["state"], "identity_mismatch")
                self.assertEqual(st_im["reason"], "identity_missing")

                # Restore identity for subprocess error classification tests
                (ava1_dir / "playvault-identity").write_bytes(b"\x11" * 32)
                for expected_state, expected_reason, detail in cases:
                    with self.subTest(state=expected_state, reason=expected_reason):
                        fake_out = json.dumps(
                            {"error": {"state": expected_state, "reason": expected_reason, "detail": detail}}
                        ).encode("utf-8")
                        fake_proc = subprocess.CompletedProcess(
                            args=["probe"], returncode=1, stdout=fake_out, stderr=b""
                        )
                        with patch.object(ava1_mod.subprocess, "run", return_value=fake_proc):
                            res = ava1_mod.read_helper_status("192.0.2.10", port=9120)
                        self.assertEqual(res["state"], expected_state)
                        self.assertEqual(res["reason"], expected_reason)

                # Reachable status preserves helper version, firmware, activity & focus
                ok_out = json.dumps(
                    {
                        "node": {"helper_version": "12.6.21", "firmware": "11.60", "instance_id": 7},
                        "activity": {"state": "unknown"},
                        "focus": {"state": "game", "title_id": "PPSA38500"},
                        "client_fingerprint": "aaaa:bbbb:cccc:dddd",
                        "peer_fingerprint": "1111:2222:3333:4444",
                    }
                ).encode("utf-8")
                with patch.object(
                    ava1_mod.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(["probe"], 0, ok_out, b""),
                ):
                    res = ava1_mod.read_helper_status("192.0.2.10", port=9120)
                self.assertEqual(res["state"], "reachable")
                self.assertEqual(res["version"], "12.6.21")
                self.assertEqual(res["activity"], {"state": "unknown"})
                self.assertEqual(res["focus"], {"state": "game", "title_id": "PPSA38500"})

                # Disabled when port is 0
                self.assertIsNone(ava1_mod.read_helper_status("192.0.2.10", port=0))

    def test_live_stdin_pairing_flow_never_leaks_code_and_forget_keeps_identity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ava1_dir = tmp / "ava1"
            ava1_dir.mkdir(parents=True)
            secret_bytes = b"\xab" * 32
            (ava1_dir / "playvault-identity").write_bytes(secret_bytes)

            probe_script = _make_fake_probe_script(
                tmp / "fake_probe.py",
                """
import hashlib
import json, sys, pathlib
args = sys.argv[1:]
action = args[0]
if action == "identity":
    state = pathlib.Path(args[1])
    paired = (state / "playvault-peers").is_file()
    print(json.dumps({
        "has_identity": (state / "playvault-identity").is_file(),
        "paired": paired,
        "client_fingerprint": "1111:2222:3333:4444",
        "peer_fingerprint": "aaaa:bbbb:cccc:dddd" if paired else None,
        "peer_name": "PS5" if paired else None,
    }))
    sys.exit(0)
if action == "pair":
    state = pathlib.Path(args[2])
    print(json.dumps({"event": "awaiting_code", "client_fingerprint": "1111:2222:3333:4444"}), flush=True)
    code = sys.stdin.readline().strip()
    if code == "654321":
        (state / "playvault-peers").write_text("aa" * 32 + " 100 PS5\\n", encoding="utf-8")
        print(json.dumps({
            "event": "paired",
            "paired": True,
            "client_fingerprint": "1111:2222:3333:4444",
            "peer_fingerprint": "aaaa:bbbb:cccc:dddd",
        }), flush=True)
        sys.exit(0)
    print(json.dumps({
        "error": {
            "state": "pairing_required",
            "reason": "pairing_code_rejected",
            "detail": "console rejected the pairing code",
        }
    }), flush=True)
    sys.exit(1)
""",
            )

            with patch.object(ava1_mod, "DATA_DIR", tmp), patch.object(ava1_mod, "PROBE_BIN", probe_script):
                # Wrong code rejected and never echoed
                s1 = ava1_mod.start_pairing("192.0.2.10", 9120)
                self.assertEqual(s1["state"], "awaiting_code")
                bad = ava1_mod.confirm_pairing(s1["session_id"], "111222")
                self.assertEqual(bad["state"], "pairing_required")
                self.assertEqual(bad["reason"], "pairing_code_rejected")
                self.assertNotIn("111222", json.dumps(bad))

                # Invalid non-6-digit code rejected locally and never echoed
                s2 = ava1_mod.start_pairing("192.0.2.10", 9120)
                inv = ava1_mod.confirm_pairing(s2["session_id"], "99999")
                self.assertEqual(inv["state"], "invalid_input")
                self.assertNotIn("99999", json.dumps(inv))

                # Valid 6-digit code completes pairing and pins peer
                ok = ava1_mod.confirm_pairing(s2["session_id"], "654321")
                self.assertEqual(ok["state"], "paired")
                self.assertTrue(ok["paired"])
                self.assertNotIn("654321", json.dumps(ok))
                self.assertNotIn(secret_bytes.hex(), json.dumps(ok))
                self.assertTrue((ava1_dir / "playvault-peers").is_file())

                # Forget clears playvault-peers ONLY, preserving playvault-identity
                forgot = ava1_mod.forget_paired_console()
                self.assertTrue(forgot["ok"])
                self.assertTrue(forgot["removed"])
                self.assertFalse((ava1_dir / "playvault-peers").exists())
                self.assertEqual((ava1_dir / "playvault-identity").read_bytes(), secret_bytes)

    def test_real_probe_binary_distinguishes_refused_and_protocol_incompatible(self) -> None:
        if not _DEBUG_PROBE.is_file():
            self.skipTest("debug playvault-ava1-probe binary not built")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # Closed port
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                closed_port = s.getsockname()[1]

            # Non-AVA1 TCP server
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(2)
            bogus_port = srv.getsockname()[1]

            def _serve_once() -> None:
                try:
                    c, _ = srv.accept()
                    c.sendall(b"220 Plain FTP not AVA1\r\n")
                    c.close()
                except OSError:
                    pass

            th = threading.Thread(target=_serve_once, daemon=True)
            th.start()
            try:
                with patch.object(ava1_mod, "DATA_DIR", tmp), patch.object(ava1_mod, "PROBE_BIN", str(_DEBUG_PROBE)):
                    res_refused = ava1_mod.check_helper("127.0.0.1", closed_port)
                    self.assertEqual(res_refused["state"], "unreachable")
                    self.assertEqual(res_refused["reason"], "connection_refused")

                    res_proto = ava1_mod.check_helper("127.0.0.1", bogus_port)
                    self.assertEqual(res_proto["state"], "protocol_incompatible")
            finally:
                srv.close()
                th.join(timeout=1.0)

    def test_readonly_helper_fs_parses_trophy_and_screenshot_bytes(self) -> None:
        t2pd_raw = _build_minimal_t2pd_bytes(trophy_id=5, earned_unix=1_750_000_123)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            shot_src = tmp / "src.png"
            if HAS_FULL_STACK:
                Image.new("RGB", (64, 36), (10, 90, 210)).save(shot_src)
                shot_raw = shot_src.read_bytes()
            else:
                shot_raw = b"\x89PNG\r\n\x1a\nMOCK"

            def _fake_run(cmd, **kwargs):
                action = cmd[1]
                path = cmd[4]
                if action == "fs-list":
                    out = json.dumps(
                        {"path": path, "entries": [{"name": "TRPTITLE.DAT", "kind": "file", "size": len(t2pd_raw), "mtime": 100}]}
                    ).encode("utf-8")
                    return subprocess.CompletedProcess(cmd, 0, out, b"")
                if action == "fs-read" and path.endswith("TRPTITLE.DAT"):
                    return subprocess.CompletedProcess(cmd, 0, t2pd_raw, b"")
                if action == "fs-read" and path.endswith("shot1.png"):
                    return subprocess.CompletedProcess(cmd, 0, shot_raw, b"")
                return subprocess.CompletedProcess(cmd, 1, b"", b'{"error":{"state":"fs_error","reason":"path_error","detail":"missing"}}')

            with patch.object(ava1_mod, "DATA_DIR", tmp), patch.object(ava1_mod.subprocess, "run", side_effect=_fake_run):
                listed = ava1_mod.read_helper_fs_list("192.0.2.10", 9120, "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00")
                self.assertTrue(listed["ok"])
                self.assertEqual(listed["entries"][0]["name"], "TRPTITLE.DAT")

                raw_dat = ava1_mod.read_helper_fs_bytes(
                    "192.0.2.10", 9120, "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00/TRPTITLE.DAT"
                )
                states = parse_trophy_states(raw_dat)
                self.assertEqual(len(states), 1)
                self.assertEqual(states[0].trophy_id, 5)
                self.assertTrue(states[0].earned)

                raw_png = ava1_mod.read_helper_fs_bytes("192.0.2.10", 9120, "/user/av_contents/photo/PPSA38500/shot1.png")
                self.assertEqual(raw_png, shot_raw)
                if HAS_FULL_STACK:
                    dl = tmp / "shot1.png"
                    dl.write_bytes(raw_png)
                    w, h, _ = media_mod.convert_screenshot(dl, tmp / "out.jpg", tmp / "thumb.jpg", max_width=0)
                    self.assertEqual((w, h), (64, 36))


@unittest.skipUnless(HAS_FULL_STACK, "fastapi/PIL not installed in local interpreter")
class TestAva1EndpointsAndFtpCompat(unittest.TestCase):
    def test_helper_endpoints_require_admin_and_keep_ftp_separate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_file = tmp / "pv.db"
            with (
                patch.object(main_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "DB_PATH", db_file),
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(media_mod, "DATA_DIR", tmp),
                patch.object(ava1_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "ADMIN_PIN", "4242"),
            ):
                db_mod.init_db()
                sync_mod._set_live(online=False, helper_status=None, helper_status_host="", helper_status_port=0)
                client = TestClient(main_mod.app)
                hdr = {"X-Admin-Pin": "4242"}

                # Default ava1_port is 0; FTP config works without helper
                r_conn = client.get("/api/connection")
                self.assertEqual(r_conn.status_code, 200)
                self.assertEqual(r_conn.json()["ava1_port"], 0)

                # Mutating helper endpoints require Admin PIN
                self.assertEqual(
                    client.post("/api/helper/pair/start", json={"console_addr": "192.0.2.10", "ava1_port": 9120}).status_code,
                    401,
                )
                self.assertEqual(
                    client.post("/api/helper/pair/confirm", json={"session_id": "s", "code": "123456"}).status_code,
                    401,
                )
                self.assertEqual(client.post("/api/helper/forget").status_code, 401)

                # Save connection with ava1_port=9120; helper reachable while FTP is offline must NOT mark online=True
                helper_ok = {
                    "state": "reachable",
                    "version": "12.6.21",
                    "firmware": "11.60",
                    "activity": {"state": "unknown"},
                    "focus": {"state": "unknown"},
                }
                saved = threading.Event()
                with (
                    patch.object(sync_mod, "read_helper_status", return_value=helper_ok),
                    patch.object(sync_mod, "create_provider", return_value=Mock(**{"probe_online.return_value": False})),
                    patch.object(main_mod, "run_sync", side_effect=lambda **_: saved.set()),
                ):
                    r_put = client.put(
                        "/api/connection",
                        json={"provider": "ftp", "console_addr": "192.0.2.10", "ftp_port": 2121, "ava1_port": 9120},
                        headers=hdr,
                    )
                    self.assertEqual(r_put.status_code, 200)
                    self.assertEqual(r_put.json()["ava1_port"], 9120)
                    self.assertTrue(saved.wait(2))

                cfg = get_connection_config()
                self.assertEqual(cfg["ava1_port"], 9120)
                self.assertEqual(cfg["provider"], "ftp")

                st = client.get("/api/status").json()
                self.assertFalse(st["online"])  # FTP still offline
                self.assertTrue(st["console_online"])  # Helper reachable
                self.assertEqual(st["helper"]["state"], "reachable")
                self.assertEqual(st["helper"]["version"], "12.6.21")

                # Triggering sync while FTP is offline must NOT start sync even though helper is reachable
                with patch.object(main_mod, "probe_console", return_value={"online": False, "current_title": "", "configured": True}):
                    r_sync = client.post("/api/sync", headers=hdr)
                    self.assertEqual(r_sync.status_code, 200)
                    self.assertFalse(r_sync.json()["started"])
                    self.assertEqual(r_sync.json()["reason"], "console_offline")

                # Disabling AVA1 port (0) hides helper status and leaves FTP intact
                with (
                    patch.object(main_mod, "refresh_helper_status", return_value=None),
                    patch.object(main_mod, "probe_console", return_value={"online": False, "current_title": "", "configured": True}),
                    patch.object(main_mod, "run_sync", return_value={"started": False}),
                ):
                    r_off = client.put(
                        "/api/connection",
                        json={"provider": "ftp", "console_addr": "192.0.2.10", "ftp_port": 2121, "ava1_port": 0},
                        headers=hdr,
                    )
                    self.assertEqual(r_off.status_code, 200)
                    self.assertEqual(r_off.json()["ava1_port"], 0)
                st_off = client.get("/api/status").json()
                self.assertIsNone(st_off["helper"])


@unittest.skipUnless(HAS_FULL_STACK, "requires FastAPI and Pillow")
class TestAva1LibrarySync(unittest.TestCase):
    def test_avatar_cache_uses_picture_fallback_and_normalizes_jpeg(self) -> None:
        from backend.providers import ava1_provider

        jpeg = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(jpeg, format="JPEG")
        cli = ava1_provider.Ava1Provider("192.0.2.10", 9120)
        with patch.object(ava1_provider, "read_helper_fs_bytes", side_effect=[
            ava1_provider.HelperReadError("io_error", "no avatar.png"), jpeg.getvalue(),
        ]) as read:
            avatar = cli.get_avatar_bytes(0x11521A9F)
            paths = [call.args[2] for call in read.call_args_list]
        self.assertEqual(paths, [f"/system_data/priv/cache/profile/0x11521A9F/{name}" for name in ("avatar.png", "picture.png")])
        with Image.open(io.BytesIO(avatar)) as im:
            self.assertEqual((im.format, im.size), ("PNG", (8, 8)))

    def test_video_transfer_preserves_existing_copy_if_truncated_or_changed(self) -> None:
        from backend.providers import ava1_provider
        from backend.providers.base import ProviderError

        cli = ava1_provider.Ava1Provider("192.0.2.10", 9120)
        path = "/user/av_contents/video/PPSA38500/capture.mp4"
        full = b"complete video"
        row = {"name": "capture.mp4", "kind": "file", "size": len(full), "mtime": 42}
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "capture.mp4"
            out.write_bytes(b"previous copy")

            def stream(_host, _port, remote, sink, size, _timeout):
                self.assertEqual((remote, size), (path, len(full)))
                sink.write(payload)

            for payload, after in ((full[:-1], row), (full, {**row, "mtime": 43}), (full, row)):
                with (
                    patch.object(cli, "list_dir", side_effect=([row], [after])),
                    patch.object(ava1_provider, "stream_helper_file", side_effect=stream),
                ):
                    if payload == full and after == row:
                        self.assertEqual(cli.download_file(path, out), out)
                        self.assertEqual(out.read_bytes(), full)
                    else:
                        with self.assertRaises(ProviderError):
                            cli.download_file(path, out)
                        self.assertEqual(out.read_bytes(), b"previous copy")
                    self.assertEqual(list(Path(td).iterdir()), [out])

    def test_background_waits_for_exited_session_and_retries_if_sync_busy(self) -> None:
        tid = "PPSA38500"
        stop = Mock()
        stop.wait.side_effect = (False, False, False, False, True)
        polls = (
            {"online": True, "current_title": "", "ended_titles": set()},
            {"online": True, "current_title": "", "ended_titles": {tid}},
            {"online": True, "current_title": "", "ended_titles": {tid}},
        )
        sync_results = ({"started": True}, {"reason": "sync_already_running"}, {"started": True})
        with patch.multiple(
            sync_mod,
            get_settings=Mock(return_value={"ts_repaired_v1": "1"}),
            get_connection_config=Mock(return_value={"configured": True}),
            get_live_state=Mock(return_value={"online": True, "current_title": tid, "last_sync_at": 0}),
            get_int_setting=Mock(return_value=0),
            refresh_helper_status=Mock(),
            probe_console=Mock(side_effect=polls),
            run_sync=Mock(side_effect=sync_results),
        ):
            sync_mod.background_loop(stop)
            self.assertEqual([c.kwargs["trigger"] for c in sync_mod.run_sync.call_args_list], ["startup", "game_exit", "game_exit"])
            self.assertEqual([c.args[0] for c in stop.wait.call_args_list].count(3.0), 1)

    def test_archives_trophies_and_screenshots_without_constructing_ftp(self) -> None:
        from backend.providers import ava1_provider
        from backend import queries

        group = "NPWR38500_00"
        home = "/user/home/11521a9f"
        trophy_root = f"{home}/trophy2/nobackup/data"
        conf = f"/user/trophy2/nobackup/conf/{group}"
        photo = "/user/av_contents/photo"
        avatar = "/system_data/priv/cache/profile/0x11521A9F/avatar.png"
        screenshot = f"{photo}/PPSA38500/screenshot.png"
        png = io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(png, format="PNG")
        package = {
            "tropconf.json": b'{"defaultLanguage":"en-US","trophies":[{"id":"5","grade":"B"}]}',
            "tropmeta_en-US.json": b'{"metadata":{"titleMetadata":{"name":"Fixture"},"trophyMetadata":[{"id":"5","name":"First trophy"}]}}',
        }
        ucp = bytearray(0x60 + len(package) * 64)
        struct.pack_into(">I", ucp, 0, 0xB228C60A)
        struct.pack_into(">II", ucp, 0x10, len(package), 64)
        for i, (name, payload) in enumerate(package.items()):
            entry = 0x60 + i * 64
            ucp[entry:entry + len(name)] = name.encode()
            struct.pack_into(">QQ", ucp, entry + 32, len(ucp), len(payload))
            ucp.extend(payload)
        files = {
            f"{home}/username.dat": b"Player\x00",
            f"{conf}/TROPHY.UCP": bytes(ucp),
            f"{trophy_root}/{group}/TRPTITLE.DAT": _build_minimal_t2pd_bytes(),
            screenshot: png.getvalue(),
            avatar: png.getvalue(),
        }
        children = {
            "/user/home": ["11521a9f"],
            trophy_root: [group],
            f"{trophy_root}/{group}": ["TRPTITLE.DAT"],
            conf: ["TROPHY.UCP"],
            photo: ["PPSA38500"],
            f"{photo}/PPSA38500": ["screenshot.png"],
        }
        reads = []

        def list_files(_host, _port, path):
            if path not in children:
                return {"ok": False, "error": {"reason": "path_error"}}
            return {"ok": True, "entries": [
                {"name": name, "kind": "file" if f"{path}/{name}" in files else "dir",
                 "size": len(files.get(f"{path}/{name}", b"")), "mtime": 1_750_000_123}
                for name in children[path]
            ]}

        def read_file(_host, _port, path, _limit, **kwargs):
            self.assertEqual(kwargs.get("unsafe_read", False), path == "/system_data/priv/mms/app.db")
            reads.append(path)
            return files[path]

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mms = "/system_data/priv/mms"
            fixture = root / "official.db"
            with sqlite3.connect(fixture) as conn:
                conn.executescript("""
                    CREATE TABLE tbl_iconinfo_11521a9f(titleId TEXT, playedTimeOnConsole INT);
                    INSERT INTO tbl_iconinfo_11521a9f VALUES('PPSA38500', 3600);
                    CREATE TABLE tbl_iconinfo_11521aa0(titleId TEXT, playedTimeOnConsole INT);
                    INSERT INTO tbl_iconinfo_11521aa0 VALUES('PPSA38500', 7200);
                """)
            children[mms] = ["app.db"]
            files[f"{mms}/app.db"] = fixture.read_bytes()
            children["/user/appmeta"] = []
            children["/user/av_contents/video"] = []
            with (
                patch.object(db_mod, "DB_PATH", root / "playvault.db"),
                patch.multiple(sync_mod, DATA_DIR=root, PROFILE_ASSETS_DIR=root / "assets/profile",
                               TROPHY_ASSETS_DIR=root / "assets/trophies", _live_state=dict(sync_mod._live_state)),
                patch.multiple(main_mod, DATA_DIR=root, THUMBS_DIR=root / "media/thumbs"),
                patch.object(queries, "DATA_DIR", root),
                patch.object(ava1_provider, "read_helper_status", return_value={"state": "reachable"}),
                patch.object(sync_mod, "read_helper_status", return_value={"state": "reachable", "save_snapshot_v1": False}),
                patch.object(ava1_provider, "read_helper_fs_list", side_effect=list_files),
                patch.object(ava1_provider, "read_helper_fs_bytes", side_effect=read_file),
                patch.object(ava1_provider.Ava1Provider, "lookup_title_name", return_value=""),
                patch("backend.providers.factory.FtpProvider", side_effect=AssertionError("FTP used")),
            ):
                db_mod.init_db()
                for key, val in {"sync_provider": "ava1", "console_addr": "192.0.2.10", "ava1_port": 9120}.items():
                    db_mod.set_setting(key, str(val))
                with db_mod.db_session(write=True) as conn:
                    conn.execute(
                        "INSERT INTO media(id, kind, title_id, filename, ps5_path, ps5_exists) "
                        "VALUES ('existing-video', 'video', '', 'old.mp4', '/user/av_contents/video/old.mp4', 1)"
                    )
                first = sync_mod.run_sync("manual")
                self.assertEqual(first["status"], "ok", first)
                self.assertEqual(first["summary"]["trophies_synced"], 1, first)
                self.assertEqual(first["summary"]["screenshots_archived"], 1, first)
                self.assertTrue(first["summary"]["appdb_pulled"], first)
                with db_mod.db_session() as conn:
                    timing = conn.execute("SELECT appdb_seconds,playtime_seconds FROM user_games WHERE title_id='PPSA38500'").fetchone()
                    self.assertEqual(timing[:], (3600, 3600))
                    self.assertEqual(conn.execute("SELECT avatar_path FROM profile").fetchone()[0], "profile/11521a9f.png")
                self.assertEqual((root / "assets/profile/11521a9f.png").read_bytes(), png.getvalue())
                client = TestClient(main_mod.app)
                self.assertEqual(client.get("/api/connection").json()["provider"], "ava1")
                with patch.object(sync_mod, "read_helper_status", return_value={
                    "state": "reachable", "activity": {"state": "no_reported_title"},
                    "titles": [{"title_id": "PPSA38500", "session_active": False}],
                }) as helper_read:
                    self.assertEqual(sync_mod.probe_console(poll_helper=True)["ended_titles"], {"PPSA38500"})
                    helper_read.assert_called_once_with("192.0.2.10", port=9120, include_titles=True)
                    self.assertNotIn("titles", client.get("/api/status").json()["helper"])
                trophy = client.get(f"/api/trophies/{group}?filter=earned")
                self.assertEqual(trophy.status_code, 200)
                self.assertEqual(len(trophy.json()["trophies"]), 1)
                shot, = client.get("/api/media?kind=screenshot&archived=1").json()["items"]
                self.assertTrue(client.get(f"/api/media/{shot['id']}/thumb").content.startswith(b"\xff\xd8"))

                reads.clear()
                second = sync_mod.run_sync("manual")
                self.assertEqual(second["summary"]["screenshots_archived"], 0)
                self.assertEqual(second["summary"]["trophies_synced"], 0)
                self.assertEqual(reads, [f"{home}/username.dat", avatar])

                del children[f"{photo}/PPSA38500"]
                partial = sync_mod.run_sync("manual")
                self.assertIn("screenshot directory scan incomplete", partial["summary"]["warnings"])
                with db_mod.db_session() as conn:
                    self.assertEqual(conn.execute("SELECT ps5_exists FROM media WHERE kind = 'screenshot'").fetchone()[0], 1)
                    self.assertEqual(conn.execute("SELECT ps5_exists FROM media WHERE id = 'existing-video'").fetchone()[0], 0)

                cleanup_url = "/api/storage/ps5-cleanup"
                with (
                    patch.object(main_mod, "ADMIN_PIN", "4242"),
                    patch.object(ava1_provider, "delete_helper_capture", side_effect=[
                        ava1_provider.HelperReadError("capture_changed", "size updated"), {"ok": True},
                    ]) as delete,
                ):
                    def request_cleanup(manifest=""):
                        return client.post(cleanup_url, headers={"X-Admin-Pin": "4242"}, json={"confirm": True, "manifest_id": manifest})

                    self.assertEqual(request_cleanup().status_code, 409)
                    preview = client.get(cleanup_url + "/preview").json()
                    self.assertEqual(preview["count"], 1)
                    self.assertEqual(request_cleanup(preview["manifest_id"]).json()["deleted"], 0)
                    with db_mod.db_session() as conn:
                        self.assertEqual(conn.execute("SELECT ps5_exists FROM media WHERE id=?", (shot["id"],)).fetchone()[0], 1)
                    self.assertEqual(request_cleanup(preview["manifest_id"]).status_code, 409)
                    preview = client.get(cleanup_url + "/preview").json()
                    self.assertEqual(request_cleanup(preview["manifest_id"]).json()["deleted"], 1)
                    delete.assert_called_with("192.0.2.10", 9120, screenshot, len(png.getvalue()))
                    with db_mod.db_session() as conn:
                        kept = conn.execute("SELECT ps5_exists,local_path FROM media WHERE id=?", (shot["id"],)).fetchone()
                    self.assertEqual(kept["ps5_exists"], 0)
                    self.assertTrue((root / kept["local_path"]).is_file())


def _build_npbind_bytes(np_comm_id: str) -> bytes:
    buf = bytearray(0x80)
    struct.pack_into(">I", buf, 0, 0xD294A018)
    raw = np_comm_id.encode("ascii") + b"\x00"
    buf.extend(struct.pack(">HH", 0x0010, len(raw)))
    buf.extend(raw)
    return bytes(buf)


def _build_trp_v3_bytes(entries: list[tuple[str, bytes, int]]) -> bytes:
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


def _ps4_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), "purple").save(buf, format="PNG")
    return buf.getvalue()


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


def _build_ps4_trophy_local_db(path: Path, earned_count: int = 1) -> bytes:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE tbl_trophy_title (id INTEGER PRIMARY KEY, trophy_title_id TEXT, title TEXT, status INTEGER);
            CREATE TABLE tbl_trophy_group (title_id INTEGER, groupid INTEGER, title TEXT);
            CREATE TABLE tbl_trophy_flag (
                title_id INTEGER, trophyid INTEGER, groupid INTEGER, title TEXT, description TEXT,
                grade TEXT, unlocked INTEGER, hidden INTEGER, time_unlocked TEXT
            );
            INSERT INTO tbl_trophy_title VALUES (1, 'NPWR09071_00', 'GRAVITY RUSH 2', 0);
            INSERT INTO tbl_trophy_group VALUES (1, 0, 'Main');
            """
        )
        conn.execute(
            "INSERT INTO tbl_trophy_flag VALUES (1, 0, 0, 'First Fall', 'Cleared intro', 'B', 1, 0, '2025-05-01T12:00:00Z')"
        )
        unlocked2 = 1 if earned_count >= 2 else 0
        ts2 = "2025-05-02T12:00:00Z" if unlocked2 else "0001-01-01T00:00:00Z"
        conn.execute(
            "INSERT INTO tbl_trophy_flag VALUES (1, 1, 0, 'Second Fall', 'Cleared stage 2', 'B', ?, 0, ?)",
            (unlocked2, ts2),
        )
    return path.read_bytes()


class TestPs4TrophiesAndSaves(unittest.TestCase):
    def test_ava1_ps4_and_npbind_allowlist(self) -> None:
        from backend.providers import ava1_provider
        from backend.providers.base import ProviderError

        prov = ava1_provider.Ava1Provider("192.0.2.10", 9120)
        for ok_path in (
            "/user/trophy/conf/NPWR09071_00/TROPHY.TRP",
            "/user/home/1152288f/trophy/data",
            "/user/home/1152288f/trophy/data/NPWR09071_00",
            "/data/playvault_trophy/manifest.json",
            "/data/playvault_trophy/NPWR09071_00/TRPTITLE.DAT",
        ):
            prov._validate_path(ok_path)

        for bad_path in (
            "/user/trophy/conf/../evil",
            "/system_data/priv/other/secret.db",
            "/mnt/pfs/trophy/1152288f/data/sce_trop/trophy_local.db",
            "/data/playvault_trophy/../../etc/passwd",
        ):
            with self.assertRaises(ProviderError):
                prov._validate_path(bad_path)

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "out.bin"
            with patch.object(ava1_provider, "read_helper_fs_bytes", return_value=b"ok"):
                with self.assertRaises(ProviderError):
                    prov.download_file("/system_data/priv/appmeta/PPSA38500/trophy2/npbind.dat", dest, unsafe_read=False)
                for np_path in (
                    "/system_data/priv/appmeta/PPSA38500/trophy2/npbind.dat",
                    "/system_data/priv/appmeta/CUSA04934/npbind.dat",
                    "/system_data/priv/appmeta/external/CUSA04934/npbind.dat",
                ):
                    prov.download_file(np_path, dest, unsafe_read=True)
                    self.assertEqual(dest.read_bytes(), b"ok")
                with self.assertRaises(ProviderError):
                    prov.download_file("/system_data/priv/other/secret.db", dest, unsafe_read=True)

    @unittest.skipUnless(HAS_FULL_STACK, "fastapi/Pillow required")
    def test_ps4_trophy_sync_and_trophy2_prune_safety(self) -> None:
        from backend import queries
        from backend.parsers.t2pd import TrophyState
        from backend.providers import ava1_provider

        home = "/user/home/11521a9f"
        ps5_group = "NPWR38500_00"
        ps4_group = "NPWR09071_00"
        ps5_trp_root = f"{home}/trophy2/nobackup/data"
        ps4_data_root = f"{home}/trophy/data"
        ps4_conf = f"/user/trophy/conf/{ps4_group}"
        trophy_key = "00112233445566778899AABBCCDDEEFF"

        png = io.BytesIO()
        Image.new("RGB", (64, 64), "blue").save(png, format="PNG")
        png_bytes = png.getvalue()

        package = {
            "tropconf.json": b'{"defaultLanguage":"en-US","trophies":[{"id":"5","grade":"B"}]}',
            "tropmeta_en-US.json": b'{"metadata":{"titleMetadata":{"name":"PS5 Fixture"},"trophyMetadata":[{"id":"5","name":"PS5 Cup"}]}}',
        }
        ucp = bytearray(0x60 + len(package) * 64)
        struct.pack_into(">I", ucp, 0, 0xB228C60A)
        struct.pack_into(">II", ucp, 0x10, len(package), 64)
        for i, (name, payload) in enumerate(package.items()):
            entry = 0x60 + i * 64
            ucp[entry:entry + len(name)] = name.encode()
            struct.pack_into(">QQ", ucp, entry + 32, len(ucp), len(payload))
            ucp.extend(payload)

        conf_xml = (
            '<trophyconf version="1.1" platform="ps4">'
            f"<npcommid>{ps4_group}</npcommid>"
            '<group id="001"/>'
            '<trophy id="000" hidden="no" ttype="P" pid="-1"/>'
            '<trophy id="001" hidden="yes" ttype="B" pid="000"/>'
            '<trophy id="002" hidden="no" ttype="S" pid="-1" gid="001"/>'
            "</trophyconf>"
        ).encode()
        meta_xml = (
            '<trophyconf version="1.1" platform="ps4">'
            "<title-name>重力异想世界2</title-name>"
            '<group id="001"><name>瑞雯的选择</name></group>'
            '<trophy id="000" hidden="no" ttype="P" pid="-1"><name>终极操控使</name><detail>收集全部奖杯</detail></trophy>'
            '<trophy id="001" hidden="yes" ttype="B" pid="000"><name>凯特升起</name><detail>返回班加</detail></trophy>'
            '<trophy id="002" hidden="no" ttype="S" pid="-1" gid="001"><name>DLC 银杯</name><detail>完成番外</detail></trophy>'
            "</trophyconf>"
        ).encode()

        trp_bytes = _build_trp_v3_bytes(
            [
                ("TROPCONF.ESFM", _encrypt_esfm(trophy_key, ps4_group, conf_xml), 3),
                ("TROP_11.ESFM", _encrypt_esfm(trophy_key, ps4_group, meta_xml), 3),
                ("ICON0.PNG", png_bytes, 0),
                ("TROP000.PNG", png_bytes, 0),
                ("TROP001.PNG", png_bytes, 0),
                ("TROP002.PNG", png_bytes, 0),
            ]
        )

        states = [
            TrophyState(trophy_id=0, earned=False, earned_at=0),
            TrophyState(trophy_id=1, earned=True, earned_at=1_750_000_123),
            TrophyState(trophy_id=2, earned=False, earned_at=0),
        ]
        fake_dumper = Mock()
        fake_dumper.load_states.return_value = ({ps4_group: states}, [])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fixture = root / "official.db"
            with sqlite3.connect(fixture) as conn:
                conn.executescript(
                    """
                    CREATE TABLE tbl_contentinfo (
                        titleId TEXT, titleName TEXT, is3rdPartyVideoApp INT, categoryType INT, metaDataPath TEXT
                    );
                    INSERT INTO tbl_contentinfo VALUES
                        ('PPSA38500', 'PS5 Fixture', 0, 0, '/system_data/priv/appmeta/PPSA38500'),
                        ('CUSA04934', 'GRAVITY RUSH 2', 0, 0, '/system_data/priv/appmeta/CUSA04934');
                    CREATE TABLE tbl_iconinfo_11521a9f(titleId TEXT, playedTimeOnConsole INT);
                    INSERT INTO tbl_iconinfo_11521a9f VALUES('PPSA38500', 3600), ('CUSA04934', 1800);
                    """
                )

            files = {
                f"{home}/username.dat": b"Player\x00",
                "/system_data/priv/mms/app.db": fixture.read_bytes(),
                f"/user/trophy2/nobackup/conf/{ps5_group}/TROPHY.UCP": bytes(ucp),
                f"{ps5_trp_root}/{ps5_group}/TRPTITLE.DAT": _build_minimal_t2pd_bytes(),
                "/system_data/priv/appmeta/PPSA38500/trophy2/npbind.dat": _build_npbind_bytes(ps5_group),
                "/system_data/priv/appmeta/CUSA04934/npbind.dat": _build_npbind_bytes(ps4_group),
                f"{ps4_conf}/TROPHY.TRP": trp_bytes,
                f"{ps4_data_root}/{ps4_group}/trophy.img": b"\x00" * 64,
                f"{ps4_data_root}/{ps4_group}/sealedkey": b"\x00" * 96,
                "/user/appmeta/PPSA38500/icon0.png": png_bytes,
                "/user/appmeta/CUSA04934/icon0.png": png_bytes,
            }
            children = {
                "/user/home": ["11521a9f"],
                ps5_trp_root: [ps5_group],
                f"{ps5_trp_root}/{ps5_group}": ["TRPTITLE.DAT"],
                f"/user/trophy2/nobackup/conf/{ps5_group}": ["TROPHY.UCP"],
                ps4_data_root: [ps4_group],
                f"{ps4_data_root}/{ps4_group}": ["trophy.img", "sealedkey"],
                "/user/trophy/conf": [ps4_group],
                ps4_conf: ["TROPHY.TRP"],
                "/system_data/priv/mms": ["app.db"],
                f"{home}/savedata": [],
                "/user/appmeta": ["PPSA38500", "CUSA04934"],
                "/user/appmeta/PPSA38500": ["icon0.png"],
                "/user/appmeta/CUSA04934": ["icon0.png"],
                "/user/av_contents/photo": [],
                "/user/av_contents/video": [],
            }

            def list_files(_host, _port, path):
                if path not in children:
                    return {"ok": False, "error": {"reason": "path_error"}}
                return {
                    "ok": True,
                    "entries": [
                        {
                            "name": name,
                            "kind": "file" if f"{path}/{name}" in files else "dir",
                            "size": len(files.get(f"{path}/{name}", b"")) if f"{path}/{name}" in files else (
                                2097152 if name == "trophy.img" else 0
                            ),
                            "mtime": 1_750_000_200,
                        }
                        for name in children[path]
                    ],
                }

            def read_file(_host, _port, path, _limit, **kwargs):
                if path not in files:
                    raise ava1_provider.HelperReadError("path_error", "not found")
                return files[path]

            with (
                patch.object(db_mod, "DB_PATH", root / "playvault.db"),
                patch.multiple(
                    sync_mod,
                    DATA_DIR=root,
                    ASSETS_DIR=root / "assets",
                    GAMES_ASSETS_DIR=root / "assets/games",
                    PROFILE_ASSETS_DIR=root / "assets/profile",
                    TROPHY_ASSETS_DIR=root / "assets/trophies",
                    Ps4TrophyDumper=Mock(return_value=fake_dumper),
                    _live_state=dict(sync_mod._live_state),
                ),
                patch.multiple(
                    main_mod,
                    DATA_DIR=root,
                    ASSETS_DIR=root / "assets",
                    THUMBS_DIR=root / "media/thumbs",
                ),
                patch.object(queries, "DATA_DIR", root),
                patch.object(setup_mod, "saved_key", return_value=trophy_key),
                patch.object(ava1_provider, "read_helper_status", return_value={"state": "reachable"}),
                patch.object(sync_mod, "read_helper_status", return_value={"state": "reachable", "save_snapshot_v1": False}),
                patch.object(ava1_provider, "read_helper_fs_list", side_effect=list_files),
                patch.object(ava1_provider, "read_helper_fs_bytes", side_effect=read_file),
                patch.object(ava1_provider.Ava1Provider, "lookup_title_name", return_value=""),
            ):
                db_mod.init_db()
                for key, val in {"sync_provider": "ava1", "console_addr": "192.0.2.10", "ava1_port": 9120}.items():
                    db_mod.set_setting(key, str(val))

                first = sync_mod.run_sync("manual")
                self.assertEqual(first["status"], "ok", first)
                self.assertEqual(first["summary"]["warnings"], [], first)
                fake_dumper.load_states.assert_called_once()

                client = TestClient(main_mod.app)
                overview = client.get("/api/trophies").json()
                sets_map = {s["np_comm_id"]: s for s in overview["sets"]}
                self.assertIn(ps5_group, sets_map)
                ps4_set = sets_map[ps4_group]
                self.assertEqual(ps4_set["platform"], "PS4")
                self.assertEqual(ps4_set["name"], "重力异想世界2")
                self.assertEqual(ps4_set["total_count"], 3)
                self.assertEqual(ps4_set["earned_count"], 1)
                self.assertTrue(ps4_set["icon_url"])
                self.assertEqual(overview["ps4_status"], {"sets": 1, "games": 1, "key_configured": True})

                icon_resp = client.get(ps4_set["icon_url"])
                self.assertEqual(icon_resp.status_code, 200)
                self.assertTrue(icon_resp.content.startswith(b"\x89PNG"))

                detail = client.get(f"/api/trophies/{ps4_group}")
                self.assertEqual(detail.status_code, 200)
                body = detail.json()
                self.assertEqual(body["set"]["platform"], "PS4")
                trophies = {t["trophy_id"]: t for t in body["trophies"]}
                self.assertEqual(trophies[0]["name"], "终极操控使")
                self.assertTrue(trophies[0]["icon_url"])
                self.assertTrue(trophies[1]["earned"])
                self.assertEqual(trophies[1]["earned_at"], 1_750_000_123)
                self.assertEqual(trophies[2]["group_id"], "0001")
                self.assertFalse(trophies[2]["earned"])

                games = {g["title_id"]: g for g in client.get("/api/games").json()["games"]}
                self.assertEqual(games["CUSA04934"]["trophy_set_id"], ps4_group)
                self.assertEqual(games["CUSA04934"]["trophies"]["earned_count"], 1)
                self.assertEqual(games["PPSA38500"]["trophy_set_id"], ps5_group)

                # Trophy2 prune must NOT drop the PS4 set when Trophy2 sets rotate
                ps5_group_2 = "NPWR38501_00"
                children[ps5_trp_root] = [ps5_group_2]
                children[f"{ps5_trp_root}/{ps5_group_2}"] = ["TRPTITLE.DAT"]
                children[f"/user/trophy2/nobackup/conf/{ps5_group_2}"] = ["TROPHY.UCP"]
                files[f"/user/trophy2/nobackup/conf/{ps5_group_2}/TROPHY.UCP"] = bytes(ucp)
                files[f"{ps5_trp_root}/{ps5_group_2}/TRPTITLE.DAT"] = _build_minimal_t2pd_bytes()
                second = sync_mod.run_sync("manual")
                self.assertEqual(second["status"], "ok")
                after_prune_ids = {s["np_comm_id"] for s in client.get("/api/trophies").json()["sets"]}
                self.assertNotIn(ps5_group, after_prune_ids)
                self.assertIn(ps5_group_2, after_prune_ids)
                self.assertIn(ps4_group, after_prune_ids)

                # Without the trophy key the definitions stay encrypted and no set row is written
                with patch.object(setup_mod, "saved_key", return_value=""), patch.object(
                    setup_mod, "PS4_TROPHY_KEY", ""
                ), patch.object(setup_mod, "BUILTIN_TROPHY_KEY_HEX", ""):
                    db_mod.set_setting(f"ps4_trp_sig_{ps4_group}", "")
                    third = sync_mod.run_sync("manual")
                    self.assertEqual(third["status"], "ok")
                    self.assertTrue(
                        any("trophy key" in w for w in third["summary"]["warnings"]),
                        third["summary"]["warnings"],
                    )
                    self.assertEqual(
                        client.get("/api/trophies").json()["ps4_status"]["key_configured"], False
                    )

    @unittest.skipUnless(HAS_FULL_STACK, "fastapi required")
    def test_ps4_trophy_setup_key_lifecycle_and_endpoints(self) -> None:
        from backend import queries
        from backend.providers import ava1_provider

        key_hex = "21F41A6BAD8A1D3ECA7AD586C101B7A9"
        np_id = "NPWR09071_00"
        conf_xml = (
            '<trophyconf version="1.1" platform="ps4">'
            f"<npcommid>{np_id}</npcommid>"
            '<trophy id="000" hidden="no" ttype="P" pid="-1"/>'
            '<trophy id="001" hidden="no" ttype="B" pid="000"/>'
            "</trophyconf>"
        ).encode()
        meta_xml = (
            '<trophyconf version="1.1" platform="ps4">'
            "<title-name>Fixture Set</title-name>"
            '<trophy id="000" hidden="no" ttype="P" pid="-1"><name>Plat</name><detail>All</detail></trophy>'
            '<trophy id="001" hidden="no" ttype="B" pid="000"><name>First</name><detail>Start</detail></trophy>'
            "</trophyconf>"
        ).encode()
        trp_bytes = _build_trp_v3_bytes(
            [
                ("TROPCONF.ESFM", _encrypt_esfm(key_hex, np_id, conf_xml), 3),
                ("TROP_01.ESFM", _encrypt_esfm(key_hex, np_id, meta_xml), 3),
                ("ICON0.PNG", _ps4_png(), 0),
            ]
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = {f"/user/trophy/conf/{np_id}/TROPHY.TRP": trp_bytes}
            children = {
                "/user/trophy/conf": [np_id],
                f"/user/trophy/conf/{np_id}": ["TROPHY.TRP"],
            }

            def list_files(_host, _port, path):
                if path not in children:
                    return {"ok": False, "error": {"reason": "path_error"}}
                return {
                    "ok": True,
                    "entries": [
                        {
                            "name": name,
                            "kind": "file" if f"{path}/{name}" in files else "dir",
                            "size": len(files.get(f"{path}/{name}", b"")),
                            "mtime": 1_750_000_000,
                        }
                        for name in children[path]
                    ],
                }

            def read_file(_host, _port, path, _limit, **kwargs):
                if path not in files:
                    raise ava1_provider.HelperReadError("path_error", "not found")
                return files[path]

            def download(_self, src, dest, unsafe_read=False, timeout_sec=300.0):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(files[src])
                return dest

            with (
                patch.object(db_mod, "DB_PATH", root / "playvault.db"),
                patch.multiple(
                    main_mod,
                    DATA_DIR=root,
                    ASSETS_DIR=root / "assets",
                    THUMBS_DIR=root / "media/thumbs",
                ),
                patch.object(queries, "DATA_DIR", root),
                patch.object(setup_mod, "PS4_TROPHY_KEY", ""),
                patch.object(ava1_provider, "read_helper_status", return_value={"state": "reachable"}),
                patch.object(ava1_provider, "read_helper_fs_list", side_effect=list_files),
                patch.object(ava1_provider, "read_helper_fs_bytes", side_effect=read_file),
                patch.object(ava1_provider.Ava1Provider, "download_file", download),
            ):
                db_mod.init_db()
                for key, val in {"sync_provider": "ava1", "console_addr": "192.0.2.10", "ava1_port": 9120}.items():
                    db_mod.set_setting(key, str(val))
                client = TestClient(main_mod.app)

                with patch.object(setup_mod, "loader_reachable", return_value=False):
                    setup = client.get("/api/trophies/ps4/setup").json()
                self.assertTrue(setup["key_configured"])
                self.assertEqual(setup["key_source"], "builtin")
                self.assertFalse(setup["key_overridden"])
                self.assertEqual(setup["loader"]["port"], 9021)
                self.assertEqual(setup["loader"]["host"], "192.0.2.10")
                self.assertFalse(setup["loader"]["reachable"])
                self.assertNotIn("key", setup)
                with patch.object(setup_mod, "loader_reachable", return_value=True):
                    self.assertTrue(client.get("/api/trophies/ps4/setup").json()["loader"]["reachable"])

                # malformed key -> 400, nothing stored
                bad = client.put("/api/trophies/ps4/key", json={"key": "zz"})
                self.assertEqual(bad.status_code, 400)
                self.assertEqual(db_mod.get_settings().get("ps4_trophy_key", ""), "")
                self.assertEqual(setup_mod.resolve_key()[1], "builtin")

                # valid key: stored, verified against the console pack, and the
                # per-set TRP cache is dropped so the next sync re-extracts.
                db_mod.set_setting(f"ps4_trp_sig_{np_id}", "1:2")
                db_mod.set_setting(f"ps4_trp_locked_{np_id}", "1")
                with patch.object(main_mod, "run_sync", Mock()):
                    saved = client.put("/api/trophies/ps4/key", json={"key": key_hex.lower()})
                self.assertEqual(saved.status_code, 200, saved.text)
                body = saved.json()
                self.assertTrue(body["key_configured"])
                self.assertEqual(body["key_source"], "settings")
                self.assertTrue(body["verified"]["ok"], body)
                self.assertEqual(body["verified"]["checked"], 1)
                self.assertEqual(body["verified"]["titles"], ["Fixture Set"])
                self.assertEqual(body["verified"]["trophy_count"], 2)
                self.assertNotIn(key_hex.lower(), saved.text)
                self.assertEqual(db_mod.get_settings().get(f"ps4_trp_sig_{np_id}", ""), "")

                self.assertTrue(client.get("/api/trophies").json()["ps4_status"]["key_configured"])
                again = client.post("/api/trophies/ps4/verify")
                self.assertEqual(again.status_code, 200, again.text)
                self.assertTrue(again.json()["verified"]["ok"])

                # wrong key is reported as a failed verification, not a crash
                with patch.object(main_mod, "run_sync", Mock()):
                    wrong = client.put("/api/trophies/ps4/key", json={"key": "00112233445566778899aabbccddeeff"})
                self.assertEqual(wrong.status_code, 200)
                self.assertFalse(wrong.json()["verified"]["ok"])
                self.assertEqual(wrong.json()["verified"]["reason"], "decrypt_failed")

                # port only
                port_only = client.put("/api/trophies/ps4/key", json={"loader_port": 9121, "verify": False})
                self.assertEqual(port_only.status_code, 200)
                self.assertEqual(port_only.json()["loader"]["port"], 9121)
                self.assertEqual(port_only.json()["key_source"], "settings")
                self.assertEqual(client.put("/api/trophies/ps4/key", json={"loader_port": 0}).status_code, 400)

                # clearing falls back to the environment variable, then to nothing
                with patch.object(main_mod, "run_sync", Mock()):
                    cleared = client.delete("/api/trophies/ps4/key")
                self.assertEqual(cleared.status_code, 200)
                self.assertEqual(cleared.json()["key_source"], "builtin")
                self.assertFalse(cleared.json()["key_overridden"])
                with patch.object(setup_mod, "PS4_TROPHY_KEY", key_hex):
                    env_body = client.get("/api/trophies/ps4/setup").json()
                    self.assertTrue(env_body["key_configured"])
                    self.assertEqual(env_body["key_source"], "env")
                    self.assertTrue(env_body["key_overridden"])
                    self.assertEqual(client.post("/api/trophies/ps4/verify").status_code, 200)
                builtin_body = client.get("/api/trophies/ps4/setup").json()
                self.assertEqual(builtin_body["key_source"], "builtin")
                self.assertEqual(client.post("/api/trophies/ps4/verify").status_code, 200)
                with patch.object(setup_mod, "BUILTIN_TROPHY_KEY_HEX", ""):
                    self.assertFalse(client.get("/api/trophies/ps4/setup").json()["key_configured"])
                    self.assertEqual(client.post("/api/trophies/ps4/verify").status_code, 400)



if __name__ == "__main__":
    unittest.main()
