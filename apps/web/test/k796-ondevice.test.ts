// K-796: the on-device loop puts the same subject line into its system text, and leaves it out once
// the reader removes the chip.
import { describe, expect, it } from "vitest";
import {
  onDeviceSystemPrompt,
  runOnDeviceTurn,
  type LanguageModelApi,
  type LanguageModelSession,
  type OnDeviceTool,
} from "@/lib/assistant/onDevice";
import type { AssistantSubject } from "@/lib/assistant/rules";

const SUBJECT: AssistantSubject = { type: "bill", id: "us/2025-2026/HR1520", title: "H.R. 1520" };

type Stub = LanguageModelApi & { system: string };

function stubModel(): Stub {
  let system = "";
  return {
    get system() {
      return system;
    },
    availability: async () => "available",
    create: async (options = {}) => {
      system = options.initialPrompts?.[0]?.content ?? "";
      const session: LanguageModelSession = {
        prompt: async () => JSON.stringify({ answer: "It passed." }),
        destroy: () => undefined,
      };
      return session;
    },
  };
}

const fetcher = (async () => Response.json({ turn: "t1", tools: [] as OnDeviceTool[] })) as unknown as typeof fetch;

async function run(subject: AssistantSubject | null, page: string | null): Promise<string> {
  const model = stubModel();
  const result = await runOnDeviceTurn(
    { question: "How did H.R. 1520 vote?", page, subject },
    { languageModel: model, fetch: fetcher, origin: "https://kestrel.test" },
  );
  expect(result.status).toBe("done");
  return model.system;
}

describe("the on-device system prompt", () => {
  it("includes the subject's one line when it is given", async () => {
    expect(await run(SUBJECT, "/bills/us/2025-2026/HR1520")).toContain(
      "The reader is looking at this bill: H.R. 1520 (us/2025-2026/HR1520).",
    );
  });

  it("leaves it out once the chip is removed", async () => {
    const system = await run(null, null);
    expect(system).toBe(onDeviceSystemPrompt([], null, null));
    expect(system).not.toContain("looking at this");
  });
});
