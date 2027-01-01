#!/bin/sh
# Build a self-contained npm tarball without modifying the working tree.
set -eu
cd "$(dirname "$0")"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
cp package.json README.md AUDIO.md index.js index.d.ts pipeline.js pipeline.d.ts providers.js providers.d.ts \
    ../wasm/bloodstream.wasm ../THIRD_PARTY_NOTICES ../LICENSE "$stage/"
npm pack "$stage" --ignore-scripts
