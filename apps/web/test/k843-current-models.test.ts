// K-843: the suggested models were a year out of date (gpt-5-mini, gemini-2.5-flash, Llama 3.3).
import { describe, expect, it } from "vitest";
import { DEFAULT_MODELS, MODELS, isModelId } from "@/lib/ai/providers/models";
import { isReasoningModel } from "@/lib/ai/providers/openai";
import { modelFromEnv } from "@/lib/bot/command-parser";

const RETIRED = /gpt-[34]|gpt-5-|gpt-5\.[0-5]\b|gemini-[12]\.|gemini-3(?:\.[0-4])?-|llama-3|claude-[0-9]|claude-(?:haiku|sonnet|opus)-[1-4]/;

describe("suggested models", () => {
  it("suggests no retired or year-old model", () => {
    for (const [provider, list] of Object.entries(MODELS)) {
      for (const m of list) {
        expect(isModelId(m), m).toBe(true);
        expect(m, `${provider}: ${m}`).not.toMatch(RETIRED);
      }
    }
  });

  it("defaults to the first suggestion, and OpenRouter starts free", () => {
    for (const [provider, list] of Object.entries(MODELS)) expect(DEFAULT_MODELS[provider as keyof typeof MODELS]).toBe(list[0]);
    expect(DEFAULT_MODELS.openrouter).toMatch(/:free$/);
  });

  it("treats GPT-6 models as reasoning models, which take no temperature", () => {
    expect(isReasoningModel("gpt-6-luna")).toBe(true);
    expect(isReasoningModel("openai/gpt-6.2-sol")).toBe(true);
    expect(isReasoningModel("gpt-5-mini")).toBe(true);
    expect(isReasoningModel("o4-mini")).toBe(true);
    expect(isReasoningModel("gpt-4.1-mini")).toBe(false);
  });

  it("gives the bot parser the current Gemini default", () => {
    expect(modelFromEnv({ BOT_MODEL_API_KEY: "k" })).not.toBeNull();
  });
});
