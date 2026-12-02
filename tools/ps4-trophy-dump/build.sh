#!/usr/bin/env bash
# Rebuild backend/payloads/ps4-trophy-dump.elf with ps5-payload-sdk.
#
# The payload is a plain static ELF for the console, so the build needs the
# PS5 payload toolchain (clang + lld + the SDK). Everything runs inside Docker
# and only the resulting ELF lands in the repository.
#
# Overridable: SDK_VERSION, IMAGE, HTTP_PROXY/HTTPS_PROXY (for offline or
# proxied networks).
set -euo pipefail

SDK_VERSION="${SDK_VERSION:-v0.50}"
IMAGE="${IMAGE:-playvault-payload-builder:local}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
TARGET="$ROOT/backend/payloads/ps4-trophy-dump.elf"

if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "building $IMAGE"
    docker build \
        --network=host \
        ${HTTP_PROXY:+--build-arg HTTP_PROXY="$HTTP_PROXY"} \
        ${HTTPS_PROXY:+--build-arg HTTPS_PROXY="$HTTPS_PROXY"} \
        --build-arg SDK_VERSION="$SDK_VERSION" \
        -t "$IMAGE" "$HERE"
fi

docker run --rm \
    -v "$HERE:/src" \
    "$IMAGE" \
    bash -lc 'cd /src && PS5_PAYLOAD_SDK=/opt/ps5-payload-sdk PATH=/opt/ps5-payload-sdk/bin:$PATH make'

mkdir -p "$ROOT/backend/payloads"
cp "$HERE/ps4-trophy-dump.elf" "$TARGET"
rm -f "$HERE/ps4-trophy-dump.elf"
shasum -a 256 "$TARGET" 2>/dev/null || sha256sum "$TARGET"
