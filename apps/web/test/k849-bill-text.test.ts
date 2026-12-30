import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { keyPathSystemPrompt } from "@/lib/assistant/rules";
import { onDeviceSystemPrompt } from "@/lib/assistant/onDevice/protocol";

it("requires fresh section evidence on both paths, even for a follow-up", () => {
  for (const prompt of [keyPathSystemPrompt(), onDeviceSystemPrompt([])]) {
    expect(prompt).toMatch(/provisions, sections, definitions or effects.*call get_bill_text in this turn/i);
    expect(prompt).toMatch(/page through.*quote or cite the specific sections/i);
    expect(prompt).toMatch(/never say.*does not address.*read the relevant part/i);
  }
});

it("requires a successful text read and a section citation on turn three", () => {
  const { questions } = JSON.parse(readFileSync("../../scripts/ask-harness/questions.json", "utf8"));
  const chat = questions.find(({ id }: { id: string }) => id === "bill-text-followup");
  expect(chat.tier).toBe("hard");
  expect(chat.turns).toHaveLength(3);
  expect(chat.turns[2]).toMatchObject({ tools: ["get_bill_text"], must: ["Sec\\.|Section|RCW"] });
});
