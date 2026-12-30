// How much each suggested model reads in one call, in tokens (K-1028, decision 0899). No adapter
// code here, so the browser can import it.
//
// Source: OpenRouter's public model list, https://openrouter.ai/api/v1/models, read 2026-12-23
// (`context_length` of each model; the provider's own model ids map to the same models). The free
// OpenRouter default, meta/muse-ember-1.1:free, was not in that list on that date, so it gets the
// cautious window like any model id not listed here. Update these with MODELS in models.ts.
import type { KeyProvider } from "./types";

/** The window of a model id that is not listed: small enough for any current chat model. */
export const CAUTIOUS_WINDOW = 32_000;

const WINDOWS: Record<string, number> = {
  "claude-haiku-5-5": 1_000_000,
  "claude-sonnet-5-5": 1_000_000,
  "gpt-6-luna": 1_050_000,
  "gpt-6.1-terra": 1_050_000,
  "gpt-6.2-sol": 1_050_000,
  "gemini-3.5-flash-lite": 1_048_576,
  "gemini-3.8-flash": 1_048_576,
  "gemini-4-hydrogen": 1_048_576,
};

/** OpenRouter's own ids for the same models ("google/gemini-3.5-flash-lite"). */
const VENDORS: Partial<Record<string, KeyProvider>> = { anthropic: "anthropic", openai: "openai", google: "gemini" };

/**
 * The context window of `model` at `provider`, in tokens. A dated id ("claude-haiku-5-5-20261101")
 * reads as its model; an OpenRouter id as the vendor's model, except a ":free" one, whose window
 * OpenRouter may set lower. Anything else gets CAUTIOUS_WINDOW.
 */
export function contextWindow(provider: KeyProvider, model: string): number {
  let id = model.replace(/^models\//, "");
  if (provider === "openrouter") {
    const [vendor, rest] = id.split("/", 2);
    if (!rest || !vendor || !VENDORS[vendor] || rest.includes(":")) return CAUTIOUS_WINDOW;
    // OpenRouter writes Anthropic's versions with dots ("claude-haiku-5.5").
    id = vendor === "anthropic" ? rest.replace(/\./g, "-") : rest;
  }
  const known = WINDOWS[id];
  if (known) return known;
  const dated = /^(.*)-\d{8}$/.exec(id);
  return (dated && WINDOWS[dated[1]!]) || CAUTIOUS_WINDOW;
}
