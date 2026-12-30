// K-412 (decision 0470): only legislators who have taken office count as sitting. A member-elect's
// role (stored after the election, starting next January) is upcoming, not current, and "today" is
// the jurisdiction's own date (AGENTS.md rule 7).
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { filterMenus } from "@/lib/data/bill-filters";
import { directoryPage, legislatures, parseDirectory } from "@/lib/data/directory";
import { memberById } from "@/lib/data/people";
import { billSponsors, committeeById } from "@/lib/data/public";
import { holdsOn, localToday, sitting } from "@/lib/data/roles";
import { chamberMakeup } from "@/lib/data/votePage";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const nt = t.replace(/[0-9]/g, (d) => "ghijklmnop"[Number(d)]!);
// The Hawaii members' names carry the tag reversed, so a search for the tag finds only the others.
const hiNt = [...nt].reverse().join("");
const abbr = `y${t.slice(0, 6)}`;
const jid = `ocd-jurisdiction/country:us/state:k412-${t}/government`;
const lower = `k412-${t}-lower`;
const hiAbbr = `h${t.slice(0, 6)}`;
const hiJid = `ocd-jurisdiction/country:us/state:k412h-${t}/government`;
const hiLower = `k412-${t}-hi-lower`;
// Next January: a member-elect's first day.
const ELECT_START = `(date_trunc('year', now()) + interval '1 year 10 days')::date`;

let web: Client;
let sessionId = "";
let committeeId = "";
let billId = "";
let dual = "";
let elect = "";

beforeAll(async () => {
  web = await webClient();
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
         ($1, 'state', $2, $3, 'America/Los_Angeles', 'Test Legislature'),
         ($4, 'state', $5, $6, 'Pacific/Honolulu', 'Test Legislature')`,
      [jid, `Sittingstate ${t}`, abbr, hiJid, `Islandstate ${t}`, hiAbbr],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
         ($1, $2, 'lower', 'House of Representatives', 'Representative', 98),
         ($3, $4, 'lower', 'House of Representatives', 'Representative', 51)`,
      [lower, jid, hiLower, hiJid],
    );
    sessionId = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
        [jid],
      )
    ).rows[0]!.id;
    // 98 sitting members (59 D, 39 R), then 30 members-elect whose roles start next January.
    // Member 1 holds a seat that ends when the new term starts, and the next term's seat after it.
    const people = (
      await c.query<{ id: string; n: number }>(
        `insert into core.people (full_name, sort_name)
         select 'Member ' || n || ' ${nt}', 'Member ' || lpad(n::text, 3, '0') || ' ${nt}'
           from generate_series(1, 128) n
         returning id, (regexp_match(full_name, '[0-9]+'))[1]::int as n`,
      )
    ).rows.sort((a, b) => a.n - b.n);
    dual = people[0]!.id;
    elect = people[100]!.id;
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)
       select x.id, $2, case when x.n <= 59 then 'Democratic' else 'Republican' end,
              case when x.n <= 98 then '2025-01-13'::date else ${ELECT_START} end,
              case when x.n = 1 then ${ELECT_START} end
         from unnest($1::uuid[]) with ordinality x(id, n)`,
      [people.map((p) => p.id), lower],
    );
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', ${ELECT_START})`,
      [dual, lower],
    );
    // Hawaii: one role that starts today there (counts), one that starts tomorrow there (does not).
    const hi = (
      await c.query<{ id: string }>(
        `insert into core.people (full_name, sort_name) values ('Today ${hiNt}', 'Today ${hiNt}'), ('Tomorrow ${hiNt}', 'Tomorrow ${hiNt}')
         returning id`,
      )
    ).rows;
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values
         ($1, $3, 'Democratic', (now() at time zone 'Pacific/Honolulu')::date),
         ($2, $3, 'Democratic', (now() at time zone 'Pacific/Honolulu')::date + 1)`,
      [hi[0]!.id, hi[1]!.id, hiLower],
    );
    committeeId = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, $2, 'Housing', 'policy') returning id`,
        [jid, lower],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $4, 'chair'), ($1, $3, $4, 'member')`,
      [committeeId, dual, people[1]!.id, sessionId],
    );
    billId = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 1, 'HB 1', 'A bill', 'introduced', '2026-02-01', '2026-02-01', '\\x00', now())
         returning id`,
        [jid, sessionId, lower],
      )
    ).rows[0]!.id;
    // Every member, sitting or elect, sponsors the bill: member 1 first.
    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
       select $1, x.id, 'Member ' || x.n, case when x.n = 1 then 'primary' else 'cosponsor' end, x.n
         from unnest($2::uuid[]) with ordinality x(id, n)`,
      [billId, people.map((p) => p.id)],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await web?.end();
  const c = await admin();
  try {
    await c.query("delete from core.bills where id = $1", [billId]);
    await c.query("delete from core.committee_members where committee_id = $1", [committeeId]);
    await c.query("delete from core.committees where id = $1", [committeeId]);
    await c.query("delete from core.person_roles where chamber_id in ($1, $2)", [lower, hiLower]);
    await c.query("delete from core.people where full_name like $1 or full_name like $2", [`% ${nt}`, `% ${hiNt}`]);
    await c.query("delete from core.sessions where id = $1", [sessionId]);
    await c.query("delete from core.chambers where id in ($1, $2)", [lower, hiLower]);
    await c.query("delete from core.jurisdictions where id in ($1, $2)", [jid, hiJid]);
  } finally {
    await c.end();
  }
});

describe("the shared rule", () => {
  it("holds a role from its start up to, not on, its end", async () => {
    const r = await web.query<{ before: boolean; first: boolean; last: boolean; end: boolean }>(
      `select ${holdsOn("r", "'2027-01-10'::date")} as before, ${holdsOn("r", "'2027-01-11'::date")} as first,
              ${holdsOn("r", "'2029-01-07'::date")} as last, ${holdsOn("r", "'2029-01-08'::date")} as end
         from (select '2027-01-11'::date as start_date, '2029-01-08'::date as end_date) r`,
    );
    expect(r.rows[0]).toEqual({ before: false, first: true, last: true, end: false });
  });

  it("reads today in the jurisdiction's zone: 05:00 UTC on Dec 3 is still Dec 2 in Hawaii", async () => {
    const now = "'2026-12-03 05:00Z'::timestamptz";
    const r = await web.query<{ hi: string; utc: string; held: boolean; notYet: boolean }>(
      `select ${localToday("'Pacific/Honolulu'", now)}::text as hi, ${localToday("'UTC'", now)}::text as utc,
              ${sitting("a", "'Pacific/Honolulu'", now)} as held, ${sitting("b", "'Pacific/Honolulu'", now)} as "notYet"
         from (select '2026-12-02'::date as start_date, null::date as end_date) a,
              (select '2026-12-03'::date as start_date, null::date as end_date) b`,
    );
    expect(r.rows[0]).toEqual({ hi: "2026-12-02", utc: "2026-12-03", held: true, notYet: false });
    // The same role, starting Dec 3 (today in UTC), counts in UTC.
    const u = await web.query<{ held: boolean }>(
      `select ${sitting("b", "'UTC'", now)} as held from (select '2026-12-03'::date as start_date, null::date as end_date) b`,
    );
    expect(u.rows[0]!.held).toBe(true);
  });
});

describe("a chamber with 98 sitting members and 30 members-elect", () => {
  it("counts 98 on the people directory", async () => {
    const all = await legislatures(web);
    expect(all.find((l) => l.abbr === abbr)?.members).toBe(98);
    const page = await directoryPage(web, parseDirectory({ q: nt, chamber: "lower", party: "dem" }), 200, all);
    expect(page.total).toBe(59);
    const reps = await directoryPage(web, parseDirectory({ q: nt, party: "rep" }), 200, all);
    expect(reps.total).toBe(39);
    const every = await directoryPage(web, parseDirectory({ q: nt }), 200, all);
    expect(every.total).toBe(98);
    expect(every.rows.every((r) => r.current)).toBe(true);
    expect(every.rows.filter((r) => r.personId === dual)).toHaveLength(1);
    expect(every.rows.some((r) => r.personId === elect)).toBe(false);
  });

  it("counts 98 in the chamber makeup", async () => {
    const m = await chamberMakeup({ client: web }, lower, null, { unity: false });
    expect(m?.seats).toHaveLength(98);
    expect(m?.seats.filter((s) => s.personId === dual)).toHaveLength(1);
  });

  it("lists 98 sponsors in the filter menus", async () => {
    const menus = await filterMenus(web, {
      id: jid,
      abbr,
      name: `Sittingstate ${t}`,
      legislatureName: "Test Legislature",
      timezone: "America/Los_Angeles",
    } as Parameters<typeof filterMenus>[1]);
    expect(menus.sponsors).toHaveLength(98);
    expect(menus.sponsors.some((s) => s.id === elect)).toBe(false);
  });

  it("shows a member-elect's seat as upcoming on their page", async () => {
    const m = await memberById(web, elect);
    expect(m).toMatchObject({ current: false, upcoming: true, endDate: null });
    const start = (await web.query<{ d: string }>(`select ${ELECT_START}::text as d`)).rows[0]!.d;
    expect(String(m?.startDate).slice(0, 10)).toBe(start);
    // A sitting member re-elected to a new seat shows the seat held today.
    expect(await memberById(web, dual)).toMatchObject({ current: true, upcoming: false });
  });

  it("lists a member with a current and a next-term seat once", async () => {
    const sponsors = await billSponsors(web, billId);
    expect(sponsors).toHaveLength(128);
    expect(sponsors.filter((s) => s.personId === dual)).toHaveLength(1);
    expect(sponsors[0]).toMatchObject({ personId: dual, party: "Democratic" });
    // A member-elect who prefiled a bill shows the party of the seat they will take.
    expect(sponsors.find((s) => s.personId === elect)?.party).toBe("Republican");
    const page = await committeeById(web, committeeId);
    expect(page?.members.map((m) => m.personId)).toHaveLength(2);
    expect(page?.members.filter((m) => m.personId === dual)).toHaveLength(1);
  });
});

describe("Hawaii", () => {
  it("counts a role that starts today in Hawaii, not one that starts tomorrow there", async () => {
    const all = await legislatures(web);
    expect(all.find((l) => l.abbr === hiAbbr)?.members).toBe(1);
  });
});
