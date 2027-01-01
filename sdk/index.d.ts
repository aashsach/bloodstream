import type { AudioFrame, Processor, RunOptions } from "./pipeline.js";
export * from "./pipeline.js";
export * from "./providers.js";

export interface Runtime {
  readonly exports: WebAssembly.Exports & { memory: WebAssembly.Memory };
  alloc(bytes: number): number;
  free(ptr: number, bytes: number): void;
}
export function loadWasm(source: string | URL | BufferSource | WebAssembly.Module): Promise<Runtime>;

export type JSONObject = Record<string, unknown>;
export interface Call {
  id?: string;
  name: string;
  arguments: JSONObject;
}
export interface Message {
  role: "user" | "assistant" | "tool";
  content: string;
  call?: Required<Call>;
  callId?: string;
}
export interface ModelRequest {
  node: string;
  prompt: string;
  history: Message[];
  tools: {name: string; description: string; parameters: JSONObject}[];
}
export type Callback<Input, Output> =
  (input: Input, context: {signal: AbortSignal}) => Output | Promise<Output>;
export interface Tool {
  description?: string;
  parameters?: JSONObject;
  execute: Callback<JSONObject, {content: string; next?: string}>;
}
export interface FlowNode {
  instructions: string;
  tools?: string[];
  terminal?: boolean;
  waitForUser?: boolean;
  reset?: boolean;
}
export interface Flow {
  initial: string;
  nodes: Record<string, FlowNode>;
}
export type AgentOptions = {
  model: Callback<ModelRequest, string | Call>;
  stt?: Callback<AudioFrame, string>;
  tts?: Callback<string, AudioFrame>;
  tools?: Record<string, Tool>;
  maxCalls?: number;
  maxHistory?: number;
} & ({instructions: string; flow?: Flow} | {instructions?: string; flow: Flow});
export interface TurnResult {
  node: string;
  reply: string;
  finished: boolean;
  audio?: AudioFrame;
}
export class Agent {
  constructor(runtime: Runtime, options: AgentOptions);
  readonly busy: boolean;
  readonly finished: boolean;
  turn(input: string | AudioFrame, options?: RunOptions): Promise<TurnResult>;
  readonly process: Processor;
  interrupt(): boolean;
  close(): void;
}
