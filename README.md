# PlayVault

[![LINUX DO](https://img.shields.io/badge/LINUX%20DO-Community-2b6cb0?style=flat-square&logo=discourse&logoColor=white)](https://linux.do)
[![Release](https://img.shields.io/github/v/release/duxiaoxiong/playvault?style=flat-square)](https://github.com/duxiaoxiong/playvault/releases)

A sleek, self-hosted personal PlayStation 5 hub — archiving playtime, Sony trophies, HDR JPEG-XR screenshots, and MP4 captures locally, inspired by the PS5 Home Screen glass UI.

**Requirements:** PlayVault runs on a computer or NAS with Docker. Live sync requires a compatible homebrew-enabled PS5 running an FTP server or a compatible AVA1 helper. Stock consoles do not provide either service.

---

## Features / 功能特性

- **Direct FTP Sync**: Uses the FTP server already running on your PS5 to read the game library, trophies, captures, and local profiles.
- **Games & Playtime (游玩)**: Reads recorded playtime from Sony `app.db`, checks its integrity, and caches game artwork.
- **Trophies (奖杯)**: Parses `/user/trophy2/nobackup/conf/*/TROPHY.UCP` and per-user `TRPTITLE.DAT`, extracts trophy icons, computes official Sony Trophy Level (1–999), and toggles hidden trophy spoilers.
- **HDR Captures & Lossless Video Streaming (媒体)**: Tone-maps `.jxr` (PQ / BT.2020) screenshots to BT.709 JPEGs, normalizes PS5 ring-buffer MP4/WebM `start_time` losslessly (`ffmpeg -c copy`), supports Range streaming (`206`), favorites, on-demand video streaming in `Lite` mode, and two-step confirmed PS5 storage cleanup.
- **Three Storage Profiles (空间策略档案)**:
  - **Lite (轻量)**: Screenshots resized to max 1920px (`1080p`); videos indexed & poster-thumbnailed only (streamed on demand; up to 2 GB temp cache).
  - **Balanced (平衡, default)**: Full-res JPEGs, auto-archived videos, 10 GB LRU eviction cap (favorites never evicted).
  - **Full Archive (完整归档)**: Full-res JPEGs and unlimited local video retention (`VIDEO_CACHE_LIMIT_MB=0`).
- **Web Onboarding & Optional `ADMIN_PIN`**: Configure and test the PS5 connection from the browser. Set `ADMIN_PIN` to protect changes while leaving browsing open.
- **7 PlayStation Themes (including PS5 Glacier White), Bilingual UI & Auto Cache-Busting**: Switch between 6 dark OLED glass themes (`Midnight Blue`, `Cosmic Red`, `Galactic Purple`, `Emerald Cyber`, `Obsidian Gold`, `Pure OLED`) plus light `PS5 Glacier White` (`ps5-white`), frosted liquid-glass mobile dock, Chinese/English UI, PWA `manifest.webmanifest`, and versioned static asset URLs (`/v/<rev>/...`) preventing stale browser JS/CSS caches after upgrades.

---

## Quick Start (Docker Compose)

Run PlayVault on a device that can reach the PS5 over the network: a Linux PC or mini PC with Docker, a Mac or Windows PC with Docker Desktop running Linux containers, or a Docker-capable NAS. For automatic syncing, leave that device and Docker running. An everyday computer is fine if you only need PlayVault while it is awake.

1. Keep your PS5 awake and start your preferred connection service: an existing FTP server or the [PS5Upload console helper](#ava1-console-helper). Note the PS5 IP address and the service port.
2. Save [`docker-compose.example.yml`](./docker-compose.example.yml) in a folder of your choice and run this command from that folder:
   ```bash
   docker compose -f docker-compose.example.yml up -d
   ```
3. Open `http://localhost:19120` on the same device, or `http://<playvault-device-ip>:19120` from another device on your network.
4. In PlayVault, open **Storage & Connection**, enter the **PS5 IP address**, and choose **FTP** or **PS5 console helper**. For FTP, enter the port and any configured credentials. For the helper, follow the pairing prompt. Select **Test Connection**, then save and sync.

The example stores the database, artwork, and archived media in the `data` folder next to the Compose file. To use a different disk or a connected external drive, replace the host side of the `./data:/data` mount with a writable directory on that disk. Keep the container side as `/data`.

### Connection troubleshooting / 连接排查

PlayVault connects from the device running Docker. That device must be able to reach the PS5, even if the browser is running on a different network. Keep FTP on your local network.

| Test result | What to do |
|---|---|
| Connection refused | Confirm FTP is running on the PS5 and use the port it reports. |
| Connection timed out | Check that the PS5 is awake, the IP is current, and the PlayVault device can reach the console's network. |
| FTP login rejected | Check the username and password configured on the PS5's FTP server. |
| Login works, but library data cannot be read | Check that the FTP server exposes the console directories PlayVault needs, including `/user/home`, `/user/appmeta`, and `/user/av_contents` for captures. |

**中文速查：** PlayVault 可装在电脑或 NAS。PS5 启动已有的 FTP 服务，或使用 PS5Upload 的主机助手。网页打开「存储与连接」，填 PS5 地址、选连接方式，再测试并保存。用 FTP 无需 PS5Upload；用主机助手同步资料无需在电脑上运行 PS5Upload。

## PS4 trophies

PS4 trophy sets sync like PS5 ones: names, descriptions, grades, hidden flags,
DLC groups, icons, unlock state and unlock time all land in the same trophy
page, with a `PS4` badge on the set.

Trophy text works out of the box: the 16-byte PS4 release trophy key is a
single Sony constant shared by every console, so PlayVault ships it and uses it
to decrypt the `*.ESFM` metadata inside `/user/trophy/conf/<NPWR>/TROPHY.TRP`
(readable over AVA1 and over FTP). It can be overridden in **PS4 trophies**
(settings drawer or the trophy page) or with `PS4_TROPHY_KEY`; overrides are
stored in your database and never echoed back by the API.

The only per-console piece is unlock state: timestamps live in the sealed
per-title `trophy.img` container, so PlayVault streams the read-only helper in
`tools/ps4-trophy-dump` to the console payload loader (`elfldr`, TCP `9021`,
port configurable). The payload unseals the container, copies the plaintext
`TRPTITLE.DAT` to `/data/playvault_trophy/<NPWR>/` and exits; dumps are cached
by the container's mtime/size, so a sync only touches the console when the
trophy state changed. Without the loader, names and icons still sync and the
trophy page explains what is missing — nothing is invented.

Details, the capability matrix (AVA1 + loader, AVA1 without loader, FTP only)
and troubleshooting live in
[docs/ps4-trophies.zh-CN.md](docs/ps4-trophies.zh-CN.md).

## GTA VI saves

After syncing your profile and game library, open **GTA VI → Progress → ⋯ → Import save file**. PlayVault accepts a readable GTA VI story save file (`SARC*` or `memory.dat`) or a ZIP containing these files, up to 16 MiB. Import works offline, keeps newer versions of the same slot, and updates the PlayVault library only. A copy of an unopened PS5 system save container is not an importable story file.

### GTA VI save export folder

If your PS5 already publishes **readable** story save files over FTP, set **FTP save export folder** in PlayVault's connection settings. Use `<folder>/<8-digit user ID in hex>/PPSA38500/` for that profile's files. PlayVault supports `SARC0000`–style filenames, `memory.dat`, and readable `.asav` or `.zip` files. Publish completed files under their final names. PlayVault checks them during normal sync and offers a **Refresh Saves** action on the progress page. Unchanged files that report a timestamp are skipped, and imports preserve newer local snapshots.

This folder is an input to PlayVault. FTP sync shows recorded game activity and the last successfully imported progress. It does not extract protected PS5 system save containers, detect live game exits, or launch games remotely.

### GTA VI automatic refresh over AVA1

The standard PS5Upload console helper handles library and media sync. To also refresh GTA VI saves automatically with the standard helper, set `SAVE_EXPORT_ENGINE` to your existing PS5Upload HTTP engine, for example `http://192.0.2.20:19113`. With the game closed, choose **Refresh Saves** or let PlayVault check on reconnect, confirmed game exit, or scheduled sync. You can import a file manually without the engine.

### GTA VI images

Official Docker images come pre-bundled with GTA VI character, weapon, vehicle, wildlife, and collectible artwork (and local builds auto-fetch missing assets into `/data/game_assets/PPSA38500/` on startup unless `AUTO_FETCH_GAME_ASSETS=0`). To override or add custom images, place them in `characters`, `weapons`, `vehicles`, `animals`, or `collectibles` under `data/game_assets/PPSA38500/`.

See [GTA VI save format and data sources](docs/GTA6-SAVE-FORMAT.md) for parser and catalog credits.

---

## Configuration / 环境变量

FTP connection settings can be edited in the Web UI (stored in SQLite `data/playvault.db` and overriding environment defaults). The following variables can be set in Compose:

| Variable | Default | Description |
|---|---|---|
| `CONSOLE` | `""` | PS5 LAN IP (optional at boot; configurable in Web UI) |
| `SYNC_PROVIDER` | `ftp` | Default sync method: `ftp` or `ava1` |
| `FTP_PORT` | `2121` | PS5 FTP port (`2121` for `ftpsrv`, `1337` for `etaHEN`) |
| `FTP_USER` | `anonymous` | FTP username |
| `FTP_PASS` | `""` | FTP password |
| `FTP_SAVE_ROOT` | `""` | Optional absolute FTP path to readable GTA VI save exports |
| `AVA1_PORT` | `0` | Optional PS5 helper port (usually `9120`); `0` disables the helper status check |
| `SAVE_EXPORT_ENGINE` | `""` | Optional existing PS5Upload HTTP engine URL for automatic GTA VI save export |
| `ADMIN_PIN` | `""` | Optional PIN protecting mutating endpoints (`X-Admin-Pin`) |
| `STATUS_POLL_SEC` | `60` | Console reachability check cadence |
| `SYNC_INTERVAL_SEC` | `1800` | Periodic fallback sync cadence (`0` = event/manual only) |
| `VIDEO_CACHE_LIMIT_MB` | `10240` | LRU video cache cap in MB (`0` = unlimited) |
| `PORT` | `19120` | HTTP listen port |
| `AUTO_FETCH_GAME_ASSETS` | `1` | Auto-fetch GTA VI compendium artwork on startup when not bundled (`0` to disable) |

---

## Local Build & Tests

```bash
# Build and start from the repository
docker compose up -d --build

# Run parser, mock-FTP provider, storage profile & API auth tests
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
cargo test --locked --manifest-path tools/ava1-probe/Cargo.toml
```

### AVA1 console helper

The bundled [read-only AVA1 probe](tools/ava1-probe/README.md) can read status and activity directly
from a compatible PS5Upload AVA1 helper already started in a supported homebrew environment (stock
consoles are not supported). FTP remains the default and works without a helper.

Choose **PS5Upload helper** in **Storage & Connection**, enter the PS5 address,
and follow the pairing prompt. The usual helper port is `9120`; change it in
advanced settings if needed. Test the connection, then save.

This mode syncs PS5 profiles and available avatars, games, official playtime, game activity, trophy progress, screenshots, and videos without FTP or the PS5Upload HTTP engine. To free console space, use **Storage & Connection → PS5 cleanup** to preview and confirm the removal of fully archived screenshots and videos. Remote game launch is unavailable in this mode.

Alternatively, pair from a private terminal (replace the example IP):

```sh
docker compose -f docker-compose.example.yml exec playvault playvault-ava1-probe pair 192.0.2.10:9120 /data/ava1
```

If the helper admits devices without showing a code, see the probe guide for setup with a verified
public key. The next status poll exposes separate `helper` and `console_online` fields in
`GET /api/status`. The `online` field reports reachability through the selected sync method.

See the [standalone architecture plan (中文)](docs/standalone-architecture.zh-CN.md) and the
[upstream helper verification, licensing & first-time setup guide (中文)](docs/ava1-helper-distribution.zh-CN.md)
for pinned upstream provenance, SHA-256 digests, GPL-3.0 compliance prerequisites, and first-time
connection steps.

---

## Community & Acknowledgements / 社区与致谢

- 感谢 [LINUX DO](https://linux.do) 社区的开源氛围与各位佬友的支持与交流（本项目已链接认可 [LINUX DO](https://linux.do) 社区，欢迎前往社区讨论与反馈）。
