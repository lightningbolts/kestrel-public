// OpenAI's Chat Completions with function calling (K-735, decision 0718), and the same wire format
// for OpenRouter. The key goes in the Authorization header. A streamed tool call arrives as
// delta.tool_calls[{index, id, function:{name, arguments}}] across chunks, so the arguments are
// joined per index and parsed once the stream ends.
import { json, readSse } from "../sse";
import { isReasoningModel } from "../openai";
import { ProviderError } from "../types";
import {
  StepError,
  postTool,
  toolArgs,
  type ToolCall,
  type ToolMessage,
  type ToolStream,
  type ToolStreamArgs,
} from "./types";

export const OPENAI_TOOLS_URL = "https://api.openai.com/v1/chat/completions";
export const OPENROUTER_TOOLS_URL = "https://openrouter.ai/api/v1/chat/completions";
export const OPENROUTER_SITE_URL = "https://kestrel.joinclick.co";

type Chunk = {
  model?: string;
  choices?: {
    delta?: {
      refusal?: string;
      content?: string | null;
      tool_calls?: { index?: number; id?: string; function?: { name?: string; arguments?: string } }[];
    };
    finish_reason?: string | null;
  }[];
  usage?: { prompt_tokens?: number; completion_tokens?: number } | null;
  error?: { code?: string | number; type?: string };
};

type WireMessage =
  | { role: "system"; content: string }
  | { role: "user"; content: string }
  | {
      role: "assistant";
      content: string | null;
      tool_calls?: { id: string; type: "function"; function: { name: string; arguments: string } }[];
    }
  | { role: "tool"; tool_call_id: string; content: string };

/** Our messages as OpenAI chat messages. */
export function openaiMessages(system: string, messages: readonly ToolMessage[]): WireMessage[] {
  const out: WireMessage[] = [{ role: "system", content: system }];
  for (const message of messages) {
    if (message.role === "user") {
      out.push({ role: "user", content: message.text });
    } else if (message.role === "assistant") {
      out.push({
        role: "assistant",
        content: message.text || null,
        ...(message.toolCalls.length
          ? {
              tool_calls: message.toolCalls.map((call) => ({
                id: call.id,
                type: "function" as const,
                function: { name: call.name, arguments: JSON.stringify(call.args) },
              })),
            }
          : {}),
      });
    } else {
      out.push({ role: "tool", tool_call_id: message.callId, content: message.content });
    }
  }
  return out;
}

export type ChatToolOptions = {
  url: string;
  headers: Record<string, string>;
  /** OpenRouter takes max_tokens; OpenAI's newer models take only max_completion_tokens. */
  tokensField: "max_tokens" | "max_completion_tokens";
};

/** One streamed chat completion that may call tools, in the OpenAI format. */
export async function* chatCompletionsTools(args: ToolStreamArgs, options: ChatToolOptions): ToolStream {
  const reasoning = isReasoningModel(args.model);
  const body: Record<string, unknown> = {
    model: args.model,
    messages: openaiMessages(args.system, args.messages),
    tools: args.tools.map((tool) => ({
      type: "function",
      function: { name: tool.name, description: tool.description, parameters: tool.inputSchema },
    })),
    stream: true,
    stream_options: { include_usage: true },
    [options.tokensField]: reasoning ? args.maxTokens * 4 + 1000 : args.maxTokens,
  };
  if (reasoning) body.reasoning_effort = "low";
  else body.temperature = args.temperature;
  const res = await postTool(options.url, { authorization: `Bearer ${args.key}`, ...options.headers }, body, args);
  let model = args.model;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let finishReason: string | null = null;
  let text = "";
  const calls = new Map<number, { id: string; name: string; json: string }>();
  for await (const { data } of readSse(res.body!, args.signal)) {
    if (data.trim() === "[DONE]") {
      finishReason ??= calls.size ? "tool_calls" : "stop";
      break;
    }
    const c = json<Chunk>(data);
    if (!c) continue;
    if (c.error) {
      const code = String(c.error.code ?? c.error.type ?? "");
      if (Number(code) >= 500 || /overloaded/.test(code)) throw new StepError("overloaded");
      if (/content_filter/.test(code)) throw new StepError("refused");
      if (code === "429" || /rate_limit/.test(code)) throw new ProviderError("provider_limited");
      if (/^(401|403|invalid_api_key)$/.test(code)) throw new ProviderError("key_rejected");
      throw new ProviderError("provider_error", res.status);
    }
    model = c.model ?? model;
    for (const choice of c.choices ?? []) {
      const delta = choice.delta;
      if (delta?.refusal) throw new StepError("refused");
      if (delta?.content) {
        text += delta.content;
        yield delta.content;
      }
      for (const part of delta?.tool_calls ?? []) {
        const index = part.index ?? 0;
        const held = calls.get(index) ?? { id: part.id ?? `openai_${index}`, name: "", json: "" };
        if (part.id) held.id = part.id;
        if (part.function?.name && !held.name) held.name = part.function.name;
        if (part.function?.arguments) held.json += part.function.arguments;
        calls.set(index, held);
      }
      finishReason = choice.finish_reason ?? finishReason;
    }
    if (c.usage) {
      inputTokens = c.usage.prompt_tokens ?? inputTokens;
      outputTokens = c.usage.completion_tokens ?? outputTokens;
    }
  }
  if (calls.size && !finishReason) throw new StepError("interrupted");
  const toolCalls: ToolCall[] = [...calls.entries()]
    .sort(([a], [b]) => a - b)
    .map(([, held]) => ({ id: held.id, name: held.name, args: toolArgs(held.json) }));
  return {
    outcome: toolCalls.length ? { toolCalls } : { text },
    text,
    model,
    inputTokens,
    outputTokens,
    finishReason,
  };
}

export function openaiTools(args: ToolStreamArgs): ToolStream {
  return chatCompletionsTools(args, { url: OPENAI_TOOLS_URL, headers: {}, tokensField: "max_completion_tokens" });
}

export function openrouterTools(args: ToolStreamArgs): ToolStream {
  return chatCompletionsTools(args, {
    url: OPENROUTER_TOOLS_URL,
    headers: { "HTTP-Referer": OPENROUTER_SITE_URL, "X-Title": "Kestrel" },
    tokensField: "max_tokens",
  });
}
