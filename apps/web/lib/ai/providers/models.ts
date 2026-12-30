// The providers a reader can bring a key for and the models each starts with (K-700, decision
// 0681). The account page (K-693) shows MODELS as suggestions; a reader can type any other model id
// their provider offers. No adapter code here, so the browser can import it.
import type { KeyProvider } from "./types";

export const KEY_PROVIDERS = ["anthropic", "openai", "gemini", "openrouter"] as const satisfies readonly KeyProvider[];

export function isKeyProvider(v: unknown): v is KeyProvider {
  return typeof v === "string" && (KEY_PROVIDERS as readonly string[]).includes(v);
}

/**
 * Inexpensive current models, the first of each list the default (K-843, checked 2026-12-13
 * against each provider's own model ids as OpenRouter lists them). Update these when a provider
 * retires a model; a reader's saved model is theirs and is never changed for them.
 * - anthropic: Haiku 5.5, then Sonnet 5.5.
 * - openai: GPT-6 Luna (the cheapest current model), GPT-6.1 Terra, GPT-6.2 Sol.
 * - gemini: 3.5 Flash-Lite (the newest Lite), 3.8 Flash, Gemini 4 Hydrogen.
 * - openrouter: a free tool-calling model first, so a reader can start at no cost, then two paid ones.
 */
export const MODELS: Record<KeyProvider, readonly string[]> = {
  anthropic: ["claude-haiku-5-5", "claude-sonnet-5-5"],
  openai: ["gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol"],
  gemini: ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen"],
  openrouter: ["meta/muse-ember-1.1:free", "google/gemini-3.5-flash-lite", "openai/gpt-6-luna"],
};

export const DEFAULT_MODELS: Record<KeyProvider, string> = {
  anthropic: MODELS.anthropic[0]!,
  openai: MODELS.openai[0]!,
  gemini: MODELS.gemini[0]!,
  openrouter: MODELS.openrouter[0]!,
};

/** A model id as a reader may type it: letters, digits, and . _ : / - only, at most 120 characters. */
export function isModelId(v: unknown): v is string {
  return typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$/.test(v);
}
