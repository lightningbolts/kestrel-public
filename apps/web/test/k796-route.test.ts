// K-796: the route's subject validation and the system line it adds. A subject is data from the
// page, so its type is a closed set, its strings are short, and its title is escaped into one line.
// With no page and no subject the system text is byte-identical to today's.
import { describe, expect, it } from "vitest";
import { assistantSystemPrompt, assistantTexts, parseAssistantSubject } from "@/lib/assistant/rules";

const VALID = { type: "bill", id: "us/2025-2026/HR1520", title: "H.R. 1520" };

describe("validating the subject", () => {
  it("keeps a known type with two short strings", () => {
    expect(parseAssistantSubject(VALID)).toEqual(VALID);
    expect(parseAssistantSubject({ ...VALID, title: "  H.R. 1520  " })).toEqual(VALID);
  });

  it("turns every kind of junk into null without throwing", () => {
    for (const value of [
      null,
      undefined,
      "bill",
      42,
      [],
      {},
      { ...VALID, type: "unicorn" },
      { ...VALID, type: 7 },
      { ...VALID, id: "x".repeat(201) },
      { ...VALID, title: "x".repeat(201) },
      { ...VALID, id: { value: "x" } },
      { ...VALID, title: ["x"] },
      { ...VALID, id: "" },
      { ...VALID, title: "   " },
    ]) {
      expect(parseAssistantSubject(value), JSON.stringify(value)).toBeNull();
    }
  });
});

describe("the system line", () => {
  it("describes the page as one context line", () => {
    const system = assistantSystemPrompt("/bills/us/2025-2026/HR1520", VALID);
    expect(system).toContain("The reader is looking at this bill: H.R. 1520 (us/2025-2026/HR1520).");
    expect(system).toContain("Use it only as context for the question.");
    expect(system).toContain("The reader is on this Kestrel page: /bills/us/2025-2026/HR1520.");
  });

  it("escapes tags and newlines out of the title and id", () => {
    const subject = parseAssistantSubject({ type: "bill", id: "a\nb", title: "<script>alert(1)</script>" });
    expect(subject).not.toBeNull();
    const system = assistantSystemPrompt(null, subject);
    expect(system).not.toContain("<script>");
    expect(system).not.toContain("</script>");
    const line = system.split("\n").find((part) => part.includes("looking at this"));
    expect(line).toBe("The reader is looking at this bill:  script alert(1) /script  (a b). Use it only as context for the question.");
  });

  it("caps the page and subject context at 300 characters", () => {
    const subject = parseAssistantSubject({ type: "bill", id: "i".repeat(200), title: "t".repeat(200) });
    const system = assistantSystemPrompt(null, subject);
    const line = system.split("\n").find((part) => part.includes("looking at this")) ?? "";
    const context = line.slice("The reader is looking at this ".length, line.indexOf(". Use it only as context"));
    expect(context.length).toBe(300);
  });

  it("is byte-identical to today's text when there is no page and no subject", () => {
    expect(assistantSystemPrompt(null, null)).toBe(assistantTexts().system);
    expect(assistantSystemPrompt(undefined)).toBe(assistantTexts().system);
  });
});
