// A roll call on an appointment or a nomination says so (UI test 2026-11-25, F-09): Illinois
// appointment message "AM 1040505" showed in vote rows like a bill number.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { floorVotePage } from "@/lib/data/floorVotes";
import { billSearchSql, recentFloorVotes } from "@/lib/data/public";
import { voteHead } from "@/lib/data/votePage";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let web: Client;
const votes: Record<string, string> = {};

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    const [, b2, b3] = core.bills;
    await c.query(
      `update core.bills set bill_type = 'AM', base_number = 1040505, identifier = 'AM 1040505',
              classification = '{appointment}' where id = $1`,
      [b2!.id],
    );
    await c.query(
      `update core.bills set bill_type = 'SN', base_number = 7, identifier = 'SN 7', classification = '{nomination}' where id = $1`,
      [b3!.id],
    );
    for (const [key, bill] of [["am", b2!], ["sn", b3!]] as const) {
      votes[key] = (
        await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                   record_kind, result, reported_counts, counts_match, source_key)
           select session_id, $2, id, '2027-02-21', 'Third Reading', 'passage', 'majority_elected', 'roll_call',
                  'pass', '{"aye": 0, "nay": 0}', true, $3 from core.bills where id = $1 returning id`,
          [bill.id, core.lower, `f09-${t}-${key}`],
        )
      ).rows[0]!.id;
    }
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  await cleanup(t);
});

describe("vote rows on appointments and nominations", () => {
  it("lead the number with the item's type, and leave a bill's number alone", async () => {
    // The public vote page's title label, read with the head since K-325 (voteById before).
    expect((await voteHead({ client: web }, votes.am!))?.billLabel).toBe("Appointment AM 1040505");
    expect((await voteHead({ client: web }, votes.sn!))?.billLabel).toBe("Nomination SN 7");
    expect((await voteHead({ client: web }, core.voteId))?.billLabel).toBe("HB 1");
    expect((await voteHead({ client: web }, votes.am!))?.billIdentifier).toBe("Appointment AM 1040505");
    const floor = await recentFloorVotes(web, core.abbr, 8);
    expect(floor.map((v) => v.billIdentifier).sort()).toEqual(["Appointment AM 1040505", "HB 1", "Nomination SN 7"]);
    // The /votes list labels them the same way, but leaves appointments and nominations out unless
    // asked (K-596; nominations since decision 0768).
    const all = (await floorVotePage(web, core.jurisdictionId)).rows.map((v) => v.billIdentifier).sort();
    expect(all).toEqual(["HB 1"]);
    const appointments = (await floorVotePage(web, core.jurisdictionId, { kind: "appointments" })).rows
      .map((v) => v.billIdentifier)
      .sort();
    expect(appointments).toEqual(["Appointment AM 1040505", "Nomination SN 7"]);
  });

  it("finds the item when its labelled number is pasted into a search", async () => {
    for (const q of ["Appointment AM 1040505", "appointment am1040505", "AM 1040505"]) {
      const params: unknown[] = [core.jurisdictionId];
      const where = billSearchSql(q, core.abbr, params);
      const { rows } = await web.query<{ identifier: string }>(
        `select b.identifier from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
          where b.jurisdiction_id = $1 and ${where}`,
        params,
      );
      expect(rows.map((r) => r.identifier)).toEqual(["AM 1040505"]);
    }
  });
});
