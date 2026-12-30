// OpenAI's Chat Completions, streamed (K-700), and the same wire format for OpenRouter. The key goes
// in the Authorization header. With stream_options.include_usage the last chunk carries the token
// counts and no choices. A reasoning model (o-series, GPT-5) takes max_completion_tokens with room
// for its reasoning, and no temperature.
import { json, readSse } from "./sse";
import { post, ProviderError, type StreamArgs, type Stream } from "./types";

export const OPENAI_URL = "https://api.openai.com/v1/chat/completions";

type Chunk = {
  model?: string;
  choices?: { delta?: { content?: string | null }; finish_reason?: string | null }[];
  usage?: { prompt_tokens?: number; completion_tokens?: number } | null;
  error?: { code?: string | number; type?: string };
};

/** A model that reasons before it answers, so takes no temperature: o-series and GPT-5 or later (K-843). */
export function isReasoningModel(model: string): boolean {
  return /^(o\d|gpt-(?:[5-9]|\d{2,}))/i.test(model.replace(/^openai\//i, ""));
}

export type ChatOptions = {
  url: string;
  headers: Record<string, string>;
  /** OpenRouter takes max_tokens; OpenAI's newer models take only max_completion_tokens. */
  tokensField: "max_tokens" | "max_completion_tokens";
};

/** One streamed chat completion in the OpenAI format. */
export async function* chatCompletions(args: StreamArgs, options: ChatOptions): Stream {
  const reasoning = isReasoningModel(args.model);
  const body: Record<string, unknown> = {
    model: args.model,
    messages: [
      { role: "system", content: args.system },
      { role: "user", content: args.user },
    ],
    stream: true,
    stream_options: { include_usage: true },
    [options.tokensField]: reasoning ? args.maxTokens * 4 + 1000 : args.maxTokens,
  };
  if (reasoning) body.reasoning_effort = "low";
  else body.temperature = args.temperature;
  const res = await post(options.url, { authorization: `Bearer ${args.key}`, ...options.headers }, body, args);
  let model = args.model;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let finishReason: string | null = null;
  for await (const { data } of readSse(res.body!, args.signal)) {
    if (data.trim() === "[DONE]") break;
    const c = json<Chunk>(data);
    if (!c) continue;
    if (c.error) {
      const code = String(c.error.code ?? c.error.type ?? "");
      throw new ProviderError(code === "429" || /rate_limit/.test(code) ? "provider_limited" : code === "401" ? "key_rejected" : "provider_error");
    }
    model = c.model ?? model;
    for (const choice of c.choices ?? []) {
      if (choice.delta?.content) yield choice.delta.content;
      finishReason = choice.finish_reason ?? finishReason;
    }
    if (c.usage) {
      inputTokens = c.usage.prompt_tokens ?? inputTokens;
      outputTokens = c.usage.completion_tokens ?? outputTokens;
    }
  }
  return { model, inputTokens, outputTokens, finishReason };
}

export function openai(args: StreamArgs): Stream {
  return chatCompletions(args, { url: OPENAI_URL, headers: {}, tokensField: "max_completion_tokens" });
}
