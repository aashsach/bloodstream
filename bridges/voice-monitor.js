// A sink on a separate branch of the microphone graph. Only speech state
// transitions cross the message port. Each call owns its own Wasm instance.
class VoiceMonitor extends AudioWorkletProcessor {
  constructor({processorOptions}) {
    super();
    this.api = new WebAssembly.Instance(processorOptions.module).exports;
    this.api.__wasm_call_ctors?.();
    this.silero = processorOptions.silero;
    // Collect 20 ms at the context rate, independently of render quantum size.
    this.size = sampleRate / 50;
    this.input = this.api.blood_alloc(this.size * 2, 16) >>> 0;
    this.output = this.api.blood_alloc(640, 16) >>> 0;
    if (!this.input || !this.output) throw Error("Cannot allocate audio buffers");
    this.reset();
    this.port.onmessage = ({data}) => {
      if (data === "stop") {
        this.api.vad_drop(this.handle);
        this.api.blood_free(this.input, this.size * 2);
        this.api.blood_free(this.output, 640);
        this.api = null;
        this.port.close();
      } else {
        this.muted = data === "mute";
        if (!this.muted) this.reset();
      }
    };
  }

  reset() {
    if (this.handle) this.api.vad_drop(this.handle);
    this.handle = this.silero ? this.api.vad_silero_new(500, 25) : this.api.vad_new(600, 25);
    if (!this.handle) throw Error("Cannot create speech detector");
    this.used = 0;
    this.speaking = null;
  }

  process(inputs) {
    if (!this.api) return false;
    const samples = inputs[0][0];
    if (!samples || this.muted) return true;
    const api = this.api;
    for (let i = 0; i < samples.length; i++) {
      // Wasm calls can grow memory and detach the old view between frames.
      if (this.used === 0 && this.frame?.buffer !== api.memory.buffer) {
        this.frame = new Int16Array(api.memory.buffer, this.input, this.size);
      }
      this.frame[this.used++] = Math.max(-32768, Math.min(32767, samples[i] * 32768));
      if (this.used !== this.size) continue;
      this.used = 0;
      const bytes = api.resample(this.input, this.size * 2, sampleRate, 16000, this.output, 640);
      if (bytes !== 640) throw Error("Cannot resample audio frame");
      const event = api.vad_push(this.handle, this.output, bytes);
      if (event < 0) throw Error("Cannot classify audio frame");
      // Start, Speech and Limit all mean speech continues.
      const speaking = event === 1 || event === 2 || event === 4;
      if (this.speaking !== speaking) {
        this.speaking = speaking;
        this.port.postMessage(speaking);
      }
    }
    return true;
  }
}

registerProcessor("voice-monitor", VoiceMonitor);
