// Anthropic's Messages API, streamed (K-700): POST /v1/messages with stream: true. The key goes in
// x-api-key. Events: message_start (model, input tokens), content_block_delta (text),
// message_delta (stop reason, output tokens), error (mid-stream failure).
import { json, readSse } from "./sse";
import { post, ProviderError, type StreamArgs, type Stream } from "./types";

export const ANTHROPIC_URL = "https://api.anthropic.com/v1/messages";
export const ANTHROPIC_VERSION = "2023-06-01";

type Event = {
  type?: string;
  message?: { model?: string; usage?: { input_tokens?: number; output_tokens?: number } };
  delta?: { type?: string; text?: string; stop_reason?: string | null };
  usage?: { input_tokens?: number; output_tokens?: number };
  error?: { type?: string };
};

const ERROR_KINDS: Record<string, ProviderError["kind"]> = {
  authentication_error: "key_rejected",
  permission_error: "key_rejected",
  rate_limit_error: "provider_limited",
};

export async function* anthropic(args: StreamArgs): Stream {
  const res = await post(
    ANTHROPIC_URL,
    { "x-api-key": args.key, "anthropic-version": ANTHROPIC_VERSION },
    {
      model: args.model,
      max_tokens: args.maxTokens,
      temperature: args.temperature,
      system: args.system,
      messages: [{ role: "user", content: args.user }],
      stream: true,
    },
    args,
  );
  let model = args.model;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let finishReason: string | null = null;
  for await (const { data } of readSse(res.body!, args.signal)) {
    const e = json<Event>(data);
    if (!e) continue;
    if (e.type === "message_start") {
      model = e.message?.model ?? model;
      inputTokens = e.message?.usage?.input_tokens ?? inputTokens;
      outputTokens = e.message?.usage?.output_tokens ?? outputTokens;
    } else if (e.type === "content_block_delta" && e.delta?.type === "text_delta" && e.delta.text) {
      yield e.delta.text;
    } else if (e.type === "message_delta") {
      finishReason = e.delta?.stop_reason ?? finishReason;
      outputTokens = e.usage?.output_tokens ?? outputTokens;
      inputTokens = e.usage?.input_tokens ?? inputTokens;
    } else if (e.type === "error") {
      throw new ProviderError(ERROR_KINDS[e.error?.type ?? ""] ?? "provider_error");
    }
  }
  return { model, inputTokens, outputTokens, finishReason };
}
