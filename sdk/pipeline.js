// One invocation runs a frame through the stages in order. Different frames may
// overlap so the microphone can still detect speech during a slow provider call.
export class Pipeline {
  #stages;
  #active = new Set();

  constructor(stages) {
    if (!Array.isArray(stages) || [...stages].some(stage => typeof stage !== "function")) {
      throw new TypeError("Expected an array of frame processors");
    }
    this.#stages = [...stages];
  }

  async run(frame, { signal } = {}) {
    signal?.throwIfAborted();
    const controller = new AbortController();
    const abort = () => controller.abort(signal.reason);
    signal?.addEventListener("abort", abort, { once: true });
    this.#active.add(controller);
    const local = controller.signal;
    // A provider may ignore cancellation. Reject promptly and prevent any
    // late result from continuing to the next processor.
    let rejectAbort;
    const cancelled = new Promise((_, reject) => { rejectAbort = () => reject(local.reason); });
    local.addEventListener("abort", rejectAbort);
    try {
      validateFrame(frame);
      for (const stage of this.#stages) {
        const result = (async () => stage(frame, { signal: local }))();
        frame = await Promise.race([result, cancelled]);
        local.throwIfAborted();
        if (frame === null) break;
        validateFrame(frame);
      }
      return frame;
    } finally {
      this.#active.delete(controller);
      signal?.removeEventListener("abort", abort);
      local.removeEventListener("abort", rejectAbort);
    }
  }

  interrupt() {
    for (const controller of this.#active) controller.abort();
  }
}

function bounded(value, min, max, name) {
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new RangeError(name + " must be an integer between " + min + " and " + max);
  }
  return value;
}

export function validateAudio(audio) {
  if (audio?.type !== "audio" || !(audio.pcm instanceof Int16Array) || !audio.pcm.length) {
    throw new TypeError("Expected non-empty mono Int16Array audio");
  }
  bounded(audio.rate, 8000, 48000, "Sample rate");
  if (audio.pcm.length > audio.rate * 60) throw new RangeError("Audio exceeds 60 seconds");
}

function validateFrame(frame) {
  if (frame?.type === "text" && typeof frame.text === "string") return;
  validateAudio(frame);
}

// No Wasm views escape this call. Allocations and the resampler itself can
// grow linear memory, invalidating views created before the call.
export function resample(runtime, audio, rate) {
  validateAudio(audio);
  bounded(rate, 8000, 48000, "Target rate");
  const api = runtime.exports;
  const input = audio.pcm.buffer === api.memory.buffer ? audio.pcm.slice() : audio.pcm;
  if (audio.rate === rate) return { type: "audio", rate, pcm: input.slice() };
  const count = Math.max(1, Math.round(input.length * rate / audio.rate));
  const size = input.byteLength + count * 2;
  const ptr = runtime.alloc(size);
  try {
    const out = ptr + input.byteLength;
    new Int16Array(api.memory.buffer, ptr, input.length).set(input);
    const bytes = api.resample(ptr, input.byteLength, audio.rate, rate, out, count * 2);
    if (bytes !== count * 2) throw new Error("Resampling failed");
    return { type: "audio", rate, pcm: new Int16Array(api.memory.buffer, out, count).slice() };
  } finally {
    runtime.free(ptr, size);
  }
}

class Detector {
  #runtime;
  #create;
  #handle;
  #ptr;
  #onStart;
  #frames = [];

  constructor(runtime, create, { silenceMs = 500, onStart }) {
    bounded(silenceMs, 1, 10000, "Silence duration in ms");
    if (onStart !== undefined && typeof onStart !== "function") {
      throw new TypeError("Expected an onStart callback");
    }
    this.#runtime = runtime;
    this.#onStart = onStart;
    this.#create = () => {
      const handle = create(Math.ceil(silenceMs / 20));
      if (!handle) throw new Error("Could not create speech detector");
      return handle;
    };
    this.#handle = this.#create();
    try {
      this.#ptr = runtime.alloc(640);
    } catch (error) {
      runtime.exports.vad_drop(this.#handle);
      throw error;
    }
  }

  push(audio) {
    if (!this.#handle) throw new Error("Speech detector closed");
    validateAudio(audio);
    if (audio.pcm.length * 50 !== audio.rate) throw new RangeError("Expected 20 ms of audio");
    const { pcm } = resample(this.#runtime, audio, 16000);
    const api = this.#runtime.exports;
    new Int16Array(api.memory.buffer, this.#ptr, 320).set(pcm);
    const event = api.vad_push(this.#handle, this.#ptr, 640);
    if (event < 0) throw new Error("Speech detection failed");
    this.#frames.push(pcm);
    // Wasm returns events only. Keep ten pre-roll frames and two possible
    // onset frames until the third voiced frame confirms speech.
    if (event === 0 && this.#frames.length > 12) this.#frames.shift();
    if (event === 1) this.#onStart?.();
    if (event !== 3 && event !== 4) return null;
    const utterance = new Int16Array(this.#frames.length * 320);
    this.#frames.forEach((frame, i) => utterance.set(frame, i * 320));
    this.#frames.length = 0;
    return { type: "audio", rate: 16000, pcm: utterance };
  }

  reset() {
    if (!this.#handle) throw new Error("Speech detector closed");
    const next = this.#create();
    this.#runtime.exports.vad_drop(this.#handle);
    this.#handle = next;
    this.#frames.length = 0;
  }

  close() {
    if (!this.#handle) return;
    this.#runtime.exports.vad_drop(this.#handle);
    this.#runtime.free(this.#ptr, 640);
    this.#handle = 0n;
    this.#frames.length = 0;
  }
}

export class EnergyVAD extends Detector {
  constructor(runtime, { threshold = 600, ...options } = {}) {
    bounded(threshold, 1, 32768, "RMS threshold");
    super(runtime, end => runtime.exports.vad_new(threshold, end), options);
  }
}

export class SileroVAD extends Detector {
  constructor(runtime, { threshold = 0.5, ...options } = {}) {
    if (!Number.isFinite(threshold) || threshold < 0.001 || threshold > 1) {
      throw new RangeError("Silero threshold must be between 0.001 and 1");
    }
    super(runtime, end => runtime.exports.vad_silero_new(Math.round(threshold * 1000), end), options);
  }
}

// In the AudioWorklet realm this same module only registers the PCM sink.
// No provider callbacks or Wasm allocations run on the rendering thread.
if (typeof AudioWorkletProcessor !== "undefined") {
  registerProcessor("bloodstream-pcm", class extends AudioWorkletProcessor {
    frame = new Int16Array(sampleRate / 50);
    used = 0;
    process(inputs) {
      const channel = inputs[0][0];
      if (!channel) return true;
      for (const sample of channel) {
        this.frame[this.used++] = Math.max(-32768, Math.min(32767, sample * 32768));
        if (this.used === this.frame.length) {
          this.port.postMessage(this.frame);
          this.used = 0;
        }
      }
      return true;
    }
  });
}

export async function startMicrophone(onFrame, { signal, onError = console.error } = {}) {
  if (typeof onFrame !== "function" || typeof onError !== "function") {
    throw new TypeError("Expected microphone callbacks");
  }
  signal?.throwIfAborted();
  const context = new AudioContext({ sampleRate: 48000 });
  let stream, source, sink, stopped = false;
  async function stop() {
    if (stopped) return;
    stopped = true;
    signal?.removeEventListener("abort", stop);
    sink?.port.close();
    sink?.disconnect();
    source?.disconnect();
    for (const track of stream?.getTracks() ?? []) track.stop();
    await context.close();
  }
  async function fail(error) {
    if (stopped) return;
    await stop();
    onError(error);
  }
  try {
    await context.resume();
    await context.audioWorklet.addModule(import.meta.url);
    signal?.throwIfAborted();
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }
    });
    signal?.throwIfAborted();
    source = context.createMediaStreamSource(stream);
    sink = new AudioWorkletNode(context, "bloodstream-pcm", {
      numberOfOutputs: 0, channelCount: 1, channelCountMode: "explicit"
    });
    sink.onprocessorerror = () => fail(new Error("Microphone processor failed"));
    sink.port.onmessage = async ({ data }) => {
      if (stopped) return;
      try {
        await onFrame({ type: "audio", pcm: data, rate: context.sampleRate });
      } catch (error) {
        await fail(error);
      }
    };
    stream.getAudioTracks()[0].addEventListener("ended", stop, { once: true });
    signal?.addEventListener("abort", stop, { once: true });
    source.connect(sink);
    return stop;
  } catch (error) {
    await stop();
    throw error;
  }
}

export class Speaker {
  #context = new AudioContext();
  #cancel;

  async play(audio, { signal } = {}) {
    validateAudio(audio);
    signal?.throwIfAborted();
    const context = this.#context;
    if (context.state === "closed") throw new Error("Speaker closed");
    this.interrupt();
    const buffer = context.createBuffer(1, audio.pcm.length, audio.rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < channel.length; i++) channel[i] = audio.pcm[i] / 32768;
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    let cancel;
    try {
      await new Promise((resolve, reject) => {
        cancel = () => {
          source.stop();
          reject(signal?.reason ?? new DOMException("Playback interrupted", "AbortError"));
        };
        this.#cancel = cancel;
        signal?.addEventListener("abort", cancel, { once: true });
        source.onended = resolve;
        source.start();
      });
    } finally {
      source.disconnect();
      signal?.removeEventListener("abort", cancel);
      if (this.#cancel === cancel) this.#cancel = undefined;
    }
  }

  interrupt() { this.#cancel?.(); }

  async close() {
    this.interrupt();
    if (this.#context.state !== "closed") await this.#context.close();
  }
}
