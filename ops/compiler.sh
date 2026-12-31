#!/bin/sh
set -eu
case "$(uname -s)-$(uname -m)" in
Linux-aarch64) target=linux-arm64; digest=657610f36a2c0b04148a651f2f1308f58ef304e11f2991a4b7e0ad2207db1bce ;;
Linux-x86_64) target=linux-x86_64; digest=6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b ;;
Darwin-arm64) target=macos-arm64; digest=67037f4b13d6e8eacfd9f320dac2a02f9f6fe393263bed06d02ba281db2d9ee1 ;;
*) echo "Unsupported build host" >&2; exit 1 ;;
esac
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl --retry 3 -fLsS "https://github.com/anomalyco/blood/releases/download/v0.0.28/blood-0.0.28-$target.tar.gz" -o "$tmp/compiler.tar.gz"
echo "$digest  $tmp/compiler.tar.gz" | shasum -a 256 -c -
tar xzf "$tmp/compiler.tar.gz" -C "$tmp"
mkdir -p "$1"
root=$(dirname "$(find "$tmp" -type f -name blood | head -1)")
test -d "$root/std-store"
cp -R "$root/." "$1/"
