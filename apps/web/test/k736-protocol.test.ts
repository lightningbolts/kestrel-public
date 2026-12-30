// K-736: the on-device JSON tool protocol. The model answers one JSON object a step; parseStep is
// strict, the response constraint is the Prompt API's shape, and the protocol text is pinned to its
// version so an edit without a bump fails here.
import { createHash } from "node:crypto";
import { describe, expect, it } from "vitest";
import { assistantSystemPrompt } from "@/lib/assistant/rules";
import {
  onDeviceProtocolText,
  onDeviceProtocolTexts,
  onDeviceResponseConstraint,
  onDeviceSystemPrompt,
  onDeviceToolLine,
  ON_DEVICE_PROTOCOL_VERSION,
  parseStep,
  type OnDeviceTool,
} from "@/lib/assistant/onDevice/protocol";

const NAMES = ["find_bills", "get_bill"];
const sha = (text: string) => createHash("sha256").update(text).digest("hex");

describe("parseStep", () => {
  it("accepts a tool call and an answer", () => {
    expect(parseStep('{"tool":"find_bills","args":{"states":["wa"]}}', NAMES)).toEqual({
      kind: "tool",
      name: "find_bills",
      args: { states: ["wa"] },
    });
    expect(parseStep('{"answer":"HB 1 moved."}', NAMES)).toEqual({ kind: "answer", text: "HB 1 moved." });
  });

  it("tolerates surrounding whitespace and one json fence", () => {
    const tool = '  ```json\n{"tool":"get_bill","args":{"bill_id":"b1"}}\n```  ';
    expect(parseStep(tool, NAMES)).toEqual({ kind: "tool", name: "get_bill", args: { bill_id: "b1" } });
    expect(parseStep('\n```json\n{"answer":"Done."}\n```\n', NAMES)).toEqual({ kind: "answer", text: "Done." });
  });

  it("rejects an unknown tool, extra keys, bad arguments, an empty answer, and junk", () => {
    expect(parseStep('{"tool":"propose_note","args":{}}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"tool":"find_bills","args":{},"extra":1}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"tool":"find_bills","args":[]}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"tool":"find_bills"}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"answer":"   "}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"answer":42}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep('{"answer":"x","tool":"find_bills","args":{}}', NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep("not json", NAMES)).toEqual({ kind: "invalid", reason: "not JSON" });
    expect(parseStep("[]", NAMES)).toMatchObject({ kind: "invalid" });
    expect(parseStep("", NAMES)).toMatchObject({ kind: "invalid" });
    // A fence that is not json is not stripped, so it is not JSON.
    expect(parseStep('```\n{"answer":"x"}\n```', NAMES)).toMatchObject({ kind: "invalid" });
  });
});

describe("onDeviceResponseConstraint", () => {
  it("allows exactly the two shapes with the allowed tool names", () => {
    const constraint = onDeviceResponseConstraint(NAMES) as {
      type: string;
      anyOf: {
        properties: { tool?: { enum: string[] }; answer?: unknown };
        additionalProperties: boolean;
        required: string[];
      }[];
    };
    expect(constraint.type).toBe("object");
    expect(constraint.anyOf).toHaveLength(2);
    expect(constraint.anyOf[0]!.properties.tool!.enum).toEqual(NAMES);
    expect(constraint.anyOf[0]!.required).toEqual(["tool", "args"]);
    expect(constraint.anyOf[0]!.additionalProperties).toBe(false);
    expect(constraint.anyOf[1]!.properties.answer).toEqual({ type: "string" });
    expect(constraint.anyOf[1]!.required).toEqual(["answer"]);
    expect(constraint.anyOf[1]!.additionalProperties).toBe(false);
  });
});

describe("the system prompt", () => {
  const tools: OnDeviceTool[] = [
    {
      name: "find_bills",
      description: "Find bills by state, stage, or a word query. Returns up to 50 bills.",
      inputSchema: {
        type: "object",
        properties: { states: { type: "array" }, query: { type: "string" } },
      },
    },
    {
      name: "get_bill",
      description: "Read one bill.",
      inputSchema: { type: "object", properties: { bill_id: { type: "string" } } },
    },
  ];

  it("reuses the assistant rules unchanged and adds a compact tool list", () => {
    const prompt = onDeviceSystemPrompt(tools, "/bills/wa/2027/HB1");
    expect(prompt.startsWith(assistantSystemPrompt("/bills/wa/2027/HB1"))).toBe(true);
    expect(prompt).toContain(onDeviceProtocolText());
    expect(prompt).toContain("- find_bills: Find bills by state, stage, or a word query.");
    expect(prompt).toContain("Arguments: states (array), query (string)");
    // The full descriptions and JSON Schemas stay out of the small context.
    expect(prompt).not.toContain("Returns up to 50 bills.");
    expect(prompt).not.toContain('"properties"');
  });

  it("gives a tool with no arguments one plain line", () => {
    expect(
      onDeviceToolLine({ name: "list_workspaces", description: "List workspaces.", inputSchema: { type: "object" } }),
    ).toBe("- list_workspaces: List workspaces. Arguments: no arguments");
  });
});

describe("the protocol version pin", () => {
  it("pins the text to its version", () => {
    const texts = onDeviceProtocolTexts();
    expect(texts.version).toBe(1);
    expect(ON_DEVICE_PROTOCOL_VERSION).toBe(1);
    expect(sha(texts.protocol)).toBe("fb3f89f4fb606c3209b104dcebafe7d6fa985dab3a9f95229359350685e8a18f");
    expect(texts.protocol).toBe(onDeviceProtocolText());
  });
});
