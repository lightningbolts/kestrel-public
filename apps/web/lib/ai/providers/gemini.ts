// Google's Gemini API, streamed (K-700): models/<model>:streamGenerateContent?alt=sse. The key goes
// in the x-goog-api-key header, never in the address. Each event is a whole GenerateContentResponse;
// the last carries usageMetadata and the finish reason.
import { json, readSse } from "./sse";
import { post, ProviderError, type StreamArgs, type Stream } from "./types";

export const GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models";

type Response = {
  candidates?: { content?: { parts?: { text?: string; thought?: boolean }[] }; finishReason?: string }[];
  usageMetadata?: { promptTokenCount?: number; candidatesTokenCount?: number; thoughtsTokenCount?: number };
  modelVersion?: string;
  error?: { code?: number; status?: string };
};

export function geminiUrl(model: string): string {
  return `${GEMINI_BASE}/${encodeURIComponent(model.replace(/^models\//, ""))}:streamGenerateContent?alt=sse`;
}

export async function* gemini(args: StreamArgs): Stream {
  const res = await post(
    geminiUrl(args.model),
    { "x-goog-api-key": args.key },
    {
      systemInstruction: { parts: [{ text: args.system }] },
      contents: [{ role: "user", parts: [{ text: args.user }] }],
      generationConfig: { temperature: args.temperature, maxOutputTokens: args.maxTokens },
    },
    args,
    // A key Google does not know is 400 INVALID_ARGUMENT with the reason API_KEY_INVALID.
    (status, text) => (status === 400 && /API_KEY_INVALID|API key not valid/.test(text) ? "key_rejected" : null),
  );
  let model = args.model;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let finishReason: string | null = null;
  for await (const { data } of readSse(res.body!, args.signal)) {
    const r = json<Response>(data);
    if (!r) continue;
    if (r.error) {
      const code = r.error.code ?? 0;
      throw new ProviderError(code === 401 || code === 403 ? "key_rejected" : code === 429 ? "provider_limited" : "provider_error");
    }
    model = r.modelVersion ?? model;
    const c = r.candidates?.[0];
    for (const part of c?.content?.parts ?? []) if (part.text && !part.thought) yield part.text;
    finishReason = c?.finishReason ?? finishReason;
    if (r.usageMetadata) {
      inputTokens = r.usageMetadata.promptTokenCount ?? inputTokens;
      outputTokens = r.usageMetadata.candidatesTokenCount ?? outputTokens;
    }
  }
  return { model, inputTokens, outputTokens, finishReason };
}
