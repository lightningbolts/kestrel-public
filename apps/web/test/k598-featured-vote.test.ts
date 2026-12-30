// K-598 (audit 2026-12-06, findings 22 and 25): the home page's featured vote is the newest floor
// roll call in the window that was close or saw a member break with their party, else the newest
// floor roll call; and the national vote list keeps at most two per legislature. Reads run as
// kestrel_web through the public connection, as the page does.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { featuredVote, mixedFloorVotes } from "@/lib/data/featuredVote";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let adminDb: Client;
let web: Client;
let closeVote: string;
let wideVote: string;
let breakVote: string;

/** One roll call on the fixture's first bill, with the casts given as [party, position]. */
async function addVote(
  day: string,
  motion: string,
  casts: [party: string, position: string][],
  source: string,
): Promise<string> {
  const v = await adminDb.query<{ id: string }>(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                             record_kind, result, reported_counts, counts_match, source_key)
     select b.session_id, $1, b.id, $2, $3, 'passage', 'majority_elected', 'roll_call', 'pass', '{}'::jsonb, null, $4
       from core.bills b where b.id = $5 returning id`,
    [core.lower, day, motion, source, core.bills[0]!.id],
  );
  const id = v.rows[0]!.id;
  for (const [i, [party, position]] of casts.entries()) {
    await adminDb.query(
      `insert into core.vote_casts (vote_id, name_raw, position, party_at_vote, district_at_vote)
       values ($1, $2, $3, $4, $5)`,
      [id, `Member ${i}`, position, party, String(i + 1)],
    );
  }
  return id;
}

beforeAll(async () => {
  core = await makeCore(t);
  adminDb = await admin();
  // makeCore's own vote on Feb 20 is close: 3 aye to 2 nay.
  closeVote = core.voteId;
  wideVote = await addVote(
    "2027-02-21",
    "Wide margin",
    [
      ...Array.from({ length: 30 }, () => ["Republican", "aye"] as [string, string]),
      ...Array.from({ length: 20 }, () => ["Democratic", "aye"] as [string, string]),
    ],
    `k598-${t}-wide`,
  );
  breakVote = await addVote(
    "2027-02-22",
    "Wide margin, one break",
    [
      ...Array.from({ length: 29 }, () => ["Republican", "aye"] as [string, string]),
      ["Republican", "nay"],
      ...Array.from({ length: 20 }, () => ["Democratic", "aye"] as [string, string]),
    ],
    `k598-${t}-break`,
  );
  web = await webClient();
});

afterAll(async () => {
  await adminDb.query("delete from core.votes where source_key like $1", [`k598-${t}%`]);
  await adminDb.end();
  await web?.end();
  await cleanup(t);
});

describe("the home page's featured vote", () => {
  it("keeps at most two floor votes per legislature in the national list", async () => {
    const votes = await mixedFloorVotes(web, 10, 2, ["city"], core.abbr);
    expect(votes.filter((v) => v.abbr === core.abbr)).toHaveLength(2);
    expect(votes.filter((v) => v.abbr === core.abbr).map((v) => v.id)).toEqual([breakVote, wideVote]);
  });

  it("picks the newest close or party-break vote, then a close vote, then the newest vote", async () => {
    const now = new Date("2027-03-01T12:00:00Z");
    const newest = await featuredVote(web, { now, days: 14, kinds: ["city"], abbr: core.abbr });
    expect(newest?.id).toBe(breakVote);
    expect(newest?.broke).toBe(true);
    expect(newest?.seats.length).toBe(50);
    // Republicans: 29 aye, 1 nay. Democrats: 20 aye.
    const rep = newest!.parties.find((p) => p.party === "Republican")!;
    expect([rep.aye, rep.nay]).toEqual([29, 1]);
    const dem = newest!.parties.find((p) => p.party === "Democratic")!;
    expect([dem.aye, dem.nay]).toEqual([20, 0]);

    await adminDb.query("delete from core.votes where id = $1", [breakVote]);
    const close = await featuredVote(web, { now, days: 14, kinds: ["city"], abbr: core.abbr });
    expect(close?.id).toBe(closeVote);

    await adminDb.query("delete from core.votes where id = $1", [closeVote]);
    const fallback = await featuredVote(web, { now, days: 14, kinds: ["city"], abbr: core.abbr });
    expect(fallback?.id).toBe(wideVote);
  });
});
