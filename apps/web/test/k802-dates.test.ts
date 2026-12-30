import { describe, expect, it } from "vitest";
import { readableDates } from "@/lib/assistant/client/dates";

describe("answer dates read like the rest of the site (K-802)", () => {
  it("rewrites a bare ISO date in prose", () => {
    expect(readableDates("It was introduced on 2025-04-30 and passed.")).toBe("It was introduced on Apr 30, 2025 and passed.");
    expect(readableDates("2026-03-11: House vote")).toBe("Mar 11, 2026: House vote");
  });
  it("leaves links, code, timestamps and non-dates alone", () => {
    const keep = [
      "[HB 1960](https://kestrel.test/bills/2025-04-30)",
      "See `2025-04-30` in the row.",
      "At 2025-04-30T10:00:00Z.",
      "Session 2025-2026.",
      "Bad 2025-13-40 value.",
    ];
    for (const s of keep) expect(readableDates(s)).toBe(s);
  });
});
