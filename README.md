# PlayVault

A sleek, self-hosted personal PlayStation 5 hub — archiving playtime, Sony trophies, HDR JPEG-XR screenshots, and MP4 captures locally, inspired by the PS5 Home Screen glass UI.

**Standalone in 2.2:** Works out of the box against a jailbroken PS5's built-in FTP server (`ftpsrv :2121` or `etaHEN :1337`) with zero extra daemon dependencies. Optionally integrates with [`ps5upload-engine`](https://github.com/GoldHEN/ps5_upload) if you already run it for live running-game telemetry.

---

## Features / 功能特性

- **Zero-Dependency FTP Provider (`ftpsrv` / `etaHEN`)**: Serialized single-connection FTP client with fast offline TCP probe, circuit breaker, `MLSD` + `LIST` fallback, gentle large-file pacing, and multi-user profile discovery (`/user/home/*/username.dat`).
- **Games & Playtime (游玩)**: Merges Sony `app.db` (`tbl_iconinfo_*`) playtime and local/helper history, caches `icon0.png` and `pic0.png` hero artwork, and checks `PRAGMA quick_check` before reading PS5 SQLite databases.
- **Trophies (奖杯)**: Parses `/user/trophy2/nobackup/conf/*/TROPHY.UCP` and per-user `TRPTITLE.DAT`, extracts trophy icons, computes official Sony Trophy Level (1–999), and toggles hidden trophy spoilers.
- **HDR Captures & Lossless Video Streaming (媒体)**: Tone-maps `.jxr` (PQ / BT.2020) screenshots to BT.709 JPEGs, normalizes PS5 ring-buffer MP4/WebM `start_time` losslessly (`ffmpeg -c copy`), supports Range streaming (`206`), favorites, on-demand video streaming in `Lite` mode, and two-step confirmed PS5 storage cleanup.
- **Three Storage Profiles (空间策略档案)**:
  - **Lite (轻量)**: Screenshots resized to max 1920px (`1080p`); videos indexed & poster-thumbnailed only (streamed on demand; up to 2 GB temp cache).
  - **Balanced (平衡, default)**: Full-res JPEGs, auto-archived videos, 10 GB LRU eviction cap (favorites never evicted).
  - **Full Archive (完整归档)**: Full-res JPEGs and unlimited local video retention (`VIDEO_CACHE_LIMIT_MB=0`).
- **Web Onboarding & Optional `ADMIN_PIN`**: Configure & test PS5 IP / FTP port from the browser UI on first run; set `ADMIN_PIN` to lock settings, sync, favorite, launch, and delete behind a clean PIN prompt while leaving browsing open.
- **7 PlayStation Themes (including PS5 Glacier White), Bilingual UI & Auto Cache-Busting**: Switch between 6 dark OLED glass themes (`Midnight Blue`, `Cosmic Red`, `Galactic Purple`, `Emerald Cyber`, `Obsidian Gold`, `Pure OLED`) plus light `PS5 Glacier White` (`ps5-white`), frosted liquid-glass mobile dock, Chinese/English UI, PWA `manifest.webmanifest`, and versioned static asset URLs (`/v/<rev>/...`) preventing stale browser JS/CSS caches after upgrades.

---

## Quick Start (Docker Compose)

1. Copy [`docker-compose.example.yml`](./docker-compose.example.yml) to `docker-compose.yml`:
   ```bash
   cp docker-compose.example.yml docker-compose.yml
   docker compose up -d
   ```
2. Open `http://<host-ip>:19120` in your browser.
3. On first launch, PlayVault prompts for your **PS5 IP address** and **FTP port** (`2121` for `ftpsrv`, `1337` for `etaHEN`), lets you run **Test Connection**, and starts syncing cleanly.

---

## Configuration / 环境变量

All connection settings can be edited in the Web UI (stored in SQLite `data/playvault.db` and overriding env defaults) or pre-seeded via environment variables:

| Variable | Default | Description |
|---|---|---|
| `PROVIDER` | auto (`ps5upload` if `ENGINE` set, else `ftp`) | `ftp` (standalone) or `ps5upload` (optional helper) |
| `CONSOLE` | `""` | PS5 LAN IP (optional at boot; configurable in Web UI) |
| `FTP_PORT` | `2121` | PS5 FTP port (`2121` for `ftpsrv`, `1337` for `etaHEN`) |
| `FTP_USER` | `anonymous` | FTP username |
| `FTP_PASS` | `""` | FTP password |
| `ENGINE` | `""` | Optional `ps5upload-engine` URL (e.g. `http://127.0.0.1:19113`) |
| `ADMIN_PIN` | `""` | Optional PIN protecting mutating endpoints (`X-Admin-Pin`) |
| `STATUS_POLL_SEC` | `60` | Console reachability check cadence |
| `SYNC_INTERVAL_SEC` | `1800` | Periodic fallback sync cadence (`0` = event/manual only) |
| `VIDEO_CACHE_LIMIT_MB` | `10240` | LRU video cache cap in MB (`0` = unlimited) |
| `PORT` | `19120` | HTTP listen port |

---

## Local Build & Tests

```bash
# Deploy to NAS (example script)
./scripts/deploy.sh

# Run parser, mock-FTP provider, storage profile & API auth tests
python3 -m unittest discover -s tests -v
```
