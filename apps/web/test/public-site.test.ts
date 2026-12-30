// Public site reads (K-10 review): which meeting takes testimony, Washington bill search by any
// version label, tenure across party changes and service gaps, paging the session vote grid, and
// the source lines on activity panels.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { memberById, sessionVoteGrid, sourcesFor } from "@/lib/data/people";
import {
  billNumberKeys,
  commentFormUrl,
  currentSession,
  listBills,
  nextAgendaItem,
  nextPublicHearing,
  takesTestimony,
  type HearingRow,
} from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

type Item = HearingRow["items"][number];

function item(billId: string | null, kind: string): Item {
  return { billId, kind, identifier: null, path: null, title: null, description: null, baseNumber: null, session: null };
}

function hearing(id: string, status: string, items: Item[]) {
  return { id, status, items };
}

describe("which meeting takes testimony", () => {
  const bill = "bill-1234";
  const other = "bill-9999";
  // Tuesday: executive action on this bill, and a public hearing on another bill.
  // Wednesday: a public hearing on this bill, cancelled. Thursday: the real public hearing.
  const week = [
    hearing("tue", "scheduled", [item(bill, "executive_action"), item(other, "public_hearing")]),
    hearing("wed", "cancelled", [item(bill, "public_hearing")]),
    hearing("thu", "scheduled", [item(bill, "public_hearing")]),
  ];

  it("picks the next open meeting where this bill's own item is a public hearing", () => {
    expect(nextPublicHearing(week, bill)?.id).toBe("thu");
    expect(nextPublicHearing([week[0]!], bill)).toBeNull();
    expect(nextPublicHearing([hearing("held", "held", [item(bill, "public_hearing")])], bill)).toBeNull();
  });

  it("keeps the next agenda appearance of any kind for the status sentence", () => {
    expect(nextAgendaItem(week, bill)).toEqual({ hearing: week[0], kind: "executive_action" });
    expect(nextAgendaItem(week.slice(1), bill)).toEqual({ hearing: week[2], kind: "public_hearing" });
  });

  it("lists only open meetings with a public hearing as ones you can speak at", () => {
    expect(week.filter(takesTestimony).map((h) => h.id)).toEqual(["tue", "thu"]);
    expect(takesTestimony(hearing("x", "held", [item(bill, "public_hearing")]))).toBe(false);
    expect(takesTestimony(hearing("x", "changed", [item(bill, "public_hearing")]))).toBe(true);
    expect(takesTestimony(hearing("x", "scheduled", [item(bill, "work_session")]))).toBe(false);
  });
});

describe("bill number keys", () => {
  it("drops Washington version prefixes and keeps other types whole", () => {
    expect(billNumberKeys("ESSB 5001", "wa")).toEqual([{ wa: true, billType: "SB", baseNumber: 5001 }]);
    expect(billNumberKeys("H.R. 25", "us")).toEqual([{ wa: false, billType: "HR", baseNumber: 25 }]);
    expect(billNumberKeys("E2SSB 5001", null)).toEqual([{ wa: true, billType: "SB", baseNumber: 5001 }]);
    expect(billNumberKeys("HB 1000", null)).toEqual([
      { wa: true, billType: "HB", baseNumber: 1000 },
      { wa: false, billType: "HB", baseNumber: 1000 },
    ]);
    expect(billNumberKeys("housing", null)).toEqual([]);
  });
});

describe("the official comment form link", () => {
  const links = [
    { kind: "comment_form", urlPattern: "https://app.leg.wa.gov/pbc/bill/{bill}", label: "Comment", checkedOn: "2026-11-20" },
  ];

  it("links a bill of the current biennium to the Legislature's form", () => {
    expect(commentFormUrl(links, { session: "2025-2026", baseNumber: 1234 }, "2025-2026")).toBe(
      "https://app.leg.wa.gov/pbc/bill/1234",
    );
  });

  it("gives no link for a bill from an earlier biennium, whose number now names another bill", () => {
    expect(commentFormUrl(links, { session: "2023-2024", baseNumber: 1234 }, "2025-2026")).toBeNull();
  });

  it("gives no link once the bill is final or its session has ended (owner decision 0121)", () => {
    const key = { session: "2025-2026", baseNumber: 1234 };
    for (const stage of ["introduced", "in_committee", "passed_origin", "to_executive"]) {
      expect(commentFormUrl(links, key, "2025-2026", stage)).toBe("https://app.leg.wa.gov/pbc/bill/1234");
    }
    for (const stage of ["enacted", "vetoed", "dead"]) {
      expect(commentFormUrl(links, key, "2025-2026", stage)).toBeNull();
    }
    expect(commentFormUrl(links, { ...key, sessionEnded: true }, "2025-2026", "in_committee")).toBeNull();
    expect(commentFormUrl(links, { ...key, sessionEnded: false }, "2025-2026", "in_committee")).not.toBeNull();
  });

  it("gives no link when the current session is unknown or no form is on file", () => {
    expect(commentFormUrl(links, { session: "2025-2026", baseNumber: 1234 }, null)).toBeNull();
    expect(commentFormUrl([], { session: "2025-2026", baseNumber: 1234 }, "2025-2026")).toBeNull();
  });
});

let web: Client;

beforeAll(async () => {
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
});

describe("the current session", () => {
  const t = tag();
  const jid = `ocd-jurisdiction/country:us/state:test-${t}/government`;

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', 'Test state', $2, 'America/Los_Angeles', 'Test Legislature')`,
        [jid, `t${t.slice(0, 6)}`],
      );
      // An older biennium with a start date from one source, the newer one undated from another.
      await c.query(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2023-2024', '2023-2024 Regular Session', 'biennium', true, '2023-01-09'),
                ($1, '2025-2026', '2025-2026 Regular Session', 'biennium', true, null)`,
        [jid],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.sessions where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.jurisdictions where id = $1", [jid]);
    } finally {
      await c.end();
    }
  });

  it("picks the newer biennium even when only the older one has a start date", async () => {
    expect((await currentSession(web, jid))?.identifier).toBe("2025-2026");
  });
});

describe("Washington bill search", () => {
  const t = tag();
  let sessionId = "";
  // A number no real bill uses, in a session of its own, so real data cannot interfere.
  const n = 90000 + (parseInt(t.slice(0, 4), 16) % 9999);

  beforeAll(async () => {
    const c = await admin();
    try {
      // Washington comes from test/shared-fixtures-setup.ts; this file never creates or deletes it.
      const j = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'")).rows[0]!.id;
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, $2, $3, 'biennium', true, '2099-01-11') returning id`,
          [j, `test-${t}`, `Test session ${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                 last_action_on, content_hash, changed_at)
         values ($1, $2, 'SB', $3, $4, 'Concerning public schools', 'introduced', '2099-01-12', '\\x00', now())`,
        [j, sessionId, n, `SB ${n}`],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.bills where session_id = $1", [sessionId]);
      await c.query("delete from core.sessions where id = $1", [sessionId]);
    } finally {
      await c.end();
    }
  });

  it.each(["SB", "SSB", "ESSB", "2SSB", "E2SSB"])("finds SB %s-prefixed searches", async (prefix) => {
    for (const abbr of ["wa", null]) {
      const rows = await listBills(web, { abbrs: abbr ? [abbr] : [], q: `${prefix} ${n}` });
      expect(rows.map((r) => r.identifier), `${prefix} ${n} in ${abbr ?? "all states"}`).toContain(`SB ${n}`);
    }
  });

  it("still finds bills by title words and does not match another number", async () => {
    expect((await listBills(web, { abbrs: ["wa"], q: "public schools" })).map((r) => r.identifier)).toContain(`SB ${n}`);
    expect((await listBills(web, { abbrs: ["wa"], q: `ESSB ${n + 1}` })).map((r) => r.identifier)).not.toContain(`SB ${n}`);
  });
});

describe("tenure and the session vote grid", () => {
  const t = tag();
  const jurisdictionId = `ocd-jurisdiction/test:k10p-${t}/government`;
  const chamber = `k10p-${t}-lower`;
  const people: Record<string, string> = {};
  let sessionId = "";
  let runId = 0;
  const VOTES = 41;

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jurisdictionId, `Test ${t}`, `p${t}`],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
         values ($1, $2, 'lower', 'House', 'Representative', 3)`,
        [chamber, jurisdictionId],
      );
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11') returning id`,
          [jurisdictionId],
        )
      ).rows[0]!.id;
      runId = (
        await c.query<{ id: number }>(
          `insert into ingest.runs (adapter, kind, status, finished_at, code_version)
           values ($1, 'live', 'succeeded', '2027-03-01T12:00:00Z', 'test') returning id`,
          [`test-${t}`],
        )
      ).rows[0]!.id;
      for (const name of ["returning", "switcher", "voter"]) {
        people[name] = (
          await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`${name} ${t}`])
        ).rows[0]!.id;
      }
      // Served 2001 to 2005, then came back in 2023.
      // Served from 2019, changed party in 2021 with no break: one role ends the day the next starts.
      // Served from 2011, with a 3-day gap in 2013 that the ingest counts as one stretch.
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date, end_date, end_reason) values
         ($1, $4, 'Democratic', '2001-01-08', '2005-01-10', 'term_end'),
         ($1, $4, 'Democratic', '2023-01-09', null, null),
         ($2, $4, 'Republican', '2019-01-14', '2021-01-11', 'party_change'),
         ($2, $4, 'Independent', '2021-01-11', null, null),
         ($3, $4, 'Democratic', '2011-01-10', '2013-01-11', 'term_end'),
         ($3, $4, 'Democratic', '2013-01-14', null, null)`,
        [people.returning, people.switcher, people.voter, chamber],
      );
      // 41 floor roll calls, two on each day, so the keyset runs across ties on the date.
      for (let i = 0; i < VOTES; i++) {
        const day = new Date(Date.UTC(2027, 0, 12 + Math.floor(i / 2))).toISOString().slice(0, 10);
        const v = await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                                   result, source_key, last_run_id)
           values ($1, $2, $3, $4, 'passage', 'majority_elected', 'roll_call', 'pass', $5, $6) returning id`,
          [sessionId, chamber, day, `Roll call ${i + 1}`, `k10p-${t}-${i}`, runId],
        );
        await c.query(
          "insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, 'Voter', 'aye')",
          [v.rows[0]!.id, people.voter],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.votes where session_id = $1", [sessionId]);
      await c.query("delete from core.person_roles where chamber_id = $1", [chamber]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.sessions where id = $1", [sessionId]);
      await c.query("delete from core.chambers where id = $1", [chamber]);
      await c.query("delete from core.jurisdictions where id = $1", [jurisdictionId]);
      await c.query("delete from ingest.runs where id = $1", [runId]);
    } finally {
      await c.end();
    }
  });

  it("counts tenure from a member's return, not their first term", async () => {
    expect((await memberById(web, people.returning!))?.since).toBe("2023-01-09");
  });

  it("keeps tenure through a party change with no break", async () => {
    expect((await memberById(web, people.switcher!))?.since).toBe("2019-01-14");
  });

  it("keeps tenure through a gap the ingest counts as one stretch", async () => {
    expect((await memberById(web, people.voter!))?.since).toBe("2011-01-10");
  });

  it("pages the whole session: the 41st roll call is on the second page", async () => {
    const first = await sessionVoteGrid(web, [people.voter!]);
    expect(first.total).toBe(VOTES);
    expect(first.skipped).toBe(0);
    expect(first.votes).toHaveLength(40);
    expect(first.votes[0]!.motion).toBe("Roll call 41");
    expect(first.older).toBe(first.votes[39]!.voteId);
    expect(first.sources).toEqual([{ adapter: `test-${t}`, asOf: new Date("2027-03-01T12:00:00Z") }]);

    const second = await sessionVoteGrid(web, [people.voter!], { before: first.older });
    expect(second.total).toBe(VOTES);
    expect(second.skipped).toBe(40);
    expect(second.votes.map((v) => v.motion)).toEqual(["Roll call 1"]);
    expect(second.older).toBeNull();
    expect(second.casts.get(second.votes[0]!.voteId)?.get(people.voter!)).toBe("aye");

    const all = [...first.votes, ...second.votes].map((v) => v.voteId);
    expect(new Set(all).size).toBe(VOTES);
  });

  it("gives an empty page for a cursor that names no vote", async () => {
    const grid = await sessionVoteGrid(web, [people.voter!], { before: "00000000-0000-0000-0000-000000000000" });
    expect(grid.total).toBe(VOTES);
    expect(grid.votes).toEqual([]);
  });

  it("names each adapter once, and a row with no run as not recorded", async () => {
    expect(await sourcesFor(web, [])).toEqual([]);
    expect(await sourcesFor(web, [`test-${t}`, `test-${t}`, null])).toEqual([
      { adapter: `test-${t}`, asOf: new Date("2027-03-01T12:00:00Z") },
      { adapter: null, asOf: null },
    ]);
  });
});
