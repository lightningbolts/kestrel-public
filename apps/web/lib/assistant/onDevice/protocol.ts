// The on-device tool protocol (K-736, decision 0722). Chrome's built-in model answers each step with
// exactly one JSON object: a tool call or the answer. The Prompt API's `responseConstraint` holds it
// to that shape, `parseStep` is the strict reader, and `onDeviceSystemPrompt` gives it the assistant
// rules plus a compact tool list that fits the model's small context.
import { assistantSystemPrompt, type AssistantSubject } from "../rules";

/** Bump when the protocol text changes; the pin test records the text with this version. */
export const ON_DEVICE_PROTOCOL_VERSION = 1;

/** A tool as the tool route returns it: a name, a description, and its JSON Schema. */
export type OnDeviceTool = {
  name: string;
  description: string;
  inputSchema: Record<string, unknown>;
};

export type ParsedStep =
  | { kind: "tool"; name: string; args: Record<string, unknown> }
  | { kind: "answer"; text: string }
  | { kind: "invalid"; reason: string };

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * The JSON Schema the Prompt API is given as `responseConstraint`: either a tool call with one of
 * the allowed names, or the answer. Every object forbids keys it did not name.
 */
export function onDeviceResponseConstraint(toolNames: readonly string[]): Record<string, unknown> {
  return {
    type: "object",
    anyOf: [
      {
        type: "object",
        properties: {
          tool: { type: "string", enum: [...toolNames] },
          args: { type: "object" },
        },
        required: ["tool", "args"],
        additionalProperties: false,
      },
      {
        type: "object",
        properties: { answer: { type: "string" } },
        required: ["answer"],
        additionalProperties: false,
      },
    ],
  };
}

/** Remove one ```json fence around the reply, when the model wrapped it. */
function unfence(raw: string): string {
  let text = raw.trim();
  if (!/^```json\s*$/i.test(text.split("\n", 1)[0] ?? "")) return text;
  const firstBreak = text.indexOf("\n");
  if (firstBreak === -1) return text;
  text = text.slice(firstBreak + 1).trimEnd();
  if (text.endsWith("```")) text = text.slice(0, -3).trimEnd();
  return text;
}

/**
 * Read one step the model wrote. Only the two shapes are accepted, with no extra keys: an unknown
 * tool name, non-object arguments, an empty answer, a fence other than one ```json, or any junk is
 * `invalid` with a short reason for the corrective re-prompt.
 */
export function parseStep(raw: string, allowedNames: readonly string[]): ParsedStep {
  const text = unfence(raw);
  if (!text) return { kind: "invalid", reason: "empty reply" };
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return { kind: "invalid", reason: "not JSON" };
  }
  if (!isObject(value)) return { kind: "invalid", reason: "not a JSON object" };
  const keys = Object.keys(value);
  const hasTool = keys.includes("tool");
  const hasAnswer = keys.includes("answer");
  if (hasTool === hasAnswer) return { kind: "invalid", reason: "needs exactly one of tool or answer" };

  if (hasTool) {
    const extra = keys.filter((key) => key !== "tool" && key !== "args");
    if (extra.length) return { kind: "invalid", reason: `unexpected keys: ${extra.join(", ")}` };
    if (typeof value.tool !== "string") return { kind: "invalid", reason: "tool must be a name" };
    if (!allowedNames.includes(value.tool)) return { kind: "invalid", reason: `unknown tool: ${value.tool}` };
    if (!isObject(value.args)) return { kind: "invalid", reason: "args must be an object" };
    return { kind: "tool", name: value.tool, args: value.args };
  }

  const extra = keys.filter((key) => key !== "answer");
  if (extra.length) return { kind: "invalid", reason: `unexpected keys: ${extra.join(", ")}` };
  if (typeof value.answer !== "string") return { kind: "invalid", reason: "answer must be text" };
  const answer = value.answer.trim();
  if (!answer) return { kind: "invalid", reason: "empty answer" };
  return toolInAnswer(answer, allowedNames) ?? { kind: "answer", text: answer };
}

/**
 * A tool call the model wrote inside the answer text, {"answer": "{\"tool\": \"get_bill\", ...}"}.
 * "Who sponsored Washington HB 1960, and how did the House vote on it?" showed that call as the
 * answer and read nothing (K-824). Only a whole answer that is exactly one well-formed call counts.
 */
function toolInAnswer(answer: string, allowedNames: readonly string[]): ParsedStep | undefined {
  const text = unfence(answer);
  if (!text.startsWith("{")) return undefined;
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return undefined;
  }
  if (!isObject(value) || Object.keys(value).some((key) => key !== "tool" && key !== "args")) return undefined;
  if (typeof value.tool !== "string" || !allowedNames.includes(value.tool) || !isObject(value.args)) return undefined;
  return { kind: "tool", name: value.tool, args: value.args };
}

// COPY: Neon
const PROTOCOL_TEXT =
  "On-device protocol:\n" +
  "Answer each step with exactly one JSON object and nothing else.\n" +
  'To call a tool, answer {"tool": "<name>", "args": {...}}; use one tool a step and only the tool names and argument names listed below.\n' +
  'When you have the answer, answer {"answer": "<markdown>"}.\n' +
  "Use only tool results. Never invent a number, a link, or a tool.";

/** The fixed protocol prose, without the tool list, for the version pin. */
export function onDeviceProtocolText(): string {
  return PROTOCOL_TEXT;
}

function firstSentence(text: string): string {
  const trimmed = text.replace(/\s+/g, " ").trim();
  const match = /^.*?[.!?](?=\s|$)/.exec(trimmed);
  return (match ? match[0] : trimmed).trim();
}

function typeName(schema: unknown): string {
  if (!isObject(schema)) return "value";
  if (typeof schema.type === "string") return schema.type;
  if (Array.isArray(schema.type) && schema.type.every((type) => typeof type === "string")) {
    return schema.type.join("|");
  }
  if ("const" in schema && typeof schema.const === "string") return "string";
  return "value";
}

/** One tool as one compact line: name, the description's first sentence, and its arguments. */
export function onDeviceToolLine(tool: OnDeviceTool): string {
  const properties = isObject(tool.inputSchema.properties)
    ? (tool.inputSchema.properties as Record<string, unknown>)
    : {};
  const textRule = tool.name === "get_bill_text"
    ? " bill_id and optional version_id must be UUIDs returned by get_bill. Omit version_id for newest stored text. max_chars is 1 to 4000; use next_start to continue."
    : "";
  const args = Object.entries(properties).map(([name, schema]) => `${name} (${typeName(schema)})`);
  // COPY: Neon
  const argText = args.length ? args.join(", ") : "no arguments";
  // COPY: Neon
  return `- ${tool.name}: ${firstSentence(tool.description)} Arguments: ${argText}${textRule}`;
}

/**
 * The full system prompt for an on-device turn: the assistant rules unchanged, then the protocol
 * and one line per tool. The tool list is compact on purpose; the full JSON Schemas would not fit
 * the on-device model's context.
 */
export function onDeviceSystemPrompt(
  tools: readonly OnDeviceTool[],
  page?: string | null,
  subject?: AssistantSubject | null,
): string {
  const lines = tools.map(onDeviceToolLine);
  // COPY: Neon
  return [assistantSystemPrompt(page, subject), PROTOCOL_TEXT, "Tools:", ...lines].join("\n\n");
}

/** The texts the version pin holds, for test/k736-protocol.test.ts. */
export function onDeviceProtocolTexts(): { version: number; protocol: string } {
  return { version: ON_DEVICE_PROTOCOL_VERSION, protocol: onDeviceProtocolText() };
}
