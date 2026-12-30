// K-364 (decision 0434): a floor sponsor, the member who carried a bill in one chamber (Idaho's
// "Floor Sponsor" line, Utah's floorSponsor), is its own sponsor kind. The bill's sponsor list
// shows it with the legislature's own term.
//
// One stand-in legislature plays a state: kind 'territory' with an abbreviation no real
// legislature uses, so real rows in a local database never meet these.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billSponsors } from "@/lib/data/public";
import { sponsorRole } from "@/lib/format";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const JID = `ocd-jurisdiction/test:k364-${t}/government`;
const LOWER = `k364-${t}-lower`;
const ids: Record<string, string> = {};
let web: Client;

beforeAll(async () => {
  web = await webClient();
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, 'xf', 'America/Boise', 'Floorland Legislature')`,
      [JID, `Floorland ${t}`],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House of Representatives', 'Representative', 3)`,
      [LOWER, JID],
    );
    ids.session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2026', '2026 Regular Session', 'regular', true, '2026-01-12') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    ids.bill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                 stage, introduced_on, content_hash, changed_at)
         values ($1, $2, $3, 'H', 1, 'H 1', 'Floor sponsors', 'passed_both', '2026-01-20', '\\x00', now())
         returning id`,
        [JID, ids.session, LOWER],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal) values
       ($1, 'Prime ${t}', 'primary', 1), ($1, 'Co ${t}', 'cosponsor', 2),
       ($1, 'Floor ${t}', 'floor', 3), ($1, 'Asked ${t}', 'requester', 4)`,
      [ids.bill],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

describe("floor sponsors (K-364)", () => {
  it("the schema accepts the kind 'floor' and no other new one", async () => {
    const c = await admin();
    try {
      await expect(
        c.query(`insert into core.bill_sponsors (bill_id, name_raw, kind, ordinal) values ($1, 'x', 'carrier', 9)`, [
          ids.bill,
        ]),
      ).rejects.toThrow(/bill_sponsors_kind_check/);
    } finally {
      await c.end();
    }
  });

  it("lists the floor sponsor on the bill, after the prime sponsor, with its role", async () => {
    const sponsors = await billSponsors(web, ids.bill!);
    expect(sponsors.map((s) => [s.name, s.kind])).toEqual([
      [`Prime ${t}`, "primary"],
      [`Co ${t}`, "cosponsor"],
      [`Floor ${t}`, "floor"],
    ]);
    expect(sponsors.map((s) => sponsorRole(s.kind))).toEqual(["prime sponsor", null, "floor sponsor"]);
  });
});
