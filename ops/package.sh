#!/bin/sh
# Package only committed source paths and the executable produced by this job.
set -eu
case "${1:-}" in
    linux-x86_64|linux-arm64|macos-arm64) name="bloodstream-$1" ;;
    *) echo "Expected linux-x86_64, linux-arm64 or macos-arm64" >&2; exit 2 ;;
esac
test -x bloodstream
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir "$stage/$name"
git archive -o "$stage/source.tar" HEAD -- README.md CONTRIBUTING.md SECURITY.md LICENSE THIRD_PARTY_NOTICES .env.example \
    Dockerfile .dockerignore .github/workflows/build.yml .github/workflows/blood-scan.yml package.blood package.lock workspace.blood \
    app core wasm sdk docs bridges dsp ops examples benchmarks
tar xf "$stage/source.tar" -C "$stage/$name"
install -m 755 bloodstream "$stage/$name/bloodstream"
tar czf "$name.tar.gz" -C "$stage" "$name"
mkdir "$stage/test"
tar xzf "$name.tar.gz" -C "$stage/test"
(
    cd "$stage/test/$name"
    test ! -e .env
    test -s LICENSE
    test -s THIRD_PARTY_NOTICES
    test -f bridges/realtime.py
    test -f core/audio/silero.blood
    test -f sdk/index.js
    test -f examples/wasm/serve.mjs
    ./bloodstream demo
    ./bloodstream flow-demo | grep -Fx '[booked] Morning appointment booked.'
)
shasum -a 256 "$name.tar.gz" > "$name.sha256"
