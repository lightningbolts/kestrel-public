import { expect, it } from "vitest";
import { floorVotePage } from "@/lib/data/floorVotes";
import { FLOOR_ORDER, FLOOR_ROLL_CALL_SQL } from "@/lib/data/public";
import { admin, tag } from "./fixtures";

it("matches the global floor vote sort in one and two chambers, including ties", async () => {
  const c = await admin();
  const t = tag();
  const jid = `ocd-jurisdiction/test:k792-${t}/government`;
  const chambers: string[] = [];
  try {
    await c.query("begin");
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jid, `K792 ${t}`, `fv${t}`],
    );
    const session = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', 'Test session', 'biennium', true, '2027-01-11') returning id`,
      [jid],
    );
    const sessionId = session.rows[0]!.id;
    for (const chamber of ["lower", "upper"]) {
      const id = `k792-${t}-${chamber}`;
      chambers.push(id);
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values ($1, $2, $3, $3, 'Member')`,
        [id, jid, chamber],
      );
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, classification, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, 'Appointment', 'passed_origin', array['appointment'], '\\x00', now())`,
        [jid, sessionId, id, chambers.length, `HB ${chambers.length}`],
      );
      await c.query(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, voted_at, day_seq, motion, motion_kind,
                                 threshold, record_kind, result, source_key)
         select b.session_id, b.origin_chamber_id, case when n % 2 = 0 then b.id end, '2027-02-01',
                case when n % 3 <> 0 then timestamptz '2027-02-01 12:00Z' end, case when n % 5 <> 0 then 201 - n end, 'Motion ' || n,
                'passage', 'majority_voting', 'roll_call', 'pass', b.origin_chamber_id || '-' || n
           from core.bills b cross join generate_series(1, 200) n where b.origin_chamber_id = $1`,
        [id],
      );
      for (const kind of ["all", "appointments"] as const) {
        const expected = await c.query<{ id: string }>(
          `select v.id, v.voted_on, v.voted_at from core.votes v
            where v.chamber_id = any($1::text[]) and ${FLOOR_ROLL_CALL_SQL}
              and (v.bill_id is not null) = $2
            order by ${FLOOR_ORDER}`,
          [chambers, kind === "appointments"],
        );
        expect(expected.rows).toHaveLength(chambers.length * 100);
        const limit = 10;
        for (const page of [1, 9 * chambers.length]) {
          const result = await floorVotePage(c, jid, { page, limit, kind });
          const start = (page - 1) * limit;
          expect(result.rows.map((v) => v.id)).toEqual(expected.rows.slice(start, start + limit).map((v) => v.id));
        }
      }
    }
  } finally {
    await c.query("rollback");
    await c.end();
  }
});

it("pages two chambers with no appointment bills like the global sort", async () => {
  const c = await admin();
  const t = tag();
  const jid = `ocd-jurisdiction/test:k792n-${t}/government`;
  const chambers: string[] = [];
  try {
    await c.query("begin");
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jid, `K792N ${t}`, `fn${t}`],
    );
    const session = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', 'Test session', 'biennium', true, '2027-01-11') returning id`,
      [jid],
    );
    const sessionId = session.rows[0]!.id;
    for (const [i, chamber] of ["lower", "upper"].entries()) {
      const id = `k792n-${t}-${chamber}`;
      chambers.push(id);
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values ($1, $2, $3, $3, 'Member')`,
        [id, jid, chamber],
      );
      // Skewed counts and interleaved dates across the chambers; no bill, so no appointment ids.
      await c.query(
        `insert into core.votes (session_id, chamber_id, voted_on, voted_at, motion, motion_kind,
                                 threshold, record_kind, result, source_key)
         select $1, $2, date '2027-02-01' + (n % 7), case when n % 3 <> 0 then timestamptz '2027-02-01 12:00Z' + n * interval '1 minute' end,
                'Motion ' || n, 'passage', 'majority_voting', 'roll_call', 'pass', $2 || '-' || n
           from generate_series(1, $3::int) n`,
        [sessionId, id, i === 0 ? 37 : 113],
      );
    }
    const expected = await c.query<{ id: string }>(
      `select v.id from core.votes v where v.chamber_id = any($1::text[]) and ${FLOOR_ROLL_CALL_SQL}
        order by ${FLOOR_ORDER}`,
      [chambers],
    );
    expect(expected.rows).toHaveLength(150);
    const limit = 10;
    for (const page of [1, 4, 8, 15]) {
      const result = await floorVotePage(c, jid, { page, limit });
      const start = (page - 1) * limit;
      expect(result.total).toBe(150);
      expect(result.rows.map((v) => v.id)).toEqual(expected.rows.slice(start, start + limit).map((v) => v.id));
    }
    const upper = await floorVotePage(c, jid, { chamberId: chambers[1]!, page: 2, limit });
    expect(upper.total).toBe(113);
  } finally {
    await c.query("rollback");
    await c.end();
  }
});
