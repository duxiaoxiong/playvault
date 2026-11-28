# PlayVault

Personal PlayStation 5 hub running on NAS (`http://192.168.31.109:19120/`), syncing incrementally from a jailbroken PS5 via `ps5upload-engine` (`:19113`).

## Features

- **游玩 (Games & Playtime)**: Merges Sony `app.db` (`tbl_iconinfo_*`) playtime and `ps5upload` live/historical activity, caches `icon0.png` and `pic0.png` hero artwork, and supports launching installed games when PS5 is online.
- **奖杯 (Trophies)**: Parses `/user/trophy2/nobackup/conf/*/TROPHY.UCP` and `/user/home/*/trophy2/nobackup/data/*/TRPTITLE.DAT`, extracts trophy icons, computes official Sony Trophy Level (1–999), and reveals/masks hidden trophies.
- **媒体 (Media Gallery)**: Decodes HDR JPEG-XR (`.jxr`, PQ / BT.2020) screenshots to tone-mapped BT.709 JPEGs, generates `ffmpeg` video poster thumbnails and streams MP4 with HTTP `206` Range seeking, supports favorites, NAS LRU video eviction (preserving favorites), and two-step confirmed PS5 original cleanup.

## Deploy

```bash
./scripts/deploy.sh
```
