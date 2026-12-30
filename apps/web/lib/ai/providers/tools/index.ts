// The provider tool-use adapters (K-735, decision 0718): one per keyed provider, beside K-700's
// text-only adapters and sharing the same fetch-only, server-sent-events shape.
import { anthropicTools } from "./anthropic";
import { geminiTools } from "./gemini";
import { openaiTools, openrouterTools } from "./openai";
import { ProviderError } from "../types";
import { RETRY_DELAYS_MS, sleep, StepError, type ToolAdapter, type ToolAdapters } from "./types";
export { StepError };

export type {
  ToolAdapter,
  ToolAdapters,
  ToolCall,
  ToolDef,
  ToolMessage,
  ToolOutcome,
  ToolStream,
  ToolStreamArgs,
  ToolStreamEnd,
} from "./types";
export { postTool, toolArgs } from "./types";
export { anthropicMessages } from "./anthropic";
export { openaiMessages } from "./openai";
export { geminiContents } from "./gemini";

// Retry inside one journal operation. Only a completed response can dispatch tools.
function resilient(adapter: ToolAdapter): ToolAdapter {
  return async function* (args) {
    let corrected = false;
    for (let attempt = 0; ; attempt++) {
      if (args.signal?.aborted) throw new ProviderError("aborted");
      try {
        const end = yield* adapter(args);
        const reason = end.finishReason;
        if (/^(SAFETY|RECITATION|BLOCKLIST|PROHIBITED_CONTENT|SPII|IMAGE_SAFETY|content_filter|refusal)$/i.test(reason ?? "")) {
          throw new StepError("refused");
        }
        if (reason === "MALFORMED_FUNCTION_CALL") throw new StepError("malformed");
        if ("toolCalls" in end.outcome && end.outcome.toolCalls.some(call => !call.name)) throw new StepError("malformed");
        if ("text" in end.outcome) {
          if (!end.text.trim()) throw new StepError("no_text");
          if (!reason) throw new StepError("interrupted");
        }
        return end;
      } catch (error) {
        // A status marks a final response. postTool already retried transient HTTP errors.
        if (!(error instanceof ProviderError) || error.status || args.signal?.aborted ||
            error.kind === "key_rejected" || error.kind === "aborted") throw error;
        if (error instanceof StepError && error.detail === "refused") throw error;
        if (error instanceof StepError && error.detail === "malformed") {
          if (corrected) throw error;
          corrected = true;
          args = { ...args, system: args.system + "\nYour last function call was malformed. Use a listed tool and valid JSON arguments matching its schema." };
        }
        if (attempt >= RETRY_DELAYS_MS.length) {
          if (!(error instanceof StepError) && error.kind === "provider_error") throw new StepError("interrupted");
          throw error;
        }
        yield ""; // Clear any partial text before restarting this step.
        await (args.sleep ?? sleep)(RETRY_DELAYS_MS[attempt]!);
      }
    }
  };
}

export const TOOL_ADAPTERS: ToolAdapters = {
  anthropic: resilient(anthropicTools),
  openai: resilient(openaiTools),
  gemini: resilient(geminiTools),
  openrouter: resilient(openrouterTools),
};
