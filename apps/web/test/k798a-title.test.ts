// K-798: an automatic chat title collapses whitespace, keeps at most 60 characters, cuts back to
// a word, drops trailing punctuation, and adds one ellipsis only when text was cut. No model call.
import { describe, expect, it } from "vitest";
import { THREAD_TITLE_MAX, threadTitle } from "@/lib/assistant/client/history";

const chars = (value: string) => Array.from(value);

describe("the automatic title", () => {
  it("keeps a short question as written", () => {
    expect(threadTitle("How did HB 1000 vote?")).toBe("How did HB 1000 vote?");
  });

  it("collapses whitespace and trims the ends", () => {
    expect(threadTitle("  How   did \n HB 1000 \t vote?  ")).toBe("How did HB 1000 vote?");
  });

  it("keeps exactly 60 characters with no ellipsis", () => {
    const exact = "a".repeat(THREAD_TITLE_MAX);
    expect(threadTitle(exact)).toBe(exact);
    expect(threadTitle(exact)).toHaveLength(60);
  });

  it("cuts a long title at a word and adds one ellipsis within 60 characters", () => {
    const question =
      "Concerned about the proposed changes to the state housing levy and what they mean for tenants";
    const title = threadTitle(question);
    expect(title.endsWith("…")).toBe(true);
    expect(title.length).toBeLessThanOrEqual(60);
    const body = title.slice(0, -1);
    expect(question.startsWith(body)).toBe(true);
    expect(body.endsWith(" ")).toBe(false);
    // The next character in the question is a space, so no word was split.
    expect(question[body.length]).toBe(" ");
  });

  it("keeps one long word whole enough and still ends at 60 characters", () => {
    const title = threadTitle("a".repeat(200));
    expect(title).toBe(`${"a".repeat(59)}…`);
    expect(chars(title)).toHaveLength(60);
  });

  it("never splits an emoji surrogate pair", () => {
    const title = threadTitle("😀".repeat(80));
    expect(title.endsWith("…")).toBe(true);
    expect(chars(title)).toHaveLength(60);
    expect(title).not.toMatch(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])/u);
  });

  it("strips trailing punctuation at the cut but keeps a short question's own mark", () => {
    const title = threadTitle("First word, second word, third word, fourth word, fifth word, sixth word.");
    expect(title).not.toMatch(/[,;:.!?]\s*…$/u);
    expect(threadTitle("What changed?")).toBe("What changed?");
  });

  it("returns an empty title for whitespace only", () => {
    expect(threadTitle("   \n\t  ")).toBe("");
  });
});
