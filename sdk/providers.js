import { resample, validateAudio } from "./pipeline.js";

// The access code authorizes a local gateway. Provider credentials and model
// selection stay with its operator.
export class ProviderGateway {
  #runtime;
  #base;
  #token;

  constructor(runtime, {token, url = "http://127.0.0.1:8092"}) {
    const base = new URL(url);
    if (base.username || base.password || base.search || base.hash ||
        !(base.protocol === "https:" || (base.protocol === "http:" && base.hostname === "127.0.0.1"))) {
      throw new TypeError("Use HTTPS or loopback for the provider gateway");
    }
    if (typeof token !== "string" || !/^[!-~]{24,1024}$/.test(token)) {
      throw new TypeError("Expected a gateway access code");
    }
    this.#runtime = runtime;
    this.#base = base.href.replace(/\/$/, "");
    this.#token = token;
  }

  async #post(path, body, signal, type) {
    const response = await fetch(this.#base + "/api/" + path, {
      method: "POST", signal, body, redirect: "error", credentials: "omit",
      headers: {Authorization: "Bearer " + this.#token, "Content-Type": type}
    });
    if (!response.ok) throw new Error(path + " failed (HTTP " + response.status + ")");
    return response;
  }

  providers({stt = "openai", tts = "openai"} = {}) {
    if (!["openai", "deepgram"].includes(stt) || !["openai", "cartesia", "elevenlabs"].includes(tts)) {
      throw new RangeError("Unknown speech provider");
    }
    return {
      stt: async (frame, {signal}) => {
        const {pcm} = resample(this.#runtime, frame, 16000);
        const response = await this.#post("transcribe/" + stt, pcm, signal, "application/octet-stream");
        return response.text();
      },
      model: async (request, {signal}) => {
        const response = await this.#post("chat/openai", JSON.stringify(request), signal, "application/json");
        const {reply, call} = await response.json();
        if (typeof reply === "string") return reply;
        if (call?.name && call.arguments) return call;
        throw new Error("Malformed model response");
      },
      tts: async (text, {signal}) => {
        const response = await this.#post("speak/" + tts, text, signal, "text/plain;charset=UTF-8");
        const frame = {type: "audio", rate: 24000, pcm: new Int16Array(await response.arrayBuffer())};
        validateAudio(frame);
        return frame;
      }
    };
  }

  // Wait for upstream authentication before acquiring the microphone.
  async deepgramLive({signal, onTranscript} = {}) {
    signal?.throwIfAborted();
    const socket = new WebSocket(this.#base.replace(/^http/, "ws") + "/api/live/deepgram");
    const finals = [];
    let ready = false, finishing = false, settled = false;
    let resolveReady, rejectReady, resolveDone, rejectDone;
    const connected = new Promise((resolve, reject) => { resolveReady = resolve; rejectReady = reject; });
    const done = new Promise((resolve, reject) => { resolveDone = resolve; rejectDone = reject; });
    // Consumers can wait until finish() to observe a mid-stream disconnect.
    done.catch(() => {});
    const end = (error, success = false) => {
      if (settled) return;
      settled = true;
      signal?.removeEventListener("abort", abort);
      if (!success) {
        rejectReady(error);
        rejectDone(error);
      } else {
        resolveDone(finals.join(" "));
      }
      socket.close();
    };
    const abort = () => end(signal?.reason ?? new DOMException("Transcription cancelled", "AbortError"));
    signal?.addEventListener("abort", abort, {once:true});
    socket.onopen = () => { if (!settled) socket.send(this.#token); };
    socket.onclose = socket.onerror = () => end(new Error("Deepgram connection closed before completion"));
    socket.onmessage = ({data}) => {
      if (settled) return;
      if (!ready && data === "ready") {
        ready = true;
        resolveReady();
        return;
      }
      if (finishing && data === "done") return end(undefined, true);
      try {
        const event = JSON.parse(data);
        if (!ready || typeof event.text !== "string" || typeof event.final !== "boolean") {
          throw new Error("Malformed transcript");
        }
        if (event.final && event.text) finals.push(event.text);
        onTranscript?.(event);
      } catch (error) {
        end(error);
      }
    };
    await connected;
    return {
      done,
      push: frame => {
        if (settled || finishing) throw new Error("Transcription is closed");
        if (frame.pcm.length * 50 !== frame.rate) throw new RangeError("Expected 20 ms of audio");
        if (socket.bufferedAmount > 64000) {
          const error = new Error("Deepgram upload stalled");
          end(error);
          throw error;
        }
        socket.send(resample(this.#runtime, frame, 16000).pcm);
      },
      finish() {
        if (!settled && !finishing) {
          finishing = true;
          socket.send("finish");
        }
        return done;
      },
      close: abort
    };
  }
}
