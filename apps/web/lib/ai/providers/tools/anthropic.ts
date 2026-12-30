// Anthropic's Messages API with tools (K-735, decision 0718): POST /v1/messages with stream: true
// and `tools` in Anthropic's shape. The key goes in x-api-key, as in the K-700 text path. Events:
// content_block_start (a tool_use block's id and name), content_block_delta (text_delta, or
// input_json_delta for a tool's arguments), content_block_stop, message_delta, and error.
import { json, readSse } from "../sse";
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

export const ANTHROPIC_TOOLS_URL = "https://api.anthropic.com/v1/messages";
export const ANTHROPIC_VERSION = "2023-06-01";

type Block = {
  type?: string;
  id?: string;
  name?: string;
  input?: Record<string, unknown>;
};

type Event = {
  type?: string;
  index?: number;
  message?: { model?: string; usage?: { input_tokens?: number; output_tokens?: number } };
  content_block?: Block;
  delta?: { type?: string; text?: string; partial_json?: string; stop_reason?: string | null };
  usage?: { input_tokens?: number; output_tokens?: number };
  error?: { type?: string };
};

const ERROR_KINDS: Record<string, ProviderError["kind"]> = {
  authentication_error: "key_rejected",
  permission_error: "key_rejected",
  rate_limit_error: "provider_limited",
};

type Content =
  | { type: "text"; text: string }
  | { type: "tool_use"; id: string; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; tool_use_id: string; content: string };

/** Our messages as Anthropic content blocks. Consecutive tool results share one user turn. */
export function anthropicMessages(messages: readonly ToolMessage[]): { role: "user" | "assistant"; content: Content[] }[] {
  const out: { role: "user" | "assistant"; content: Content[] }[] = [];
  for (const message of messages) {
    if (message.role === "user") {
      out.push({ role: "user", content: [{ type: "text", text: message.text }] });
      continue;
    }
    if (message.role === "assistant") {
      const content: Content[] = [];
      if (message.text) content.push({ type: "text", text: message.text });
      for (const call of message.toolCalls) {
        content.push({ type: "tool_use", id: call.id, name: call.name, input: call.args });
      }
      out.push({ role: "assistant", content });
      continue;
    }
    const result: Content = { type: "tool_result", tool_use_id: message.callId, content: message.content };
    const last = out.at(-1);
    if (last?.role === "user" && last.content.every((c) => c.type === "tool_result")) last.content.push(result);
    else out.push({ role: "user", content: [result] });
  }
  return out;
}

export async function* anthropicTools(args: ToolStreamArgs): ToolStream {
  const res = await postTool(
    ANTHROPIC_TOOLS_URL,
    { "x-api-key": args.key, "anthropic-version": ANTHROPIC_VERSION },
    {
      model: args.model,
      max_tokens: args.maxTokens,
      temperature: args.temperature,
      system: args.system,
      messages: anthropicMessages(args.messages),
      tools: args.tools.map((tool) => ({
        name: tool.name,
        description: tool.description,
        input_schema: tool.inputSchema,
      })),
      stream: true,
    },
    args,
  );
  let model = args.model;
  let inputTokens: number | null = null;
  let outputTokens: number | null = null;
  let finishReason: string | null = null;
  let text = "";
  const blocks = new Map<number, { id: string; name: string; json: string }>();
  const calls: ToolCall[] = [];
  for await (const { data } of readSse(res.body!, args.signal)) {
    const e = json<Event>(data);
    if (!e) continue;
    if (e.type === "message_start") {
      model = e.message?.model ?? model;
      inputTokens = e.message?.usage?.input_tokens ?? inputTokens;
      outputTokens = e.message?.usage?.output_tokens ?? outputTokens;
    } else if (e.type === "content_block_start" && e.content_block?.type === "tool_use") {
      blocks.set(e.index ?? blocks.size, {
        id: e.content_block.id ?? `anthropic_${e.index ?? blocks.size}`,
        name: e.content_block.name ?? "",
        json: e.content_block.input && Object.keys(e.content_block.input).length ? JSON.stringify(e.content_block.input) : "",
      });
    } else if (e.type === "content_block_delta") {
      if (e.delta?.type === "text_delta" && e.delta.text) {
        text += e.delta.text;
        yield e.delta.text;
      } else if (e.delta?.type === "input_json_delta" && e.delta.partial_json !== undefined) {
        const block = blocks.get(e.index ?? 0);
        if (block) block.json += e.delta.partial_json;
      }
    } else if (e.type === "content_block_stop") {
      const block = blocks.get(e.index ?? 0);
      if (block) {
        calls.push({ id: block.id, name: block.name, args: toolArgs(block.json) });
        blocks.delete(e.index ?? 0);
      }
    } else if (e.type === "message_delta") {
      finishReason = e.delta?.stop_reason ?? finishReason;
      outputTokens = e.usage?.output_tokens ?? outputTokens;
      inputTokens = e.usage?.input_tokens ?? inputTokens;
    } else if (e.type === "error") {
      if (e.error?.type === "overloaded_error") throw new StepError("overloaded");
      const kind = ERROR_KINDS[e.error?.type ?? ""];
      if (kind) throw new ProviderError(kind);
      throw new ProviderError("provider_error", res.status);
    }
  }
  if (blocks.size || (calls.length && !finishReason)) throw new StepError("interrupted");
  return {
    outcome: calls.length ? { toolCalls: calls } : { text },
    text,
    model,
    inputTokens,
    outputTokens,
    finishReason,
  };
}
