# Running the streaming server

Build from the repository root. Blood 0.0.28 needs its companion `share` and `std-store` directories. The optional installer downloads the release for the host and checks its SHA-256 digest. Use a new directory outside the checkout.

```sh
toolchain=$(mktemp -d)
sh ops/compiler.sh "$toolchain"
export PATH="$toolchain:$PATH"
blood check && blood test && blood build --release
./bloodstream stream-mock --serve
```

Blood's HTTP client and Realtime sockets use TLS 1.3 through `tls.awslc`. The build needs a C toolchain for that package and fetches pinned static AWS-LC archives. On Linux, install `ca-certificates` and `libatomic1` (Ubuntu package names). Only macOS builds include AudioToolbox. See [provider settings](providers.md) before enabling paid calls.

## Container

The Docker build runs native checks and the demo on Ubuntu 24.04. The runtime uses an unprivileged UID. The build context contains the native sources, manifests and installer. No credentials are needed during build.

```sh
docker build -t bloodstream:local .
export BLOODSTREAM_TOKEN="$(openssl rand -hex 32)"
docker run --rm --read-only --cap-drop=ALL -p 127.0.0.1:8765:8765 \
  -e BLOODSTREAM_TOKEN -e BLOODSTREAM_MAX_SESSIONS=32 bloodstream:local
```

The default command is `stream-mock --serve --bind-all`. Connect from the host with the same token. To enable the [media bridges](transports.md), append `stream-mock --serve --bind-all --vad`. For paid calls, pass just the selected provider variables at runtime and switch to `stream-openai`. Store secrets outside the image and avoid putting values on the command line.

## Access and limits

The native default is loopback. `--bind-all` listens on all IPv4 interfaces and requires a token of at least 24 bytes. WebSockets use cleartext on this listener. Keep it on a private network behind a TLS proxy, enforce request rate limits there and restrict access to trusted clients. The shared bearer grants access to all configured providers. It does not separate tenants. Rotate by restarting with a new token.

`curl --fail http://127.0.0.1:8765/healthz` checks server responsiveness. It can fail when all session slots are occupied and does not contact inference endpoints. Size the session cap below your file descriptor, memory and provider limits. [Load measurements](load.md) used synthetic providers. Live turns also allocate HTTP buffers and sockets. The server closes idle sessions and stalled writes. Drain connections at the proxy before stopping the process. A restart loses conversation history.

[Turn summaries](telemetry.md) omit speech and credentials. Direct transcription mode prints transcript text. Keep it out of shared log sinks.

## Releases

The [workflow](../.github/workflows/build.yml) builds Linux x86-64, Linux ARM64 and macOS ARM64 archives plus the [standalone WebAssembly audio module](../wasm/). Pull requests and pushes to main run tests and upload workflow artifacts. A pushed `v*` tag also creates a GitHub release after all build jobs pass. Verify a downloaded archive with its matching checksum file in the same directory. For the Wasm module, run `shasum -a 256 -c bloodstream.wasm.sha256`.

```sh
shasum -a 256 -c bloodstream-linux-arm64.sha256
tar xzf bloodstream-linux-arm64.tar.gz
cd bloodstream-linux-arm64
./bloodstream demo
```
