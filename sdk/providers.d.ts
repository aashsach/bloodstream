import type { Runtime, AgentOptions, AudioFrame } from "./index.js";

export interface Transcript {
  text: string;
  final: boolean;
  speechFinal: boolean;
  words: { word: string; start: number; end: number; confidence: number }[];
}
export interface LiveTranscription {
  readonly done: Promise<string>;
  push(frame: AudioFrame): void;
  finish(): Promise<string>;
  close(): void;
}
export interface SpeechProviders {
  stt?: "openai" | "deepgram";
  tts?: "openai" | "elevenlabs" | "cartesia";
}
export class ProviderGateway {
  constructor(runtime: Runtime, options: {token: string; url?: string});
  providers(options?: SpeechProviders): Required<Pick<AgentOptions, "model" | "stt" | "tts">>;
  deepgramLive(options?: {
    signal?: AbortSignal;
    onTranscript?: (event: Transcript) => void;
  }): Promise<LiveTranscription>;
}
