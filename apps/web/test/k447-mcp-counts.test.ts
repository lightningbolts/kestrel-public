// K-447: the MCP tools print a roll call's reported counts as Aye and Nay (AGENTS.md rule 9,
// design spec). Stored counts keep the source's keys: on 2026-12-04, 375,356 votes said yes and no
// and 7,923 said yea, and get_bill and get_vote passed them on as "Yes", "No" and "Yea".
import { describe, expect, it } from "vitest";
import { counts } from "@/lib/mcp/tools";

describe("MCP reported counts", () => {
  it("prints yes and no as Aye and Nay", () => {
    expect(counts({ yes: 41, no: 7, excused: 1 })).toEqual({ Aye: 41, Nay: 7, Excused: 1 });
  });

  it("prints yea as Aye, as the House reports it", () => {
    expect(counts({ yea: 419, nay: 4, present: 0, "not voting": 10 })).toEqual({ Aye: 419, Nay: 4, Present: 0, "Not voting": 10 });
  });

  it("keeps aye and nay, and the other positions, as before", () => {
    expect(counts({ aye: 30, nay: 18, not_voting: 1, absent: 2, abstain: 1, paired: 2 })).toEqual({
      Aye: 30,
      Nay: 18,
      "Not voting": 1,
      Absent: 2,
      Abstain: 1,
      Paired: 2,
    });
  });

  it("never prints Yes, No or Yea", () => {
    const keys = Object.keys(counts({ yes: 1, no: 1, yea: 1, Yes: 1, NO: 1 }));
    expect(keys.filter((k) => ["Yes", "No", "Yea"].includes(k))).toEqual([]);
  });

  it("skips values that are not numbers and reads a missing record as none", () => {
    expect(counts({ yes: "41", no: 3 })).toEqual({ Nay: 3 });
    expect(counts(null)).toEqual({});
  });
});
