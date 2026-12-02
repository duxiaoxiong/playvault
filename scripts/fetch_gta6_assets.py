#!/usr/bin/env python3
"""Optional local asset-pack fetcher for PlayVault GTA VI Progress Hub.

Downloads community-maintained character avatars, weapon art, and vehicle art
into a local directory (outside git) and optionally pushes them to your NAS
PlayVault data directory (`/volume2/docker/ps5/playvault/data/game_assets/PPSA38500`).

Usage:
    python3 scripts/fetch_gta6_assets.py --out /tmp/gta6_assets --sync-nas nas:/volume2/docker/ps5/playvault/data/game_assets/PPSA38500
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

UA = {"User-Agent": "PlayVault-AssetFetcher/1.0"}


def _github_tree(repo: str, branch: str = "main") -> list[str]:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1",
        headers=UA,
    )
    data = json.loads(urllib.request.urlopen(req, timeout=20).read())
    return [x["path"] for x in data.get("tree", []) if x.get("type") == "blob"]


def _download(url: str, dest: Path) -> bool:
    if dest.is_file() and dest.stat().st_size > 0:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    try:
        raw = urllib.request.urlopen(req, timeout=20).read()
        if raw:
            dest.write_bytes(raw)
            return True
    except Exception:
        return False
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/playvault_gta6_assets", help="Local staging directory")
    ap.add_argument(
        "--sync-nas",
        default="",
        help="Optional ssh target e.g. nas:/volume2/docker/ps5/playvault/data/game_assets/PPSA38500",
    )
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()

    out = Path(args.out)
    for b in ("characters", "weapons", "vehicles"):
        (out / b).mkdir(parents=True, exist_ok=True)

    tasks: list[tuple[str, Path]] = []

    print("==> Indexing NotHGM/save-garage (WebP avatars, weapons, vehicles)...")
    sg_paths = _github_tree("NotHGM/save-garage")
    sg_raw = "https://raw.githubusercontent.com/NotHGM/save-garage/main/"
    seen_weps: set[str] = set()
    seen_vehs: set[str] = set()

    for p in sg_paths:
        if p == "ui/art/jason-avatar-256.webp":
            tasks.append((sg_raw + p, out / "characters" / "jason.webp"))
        elif p == "ui/art/lucia-avatar-256.webp":
            tasks.append((sg_raw + p, out / "characters" / "lucia.webp"))
        elif p.startswith("ui/art/weapons/") and p.endswith(".webp"):
            fname = Path(p).name
            stem = Path(p).stem.lower()
            seen_weps.add(stem.removesuffix("-192"))
            tasks.append((sg_raw + p, out / "weapons" / fname))
        elif p.startswith("ui/art/vehicles/") and p.endswith(".webp"):
            fname = Path(p).name
            stem = Path(p).stem.lower()
            seen_vehs.add(stem.removesuffix("-320"))
            tasks.append((sg_raw + p, out / "vehicles" / fname))

    print("==> Indexing NeonTideVI/neon-tide (supplemental vehicle & weapon art)...")
    nt_paths = _github_tree("NeonTideVI/neon-tide")
    nt_raw = "https://raw.githubusercontent.com/NeonTideVI/neon-tide/main/"
    for p in nt_paths:
        if p.startswith("assets/vehicles/") and p.lower().endswith((".jpg", ".webp", ".png")):
            fname = Path(p).name
            stem = Path(p).stem.lower()
            if stem not in seen_vehs:
                tasks.append((nt_raw + p, out / "vehicles" / fname))
        elif p.startswith("assets/weapons/") and p.lower().endswith((".jpg", ".webp", ".png")):
            fname = Path(p).name
            stem = Path(p).stem.lower()
            if stem not in seen_weps:
                tasks.append((nt_raw + p, out / "weapons" / fname))

    print(f"==> Downloading {len(tasks)} image assets ({args.workers} workers)...")
    ok = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = [pool.submit(_download, url, dest) for url, dest in tasks]
        for fut in concurrent.futures.as_completed(futs):
            if fut.result():
                ok += 1

    counts = {b: len(list((out / b).iterdir())) for b in ("characters", "weapons", "vehicles")}
    print(f"==> Downloaded {ok}/{len(tasks)} assets: {counts}")

    if args.sync_nas:
        host, remote_dir = args.sync_nas.split(":", 1)
        print(f"==> Syncing to {host}:{remote_dir} ...")
        subprocess.run(["ssh", host, f"mkdir -p {remote_dir}"], check=True)
        tar_cmd = f"COPYFILE_DISABLE=1 tar -C '{out}' -cf - characters weapons vehicles | ssh '{host}' 'tar -C \"{remote_dir}\" -xf -'"
        subprocess.run(tar_cmd, shell=True, check=True)
        print("==> NAS asset pack synced!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
