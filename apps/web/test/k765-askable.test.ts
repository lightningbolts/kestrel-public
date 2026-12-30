// K-765: the search bar offers "Ask Kestrel: ..." only when the text reads like a question or a
// request, and never for a bill number. The rule is pure: no model, no fetch, no database.
import { describe, expect, it } from "vitest";
import { isAskable } from "@/lib/assistant/askable";

describe("askable text", () => {
  it("shows for a question word at the start", () => {
    for (const text of [
      "who voted on this bill",
      "What does this bill do",
      "when is the hearing",
      "where is the hearing",
      "which bills passed",
      "why did it fail",
      "how many bills passed",
      "is this bill dead",
      "are there hearings",
      "does this pass",
      "do they vote",
      "did it pass",
      "can I testify",
      "should I track this",
      "will it pass",
    ]) {
      expect(isAskable(text), text).toBe(true);
    }
  });

  it("shows for a request verb at the start", () => {
    for (const text of ["list the bills", "show me recent votes", "find bills about housing", "compare these two votes", "count the ayes"]) {
      expect(isAskable(text), text).toBe(true);
    }
  });

  it("shows for a question mark", () => {
    expect(isAskable("who?")).toBe(true);
    expect(isAskable("the governor signed it?")).toBe(true);
  });

  it("shows for more than four words, even with no question word", () => {
    expect(isAskable("the governor signed this bill today")).toBe(true);
    expect(isAskable("four words are here")).toBe(false);
  });

  it("never shows for a bill number, with or without punctuation", () => {
    for (const text of ["HB 1000", "SB5001", "ESSB 5001", "hb1000", "HB 1000?", "1000", "SB 5"]) {
      expect(isAskable(text), text).toBe(false);
    }
  });

  it("never shows for one plain word, two-word names, or empty text", () => {
    for (const text of ["", "   ", "housing", "transportation", "Jay Inslee", "affordable housing"]) {
      expect(isAskable(text), text).toBe(false);
    }
  });

  it("ignores punctuation and case around the first word", () => {
    expect(isAskable("Why, this bill?")).toBe(true);
    expect(isAskable("WHAT does it do")).toBe(true);
  });
});
