// K-842: Gemini refused every keyed Ask Kestrel turn on its first step. A function declaration's
// `parameters` takes only Gemini's Schema fields, and Kestrel's tool schemas carry
// `additionalProperties: false`. The plain summary path, with no tools, worked on the same key.
import { describe, expect, it } from "vitest";
import { geminiSchema } from "@/lib/ai/providers/tools/gemini";
import { TOOL_ADAPTERS, type ToolStreamArgs } from "@/lib/ai/providers/tools";
import { toolDefsFor, RUN_CODE_TOOL } from "@/lib/assistant/tools";
import { PROPOSAL_TOOLS, DRAFT_REPORT_TOOLS } from "@/lib/assistant/proposals";

const ALLOWED = new Set([
  "type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems",
  "properties", "required", "minProperties", "maxProperties", "minLength", "maxLength",
  "pattern", "example", "anyOf", "propertyOrdering", "default", "items", "minimum", "maximum",
]);

/** Every schema field Gemini would not take, with its path. Property names are not fields. */
function refused(schema: unknown, path = "$"): string[] {
  if (Array.isArray(schema)) return schema.flatMap((s, i) => refused(s, `${path}[${i}]`));
  if (!schema || typeof schema !== "object") return [];
  const out: string[] = [];
  for (const [key, value] of Object.entries(schema as Record<string, unknown>)) {
    if (!ALLOWED.has(key)) out.push(`${path}.${key}`);
    else if (key === "properties") {
      for (const [name, sub] of Object.entries(value as Record<string, unknown>)) out.push(...refused(sub, `${path}.properties.${name}`));
    } else if (key === "items" || key === "anyOf") out.push(...refused(value, `${path}.${key}`));
  }
  return out;
}

const every = [
  ...toolDefsFor("firm", false, false, true),
  ...toolDefsFor("public", false, false, false),
  ...PROPOSAL_TOOLS,
  ...DRAFT_REPORT_TOOLS,
  RUN_CODE_TOOL,
];

describe("Gemini tool schemas", () => {
  it("the assistant's real schemas would be refused as they are", () => {
    expect(every.flatMap((t) => refused(t.inputSchema)).length).toBeGreaterThan(0);
  });

  it("reduces every assistant tool schema to fields Gemini takes", () => {
    for (const tool of every) expect(refused(geminiSchema(tool.inputSchema)), tool.name).toEqual([]);
  });

  it("keeps a property named like a schema field, and nested items and required", () => {
    const schema = {
      type: "object",
      additionalProperties: false,
      properties: {
        type: { type: "string", enum: ["all", "bills"] },
        additionalProperties: { type: "boolean" },
        ids: { type: "array", items: { type: "object", additionalProperties: false, properties: { id: { type: "string" } } } },
      },
      required: ["type"],
    };
    expect(geminiSchema(schema)).toEqual({
      type: "object",
      properties: {
        type: { type: "string", enum: ["all", "bills"] },
        additionalProperties: { type: "boolean" },
        ids: { type: "array", items: { type: "object", properties: { id: { type: "string" } } } },
      },
      required: ["type"],
    });
  });

  it("sends the reduced schemas on the wire", async () => {
    let body = "";
    const f = (async (_url: RequestInfo | URL, init?: RequestInit) => {
      body = String(init?.body ?? "");
      const data = JSON.stringify({ candidates: [{ content: { parts: [{ text: "ok" }] }, finishReason: "STOP" }] });
      return new Response(`data: ${data}\n\n`, { headers: { "content-type": "text/event-stream" } });
    }) as typeof fetch;
    const args: ToolStreamArgs = {
      key: "k", model: "m", system: "s", messages: [{ role: "user", text: "q" }],
      tools: every, maxTokens: 10, temperature: 0, fetch: f,
    };
    const stream = TOOL_ADAPTERS.gemini(args);
    while (!(await stream.next()).done);
    const sent = JSON.parse(body) as { tools: { functionDeclarations: { parameters: unknown }[] }[] };
    expect(sent.tools[0]!.functionDeclarations.length).toBe(every.length);
    for (const d of sent.tools[0]!.functionDeclarations) expect(refused(d.parameters)).toEqual([]);
  });
});
