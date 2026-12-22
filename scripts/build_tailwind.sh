#!/usr/bin/env bash
# Build the Tailwind CSS bundle using the standalone CLI binary.
#
# On first run, downloads the appropriate `tailwindcss` binary for the host
# OS/arch into ./bin/tailwindcss and caches it there. Subsequent runs reuse
# the cached binary.
#
# Usage:
#   ./scripts/build_tailwind.sh          # one-shot production build (minified)
#   ./scripts/build_tailwind.sh --watch  # dev watch mode

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

TAILWIND_VERSION="${TAILWIND_VERSION:-v3.4.14}"
BIN_DIR="$ROOT_DIR/bin"
TAILWIND_BIN="$BIN_DIR/tailwindcss"

detect_target() {
    local os arch
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"
    arch="$(uname -m)"

    case "$os" in
        linux)  os="linux" ;;
        darwin) os="macos" ;;
        *)      echo "Unsupported OS: $os" >&2; exit 1 ;;
    esac

    case "$arch" in
        x86_64|amd64) arch="x64" ;;
        arm64|aarch64) arch="arm64" ;;
        *) echo "Unsupported arch: $arch" >&2; exit 1 ;;
    esac

    echo "tailwindcss-${os}-${arch}"
}

# From sha256sums.txt of the v3.4.14 release (same values in Dockerfile).
# With another TAILWIND_VERSION, pass its checksum in TAILWIND_SHA256.
expected_sha256() {
    if [[ -n "${TAILWIND_SHA256:-}" ]]; then
        echo "$TAILWIND_SHA256"
        return
    fi
    case "${TAILWIND_VERSION}/$1" in
        v3.4.14/tailwindcss-linux-x64)   echo 85a474091c8770af215d40245bdebc522eaf1a988f3f95759a2ee7ea5392ef53 ;;
        v3.4.14/tailwindcss-linux-arm64) echo a358ee6f2401abfcfcdc23f34c823a65c95950755755a86cbb4db819716bc57f ;;
        v3.4.14/tailwindcss-macos-x64)   echo ada784cfe29dddc7f33c64ca0bbf61e75bdc5e91860d1b9963b96e0c666985bb ;;
        v3.4.14/tailwindcss-macos-arm64) echo cb5fff9d398d0d4f21c37c2e99578ada43766fbc6807b5f929d835ebfd07526b ;;
        *) echo "No known checksum for $1 ${TAILWIND_VERSION}; set TAILWIND_SHA256" >&2; return 1 ;;
    esac
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    else
        shasum -a 256 "$1" | cut -d' ' -f1
    fi
}

download_tailwind() {
    local target url expected actual
    target="$(detect_target)"
    url="https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/${target}"
    expected="$(expected_sha256 "$target")"
    mkdir -p "$BIN_DIR"
    echo "Downloading $url -> $TAILWIND_BIN"
    curl -fsSL -o "$TAILWIND_BIN.part" "$url"
    actual="$(sha256_of "$TAILWIND_BIN.part")"
    if [[ "$actual" != "$expected" ]]; then
        rm -f "$TAILWIND_BIN.part"
        echo "Checksum mismatch for $target: got $actual, expected $expected" >&2
        exit 1
    fi
    mv "$TAILWIND_BIN.part" "$TAILWIND_BIN"
    chmod +x "$TAILWIND_BIN"
}

if [[ ! -x "$TAILWIND_BIN" ]]; then
    download_tailwind
fi

INPUT="app/static/css/input.css"
OUTPUT="app/static/css/app.css"

if [[ "${1:-}" == "--watch" ]]; then
    exec "$TAILWIND_BIN" -c tailwind.config.js -i "$INPUT" -o "$OUTPUT" --watch
else
    exec "$TAILWIND_BIN" -c tailwind.config.js -i "$INPUT" -o "$OUTPUT" --minify
fi
