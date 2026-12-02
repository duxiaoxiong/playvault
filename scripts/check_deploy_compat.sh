#!/usr/bin/env bash
# Protect the existing NAS installation while AVA1 is still a preview.
set -euo pipefail

nas_host="${1:-${NAS_HOST:-nas}}"

ssh -o BatchMode=yes -o ConnectTimeout=5 "$nas_host" 'set -eu
    current=$(docker ps -a --filter "name=^/playvault$" --format "{{.Names}}")
    if [ -z "$current" ]; then
        exit 0
    fi
    docker exec -i playvault python3 -
' <<'PY'
import json
import sys
from urllib.request import urlopen

try:
    with urlopen("http://127.0.0.1:19120/api/status", timeout=5) as response:
        provider = json.load(response)["capabilities"]["provider"]
except (OSError, ValueError, KeyError, TypeError):
    sys.exit("Cannot verify current PlayVault capabilities. Deployment stopped before changing the NAS.")

if provider == "ps5upload":
    sys.exit(
        "Deployment stopped: current PlayVault uses the PS5Upload engine. "
        "Migrating it to AVA1 requires verified feature parity, including GTA VI save refresh "
        "and any console actions this installation uses. The existing service is unchanged."
    )

if provider not in ("ftp", "ava1"):
    sys.exit("Unknown current PlayVault provider. Deployment stopped before changing the NAS.")
PY
