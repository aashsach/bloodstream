import type { Runtime } from "./index.js";

export interface AudioFrame {
  type: "audio";
  /** Mono, signed 16-bit samples. */
  pcm: Int16Array;
  /** Sample rate in Hz, from 8000 through 48000. */
  rate: number;
}
export interface TextFrame { type: "text"; text: string }
export type Frame = AudioFrame | TextFrame;
export interface RunOptions { signal?: AbortSignal }
export type Processor = (
  frame: Frame,
  context: { signal: AbortSignal }
) => Frame | null | Promise<Frame | null>;

export class Pipeline {
  constructor(stages: readonly Processor[]);
  run(frame: Frame, options?: RunOptions): Promise<Frame | null>;
  /** Abort all pending runs. The next run starts fresh. */
  interrupt(): void;
}

export function validateAudio(audio: unknown): asserts audio is AudioFrame;
export function resample(runtime: Runtime, audio: AudioFrame, rate: number): AudioFrame;

export interface VADOptions {
  /** Energy RMS amplitude (1–32768) or Silero probability (0.001–1). */
  threshold?: number;
  /** Rounded up to 20 ms. Default 500. */
  silenceMs?: number;
  /** Called synchronously when the detector confirms speech. */
  onStart?: () => void;
}

declare class Detector {
  constructor(runtime: Runtime, options?: VADOptions);
  /** Accept one 20 ms frame. Returns 16 kHz audio at end or segment limit. */
  push(audio: AudioFrame): AudioFrame | null;
  reset(): void;
  close(): void;
}
export class EnergyVAD extends Detector {}
export class SileroVAD extends Detector {}

export function startMicrophone(
  onFrame: (audio: AudioFrame) => void | Promise<void>,
  options?: RunOptions & { onError?: (error: unknown) => void }
): Promise<() => Promise<void>>;

export class Speaker {
  /** Playing a new clip interrupts any previous clip. */
  play(audio: AudioFrame, options?: RunOptions): Promise<void>;
  interrupt(): void;
  close(): Promise<void>;
}
