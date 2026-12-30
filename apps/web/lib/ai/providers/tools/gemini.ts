// Google's Gemini API with function declarations (K-735, decision 0718):
// models/<model>:streamGenerateContent?alt=sse. The key goes in x-goog-api-key, never in the
// address. A streamed chunk carries content.parts, which are text, thought, or functionCall.
import { json, readSse } from "../sse";
import { ProviderError } from "../types";
import { geminiUrl } from "../gemini";
import {
  StepError,
  logProviderFailure,
  postTool,
  type ToolCall,
  type ToolMessage,
  type ToolStream,
  type ToolStreamArgs,
} from "./types";

type Part = {
  text?: string;
  thought?: boolean;
  functionCall?: { name?: string; args?: Record<string, unknown> };
  /** Gemini 3 returns this on a functionCall and requires it back on the next request. */
  thoughtSignature?: string;
};

type Response = {
  promptFeedback?: { blockReason?: string };
  candidates?: {
    content?: { parts?: Part[] };
    finishReason?: string;
  }[];
  usageMetadata?: { promptTokenCount?: number; candidatesTokenCount?: number };
  modelVersion?: string;
  error?: { code?: number; status?: string };
};

type WireContent = { role: "user" | "model"; parts: Record<string, unknown>[] };

/** Our messages as Gemini contents. A tool result answers a function by name, as Gemini asks. */
export function geminiContents(system: string, messages: readonly ToolMessage[]): { systemInstruction: unknown; contents: WireContent[] } {
  const contents: WireContent[] = [];
  for (const message of messages) {
    if (message.role === "user") {
      contents.push({ role: "user", parts: [{ text: message.text }] });
    } else if (message.role === "assistant") {
      const parts: Record<string, unknown>[] = [];
      if (message.text) parts.push({ text: message.text });
      for (const call of message.toolCalls) {
        const signature = call.providerMeta?.thoughtSignature;
        parts.push({
          functionCall: { name: call.name, args: call.args },
          ...(typeof signature === "string" ? { thoughtSignature: signature } : {}),
        });
      }
      // K-845: Gemini refuses a content with no parts; an earlier turn that ended without an
      // answer is sent as a short note instead.
      contents.push({ role: "model", parts: parts.length ? parts : [{ text: "(no answer)" }] });
    } else {
      const part = { functionResponse: { name: message.name, response: { result: message.content } } };
      // Gemini expects every functionResponse for one model turn in a single user content.
      const last = contents.at(-1);
      if (last?.role === "user" && last.parts.every((p) => "functionResponse" in p)) last.parts.push(part);
      else contents.push({ role: "user", parts: [part] });
    }
  }
  return { systemInstruction: { parts: [{ text: system }] }, contents };
}

/**
 * K-842: the fields of Gemini's Schema object. A function declaration's `parameters` takes only
 * these, and Google refuses the whole request (400) for any other, such as `additionalProperties`
 * or `$schema`. Every keyed Gemini turn failed on its first step that way.
 */
const GEMINI_SCHEMA_FIELDS = new Set([
  "type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems",
  "properties", "required", "minProperties", "maxProperties", "minLength", "maxLength",
  "pattern", "example", "anyOf", "propertyOrdering", "default", "items", "minimum", "maximum",
]);

/** A JSON Schema reduced to the fields Gemini's Schema takes; property names are kept as they are. */
export function geminiSchema(schema: unknown): unknown {
  if (Array.isArray(schema)) return schema.map(geminiSchema);
  if (!schema || typeof schema !== "object") return schema;
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(schema as Record<string, unknown>)) {
    if (!GEMINI_SCHEMA_FIELDS.has(key)) continue;
    if (key === "properties" && value && typeof value === "object" && !Array.isArray(value)) {
      out.properties = Object.fromEntries(Object.entries(value).map(([name, sub]) => [name, geminiSchema(sub)]));
    } else if (key === "items" || key === "anyOf") {
      out[key] = geminiSchema(value);
    } else {
      out[key] = value;
    }
  }
  return out;
}

/** Names the host in a failure log for an error sent inside the stream. */
const GEMINI_LOG_URL = "https://generativelanguage.googleapis.com/";

export async function* geminiTools(args: ToolStreamArgs): ToolStream {
  const request = geminiContents(args.system, args.messages);
  const res = await postTool(
    geminiUrl(args.model),
    { "x-goog-api-key": args.key },
    {
      systemInstruction: request.systemInstruction,
      contents: request.contents,
      tools: [
        {
          functionDeclarations: args.tools.map((tool) => ({
            name: tool.name,
            description: tool.description,
            parameters: geminiSchema(tool.inputSchema),
          })),
        },
      ],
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
  let text = "";
  const calls: ToolCall[] = [];
  let looseSignature: string | undefined;
  for await (const { data } of readSse(res.body!, args.signal)) {
    const r = json<Response>(data);
    if (!r) continue;
    if (r.promptFeedback?.blockReason) throw new StepError("refused");
    if (r.error) {
      const code = r.error.code ?? 0;
      logProviderFailure(GEMINI_LOG_URL, code, JSON.stringify({ error: r.error }), args.key);
      if (code >= 500 || r.error.status === "UNAVAILABLE") throw new StepError("overloaded");
      if (code === 429 || r.error.status === "RESOURCE_EXHAUSTED") throw new ProviderError("provider_limited");
      if (code === 401 || code === 403 || /API_KEY_INVALID|API key not valid/.test(data)) throw new ProviderError("key_rejected");
      throw new ProviderError("provider_error", res.status);
    }
    model = r.modelVersion ?? model;
    const candidate = r.candidates?.[0];
    for (const part of candidate?.content?.parts ?? []) {
      if (part.functionCall?.name) {
        calls.push({
          id: crypto.randomUUID(),
          name: part.functionCall.name,
          args: part.functionCall.args ?? {},
          ...(part.thoughtSignature ? { providerMeta: { thoughtSignature: part.thoughtSignature } } : {}),
        });
      } else {
        // K-845: a streamed step may send its thought signature on a part of its own, before or
        // after the function call. Gemini refuses the next request when the step's first call
        // comes back without it, so a loose signature is kept for that call.
        if (part.thoughtSignature) looseSignature ??= part.thoughtSignature;
        if (part.text && !part.thought) {
          text += part.text;
          yield part.text;
        }
      }
    }
    finishReason = candidate?.finishReason ?? finishReason;
    if (r.usageMetadata) {
      inputTokens = r.usageMetadata.promptTokenCount ?? inputTokens;
      outputTokens = r.usageMetadata.candidatesTokenCount ?? outputTokens;
    }
  }
  const first = calls[0];
  if (first && looseSignature && typeof first.providerMeta?.thoughtSignature !== "string") {
    first.providerMeta = { ...first.providerMeta, thoughtSignature: looseSignature };
  }
  return {
    outcome: calls.length ? { toolCalls: calls } : { text },
    text,
    model,
    inputTokens,
    outputTokens,
    finishReason,
  };
}
