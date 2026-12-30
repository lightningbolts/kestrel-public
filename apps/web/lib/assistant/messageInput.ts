// A saved message as the routes accept it (K-743, K-1131): the question or the final answer only.
import { AI_MODES, AI_PROVIDERS, type AiMode, type AiProvider } from "@kestrel/schema/ai";
import { MAX_BODY_BYTES, MAX_STEPS, type MessageInput, type MessageRole } from "./history";

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** A message as the route accepts it, or the reason it is refused. */
export function messageOf(body: unknown): MessageInput | { error: "bad_request" } {
  if (!isRecord(body)) return { error: "bad_request" };
  const role = body.role;
  if (role !== "user" && role !== "assistant") return { error: "bad_request" };
  const text = body.body;
  if (typeof text !== "string" || text.length === 0) return { error: "bad_request" };
  if (new TextEncoder().encode(text).byteLength > MAX_BODY_BYTES) return { error: "bad_request" };
  const sources = body.sources ?? [];
  if (!Array.isArray(sources)) return { error: "bad_request" };
  const steps = body.steps ?? [];
  if (!Array.isArray(steps) || steps.length > MAX_STEPS || !steps.every((s) => typeof s === "string")) {
    return { error: "bad_request" };
  }
  const checks = body.checks ?? null;
  if (checks !== null && !isRecord(checks)) return { error: "bad_request" };
  const provider = body.provider;
  if (typeof provider !== "string" || !(AI_PROVIDERS as readonly string[]).includes(provider)) {
    return { error: "bad_request" };
  }
  const mode = body.mode;
  if (typeof mode !== "string" || !(AI_MODES as readonly string[]).includes(mode)) return { error: "bad_request" };
  const model = body.model;
  if (typeof model !== "string" || model.trim().length === 0 || model.length > 200) return { error: "bad_request" };
  return {
    role: role as MessageRole,
    body: text,
    sources,
    steps: steps as string[],
    checks,
    provider: provider as AiProvider,
    model: model.trim(),
    mode: mode as AiMode,
  };
}

/** A finished turn's question and answer, sent as `messages`; null when the body has none. */
export function pairOf(body: unknown): [MessageInput, MessageInput] | { error: "bad_request" } | null {
  if (!isRecord(body) || body.messages === undefined) return null;
  if (!Array.isArray(body.messages) || body.messages.length !== 2) return { error: "bad_request" };
  const [question, answer] = body.messages.map(messageOf);
  if (!question || !answer || "error" in question || "error" in answer) return { error: "bad_request" };
  return question.role === "user" && answer.role === "assistant" ? [question, answer] : { error: "bad_request" };
}
