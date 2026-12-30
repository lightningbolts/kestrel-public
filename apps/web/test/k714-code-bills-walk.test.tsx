// K-714 (decision 0694): a code's page picks its newest bills by walking the bills newest first and
// keeping those on the code's list (core.statute_code_bills), instead of reading every listed bill
// to sort them. The pick must be exactly the old one for every session filter and cursor, and the
// plan must walk the bill list index. Core rows are written as the superuser, standing in for the
// normalizer; reads go through kestrel_web.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { CODES, statuteBills, type Code } from "@/lib/data/statutes";
import { billAfter } from "@/lib/paging";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: Code;
let older: string;
let newer: string;

/** The pick before K-714: every listed bill, sorted. Kept here to prove the new one equal. */
const OLD_PICK = (limit: number) => `
  select b.id from core.statute_code_bills c
    join core.bills b on b.id = c.bill_id
   where c.jurisdiction_id = $1 and $2::text is null and b.removed_at is null
     and ($3::uuid is null or b.session_id = $3)
     and ($4::uuid is null or b.session_id <> $4)
     and ($5::uuid is null or ${billAfter("b", 5, "latest")})
   order by b.last_action_on desc nulls last, b.identifier, b.id
   limit ${limit}`;

/** The SQL texts `statuteBills` sends, from a client that runs nothing. */
async function sent(sessionId: string | null): Promise<string[]> {
  const texts: string[] = [];
  const capture = {
    query: async (text: string) => {
      texts.push(text);
      return { rows: [] };
    },
  } as unknown as Client;
  await statuteBills(capture, code, null, 10, sessionId);
  return texts;
}

/** The generic plan of `sql` for these values: the one a pooled prepared read reuses. */
async function genericPlan(sql: string, values: unknown[]): Promise<string> {
  await c.query("begin");
  try {
    await c.query("set local plan_cache_mode = force_generic_plan");
    await c.query(`prepare k714_pick as ${sql}`);
    const params = values.map((v) => (v === null ? "null" : c.escapeLiteral(String(v)))).join(", ");
    const { rows } = await c.query<{ "QUERY PLAN": string }>(
      `explain (costs off) execute k714_pick(${params})`,
    );
    return rows.map((r) => r["QUERY PLAN"]).join("\n");
  } finally {
    await c.query("rollback");
    await c.query("deallocate all");
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  code = { ...CODES.wa!, jurisdictionId: core.jurisdictionId };
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  older = (
    await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [j])
  ).rows[0]!.id;
  newer = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2029-2030', '2029-30 session', 'biennium', true, '2029-01-08') returning id`,
      [j],
    )
  ).rows[0]!.id;
  // 60 more bills in both sessions. Dates repeat (ties broken by identifier, then id), some are
  // null (they sort last), and one is removed. Every third bill is off the code's list.
  for (let n = 10; n < 70; n++) {
    const session = n % 2 ? older : newer;
    const day = n % 7 === 0 ? null : `2028-0${1 + (n % 9)}-${10 + (n % 5)}`;
    const bill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash,
                                 changed_at, removed_at)
         values ($1, $2, $3, 'HB', $4, $5, 'A bill', 'introduced', '2027-01-12', $6, '\\x00', now(),
                 case when $4 = 33 then now() end)
         returning id`,
        [j, session, core.lower, n, `HB ${n}`, day],
      )
    ).rows[0]!.id;
    if (n % 3 === 0) continue;
    const version = (
      await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'v1', 'Original', 1, 'https://example.test/v.pdf') returning id`,
        [bill],
      )
    ).rows[0]!.id;
    const section = (
      await c.query<{ id: string }>(
        `insert into core.bill_version_sections
           (version_id, ordinal, heading, amends_cite, change_kind, body, char_start, char_end)
         values ($1, 1, 'Sec. 1.', 'RCW 49.46.020', 'amend', 'Sec. 1.', 0, 7) returning id`,
        [version],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, 'RCW 49.46.020', 'amends', $2, $3, $4)`,
      [j, bill, version, section],
    );
    await c.query(
      `insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id) values ($1, $2, $3)`,
      [j, bill, session],
    );
  }
  await c.query("analyze core.bills");
  await c.query("analyze core.statute_code_bills");
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.statute_code_bills where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("a code's page of bills", () => {
  it("picks the same bills, in the same order, as before", async () => {
    const j = core.jurisdictionId;
    let compared = 0;
    for (const [sessionId, exclude] of [
      [null, null],
      [older, null],
      [newer, null],
      [null, older],
    ] as const) {
      for (const limit of [7, 500]) {
        // Walk every page, carrying the last bill of each as the next page's cursor.
        let after: string | null = null;
        for (let page = 0; page < 20; page++) {
          const old: { rows: { id: string }[] } = await web.query<{ id: string }>(OLD_PICK(limit), [j, null, sessionId, exclude, after]);
          const got = await statuteBills(web, code, null, limit, sessionId, after, exclude);
          expect(got.rows.map((r) => r.billId)).toEqual(old.rows.map((r) => r.id));
          compared += old.rows.length;
          if (old.rows.length < limit) break;
          after = old.rows.at(-1)!.id;
        }
      }
    }
    expect(compared).toBeGreaterThan(100);
  });

  it("walks the bill list index and stops at the page", async () => {
    const j = core.jurisdictionId;
    // A state's real shape for the planner, added after the comparisons above: production codes
    // list 45 to 80% of their state's bills (Texas 10,065 of 14,692). With 60 bills a whole sort
    // is cheaper, which is not what production plans. Older than the bills above, two in three
    // listed; the page never reaches them.
    await c.query(
      `with b as (
         insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         select $1, $2, $3, 'SB', g, 'SB ' || g, 'Filler', 'introduced', '2020-01-10',
                date '2020-01-10' + (g % 300), '\\x00', now()
           from generate_series(1, 4000) g
         returning id, session_id, base_number)
       insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id)
       select $1, id, session_id from b where base_number % 3 <> 0`,
      [j, older, core.lower],
    );
    await c.query("analyze core.bills");
    await c.query("analyze core.statute_code_bills");
    for (const [sessionId, index] of [
      // The all-states form of the index serves too when, as here, one state holds nearly every
      // bill; either walks in the page's order and stops at the page.
      [null, "bills_list_latest(_jur)?"],
      [older, "bills_list_latest_session"],
    ] as const) {
      const pick = (await sent(sessionId))[1]!.split(/\n\s*m as \(/)[0]!.replace(/,\s*$/, "") + " select id from picked";
      const plan = await genericPlan(pick, [j, null, sessionId, null, null]);
      expect(plan).toMatch(new RegExp(`Index (Only )?Scan using ${index} on bills`));
      // No sort of every listed bill: the index already gives the page's order.
      expect(plan).not.toMatch(/Sort/);
      expect(plan).toMatch(/statute_code_bills_pkey/);
    }
  });
});
