#!/bin/sh
# Install only the model, native libraries and notices from a verified wheel.
# A wheel is a ZIP archive. Neither installation nor inference needs Python.
set -eu
umask 077
target=${1:-"$HOME/.local/share/bloodstream/silero-0.4.0"}
case "$target" in
    /*) ;;
    *) echo "Choose an absolute install path" >&2; exit 2 ;;
esac
case "$(uname -s)-$(uname -m)" in
    Darwin-arm64)
        path=1a/61/ed9bd2496a90f34ad5bfa0bf681d8f51d7169f217ad2d3958ffad824b08a
        platform=macosx_11_0_arm64
        sha=9ca9eba1e59cdc5cdf2a53b90b1421f83ce8add2bffce0dc42bd574ba9bd1fda
        ;;
    Darwin-x86_64)
        path=ab/c8/31a69fe0436a3da18d55648853ff6eda678a7f5b0e1b3ff8b88187c941ed
        platform=macosx_11_0_x86_64
        sha=f97792f0966e122b2caa08035e8e6df8178017451b5287e74ec02523434a28b3
        ;;
    Linux-x86_64)
        path=0a/64/e3f50b58ac9cc3dd6cb8211d2508147d9b104d7ed499332f498fabf4ee28
        platform=manylinux2014_x86_64.manylinux_2_17_x86_64
        sha=38b01a2731d6f8bf65f5b7b679b64c7437b305966e28af5bb4ec418cfd34eb74
        ;;
    *) echo "No pinned Silero VAD Lite archive for this platform" >&2; exit 2 ;;
esac

if [ -e "$target" ]; then
    echo "Install directory already exists: $target" >&2
    exit 2
fi
parent=$(dirname "$target")
mkdir -p "$parent"
tmp=$(mktemp -d "$parent/.silero.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
archive=silero_vad_lite-0.4.0-cp314-cp314-$platform.whl
curl --proto '=https' -fsS --retry 3 -o "$tmp/model.zip" "https://files.pythonhosted.org/packages/$path/$archive"
(cd "$tmp" && echo "$sha  model.zip" | shasum -a 256 -c -)
unzip -q "$tmp/model.zip" -d "$tmp/files"
install="$tmp/files/silero_vad_lite"
mkdir "$tmp/native"
mkdir "$tmp/native/data"
mv "$install/data"/silero_vad* "$install/data/LICENSE.silero" "$tmp/native/data"
if [ -d "$install/.dylibs" ]; then
    mv "$install/.dylibs" "$tmp/native/.dylibs"
fi
mv "$tmp/files/silero_vad_lite-0.4.0.dist-info/licenses" "$tmp/native/licenses"
test -s "$tmp/native/data/silero_vad.onnx"
mv "$tmp/native" "$target"
echo "Installed native Silero VAD Lite 0.4.0 in $target"
echo "Set BLOODSTREAM_SILERO_DIR to this directory when using a custom install path."
