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


if __name__ == "__main__":
    unittest.main()
