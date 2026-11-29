"""Media decoding (HDR JXR -> JPEG), ffmpeg poster thumbnails, and safe LRU cache eviction."""

from __future__ import annotations

import json
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image

from .config import DATA_DIR
from .db import db_session, get_int_setting

_BT2020_TO_BT709 = np.array(
    [
        [1.6605, -0.5876, -0.0728],
        [-0.1246, 1.1329, -0.0083],
        [-0.0182, -0.1006, 1.1187],
    ],
    dtype=np.float32,
)


def _pq_to_linear(v: np.ndarray) -> np.ndarray:
    """SMPTE ST 2084 EOTF: signal 0..1 -> linear 0..1 (10000 nits full scale)."""
    m1, m2 = 0.1593017578125, 78.84375
    c1, c2, c3 = 0.8359375, 18.8515625, 18.6875
    v = np.clip(v, 0.0, 1.0) ** (1.0 / m2)
    num = np.maximum(v - c1, 0.0)
    den = np.maximum(c2 - c3 * v, 1e-6)
    return (num / den) ** (1.0 / m1)


def _tone_map(lin: np.ndarray, target_nits: float = 160.0, knee: float = 0.78) -> np.ndarray:
    """Auto-expose HDR linear frame by p99 luminance and soft-clip highlights."""
    nits = lin * 10000.0
    lum = nits.mean(axis=2, keepdims=True)
    p99 = float(np.percentile(lum, 99.0))
    exposure = float(np.clip(target_nits / max(p99, 1.0), 0.08, 3.0))
    x = nits * exposure / 203.0
    y = np.where(x <= knee, x, knee + (1.0 - knee) * (1.0 - np.exp(-(x - knee) / (1.0 - knee))))
    return np.clip(y, 0.0, 1.0)


def _decode_to_rgb_u8(src_path: Path) -> np.ndarray:
    suffix = src_path.suffix.lower()
    if suffix == ".jxr":
        import imagecodecs

        arr = imagecodecs.jpegxr_decode(src_path.read_bytes())
        if arr.ndim == 2:
            arr = np.repeat(arr[:, :, None], 3, axis=2)
        if arr.shape[2] > 3:
            arr = arr[:, :, :3]
        if arr.dtype == np.uint16:
            sig = arr.astype(np.float32) / 65535.0
            lin = _tone_map(_pq_to_linear(sig))
            lin = np.clip(lin @ _BT2020_TO_BT709.T, 0.0, 1.0)
            return (lin ** (1.0 / 2.2) * 255.0 + 0.5).astype(np.uint8)
        return np.clip(arr, 0, 255).astype(np.uint8)

    with Image.open(src_path) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def convert_screenshot(
    src_path: Path, full_dest: Path, thumb_dest: Path, max_width: int = 0
) -> tuple[int, int, int]:
    """Decode PS5 screenshot (.jxr/.jpg/.png) and write full JPEG + 640px thumbnail."""
    rgb = _decode_to_rgb_u8(src_path)
    img = Image.fromarray(rgb, mode="RGB")
    if max_width and max_width > 0 and img.width > max_width:
        new_h = max(1, int(round(img.height * (max_width / img.width))))
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
    width, height = img.size

    full_dest.parent.mkdir(parents=True, exist_ok=True)
    thumb_dest.parent.mkdir(parents=True, exist_ok=True)

    img.save(full_dest, format="JPEG", quality=90, subsampling=0, optimize=True)

    thumb = img
    if width > 640:
        thumb_h = max(1, int(round(height * (640.0 / width))))
        thumb = img.resize((640, thumb_h), Image.Resampling.LANCZOS)
    thumb.save(thumb_dest, format="JPEG", quality=84, optimize=True)

    return width, height, full_dest.stat().st_size


def convert_hero_image(src_bytes: bytes, dest_path: Path, max_width: int = 1920) -> Path | None:
    """Convert raw PS5 pic0/pic1 bytes to web hero artwork (preserving alpha if PNG has transparency)."""
    try:
        with Image.open(BytesIO(src_bytes)) as raw:
            has_alpha = False
            if raw.mode in ("RGBA", "LA") or (raw.mode == "P" and "transparency" in raw.info):
                rgba = raw.convert("RGBA")
                min_a, _ = rgba.getchannel("A").getextrema()
                has_alpha = min_a < 250
                img = rgba if has_alpha else rgba.convert("RGB")
            else:
                img = raw.convert("RGB")

            if img.width > max_width:
                new_h = max(1, int(round(img.height * (max_width / img.width))))
                img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)

            if has_alpha:
                out_path = dest_path.with_suffix(".png")
                out_path.parent.mkdir(parents=True, exist_ok=True)
                img.save(out_path, format="PNG", optimize=True)
                return out_path
            out_path = dest_path.with_suffix(".jpg")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            img.save(out_path, format="JPEG", quality=88, optimize=True)
            return out_path
    except Exception:
        return None


def probe_video_meta(video_path: Path) -> tuple[int, int, float, float]:
    """Return (width, height, duration_sec, start_time_sec) via ffprobe."""
    width = 0
    height = 0
    duration = 0.0
    start_time = 0.0

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if probe.returncode == 0 and probe.stdout:
        try:
            meta = json.loads(probe.stdout)
            fmt = meta.get("format") or {}
            duration = float(fmt.get("duration") or 0.0)
            start_time = float(fmt.get("start_time") or 0.0)
            for s in meta.get("streams") or []:
                if s.get("codec_type") == "video":
                    width = int(s.get("width") or 0)
                    height = int(s.get("height") or 0)
                    if not duration and s.get("duration"):
                        duration = float(s["duration"])
                    if abs(start_time) <= 1.0 and s.get("start_time"):
                        start_time = float(s["start_time"])
                    break
        except (ValueError, TypeError):
            pass
    return width, height, duration, start_time


def normalize_video_timestamps(video_path: Path) -> bool:
    """Losslessly reset PS5 ring-buffer video timestamps to start near 0s if offset > 1s."""
    _, _, _, start_time = probe_video_meta(video_path)
    if abs(start_time) <= 1.0:
        return False

    suffix = video_path.suffix.lower()
    tmp = video_path.with_name(f"{video_path.stem}.fix{video_path.suffix}")
    if suffix in (".webm", ".mkv"):
        extra = ["-cues_to_front", "1"]
    else:
        extra = ["-movflags", "+faststart"]

    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-map",
                "0:v?",
                "-map",
                "0:a?",
                "-c",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
                *extra,
                str(tmp),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if res.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            _, _, _, new_start = probe_video_meta(tmp)
            if abs(new_start) <= 1.0:
                tmp.replace(video_path)
                return True
        return False
    finally:
        tmp.unlink(missing_ok=True)


def process_video(video_path: Path, thumb_dest: Path) -> tuple[int, int, float]:
    """Normalize ring-buffer timestamps, probe metadata, and extract a 640px poster JPEG."""
    normalize_video_timestamps(video_path)
    width, height, duration, _ = probe_video_meta(video_path)

    thumb_dest.parent.mkdir(parents=True, exist_ok=True)
    seek = "2" if duration == 0 or duration > 3.0 else "0"
    for ss in (seek, "0") if seek != "0" else ("0",):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                ss,
                "-i",
                str(video_path),
                "-vframes",
                "1",
                "-vf",
                "scale=640:-2",
                "-q:v",
                "4",
                str(thumb_dest),
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if thumb_dest.exists() and thumb_dest.stat().st_size > 0:
            break

    return width, height, round(duration, 2)


def repair_archived_videos() -> int:
    """One-pass in-place repair for previously archived videos with non-zero start timestamps."""
    repaired = 0
    with db_session() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, local_path FROM media WHERE kind = 'video' AND archived = 1 AND local_path IS NOT NULL AND local_path != ''"
            ).fetchall()
        ]
    for r in rows:
        fp = DATA_DIR / r["local_path"]
        if not fp.is_file():
            continue
        if normalize_video_timestamps(fp):
            w, h, dur, _ = probe_video_meta(fp)
            sz = fp.stat().st_size
            with db_session(write=True) as conn:
                conn.execute(
                    "UPDATE media SET local_size = ?, width = ?, height = ?, duration_sec = ? WHERE id = ?",
                    (sz, w, h, round(dur, 2), r["id"]),
                )
            repaired += 1
    return repaired


def _video_lru_candidates(conn) -> tuple[int, list[dict]]:
    rows = conn.execute(
        """
        SELECT id, local_path, local_size, favorited, ps5_exists,
               COALESCE(NULLIF(last_accessed_at, 0), captured_at, created_at) AS lru_ts
        FROM media
        WHERE kind = 'video' AND archived = 1 AND local_path IS NOT NULL AND local_path != ''
        ORDER BY lru_ts ASC, captured_at ASC
        """
    ).fetchall()
    total_bytes = 0
    items: list[dict] = []
    for r in rows:
        fp = DATA_DIR / r["local_path"]
        sz = fp.stat().st_size if fp.exists() else int(r["local_size"] or 0)
        total_bytes += sz
        items.append({**dict(r), "_size": sz, "_path": fp})
    return total_bytes, items


def preview_video_cache_eviction(limit_mb: int, active_leases: Iterable[str] = ()) -> dict:
    """Dry-run LRU cache eviction impact without deleting any files."""
    if limit_mb <= 0:
        return {"would_evict": 0, "would_free_bytes": 0, "protected_remaining": 0}
    limit_bytes = limit_mb * 1024 * 1024
    leases = set(active_leases)
    with db_session() as conn:
        total_bytes, rows = _video_lru_candidates(conn)
    if total_bytes <= limit_bytes:
        return {"would_evict": 0, "would_free_bytes": 0, "protected_remaining": 0}
    evict = 0
    freed = 0
    rem = total_bytes
    for r in rows:
        if rem <= limit_bytes:
            break
        # Never evict favorited, active leases, or the last remaining copy (ps5_exists = 0)
        if int(r["favorited"] or 0) == 1 or int(r["ps5_exists"] or 0) == 0 or r["id"] in leases:
            continue
        evict += 1
        freed += r["_size"]
        rem = max(0, rem - r["_size"])
    return {
        "would_evict": evict,
        "would_free_bytes": freed,
        "protected_remaining": max(0, rem - limit_bytes),
    }


def enforce_video_cache_limit(active_leases: Iterable[str] = ()) -> dict:
    """Evict oldest un-favorited archived video files ONLY when PS5 copy still exists."""
    limit_mb = get_int_setting("video_cache_limit_mb", 10240)
    if limit_mb <= 0:
        return {"evicted": 0, "freed_bytes": 0, "remaining_bytes": 0, "skipped_last_copy": 0}
    limit_bytes = limit_mb * 1024 * 1024
    leases = set(active_leases)

    evicted_count = 0
    freed_bytes = 0
    skipped_last_copy = 0

    with db_session(write=True) as conn:
        total_bytes, rows = _video_lru_candidates(conn)
        if total_bytes <= limit_bytes:
            return {
                "evicted": 0,
                "freed_bytes": 0,
                "remaining_bytes": total_bytes,
                "skipped_last_copy": 0,
            }

        for r in rows:
            if total_bytes <= limit_bytes:
                break
            if int(r["favorited"] or 0) == 1 or r["id"] in leases:
                continue
            if int(r["ps5_exists"] or 0) == 0:
                skipped_last_copy += 1
                continue
            fp = r["_path"]
            sz = r["_size"]
            if fp.exists():
                try:
                    fp.unlink()
                except OSError:
                    continue
            conn.execute(
                "UPDATE media SET local_path = NULL, local_size = 0, archived = 0 WHERE id = ?",
                (r["id"],),
            )
            total_bytes = max(0, total_bytes - sz)
            evicted_count += 1
            freed_bytes += sz

    return {
        "evicted": evicted_count,
        "freed_bytes": freed_bytes,
        "remaining_bytes": total_bytes,
        "skipped_last_copy": skipped_last_copy,
    }
