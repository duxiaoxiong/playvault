# GTA VI PS5 story saves

PlayVault reads exported story saves for `PPSA38500`. It validates the ASAV
header and integrity tag, decodes the AES-CTR and LZ4 body, and extracts
progress from JSAV blocks. The parser does not write game saves. Exporting a
readable file from a protected PS5 system container is a separate step.

The format implementation follows the public format and algorithm findings
from [alfizari/GTA-6-Save-decrypt](https://github.com/alfizari/GTA-6-Save-decrypt).
The hash lookup tables include data from
[NotHGM/gta6-hash-database](https://github.com/NotHGM/gta6-hash-database)
under [its MIT license](../backend/parsers/gta6save/hashdb/LICENSE-NotHGM).
The included image pack and optional local image tool use art from
[save-garage](https://github.com/NotHGM/save-garage) and
[neon-tide](https://github.com/NeonTideVI/neon-tide). See the
[image credits](../backend/bundled_game_assets/README.md).
