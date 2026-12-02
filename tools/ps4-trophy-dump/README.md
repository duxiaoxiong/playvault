# ps4-trophy-dump

Read-only console helper that exports PS4 trophy unlock state.

PS4 keeps per-title unlock state in a sealed PFS image
(`/user/home/<uid>/trophy/data/<NPWR>/trophy.img`). The volume key comes from
`/dev/pfsmgr` and can only be derived on the console, so this payload does the
minimum amount of work needed and leaves everything else alone:

1. unseal `sealedkey` through `/dev/pfsmgr` (ioctl `0xc0845302`) while the
   process temporarily holds the save-tool authid, then put the original
   authid and capability set back;
2. copy `trophy.img` to `/data/playvault_trophy/trophy.img`, mount it with
   `sceFsMountTrophyData`, copy out `TRPTITLE.DAT`, unmount and delete the copy;
3. write `/data/playvault_trophy/manifest.json` last (atomic rename), listing
   each title with its source `trophy.img` mtime/size so the backend can tell
   whether a dump is still current.

Nothing under `/user/home` is written. The dump directory is skipped for a
title whose cached `source.meta` still matches the container mtime/size, so
repeat runs cost a `stat` per title.

## Build

```sh
./build.sh
```

The script builds `ps4-trophy-dump.elf` against [ps5-payload-sdk][sdk] (v0.50)
inside Docker and copies the result to `backend/payloads/ps4-trophy-dump.elf`,
which is what the PlayVault image ships at runtime. Output is deterministic for
a given SDK version, so the checked-in ELF can be verified by rebuilding.

## Run

The payload is executed by the console payload loader (`elfldr`) listening on
TCP 9021. PlayVault does this itself during sync; to run it by hand:

```sh
python3 - <<'PY'
import socket, pathlib
elf = pathlib.Path("backend/payloads/ps4-trophy-dump.elf").read_bytes()
with socket.create_connection(("192.168.50.2", 9021), timeout=10) as s:
    s.sendall(elf)
PY
```

Then read the manifest back over AVA1 (or any file transport that can see
`/data`):

```sh
playvault-ava1-probe fs-read 192.168.50.2:9120 /data/ava1 /data/playvault_trophy/manifest.json
```

## Manifest

```json
{
  "format": 1,
  "finished_at": 1796215331,
  "titles": [
    {
      "np_comm_id": "NPWR09071_00",
      "uid_hex": "1152288f",
      "ok": true,
      "cached": false,
      "src_mtime": 1795963406,
      "src_size": 2097152,
      "state_size": 12768,
      "error": ""
    }
  ]
}
```

`error` is one of `no_trophy_img`, `unseal_failed`, `copy_failed`,
`mount_failed`, `state_unreadable`, `state_write_failed`, `pfsmgr_unavailable`
or `mkdir_dump`.

[sdk]: https://github.com/ps5-payload-dev/sdk
