// The provider adapters (K-700, decision 0681), one per provider a reader can bring a key for.
import { anthropic } from "./anthropic";
import { gemini } from "./gemini";
import { openai } from "./openai";
import { openrouter } from "./openrouter";
import type { Adapter, KeyProvider } from "./types";

export type { Adapter, KeyProvider, StreamArgs, StreamEnd, Stream, ProviderErrorKind } from "./types";
export { ProviderError } from "./types";
export { DEFAULT_MODELS, isKeyProvider, isModelId, KEY_PROVIDERS, MODELS } from "./models";

export const ADAPTERS: Record<KeyProvider, Adapter> = { anthropic, openai, gemini, openrouter };
