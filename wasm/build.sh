#!/bin/sh
set -eu
cd "$(dirname "$0")"

# Blood defaults to wasm-ld on PATH. Rust installations often bundle it too.
if [ -z "${BLOOD_WASM_LD:-}" ] && ! command -v wasm-ld >/dev/null 2>&1; then
    libdir=$(rustc --print target-libdir 2>/dev/null || true)
    linker="${libdir%/lib}/bin/gcc-ld/wasm-ld"
    if [ -n "$libdir" ] && [ -x "$linker" ]; then
        export BLOOD_WASM_LD="$linker"
    fi
fi

exec blood build --offline --release --emit cdylib --target wasm32-unknown-unknown -o bloodstream.wasm
