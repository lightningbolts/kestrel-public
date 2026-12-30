// K-797: a page whose subject id is a real UUID adds one line after the subject line telling the
// model to pass that id straight to the matching tool. The existing subject line never changes, and
// a path id, a dashboard, and a law add nothing.
import { describe, expect, it } from "vitest";
import { assistantSystemPrompt, type AssistantSubject } from "@/lib/assistant/rules";

const UUID = "11111111-1111-4111-8111-111111111111";

const subject = (type: string, id: string): AssistantSubject => ({ type, id, title: "The page" });

const lineFor = (type: string, id: string): string | undefined =>
  assistantSystemPrompt(null, subject(type, id))
    .split("\n")
    .find((line) => line.startsWith("Pass this id"));

describe("the system prompt's subject id line", () => {
  it("names the matching argument for each subject kind", () => {
    expect(lineFor("bill", UUID)).toBe(
      "Pass this id to the matching tool (bill_id) when the question is about this page; do not search for it.",
    );
    expect(lineFor("person", UUID)).toContain("(person_id)");
    expect(lineFor("committee", UUID)).toContain("(committee_id)");
    expect(lineFor("vote", UUID)).toContain("(vote_id)");
    expect(lineFor("list", UUID)).toContain("(list_id)");
  });

  it("keeps the existing subject line byte-identical", () => {
    const system = assistantSystemPrompt("/bills/wa/2025-26/HB-1960", subject("bill", UUID));
    expect(system).toContain("The reader is looking at this bill: The page (11111111-1111-4111-8111-111111111111). Use it only as context for the question.");
  });

  it("adds nothing for a path id, a dashboard, or a law", () => {
    expect(lineFor("bill", "wa/2025-26/HB-1960")).toBeUndefined();
    expect(lineFor("dashboard", UUID)).toBeUndefined();
    expect(lineFor("law", UUID)).toBeUndefined();
  });

  it("is byte-identical to the old text when no subject id is a UUID", () => {
    const system = assistantSystemPrompt(null, subject("bill", "wa/2025-26/HB-1960"));
    expect(system).toBe(
      assistantSystemPrompt(null, null) + "\n\nThe reader is looking at this bill: The page (wa/2025-26/HB-1960). Use it only as context for the question.",
    );
    expect(system).not.toContain("Pass this id");
  });
});
