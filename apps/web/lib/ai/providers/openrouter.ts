// OpenRouter (K-700): the OpenAI chat format at its own address. HTTP-Referer and X-Title name the
// site, as OpenRouter asks of every app.
import { chatCompletions } from "./openai";
import type { StreamArgs, Stream } from "./types";

export const OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions";
export const SITE_URL = "https://kestrel.joinclick.co";

export function openrouter(args: StreamArgs): Stream {
  return chatCompletions(args, {
    url: OPENROUTER_URL,
    headers: { "HTTP-Referer": SITE_URL, "X-Title": "Kestrel" },
    tokensField: "max_tokens",
  });
}
