// K-815: "What changed on my bills this week?" sent recent_events since "week" (refused: "since must
// be a date") and list_id "unknown" (a list to choose from instead of every list).
import { describe, expect, it } from "vitest";
import { coerceArgs, wordDate } from "@/lib/assistant/coerce";
import { resolveList } from "@/lib/assistant/resolve";

const NOW = new Date("2026-12-12T20:00:00Z");

describe("a date said in words (K-815)", () => {
  it("counts back from today", () => {
    expect(wordDate("week", NOW)).toBe("2026-12-05");
    expect(wordDate("this week", NOW)).toBe("2026-12-05");
    expect(wordDate("past month", NOW)).toBe("2026-11-12");
    expect(wordDate("3 days ago", NOW)).toBe("2026-12-09");
    expect(wordDate("last 2 weeks", NOW)).toBe("2026-11-28");
    expect(wordDate("yesterday", NOW)).toBe("2026-12-11");
    expect(wordDate("today", NOW)).toBe("2026-12-12");
  });

  it("reads written dates and leaves what it cannot read", () => {
    expect(wordDate("2026-12-01", NOW)).toBe("2026-12-01");
    expect(wordDate("2026-12-01T08:00:00Z", NOW)).toBe("2026-12-01");
    expect(wordDate("Dec 5, 2026", NOW)).toBe("2026-12-05");
    expect(wordDate("soon", NOW)).toBeNull();
  });

  it("applies to date arguments only, and drops an optional one it cannot read", () => {
    const schema = {
      properties: {
        since: { type: "string", description: "A date such as 2027-02-01." },
        query: { type: "string", description: "Words." },
      },
    };
    const week = coerceArgs(schema, { since: "week", query: "week" });
    expect(week.args.query).toBe("week");
    expect(week.args.since).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(coerceArgs(schema, { since: "2026-12-01" }).args).toEqual({ since: "2026-12-01" });
    expect(coerceArgs(schema, { since: "soon" })).toEqual({ args: {}, ignored: ['since="soon"'] });
  });
});

describe("a placeholder list is no list (K-815)", () => {
  const search = async () => ({
    workspaces: [{ workspace: "click", name: "Click", lists: [
      { list_id: "01a2005f-ce6f-7858-8dfc-c260c82e928f", name: "Energy", client: null, bills: 3 },
      { list_id: "01a2005f-ce6f-7858-8dfc-c260c82e9290", name: "Schools", client: null, bills: 2 },
    ] }],
  });

  it("reads recent events for the whole workspace", async () => {
    for (const list_id of ["unknown", "all", "none", "my lists"]) {
      expect(await resolveList("recent_events", { list_id, since: "2026-12-05" }, search), list_id)
        .toEqual({ kind: "ok", args: { since: "2026-12-05", workspace: "click" } });
    }
  });
});
