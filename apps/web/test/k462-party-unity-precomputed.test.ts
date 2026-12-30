// K-462 (decision 0515): the workspace vote page and chamber page read party unity from
// ml.member_party_unity, which kestrel_ml.members writes, and never from the core.party_unity
// view. That view works out a party majority for every cast of the session, and on a U.S. House
// roll call it hit the statement timeout in production, so every large chamber's workspace vote
// page failed (AGENTS.md rule 25). The readers run here on a client that records their SQL.
import type { ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { chamberMakeup, voteSeats, type VoteHead } from "@/lib/data/votePage";

function recorder() {
  const sql: string[] = [];
  const client = {
    query: async (text: string) => {
      sql.push(text);
      // The chamber page's head: a chamber with a current session.
      if (text.includes("from core.chambers ch")) {
        return {
          rows: [{ id: "c", name: "House", seats: 435, memberTitle: "Representative", termYears: 2, sessionId: "s", sessionName: "119th", asOf: null, adapter: null, timeZone: "America/New_York" }],
        };
      }
      return { rows: [] };
    },
  } as unknown as ClientBase;
  return { sql, reader: { client } };
}

const head = { id: "v", sessionId: "s", chamberId: "us-lower", memberTitle: "Representative", termYears: 2 } as VoteHead;

// A reference to the view itself: core.party_unity as a word, not ml.member_party_unity.
const VIEW = /core\.party_unity\b/;

describe("party unity on the workspace pages", () => {
  it("reads the vote page's unity from the stored rows, not the view", async () => {
    const { sql, reader } = recorder();
    await voteSeats(reader, head, null, { unity: true });
    expect(sql.some((s) => VIEW.test(s))).toBe(false);
    expect(sql.some((s) => s.includes("ml.member_party_unity"))).toBe(true);
  });

  it("reads the chamber page's unity from the stored rows, not the view", async () => {
    const { sql, reader } = recorder();
    await chamberMakeup(reader, "us-lower", null, { unity: true });
    expect(sql.some((s) => VIEW.test(s))).toBe(false);
    expect(sql.some((s) => s.includes("ml.member_party_unity"))).toBe(true);
  });

  it("reads no unity at all on the public pages", async () => {
    for (const read of [
      (r: { client: ClientBase }) => voteSeats(r, head, null, { unity: false }),
      (r: { client: ClientBase }) => chamberMakeup(r, "us-lower", null, { unity: false }),
    ]) {
      const { sql, reader } = recorder();
      await read(reader);
      expect(sql.some((s) => VIEW.test(s) || s.includes("member_party_unity"))).toBe(false);
    }
  });
});
