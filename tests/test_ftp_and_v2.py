"""Automated tests for PlayVault 2.0: Mock-FTP provider, storage profiles, resize & ADMIN_PIN."""

from __future__ import annotations

import ftplib
import json
import os
import posixpath
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from backend import db as db_mod
from backend import media as media_mod
from backend import queries as queries_mod
from backend.config import STORAGE_PROFILES
from backend.providers.base import ProviderError
from backend.providers.factory import create_provider, get_connection_config, normalize_save_root
from backend.providers.ftp_provider import FtpProvider, parse_unix_list_lines
from backend.save_sync import scan_ftp_saves


class _MockFtpServer:
    """Minimal pure-stdlib passive FTP server supporting USER/PASS/TYPE/PASV/MLSD/LIST/RETR/DELE."""

    def __init__(self, files: dict[str, bytes], dirs: dict[str, list[str]], enable_mlsd: bool = False) -> None:
        self.files = dict(files)
        self.dirs = {k.rstrip("/") or "/": list(v) for k, v in dirs.items()}
        self.enable_mlsd = enable_mlsd
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=1.0)

    def _serve(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        pasv_sock: socket.socket | None = None
        cwd = "/"

        def send(line: str) -> None:
            conn.sendall((line + "\r\n").encode("utf-8"))

        def open_data() -> socket.socket | None:
            nonlocal pasv_sock
            if not pasv_sock:
                return None
            pasv_sock.settimeout(3.0)
            data_conn, _ = pasv_sock.accept()
            pasv_sock.close()
            pasv_sock = None
            return data_conn

        try:
            send("220 PlayVault Mock FTP ready")
            buf = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", errors="ignore").strip("\r\n")
                    if not line:
                        continue
                    parts = line.split(" ", 1)
                    cmd = parts[0].upper()
                    arg = parts[1] if len(parts) > 1 else ""

                    if cmd == "USER":
                        send("331 OK")
                    elif cmd == "PASS":
                        send("230 Logged in")
                    elif cmd == "TYPE":
                        send("200 Type set")
                    elif cmd == "PWD":
                        send(f'257 "{cwd}"')
                    elif cmd == "CWD":
                        target = posixpath.normpath(arg if arg.startswith("/") else posixpath.join(cwd, arg))
                        if target in self.dirs:
                            cwd = target
                            send("250 OK")
                        else:
                            send("550 Directory not found")
                    elif cmd == "FEAT":
                        if self.enable_mlsd:
                            send("211-Features:")
                            conn.sendall(b" MLSD\r\n")
                            send("211 End")
                        else:
                            send("502 Not implemented")
                    elif cmd == "OPTS":
                        send("200 OK")
                    elif cmd == "PASV":
                        if pasv_sock:
                            pasv_sock.close()
                        pasv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        pasv_sock.bind(("127.0.0.1", 0))
                        pasv_sock.listen(1)
                        p = pasv_sock.getsockname()[1]
                        send(f"227 Entering Passive Mode (127,0,0,1,{p >> 8},{p & 255})")
                    elif cmd in ("LIST", "MLSD"):
                        target = posixpath.normpath(arg if arg.startswith("/") else posixpath.join(cwd, arg or "."))
                        if cmd == "MLSD" and not self.enable_mlsd:
                            send("502 MLSD unsupported")
                            continue
                        if target not in self.dirs:
                            send("550 Not a directory")
                            if pasv_sock:
                                pasv_sock.close()
                                pasv_sock = None
                            continue
                        data_conn = open_data()
                        if not data_conn:
                            send("425 Use PASV first")
                            continue
                        send("150 Opening data connection")
                        out_lines: list[str] = []
                        for name in self.dirs[target]:
                            full = posixpath.join(target, name)
                            if full in self.dirs:
                                if cmd == "MLSD":
                                    out_lines.append(f"type=dir;modify=20261128120000; {name}")
                                else:
                                    out_lines.append(f"drwxr-xr-x 2 root wheel 0 Nov 28 12:00 {name}")
                            else:
                                sz = len(self.files.get(full, b""))
                                if cmd == "MLSD":
                                    out_lines.append(f"type=file;size={sz};modify=20261128120000; {name}")
                                else:
                                    out_lines.append(f"-rw-r--r-- 1 root wheel {sz} Nov 28 12:00 {name}")
                        payload = ("\r\n".join(out_lines) + ("\r\n" if out_lines else "")).encode("utf-8")
                        data_conn.sendall(payload)
                        data_conn.close()
                        send("226 Transfer complete")
                    elif cmd == "RETR":
                        target = posixpath.normpath(arg if arg.startswith("/") else posixpath.join(cwd, arg))
                        if target not in self.files:
                            send("550 File not found")
                            if pasv_sock:
                                pasv_sock.close()
                                pasv_sock = None
                            continue
                        data_conn = open_data()
                        if not data_conn:
                            send("425 Use PASV first")
                            continue
                        send("150 Opening binary connection")
                        data_conn.sendall(self.files[target])
                        data_conn.close()
                        send("226 Transfer complete")
                    elif cmd == "DELE":
                        target = posixpath.normpath(arg if arg.startswith("/") else posixpath.join(cwd, arg))
                        if target in self.files:
                            del self.files[target]
                            parent = posixpath.dirname(target)
                            base = posixpath.basename(target)
                            if parent in self.dirs and base in self.dirs[parent]:
                                self.dirs[parent].remove(base)
                            send("250 Deleted")
                        else:
                            send("550 Not found")
                    elif cmd == "QUIT":
                        send("221 Bye")
                        return
                    else:
                        send("502 Unknown command")
        except OSError:
            pass
        finally:
            if pasv_sock:
                pasv_sock.close()
            try:
                conn.close()
            except OSError:
                pass


class TestFtpProvider(unittest.TestCase):
    def _build_fixture(self) -> tuple[dict[str, bytes], dict[str, list[str]]]:
        files = {
            "/user/home/11521a9f/username.dat": b"XiaoXiong\x00\x00",
            "/user/home/22334455/username.dat": b"GuestUser\x00",
            "/system_data/priv/cache/profile/0x11521A9F/avatar.png": b"\x89PNG\r\n\x1a\nAVATAR",
            "/user/appmeta/PPSA38500/icon0.png": b"\x89PNG\r\n\x1a\nICON0",
            "/user/av_contents/photo/PPSA38500/shot1.png": b"PNG_SHOT_1",
            "/user/av_contents/photo/PPSA38500/thumbnails/thumb1.jpg": b"IGNORE_THUMB",
            "/user/av_contents/video/PPSA38500/clip1.mp4": b"MP4_VIDEO_BYTES",
        }
        dirs = {
            "/": ["user", "system_data"],
            "/user": ["home", "appmeta", "av_contents"],
            "/user/home": ["11521a9f", "22334455"],
            "/user/home/11521a9f": ["username.dat"],
            "/user/home/22334455": ["username.dat"],
            "/system_data": ["priv"],
            "/system_data/priv": ["cache"],
            "/system_data/priv/cache": ["profile"],
            "/system_data/priv/cache/profile": ["0x11521A9F"],
            "/system_data/priv/cache/profile/0x11521A9F": ["avatar.png"],
            "/user/appmeta": ["PPSA38500"],
            "/user/appmeta/PPSA38500": ["icon0.png"],
            "/user/av_contents": ["photo", "video"],
            "/user/av_contents/photo": ["PPSA38500"],
            "/user/av_contents/photo/PPSA38500": ["shot1.png", "thumbnails"],
            "/user/av_contents/photo/PPSA38500/thumbnails": ["thumb1.jpg"],
            "/user/av_contents/video": ["PPSA38500"],
            "/user/av_contents/video/PPSA38500": ["clip1.mp4"],
        }
        return files, dirs

    def test_parse_unix_list_lines(self) -> None:
        lines = [
            "total 16",
            "drwxr-xr-x 2 root wheel 512 Nov 28 12:00 .",
            "drwxr-xr-x 2 root wheel 512 Nov 28 12:00 ..",
            "drwxr-xr-x 2 root wheel 512 Nov 28 12:00 PPSA38500",
            "-rw-r--r-- 1 root wheel 12345 Nov 28 2025 shot1.jxr",
            "lrwxr-xr-x 1 root wheel 7 Nov 28 12:00 link -> real",
        ]
        entries = parse_unix_list_lines(lines)
        names = [e["name"] for e in entries]
        self.assertEqual(names, ["PPSA38500", "shot1.jxr", "link"])
        self.assertEqual(entries[0]["kind"], "dir")
        self.assertEqual(entries[1]["kind"], "file")
        self.assertEqual(entries[1]["size"], 12345)
        self.assertGreater(entries[1]["mtime"], 0)

    def test_ftp_provider_list_fallback_and_ops(self) -> None:
        files, dirs = self._build_fixture()
        srv = _MockFtpServer(files, dirs, enable_mlsd=False)
        prov = FtpProvider("127.0.0.1", srv.port)
        try:
            self.assertTrue(prov.probe_online())
            res = prov.test_connection()
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["profiles"]), 2)
            self.assertEqual(res["profiles"][0]["username"], "XiaoXiong")
            self.assertEqual(res["profiles"][1]["uid_hex"], "22334455")

            # Missing path (550) should return None and NOT trip circuit breaker
            self.assertIsNone(prov.read_bytes("/user/home/11521a9f/missing.bin"))
            self.assertIsNone(prov.read_bytes("/user/home/11521a9f/missing2.bin"))
            self.assertEqual(prov._consecutive_failures, 0)

            self.assertEqual(prov.get_avatar_bytes(0x11521A9F), b"\x89PNG\r\n\x1a\nAVATAR")
            apps = prov.get_installed_apps()
            self.assertEqual(apps, [{"title_id": "PPSA38500", "title_name": ""}])
            self.assertEqual(prov.get_app_icon("PPSA38500"), b"\x89PNG\r\n\x1a\nICON0")

            shots = prov.list_screenshots()
            self.assertEqual([s["path"] for s in shots], ["/user/av_contents/photo/PPSA38500/shot1.png"])
            vids = prov.list_videos()
            self.assertEqual([v["path"] for v in vids], ["/user/av_contents/video/PPSA38500/clip1.mp4"])

            with tempfile.TemporaryDirectory() as td:
                dest = Path(td) / "clip1.mp4"
                prov.download_file("/user/av_contents/video/PPSA38500/clip1.mp4", dest)
                self.assertEqual(dest.read_bytes(), b"MP4_VIDEO_BYTES")

            prov.delete_file("/user/av_contents/photo/PPSA38500/shot1.png")
            self.assertEqual(prov.list_screenshots(), [])
        finally:
            prov.close()
            srv.close()

    def test_ftp_provider_mlsd_and_circuit_breaker(self) -> None:
        files, dirs = self._build_fixture()
        srv = _MockFtpServer(files, dirs, enable_mlsd=True)
        prov = FtpProvider("127.0.0.1", srv.port, timeout=2.0)
        try:
            shots = prov.list_screenshots()
            self.assertEqual(len(shots), 1)
            self.assertGreater(shots[0]["mtime"], 0)
        finally:
            prov.close()
            srv.close()

        # Closed port trips circuit breaker after 2 network failures
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            closed_port = s.getsockname()[1]
        dead = FtpProvider("127.0.0.1", closed_port, timeout=1.0)
        self.assertFalse(dead.probe_online())
        for _ in range(2):
            with self.assertRaises(Exception):
                dead.list_dir("/")
        with self.assertRaises(Exception) as ctx:
            dead.list_dir("/")
        self.assertIn("circuit_open", str(ctx.exception))


class TestStandaloneSaveSync(unittest.TestCase):
    def test_legacy_settings_cannot_select_an_external_engine(self) -> None:
        with tempfile.TemporaryDirectory() as td, patch.object(db_mod, "DB_PATH", Path(td) / "pv.db"):
            db_mod.init_db()
            db_mod.set_setting("provider", "ps5upload")
            db_mod.set_setting("engine_url", "http://127.0.0.1:19113")
            db_mod.set_setting("console_addr", "192.0.2.10")
            cfg = get_connection_config()
            self.assertEqual(cfg["provider"], "ftp")
            self.assertNotIn("engine_url", cfg)
            self.assertIsInstance(create_provider(), FtpProvider)
        self.assertEqual(normalize_save_root("/exports/saves/"), "/exports/saves")
        for path in ("/", "../saves", "/exports/../saves", "/exports\r\nNOOP"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                normalize_save_root(path)

    def test_standalone_downloads_a_save_once_and_preserves_it_after_bad_export(self) -> None:
        from test_gta6save import _build_synthetic_gta6_save

        root = "/exports"
        uid_hex = "00000007"
        folder = f"{root}/{uid_hex}/PPSA38500"
        valid_path = f"{folder}/SARC0003"
        bad_path = f"{folder}/broken.zip"
        backup = _build_synthetic_gta6_save()
        srv = _MockFtpServer(
            {valid_path: backup, bad_path: b"invalid ZIP"},
            {folder: ["SARC0003", "broken.zip"]},
            enable_mlsd=True,
        )
        self.addCleanup(srv.close)
        cfg = {"ftp_save_root": root, "console_addr": "127.0.0.1", "ftp_port": srv.port}
        cli = FtpProvider("127.0.0.1", srv.port, timeout=2.0)
        self.addCleanup(cli.close)
        with tempfile.TemporaryDirectory() as td, patch.object(db_mod, "DB_PATH", Path(td) / "pv.db"):
            db_mod.init_db()
            with patch.object(cli, "read_bytes", wraps=cli.read_bytes) as read:
                result = scan_ftp_saves(cli, cfg, 7, uid_hex)
                self.assertEqual(result["slots_updated"], 1)
                self.assertEqual(len(result["warnings"]), 1)
                self.assertEqual(srv.files[valid_path], backup)
                read.reset_mock()
                result = scan_ftp_saves(cli, cfg, 7, uid_hex)
                self.assertEqual(result["slots_updated"], 0)
                read.assert_called_once_with(bad_path, max_bytes=len(srv.files[bad_path]))
            with self.assertRaises(ProviderError):
                scan_ftp_saves(cli, cfg, 8, uid_hex)
            with db_mod.db_session() as conn:
                self.assertEqual(conn.execute("SELECT uid,slot_name FROM user_game_saves").fetchone()[:], (7, "SARC0003"))


class TestStorageProfilesAndMedia(unittest.TestCase):
    def test_profiles_resize_and_unlimited_cache(self) -> None:
        self.assertEqual(STORAGE_PROFILES["lite"]["screenshot_max_width"], 1920)
        self.assertFalse(STORAGE_PROFILES["lite"]["auto_archive_videos"])
        self.assertEqual(STORAGE_PROFILES["lite"]["video_cache_limit_mb"], 2048)
        self.assertEqual(STORAGE_PROFILES["archive"]["video_cache_limit_mb"], 0)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / "shot.png"
            Image.new("RGB", (3840, 2160), (20, 120, 220)).save(src)

            full_out = tmp / "full.jpg"
            full_thumb = tmp / "full_t.jpg"
            w0, h0, _ = media_mod.convert_screenshot(src, full_out, full_thumb, max_width=0)
            self.assertEqual((w0, h0), (3840, 2160))

            lite_out = tmp / "lite.jpg"
            lite_thumb = tmp / "lite_t.jpg"
            w1, h1, _ = media_mod.convert_screenshot(src, lite_out, lite_thumb, max_width=1920)
            self.assertEqual((w1, h1), (1920, 1080))

            db_file = tmp / "pv.db"
            vid_dir = tmp / "media" / "videos"
            vid_dir.mkdir(parents=True, exist_ok=True)
            vfile = vid_dir / "old.mp4"
            vfile.write_bytes(b"X" * 2048)

            with patch.object(db_mod, "DB_PATH", db_file), patch.object(media_mod, "DATA_DIR", tmp):
                db_mod.init_db()
                db_mod.set_setting("video_cache_limit_mb", 0)
                with db_mod.db_session(write=True) as conn:
                    conn.execute(
                        """
                        INSERT INTO media (id, kind, title_id, filename, ps5_path, ps5_exists, ps5_size,
                                           local_path, local_size, archived, favorited, captured_at, created_at)
                        VALUES ('m1', 'video', 'PPSA38500', 'old.mp4', '/user/av/old.mp4', 1, 2048,
                                'media/videos/old.mp4', 2048, 1, 0, 1000, 1000)
                        """
                    )
                res = media_mod.enforce_video_cache_limit()
                self.assertEqual(res["evicted"], 0)
                self.assertTrue(vfile.is_file())


try:
    from fastapi.testclient import TestClient
    import backend.main as main_mod

    HAS_FASTAPI = True
except Exception:
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx not installed in local interpreter")
class TestAdminPinAndEndpoints(unittest.TestCase):
    def test_admin_pin_protects_mutations_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_file = tmp / "pv.db"
            with (
                patch.object(main_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "DB_PATH", db_file),
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(media_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "ADMIN_PIN", "4242"),
            ):
                db_mod.init_db()
                client = TestClient(main_mod.app)

                # Read endpoints stay open
                r_st = client.get("/api/status")
                self.assertEqual(r_st.status_code, 200)
                self.assertTrue(r_st.json()["auth_required"])
                self.assertEqual(client.get("/api/games").status_code, 200)
                self.assertEqual(client.get("/api/connection").status_code, 200)

                # PIN verification
                self.assertEqual(client.post("/api/auth/verify", json={"pin": "wrong"}).status_code, 401)
                self.assertEqual(client.post("/api/auth/verify", json={"pin": "4242"}).status_code, 200)

                # Mutations blocked without PIN
                self.assertEqual(client.post("/api/sync").status_code, 401)
                self.assertEqual(client.patch("/api/settings", json={"storage_profile": "lite"}).status_code, 401)
                self.assertEqual(client.put("/api/connection", json={"provider": "ftp", "console_addr": "192.168.1.9"}).status_code, 401)

                # Succeeds with X-Admin-Pin
                hdr = {"X-Admin-Pin": "4242"}
                r_set = client.patch("/api/settings", json={"storage_profile": "lite"}, headers=hdr)
                self.assertEqual(r_set.status_code, 200)
                self.assertEqual(r_set.json()["settings"]["storage_profile"], "lite")
                self.assertEqual(r_set.json()["settings"]["screenshot_max_width"], 1920)
                self.assertEqual(r_set.json()["settings"]["video_cache_limit_mb"], 2048)

                r_arch = client.patch("/api/settings", json={"storage_profile": "archive"}, headers=hdr)
                self.assertEqual(r_arch.status_code, 200)
                self.assertEqual(r_arch.json()["settings"]["video_cache_limit_mb"], 0)

    def test_frontend_versioning_and_ui_theme_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_file = tmp / "pv.db"
            with (
                patch.object(main_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "DB_PATH", db_file),
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(media_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "ADMIN_PIN", "4242"),
            ):
                db_mod.init_db()
                client = TestClient(main_mod.app)

                r_root = client.get("/")
                self.assertEqual(r_root.status_code, 200)
                self.assertIn("no-cache", r_root.headers.get("cache-control", ""))
                self.assertIn(f"{main_mod.FRONTEND_MOUNT}/css/app.css", r_root.text)
                self.assertIn(f"{main_mod.FRONTEND_MOUNT}/js/app.js", r_root.text)

                r_api_js = client.get(f"{main_mod.FRONTEND_MOUNT}/js/api.js")
                self.assertEqual(r_api_js.status_code, 200)
                self.assertIn("immutable", r_api_js.headers.get("cache-control", ""))
                self.assertIn("getConnection", r_api_js.text)

                hdr = {"X-Admin-Pin": "4242"}
                r_th = client.patch("/api/settings", json={"ui_theme": "cosmic-red"}, headers=hdr)
                self.assertEqual(r_th.status_code, 200)
                self.assertEqual(r_th.json()["settings"]["ui_theme"], "cosmic-red")
                self.assertEqual(client.get("/api/storage").json()["settings"]["ui_theme"], "cosmic-red")
                self.assertEqual(client.get("/api/status").json()["ui_theme"], "cosmic-red")

                r_bad = client.patch("/api/settings", json={"ui_theme": "not-a-theme"}, headers=hdr)
                self.assertEqual(r_bad.status_code, 422)

                r_white = client.patch("/api/settings", json={"ui_theme": "ps5-white"}, headers=hdr)
                self.assertEqual(r_white.status_code, 200)
                self.assertEqual(r_white.json()["settings"]["ui_theme"], "ps5-white")
                self.assertEqual(client.get("/api/status").json()["ui_theme"], "ps5-white")

    def test_v24_cleanup_manifest_lite_exclusion_delete_and_range_416(self) -> None:
        class _FakeProvider:
            def __init__(self) -> None:
                self.deleted: list[str] = []

            def capabilities(self) -> dict:
                return {"mode": "ftp", "launch": False, "delete_remote": True, "live_title": False, "activity_log": False}

            def probe_online(self) -> bool:
                return True

            def delete_file(self, path: str, missing_ok: bool = False) -> None:
                self.deleted.append(path)

            def close(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_file = tmp / "pv.db"
            ss_dir = tmp / "media" / "screenshots"
            vid_dir = tmp / "media" / "videos"
            th_dir = tmp / "media" / "thumbs"
            as_dir = tmp / "assets"
            for d in (ss_dir, vid_dir, th_dir, as_dir):
                d.mkdir(parents=True, exist_ok=True)
            fake_cli = _FakeProvider()

            with (
                patch.object(main_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "DB_PATH", db_file),
                patch.object(main_mod, "SCREENSHOTS_DIR", ss_dir),
                patch.object(main_mod, "VIDEOS_DIR", vid_dir),
                patch.object(main_mod, "THUMBS_DIR", th_dir),
                patch.object(main_mod, "ASSETS_DIR", as_dir),
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(media_mod, "DATA_DIR", tmp),
                patch.object(queries_mod, "DATA_DIR", tmp),
                patch.object(main_mod, "ADMIN_PIN", "4242"),
                patch.object(main_mod, "create_provider", return_value=fake_cli),
            ):
                db_mod.init_db()
                (ss_dir / "lite.jpg").write_bytes(b"LITE_IMG")
                (vid_dir / "full.mp4").write_bytes(b"0123456789ABCDEF")
                with db_mod.db_session(write=True) as conn:
                    conn.execute(
                        "INSERT INTO games(title_id, name, is_installed, is_game) VALUES ('PPSA11111', 'Test Game', 1, 1)"
                    )
                    conn.execute(
                        """
                        INSERT INTO media(id, kind, title_id, filename, ps5_path, ps5_exists, ps5_size,
                                          local_path, local_size, archive_quality, archived, captured_at, created_at)
                        VALUES
                        ('m_lite', 'screenshot', 'PPSA11111', 'lite.png', '/user/av/lite.png', 1, 5000,
                         'media/screenshots/lite.jpg', 8, 'lite', 1, 1000, 1000),
                        ('m_full', 'video', 'PPSA11111', 'full.mp4', '/user/av/full.mp4', 1, 16000,
                         'media/videos/full.mp4', 16, 'full', 1, 2000, 2000),
                        ('m_unarch', 'video', 'PPSA11111', 'unarch.mp4', '/user/av/unarch.mp4', 1, 9000,
                         NULL, 0, 'full', 0, 3000, 3000)
                        """
                    )

                client = TestClient(main_mod.app)
                hdr = {"X-Admin-Pin": "4242"}

                # Non-numeric Range returns 416
                r_416 = client.get("/api/media/m_full/file", headers={"Range": "bytes=abc-def"})
                self.assertEqual(r_416.status_code, 416)

                # Cleanup preview excludes Lite compressed screenshot and locks manifest_id
                r_prev = client.get("/api/storage/ps5-cleanup/preview?kind=all&older_than_days=0")
                self.assertEqual(r_prev.status_code, 200)
                pj = r_prev.json()
                self.assertEqual(pj["count"], 1)
                self.assertEqual(pj["excluded_lite"], 1)
                self.assertTrue(pj["manifest_id"])

                # Mismatched manifest_id yields 409
                r_stale = client.post(
                    "/api/storage/ps5-cleanup",
                    json={"confirm": True, "kind": "all", "older_than_days": 0, "manifest_id": "stale-id"},
                    headers=hdr,
                )
                self.assertEqual(r_stale.status_code, 409)

                # Valid manifest deletes only m_full on PS5, never m_lite
                r_exec = client.post(
                    "/api/storage/ps5-cleanup",
                    json={"confirm": True, "kind": "all", "older_than_days": 0, "manifest_id": pj["manifest_id"]},
                    headers=hdr,
                )
                self.assertEqual(r_exec.status_code, 200)
                self.assertEqual(r_exec.json()["deleted"], 1)
                self.assertEqual(fake_cli.deleted, ["/user/av/full.mp4"])

                # Unarchived DELETE?scope=ps5 deletes row cleanly (no zombie row)
                r_del = client.delete("/api/media/m_unarch?scope=ps5", headers=hdr)
                self.assertEqual(r_del.status_code, 200)
                with db_mod.db_session() as conn:
                    self.assertIsNone(conn.execute("SELECT 1 FROM media WHERE id = 'm_unarch'").fetchone())


class TestFtpDeleteAndUserIsolation(unittest.TestCase):
    def test_ftp_delete_550_failure_vs_missing_ok(self) -> None:
        from unittest.mock import MagicMock

        prov = FtpProvider("127.0.0.1", 2121)
        fake_ftp = MagicMock()
        fake_ftp.voidcmd.return_value = "200 OK"
        fake_ftp.delete.side_effect = ftplib.error_perm("550 Delete forbidden")
        prov._ftp = fake_ftp
        with self.assertRaises(ProviderError):
            prov.delete_file("/data/test.mp4")

        fake_ftp.delete.side_effect = ftplib.error_perm("550 No such file or directory")
        self.assertIsNone(prov._run_ftp(lambda ftp: ftp.delete("/data/missing.mp4"), missing_ok=True))

    def test_lru_cache_never_evicts_nas_only_or_leased(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            vdir = tmp / "media" / "videos"
            vdir.mkdir(parents=True, exist_ok=True)
            db_file = tmp / "pv.db"
            (vdir / "nas_only.mp4").write_bytes(b"A" * 2_000_000)
            (vdir / "leased.mp4").write_bytes(b"B" * 2_000_000)
            (vdir / "evictable.mp4").write_bytes(b"C" * 2_000_000)

            with (
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(media_mod, "DATA_DIR", tmp),
            ):
                db_mod.init_db()
                with db_mod.db_session(write=True) as conn:
                    db_mod.set_setting("video_cache_limit_mb", 3, conn=conn)
                    conn.execute(
                        """
                        INSERT INTO media(id, kind, title_id, filename, ps5_path, ps5_exists, ps5_size,
                                          local_path, local_size, archived, favorited, captured_at, last_accessed_at, created_at)
                        VALUES
                        ('m_nasonly', 'video', 'PPSA1', 'nas_only.mp4', '/user/av/1.mp4', 0, 2000000,
                         'media/videos/nas_only.mp4', 2000000, 1, 0, 100, 100, 100),
                        ('m_leased', 'video', 'PPSA1', 'leased.mp4', '/user/av/2.mp4', 1, 2000000,
                         'media/videos/leased.mp4', 2000000, 1, 0, 200, 200, 200),
                        ('m_evict', 'video', 'PPSA1', 'evictable.mp4', '/user/av/3.mp4', 1, 2000000,
                         'media/videos/evictable.mp4', 2000000, 1, 0, 300, 300, 300)
                        """
                    )

                res = media_mod.enforce_video_cache_limit(active_leases={"m_leased"})
                self.assertEqual(res["evicted"], 1)
                self.assertTrue((vdir / "nas_only.mp4").is_file())
                self.assertTrue((vdir / "leased.mp4").is_file())
                self.assertFalse((vdir / "evictable.mp4").is_file())

    def test_user_scope_isolation_and_unlock_moment_correlation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_file = tmp / "pv.db"
            (tmp / "media" / "screenshots").mkdir(parents=True, exist_ok=True)
            (tmp / "media" / "videos").mkdir(parents=True, exist_ok=True)
            (tmp / "media" / "screenshots" / "u1.jpg").write_bytes(b"SHOT")
            (tmp / "media" / "videos" / "clip15.mp4").write_bytes(b"CLIP")
            (tmp / "media" / "videos" / "long300.mp4").write_bytes(b"LONG")

            with (
                patch.object(db_mod, "DB_PATH", db_file),
                patch.object(queries_mod, "DATA_DIR", tmp),
            ):
                db_mod.init_db()
                earned_ts = 1_750_000_000
                groups_json = json.dumps(
                    [
                        {"id": "0000", "name": "Base", "is_base": True, "icon_path": ""},
                        {"id": "0001", "name": "DLC", "is_base": False, "icon_path": ""},
                    ]
                )
                with db_mod.db_session(write=True) as conn:
                    conn.execute(
                        "INSERT INTO profile(uid, uid_hex, username) VALUES (101, '00000065', 'Alice'), (202, '000000ca', 'Bob')"
                    )
                    conn.execute(
                        "INSERT INTO games(title_id, name, is_installed, is_game, trophy_set_id) VALUES ('PPSA99999', 'Odyssey', 1, 1, 'NPWR99999_00')"
                    )
                    conn.execute(
                        "INSERT INTO user_games(uid, title_id, playtime_seconds, last_played_at) VALUES (101, 'PPSA99999', 7200, 1750000100), (202, 'PPSA99999', 300, 1750000050)"
                    )
                    conn.execute(
                        """
                        INSERT INTO trophy_sets(np_comm_id, title_id, name, groups_json, total_count, platinum_total, gold_total, silver_total, bronze_total)
                        VALUES ('NPWR99999_00', 'PPSA99999', 'Odyssey', ?, 4, 1, 1, 0, 2)
                        """,
                        (groups_json,),
                    )
                    conn.execute(
                        """
                        INSERT INTO user_trophy_sets(uid, np_comm_id, total_count, earned_count, platinum_earned, platinum_total, gold_earned, gold_total, bronze_earned, bronze_total, progress_pct, last_earned_at)
                        VALUES
                        (101, 'NPWR99999_00', 4, 1, 0, 1, 1, 1, 0, 2, 75, ?),
                        (202, 'NPWR99999_00', 4, 0, 0, 1, 0, 1, 0, 2, 0, 0)
                        """,
                        (earned_ts,),
                    )
                    conn.execute(
                        """
                        INSERT INTO trophies(np_comm_id, trophy_id, group_id, grade, hidden, name, detail)
                        VALUES
                        ('NPWR99999_00', 0, '0000', 'platinum', 0, 'Plat', 'All base'),
                        ('NPWR99999_00', 1, '0000', 'gold', 0, 'Boss', 'Defeat boss'),
                        ('NPWR99999_00', 2, '0001', 'bronze', 0, 'DLC Trial', 'Finish trial'),
                        ('NPWR99999_00', 3, '0000', 'bronze', 0, 'Intro', 'Finish intro')
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO user_trophies(uid, np_comm_id, trophy_id, earned, earned_at, pinned)
                        VALUES
                        (101, 'NPWR99999_00', 0, 0, 0, 0),
                        (101, 'NPWR99999_00', 1, 1, ?, 0),
                        (101, 'NPWR99999_00', 2, 0, 0, 1),
                        (101, 'NPWR99999_00', 3, 0, 0, 0)
                        """,
                        (earned_ts,),
                    )
                    conn.execute(
                        """
                        INSERT INTO media(id, kind, title_id, filename, ps5_path, ps5_exists, local_path, archived, captured_at, duration_sec, created_at)
                        VALUES
                        ('ms1', 'screenshot', 'PPSA99999', 'u1.jpg', '/user/av/u1.jpg', 1, 'media/screenshots/u1.jpg', 1, ?, 0, 1),
                        ('mv15', 'video', 'PPSA99999', 'clip15.mp4', '/user/av/clip15.mp4', 1, 'media/videos/clip15.mp4', 1, ?, 15.0, 2),
                        ('mv300', 'video', 'PPSA99999', 'long300.mp4', '/user/av/long300.mp4', 1, 'media/videos/long300.mp4', 1, ?, 300.0, 3)
                        """,
                        (earned_ts + 2, earned_ts + 95, earned_ts + 30),
                    )

                alice_games = queries_mod.query_games(101)
                bob_games = queries_mod.query_games(202)
                self.assertEqual(alice_games["total_playtime_seconds"], 7200)
                self.assertEqual(bob_games["total_playtime_seconds"], 300)

                alice_det = queries_mod.query_trophy_set_detail("NPWR99999_00", 101)
                bob_det = queries_mod.query_trophy_set_detail("NPWR99999_00", 202)
                # 90 / (90 + 15) = 85%
                self.assertEqual(alice_det["set"]["base_progress_pct"], 85)
                self.assertEqual(alice_det["set"]["remaining_to_platinum"], 1)
                self.assertEqual(bob_det["set"]["earned_count"], 0)
                gold_t = next(x for x in alice_det["trophies"] if x["trophy_id"] == 1)
                self.assertEqual([m["id"] for m in gold_t["matched_media"]], ["ms1", "mv15"])
                bob_gold_t = next(x for x in bob_det["trophies"] if x["trophy_id"] == 1)
                self.assertEqual(bob_gold_t["matched_media"], [])


if __name__ == "__main__":
    unittest.main()
