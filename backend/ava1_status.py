"""Direct read-only status, pairing, and read-only FS queries via playvault-ava1-probe."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path

from .config import AVA1_PORT, DATA_DIR

PROBE_BIN = os.environ.get("AVA1_PROBE_BIN", "playvault-ava1-probe")
PAIR_SESSION_TTL_SEC = 55.0

_TITLE_ID = re.compile(r"(?:PPSA|CUSA)[0-9]{5}\Z")
_PAIR_CODE_RE = re.compile(r"[0-9]{6}\Z")
_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}\Z")

_PAIR_LOCK = threading.Lock()
_ACTIVE_PAIR: dict | None = None


def _state_dir() -> Path:
    return DATA_DIR / "ava1"


def _format_endpoint(host: str, port: int) -> tuple[str | None, dict | None]:
    if not host or port <= 0 or port > 65535:
        return None, {"state": "disabled", "reason": "disabled"}
    try:
        ip = ipaddress.ip_address(host.strip())
    except ValueError:
        return None, {
            "state": "invalid_address",
            "reason": "invalid_address",
            "detail": "PS5 helper address must be a valid IPv4 or IPv6 address",
        }
    endpoint = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
    return endpoint, None


def _observation(value: object) -> dict:
    if isinstance(value, dict):
        state = value.get("state")
        tid = value.get("title_id")
        if state == "game" and isinstance(tid, str) and _TITLE_ID.fullmatch(tid):
            return {"state": "game", "title_id": tid}
        if state == "no_reported_title":
            return {"state": state}
    return {"state": "unknown"}


def _extract_error(stdout: bytes, stderr: bytes) -> dict:
    for stream in (stdout, stderr):
        text = stream.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                err = parsed["error"]
                out = {
                    "state": str(err.get("state") or "unreachable"),
                    "reason": str(err.get("reason") or "probe_error"),
                    "detail": str(err.get("detail") or "PS5 helper request failed"),
                }
                for key in ("protocol_min", "protocol_max", "protocol_ours"):
                    if isinstance(err.get(key), int):
                        out[key] = err[key]
                return out
    return {
        "state": "unreachable",
        "reason": "probe_error",
        "detail": "PS5 helper probe failed",
    }


def inspect_local_identity() -> dict:
    """Return non-secret local AVA1 identity and pinned peer metadata."""
    state = _state_dir()
    key_path = state / "playvault-identity"
    peers_path = state / "playvault-peers"
    try:
        res = subprocess.run(
            [PROBE_BIN, "identity", str(state), "--json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
            check=False,
        )
        if res.returncode == 0:
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                return {
                    "probe_available": True,
                    "has_identity": bool(data.get("has_identity")),
                    "paired": bool(data.get("paired")),
                    "client_fingerprint": data.get("client_fingerprint"),
                    "peer_fingerprint": data.get("peer_fingerprint"),
                    "peer_name": data.get("peer_name"),
                }
        err = _extract_error(res.stdout, res.stderr)
        return {
            "probe_available": True,
            "has_identity": key_path.is_file(),
            "paired": False,
            "client_fingerprint": None,
            "peer_fingerprint": None,
            "peer_name": None,
            "error": err,
        }
    except FileNotFoundError:
        return {
            "probe_available": False,
            "has_identity": key_path.is_file(),
            "paired": key_path.is_file() and peers_path.is_file() and peers_path.stat().st_size > 0,
            "client_fingerprint": None,
            "peer_fingerprint": None,
            "peer_name": None,
        }
    except (OSError, subprocess.SubprocessError, ValueError):
        return {
            "probe_available": False,
            "has_identity": key_path.is_file(),
            "paired": False,
            "client_fingerprint": None,
            "peer_fingerprint": None,
            "peer_name": None,
        }


def read_helper_status(host: str, port: int | None = None, *, include_titles: bool = False) -> dict | None:
    """Read live status directly from a paired PS5 helper."""
    effective_port = AVA1_PORT if port is None else int(port or 0)
    if not host or effective_port <= 0:
        return None
    endpoint, err = _format_endpoint(host, effective_port)
    if err or not endpoint:
        return err

    state = _state_dir()
    key_path = state / "playvault-identity"
    peers_path = state / "playvault-peers"
    if not peers_path.is_file():
        return {"state": "not_paired", "reason": "not_paired", "paired": False}
    if not key_path.is_file():
        return {
            "state": "identity_mismatch",
            "reason": "identity_missing",
            "detail": "PlayVault identity key is missing while a paired console key is saved",
            "paired": False,
        }

    try:
        result = subprocess.run(
            [PROBE_BIN, "status", endpoint, str(state), "--json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=24,
            check=False,
        )
        if result.returncode != 0:
            return _extract_error(result.stdout, result.stderr)
        value = json.loads(result.stdout)
        if not isinstance(value, dict) or not isinstance(value.get("node"), dict):
            return {
                "state": "protocol_incompatible",
                "reason": "protocol_error",
                "detail": "PS5 helper returned an unrecognized status payload",
            }
        node = value["node"]
        version = node.get("helper_version")
        firmware = node.get("firmware")
        if not all(isinstance(v, str) and v.strip() for v in (version, firmware)):
            return {
                "state": "protocol_incompatible",
                "reason": "protocol_error",
                "detail": "PS5 helper status is missing version or firmware",
            }
        return {
            "state": "reachable",
            "version": version,
            "firmware": firmware,
            "instance_id": node.get("instance_id"),
            "activity": _observation(value.get("activity")),
            **({"titles": value.get("titles")} if include_titles else {}),
            "focus": _observation(value.get("focus")),
            "save_snapshot_v1": value.get("save_snapshot_v1") if type(value.get("save_snapshot_v1")) is bool else None,
            "client_fingerprint": value.get("client_fingerprint"),
            "peer_fingerprint": value.get("peer_fingerprint"),
        }
    except FileNotFoundError:
        return {
            "state": "probe_missing",
            "reason": "probe_missing",
            "detail": "playvault-ava1-probe binary is not installed in this environment",
        }
    except subprocess.TimeoutExpired:
        return {
            "state": "unreachable",
            "reason": "timeout",
            "detail": "timed out waiting for PS5 helper status",
        }
    except (OSError, subprocess.SubprocessError, ValueError):
        return {
            "state": "unreachable",
            "reason": "probe_error",
            "detail": "failed to query PS5 helper status",
        }


def check_helper(host: str, port: int) -> dict:
    """Probe helper reachability, pairing admission, identity match, and protocol compatibility."""
    endpoint, err = _format_endpoint(host, int(port or 0))
    if err or not endpoint:
        return err or {"state": "disabled", "reason": "disabled"}

    state = _state_dir()
    try:
        res = subprocess.run(
            [PROBE_BIN, "check", endpoint, str(state), "--json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=18,
            check=False,
        )
    except FileNotFoundError:
        return {
            "state": "probe_missing",
            "reason": "probe_missing",
            "detail": "playvault-ava1-probe binary is not installed in this environment",
        }
    except subprocess.TimeoutExpired:
        return {
            "state": "unreachable",
            "reason": "timeout",
            "detail": "timed out waiting for PS5 helper",
        }
    except (OSError, subprocess.SubprocessError):
        return {
            "state": "unreachable",
            "reason": "probe_error",
            "detail": "failed to run PS5 helper check",
        }

    if res.returncode != 0:
        return _extract_error(res.stdout, res.stderr)

    try:
        data = json.loads(res.stdout)
    except ValueError:
        return {
            "state": "protocol_incompatible",
            "reason": "protocol_error",
            "detail": "unexpected probe response",
        }

    admission = str(data.get("admission") or "")
    if admission == "paired":
        status = read_helper_status(host, port=int(port))
        return status or {"state": "reachable", "paired": True}

    if admission in ("pairing_required", "pairing_closed", "console_did_not_request_code"):
        return {
            "state": "pairing_required",
            "reason": admission,
            "paired": False,
            "pinned": bool(data.get("pinned")),
            "client_fingerprint": data.get("client_fingerprint"),
            "peer_fingerprint": data.get("peer_fingerprint"),
        }

    return {
        "state": "protocol_incompatible",
        "reason": "protocol_error",
        "detail": "unrecognized helper admission response",
    }


def _terminate_proc(proc: subprocess.Popen) -> None:
    try:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
    except OSError:
        pass
    for pipe in (proc.stdout, proc.stderr):
        try:
            if pipe and not pipe.closed:
                pipe.close()
        except OSError:
            pass


def _close_active_pair_locked() -> None:
    global _ACTIVE_PAIR
    active = _ACTIVE_PAIR
    _ACTIVE_PAIR = None
    if active is not None:
        _terminate_proc(active["proc"])


def _readline_with_timeout(stream, timeout_sec: float) -> tuple[bool, bytes]:
    box: list[bytes] = []

    def _reader() -> None:
        try:
            box.append(stream.readline())
        except Exception:
            box.append(b"")

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    th.join(timeout=timeout_sec)
    if th.is_alive():
        return False, b""
    return True, box[0] if box else b""


def start_pairing(host: str, port: int, console_key: str | None = None) -> dict:
    """Start a live AVA1 pairing session using PlayVault's own identity."""
    global _ACTIVE_PAIR

    endpoint, err = _format_endpoint(host, int(port or 0))
    if err or not endpoint:
        return err or {"state": "disabled", "reason": "disabled"}

    clean_key: str | None = None
    if console_key is not None and console_key.strip():
        candidate = console_key.strip()
        if not _HEX64_RE.fullmatch(candidate):
            return {
                "state": "invalid_input",
                "reason": "invalid_console_key",
                "detail": "trusted console public key must be 64 hexadecimal characters",
            }
        clean_key = candidate.lower()

    state = _state_dir()
    cmd = [PROBE_BIN, "pair", endpoint, str(state), "--stdin-session", "--json"]
    if clean_key:
        cmd.extend(["--console-key", clean_key])

    with _PAIR_LOCK:
        _close_active_pair_locked()

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        return {
            "state": "probe_missing",
            "reason": "probe_missing",
            "detail": "playvault-ava1-probe binary is not installed in this environment",
        }
    except OSError:
        return {
            "state": "unreachable",
            "reason": "probe_error",
            "detail": "failed to start pairing probe",
        }

    ok, first_line = _readline_with_timeout(proc.stdout, 15.0)
    if not ok:
        _terminate_proc(proc)
        return {
            "state": "unreachable",
            "reason": "timeout",
            "detail": "timed out waiting for PS5 helper pairing handshake",
        }

    if not first_line:
        try:
            _, stderr = proc.communicate(timeout=3.0)
        except subprocess.TimeoutExpired:
            _terminate_proc(proc)
            stderr = b""
        return _extract_error(b"", stderr)

    try:
        payload = json.loads(first_line.decode("utf-8", errors="replace"))
    except ValueError:
        _terminate_proc(proc)
        return {
            "state": "protocol_incompatible",
            "reason": "protocol_error",
            "detail": "unexpected probe output while starting pairing",
        }

    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        _terminate_proc(proc)
        return _extract_error(first_line, b"")

    event = payload.get("event") if isinstance(payload, dict) else None
    if event == "awaiting_code":
        session_id = secrets.token_urlsafe(18)
        with _PAIR_LOCK:
            _close_active_pair_locked()
            _ACTIVE_PAIR = {
                "session_id": session_id,
                "proc": proc,
                "host": host.strip(),
                "port": int(port),
                "expires_at": time.monotonic() + PAIR_SESSION_TTL_SEC,
                "client_fingerprint": payload.get("client_fingerprint"),
            }
        return {
            "state": "awaiting_code",
            "session_id": session_id,
            "client_fingerprint": payload.get("client_fingerprint"),
            "expires_in_sec": int(PAIR_SESSION_TTL_SEC),
        }

    if event == "paired" or (isinstance(payload, dict) and payload.get("paired") is True):
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            _terminate_proc(proc)
        return {
            "state": "paired",
            "paired": True,
            "client_fingerprint": payload.get("client_fingerprint"),
            "peer_fingerprint": payload.get("peer_fingerprint"),
        }

    _terminate_proc(proc)
    return {
        "state": "protocol_incompatible",
        "reason": "protocol_error",
        "detail": "unexpected pairing probe state",
    }


def confirm_pairing(session_id: str, code: str) -> dict:
    """Submit a six-digit on-screen code to the live AVA1 pairing session without logging it."""
    global _ACTIVE_PAIR
    clean_code = code.strip()
    if not _PAIR_CODE_RE.fullmatch(clean_code):
        return {
            "state": "invalid_input",
            "reason": "invalid_code",
            "detail": "pairing code must contain exactly six digits",
        }

    with _PAIR_LOCK:
        active = _ACTIVE_PAIR
        if active is None or active["session_id"] != session_id:
            return {
                "state": "pairing_required",
                "reason": "pairing_expired",
                "detail": "pairing session is no longer active; start pairing again",
            }
        if time.monotonic() > active["expires_at"] or active["proc"].poll() is not None:
            _close_active_pair_locked()
            return {
                "state": "pairing_required",
                "reason": "pairing_expired",
                "detail": "pairing session expired; start pairing again",
            }
        proc = active["proc"]
        _ACTIVE_PAIR = None

    try:
        stdout, stderr = proc.communicate(
            input=(clean_code + "\n").encode("ascii"),
            timeout=18.0,
        )
    except subprocess.TimeoutExpired:
        _terminate_proc(proc)
        return {
            "state": "unreachable",
            "reason": "timeout",
            "detail": "timed out waiting for console pairing confirmation",
        }
    except OSError:
        _terminate_proc(proc)
        return {
            "state": "pairing_required",
            "reason": "pairing_expired",
            "detail": "pairing session closed before confirmation",
        }

    if proc.returncode != 0:
        return _extract_error(stdout, stderr)

    text = stdout.decode("utf-8", errors="replace").strip()
    for line in reversed(text.splitlines()):
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict) and (payload.get("event") == "paired" or payload.get("paired") is True):
            return {
                "state": "paired",
                "paired": True,
                "client_fingerprint": payload.get("client_fingerprint"),
                "peer_fingerprint": payload.get("peer_fingerprint"),
            }
    return {
        "state": "protocol_incompatible",
        "reason": "protocol_error",
        "detail": "pairing confirmation produced an unrecognized reply",
    }


def cancel_pairing(session_id: str | None = None) -> dict:
    """Cancel an active live pairing session."""
    with _PAIR_LOCK:
        if _ACTIVE_PAIR is None:
            return {"ok": True, "cancelled": False}
        if session_id and _ACTIVE_PAIR["session_id"] != session_id:
            return {"ok": True, "cancelled": False}
        _close_active_pair_locked()
        return {"ok": True, "cancelled": True}


def forget_paired_console() -> dict:
    """Forget the pinned console key so the user can intentionally re-pair after a key change."""
    with _PAIR_LOCK:
        _close_active_pair_locked()
    state = _state_dir()
    peers_path = state / "playvault-peers"
    lock_path = state / "playvault-peers.lock"
    removed = False
    if peers_path.is_file():
        peers_path.unlink()
        removed = True
    lock_path.unlink(missing_ok=True)
    return {"ok": True, "removed": removed, "identity": inspect_local_identity()}


class HelperReadError(RuntimeError):
    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


def read_helper_save_snapshot(host: str, port: int, uid_hex: str) -> bytes:
    endpoint, _ = _format_endpoint(host, port)
    if not endpoint or not re.fullmatch(r"[0-9a-f]{8}", uid_hex):
        raise HelperReadError("invalid_input", "invalid PS5 endpoint or profile")
    try:
        result = subprocess.run(
            [PROBE_BIN, "save-snapshot", endpoint, str(_state_dir()), uid_hex, "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=150, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HelperReadError("snapshot_unavailable", "failed to read the PS5 save snapshot") from exc
    if result.returncode:
        error = _extract_error(b"", result.stderr)
        raise HelperReadError(error["reason"], error["detail"])
    return result.stdout


def delete_helper_capture(host: str, port: int, path: str, expected_size: int) -> dict:
    endpoint, _ = _format_endpoint(host, port)
    if not endpoint or expected_size <= 0:
        raise HelperReadError("invalid_input", "无法确认截图或录像原文件")
    try:
        result = subprocess.run(
            [PROBE_BIN, "media-delete", endpoint, str(_state_dir()), path, "--expected-size", str(expected_size), "--json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HelperReadError("delete_unconfirmed", "无法确认清理结果，请先同步再重试") from exc
    if result.returncode:
        error = _extract_error(result.stdout, result.stderr)
        raise HelperReadError(error["reason"], error["detail"])
    try:
        reply = json.loads(result.stdout)
    except (UnicodeError, ValueError):
        reply = None
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise HelperReadError("delete_unconfirmed", "无法确认清理结果，请先同步再重试")
    return {"ok": True}


def read_helper_fs_list(host: str, port: int, path: str) -> dict:
    """Minimal read-only directory listing via AVA1 fs.list (method 33)."""
    endpoint, err = _format_endpoint(host, int(port or 0))
    if err or not endpoint:
        return {"ok": False, "error": err or {"state": "disabled", "reason": "disabled"}}
    state = _state_dir()
    try:
        res = subprocess.run(
            [PROBE_BIN, "fs-list", endpoint, str(state), path, "--json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=25,
            check=False,
        )
    except FileNotFoundError:
        return {"ok": False, "error": {"state": "probe_missing", "reason": "probe_missing"}}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "error": {"state": "unreachable", "reason": "probe_error"}}
    if res.returncode != 0:
        return {"ok": False, "error": _extract_error(res.stdout, res.stderr)}
    try:
        data = json.loads(res.stdout)
        if not isinstance(data, dict) or data.get("path") != path or not isinstance(data.get("entries"), list):
            raise ValueError("invalid AVA1 directory listing")
        return {"ok": True, "path": path, "entries": data["entries"]}
    except ValueError:
        return {"ok": False, "error": {"state": "protocol_incompatible", "reason": "protocol_error"}}


def read_helper_fs_bytes(
    host: str,
    port: int,
    path: str,
    max_bytes: int = 4 * 1024 * 1024,
    unsafe_read: bool = False,
    timeout_sec: float = 30.0,
) -> bytes:
    """Minimal read-only file read via AVA1 fs.read (method 38)."""
    endpoint, err = _format_endpoint(host, int(port or 0))
    if err or not endpoint:
        raise RuntimeError(str((err or {}).get("detail") or "AVA1 helper is disabled"))
    state = _state_dir()
    cmd = [
        PROBE_BIN,
        "fs-read",
        endpoint,
        str(state),
        path,
        "--max-bytes",
        str(int(max_bytes)),
        "--json",
    ]
    if unsafe_read:
        cmd.append("--unsafe-read")
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_sec,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("playvault-ava1-probe is missing") from exc
    except subprocess.SubprocessError as exc:
        raise RuntimeError("AVA1 read-only fs-read failed") from exc
    if res.returncode != 0:
        parsed = _extract_error(b"", res.stderr)
        raise HelperReadError(parsed["reason"], parsed["detail"])
    return res.stdout


def stream_helper_file(host: str, port: int, path: str, output, limit: int, timeout_sec: float) -> None:
    """Direct bounded subprocess output to an application-owned temporary file."""
    endpoint, _ = _format_endpoint(host, port)
    if not endpoint:
        raise RuntimeError("AVA1 helper is disabled")
    try:
        res = subprocess.run(
            [PROBE_BIN, "fs-read", endpoint, str(_state_dir()), path,
             "--max-bytes", str(limit), "--stream", "--json"],
            stdout=output, stderr=subprocess.PIPE, timeout=timeout_sec, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("AVA1 file transfer failed or timed out") from exc
    if res.returncode:
        error = _extract_error(b"", res.stderr)
        raise HelperReadError(error["reason"], error["detail"])
