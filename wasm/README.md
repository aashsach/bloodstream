# WebAssembly audio

Run Bloodstream’s [energy detector](../core/audio/vad.blood) and [resampler](../core/audio/resample.blood) in a browser or Node. The module has no host imports. Your host supplies PCM audio and handles device access, playback and networking. Keep provider credentials on the server.

## Build and verify

GitHub Actions builds the module from source and uploads it with a SHA-256 checksum as the `bloodstream-wasm` artifact. To use a prebuilt module, extract the artifact into `wasm/`, then run `node wasm/check.mjs` from the repository root. This check requires no Blood installation.

Use Blood 0.0.28 and `wasm-ld` from LLD. Set `BLOOD_WASM_LD` if the linker is outside your PATH. The script also checks for a linker bundled with Rust. Run from the repository root.

```sh
sh wasm/build.sh
node wasm/check.mjs
```

The output is `wasm/bloodstream.wasm`. To repeat the [same checks](check.mjs) in Chromium, install the existing browser test dependencies and run the optional browser check.

```sh
npm ci --prefix bridges/interop --ignore-scripts
bridges/interop/node_modules/.bin/playwright install chromium --only-shell
node wasm/check.mjs --chromium
```

## Browser example

Serve the module as `application/wasm` next to the page. Each stream gets its own detector handle. This example sends three identical loud frames to trigger speech onset.

```js
const { instance } = await WebAssembly.instantiateStreaming(fetch("./bloodstream.wasm"));
const e = instance.exports;
e.__wasm_call_ctors?.();
const handle = e.vad_new(600, 25);
if (!handle) throw new Error("Could not create VAD");
const ptr = e.blood_alloc(640, 16) >>> 0;
if (!ptr) {
  e.vad_drop(handle);
  throw new Error("Could not allocate a frame");
}
new Int16Array(e.memory.buffer, ptr, 320).fill(900);
for (let i = 0; i < 3; i++) {
  console.log(e.vad_push(handle, ptr, 640)); // 0, 0, 1
}
e.blood_free(ptr, 640);
e.vad_drop(handle);
```

## Interface

All audio is mono signed PCM16 little-endian. Pass byte offsets and byte lengths into the exported memory. Use disjoint live allocations for input and output. Recreate typed views after any call that may grow memory. Discard the instance if a Wasm trap escapes.

| Export | Behavior |
| --- | --- |
| `vad_new(threshold, endFrames)` | Returns a BigInt handle or `0n` on failure. RMS threshold accepts 1–32768. Silence duration accepts 1–500 frames. |
| `vad_push(handle, ptr, bytes)` | Expects one 640-byte frame (20 ms at 16 kHz). Returns 0 quiet, 1 start, 2 speech, 3 end, 4 segment limit with speech continuing, or −1 for an invalid handle or frame length. Only the event code is returned. Buffer pre-roll in the host if needed. |
| `vad_drop(handle)` | Releases the stream and returns 1 on success or 0 for an invalid handle. |
| `resample(ptr, bytes, sourceHz, targetHz, outPtr, capacity)` | Converts one independent clip up to 60 seconds at 8–48 kHz. Returns bytes written, −1 for invalid audio or −2 for insufficient capacity. A 20 ms frame at 48 kHz takes 1,920 bytes and produces 640 bytes at 16 kHz. |

The full native executable depends on AWS-LC, which has no archive for either Blood Wasm target. This module excludes the server, provider clients, native audio drivers and Silero.
