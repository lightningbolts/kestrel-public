// K-220 A cast with no party is "Not matched", never an independent (decision 0300).
import { describe, expect, it } from "vitest";
import type { Cast } from "@/lib/data/bills";
import { groupOf, legend, legendText, type Seat } from "@/lib/seats";
import { partyTable } from "@/lib/votes";

const cast = (name: string, position: string, party: string | null): Cast => ({
  voteId: "v",
  personId: party ? `p-${name}` : null,
  name,
  position,
  party,
  district: null,
});

const seat = (name: string, position: string, party: string | null): Seat => ({
  key: name,
  personId: party ? `p-${name}` : null,
  name,
  title: "Del.",
  party,
  district: null,
  position,
  brokeWithParty: false,
  committeeKind: null,
  tenureYears: null,
  termYears: null,
  unity: null,
  onCommittee: null,
  chair: false,
});

describe("unmatched casts", () => {
  it("count as Not matched in the party table, and independents stay independents", () => {
    const rows = partyTable([
      cast("Hanna", "aye", "Republican"),
      cast("Young", "nay", "Democratic"),
      cast("Pushkin", "aye", "Independent"),
      cast("Adkins", "aye", null),
      cast("Clark, T", "not_voting", null),
    ]);
    expect(rows.map((r) => [r.name, r.aye, r.nay, r.other])).toEqual([
      ["Democrats", 0, 1, 0],
      ["Independents", 1, 0, 0],
      ["Republicans", 1, 0, 0],
      ["Not matched", 1, 0, 1],
    ]);
  });

  it("a roll call no member matched has no party rows at all", () => {
    expect(partyTable([cast("BOLEY", "aye", null)]).map((r) => r.name)).toEqual(["Not matched"]);
  });

  it("are never drawn in a party color or named as independents on the seat chart", () => {
    const seats = [seat("Adkins", "aye", null), seat("Devault", "nay", null), seat("Fast", "absent", null)];
    for (const mode of ["party", "party_vote"] as const) {
      for (const s of seats) expect(groupOf(s, mode).fill).not.toMatch(/--(dem|rep|ind)\b/);
      const words = legend(seats, mode).map((r) => legendText(r).label);
      expect(words.join(" ")).not.toMatch(/Independent/);
      expect(words.every((w) => w.startsWith("Party not on file"))).toBe(true);
    }
    expect(groupOf(seat("Pushkin", "aye", "Independent"), "party").label).toBe("Independents");
  });
});
