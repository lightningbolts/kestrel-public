// K-769: both system prompts ask for the fewest steps: independent reads together, and the answer
// as soon as the results are enough. The bill-version presets and SUBJECT_RULES are not touched;
// their hashes and PRESET_VERSION below are the values on origin/main (commit c6a33cbe).
import { createHash } from "node:crypto";
import { describe, expect, it } from "vitest";
import { PRESET_VERSION, RULES } from "@/lib/ai/presets";
import { SUBJECT_RULES } from "@/lib/ai/subjects/presets";
import { ASSISTANT_RULES_VERSION, KEY_PATH_STEP_RULE, assistantSystemPrompt, keyPathSystemPrompt } from "@/lib/assistant/rules";
import {
  ON_DEVICE_PROTOCOL_VERSION,
  onDeviceProtocolText,
  onDeviceSystemPrompt,
  type OnDeviceTool,
} from "@/lib/assistant/onDevice/protocol";

const SENTENCE =
  "Use as few steps as you can: look up only what the question needs, and write the answer as soon as the results are enough.";
const BATCH = "When several read tools are independent, call them together in one step. Batch independent get_vote reads after get_bill.";

const sha = (text: string) => createHash("sha256").update(text).digest("hex");

const TOOLS: OnDeviceTool[] = [
  { name: "find_bills", description: "Find bills.", inputSchema: { type: "object", properties: { states: { type: "array" } } } },
];

describe("the fewest-steps sentence", () => {
  it("is in the key path's system prompt", () => {
    expect(assistantSystemPrompt(null)).toContain(SENTENCE);
    expect(keyPathSystemPrompt("/bills")).toBe(`${assistantSystemPrompt("/bills")}\n\n${BATCH}`);
  });

  it("is in the on-device system prompt", () => {
    expect(onDeviceSystemPrompt(TOOLS, "/bills")).toContain(SENTENCE);
  });

  it("keeps the batching line off the on-device prompt, which takes one tool a step", () => {
    expect(KEY_PATH_STEP_RULE).toBe(BATCH);
    expect(onDeviceSystemPrompt(TOOLS, "/bills")).not.toContain(BATCH);
    expect(onDeviceProtocolText()).toContain("use one tool a step");
  });

  it("bumps the assistant rules version and leaves the on-device protocol at 1", () => {
    expect(ASSISTANT_RULES_VERSION).toBe(6);
    expect(ON_DEVICE_PROTOCOL_VERSION).toBe(1);
  });
});

describe("the bill-version presets are byte-identical to origin/main", () => {
  it("keeps RULES, SUBJECT_RULES, and PRESET_VERSION as they were", () => {
    expect(sha(RULES)).toBe("b49144218a55fe4974bc906cc35daffb592cf8dd36d844871e62647421e55557");
    expect(sha(SUBJECT_RULES)).toBe("6cbbfc7e74892a360f0fe3d8920112fd285537d37860d8987f472e65aa8be394");
    expect(PRESET_VERSION).toBe("r1.t1.a1.l1.f1.g1");
  });
});
