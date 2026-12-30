// K-1044 (decision 0912): "All legislatures" on the floor votes page. Every legislature's floor roll
// calls, newest first, a page at a time by keyset: no row twice, none skipped, appointments left out,
// a stale cursor answered with an empty page, and a search read either way it can be.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { ALL_FLOOR_VOTES, allFloorVotePage, floorVotePage, outOfTime } from "@/lib/data/floorVotes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let a: Core;
let b: Core;
let web: Client;
// Each roll call here is dated 1901, which no other test file uses, so a range keeps the list to them.
const FROM = "1901-01-01";
const TO = "1901-12-31";
const ours: string[] = [];
let appointment = "";

beforeAll(async () => {
  a = await makeCore(t);
  b = await makeCore(`${t}b`);
  web = await webClient();
  const c = await admin();
  try {
    for (const core of [a, b]) {
      const session = (await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [core.voteId])).rows[0]!.id;
      for (let i = 0; i < 23; i++) {
        const chamber = i % 2 ? core.upper : core.lower;
        // Some share a day, some have no time or no day order, so the tie-breaks are exercised.
        const r = await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, voted_at, day_seq, motion, motion_kind, threshold, record_kind, result, source_key)
           values ($1, $2, $3, $4, $5, $6, $7, 'passage', 'majority_voting', 'roll_call', $8, $9) returning id`,
          [session, chamber, core.bills[i % 3]!.id, `1901-0${1 + (i % 5)}-1${i % 3}`, i % 4 === 0 ? null : `1901-0${1 + (i % 5)}-1${i % 3}T1${i % 7}:00:00Z`,
           i % 3 === 0 ? null : i, `Final passage ${t} ${core.abbr} ${i}${i === 7 ? " zymurgic" : ""}`, i % 5 === 0 ? "fail" : "pass", `k1044-${t}-${core.abbr}-${i}`],
        );
        ours.push(r.rows[0]!.id);
      }
      // A committee vote and a removed roll call never show.
      await c.query(
        `insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind, source_key, removed_at)
         values ($1, $2, '1901-06-01', 'Removed', 'passage', 'majority_voting', 'roll_call', $3, now())`,
        [session, core.lower, `k1044-${t}-${core.abbr}-removed`],
      );
    }
    // A vote on an appointment record stays out, as in each legislature's default list.
    const session = (await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [a.voteId])).rows[0]!.id;
    await c.query("update core.bills set classification = array['appointment'] where id = $1", [a.bills[2]!.id]);
    appointment = (
      await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, source_key)
         values ($1, $2, $3, '1901-12-01', 'Confirm the appointment', 'passage', 'majority_voting', 'roll_call', 'pass', $4) returning id`,
        [session, a.upper, a.bills[2]!.id, `k1044-${t}-appointment`],
      )
    ).rows[0]!.id;
  } finally {
    await c.end();
  }
}, 60_000);

afterAll(async () => {
  await web?.end();
  // The fixtures' cleanup deletes votes by bill; the removed roll call here has none.
  const c = await admin();
  try {
    await c.query("delete from core.votes where chamber_id = any($1::text[])", [[a?.lower, a?.upper, b?.lower, b?.upper].filter(Boolean)]);
  } finally {
    await c.end();
  }
  await cleanup(t);
  await cleanup(`${t}b`);
});

async function walk(opts: Parameters<typeof allFloorVotePage>[1], limit: number) {
  const seen: string[] = [];
  let after: string | null = null;
  for (let i = 0; i < 50; i++) {
    const page = await allFloorVotePage(web, { ...opts, after, limit });
    seen.push(...page.rows.map((r) => r.id));
    if (!page.more) break;
    after = page.next;
  }
  return seen;
}

describe("every legislature's floor roll calls", () => {
  it("lists both legislatures newest first, in the one-legislature order, by keyset with no repeat or gap", async () => {
    const all = await allFloorVotePage(web, { from: FROM, to: TO, limit: 100 });
    const ids = all.rows.map((r) => r.id);
    expect(all.more).toBe(false);
    // Every roll call of ours but those on the appointment record (its own and the seven on that
    // bill), none twice.
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids.length).toBe(39);
    expect(ids).not.toContain(appointment);
    expect(all.rows.some((r) => r.billPath && r.legislature === a.abbr && r.billIdentifier === a.bills[2]!.identifier)).toBe(false);
    expect(all.rows.every((r) => r.legislature === a.abbr || r.legislature === b.abbr)).toBe(true);
    // Each legislature's rows keep that legislature's own list order (floorVotePage).
    for (const core of [a, b]) {
      const one = await floorVotePage(web, core.jurisdictionId, { from: FROM, to: TO, limit: 100 });
      expect(ids.filter((id) => one.rows.some((r) => r.id === id))).toEqual(one.rows.map((r) => r.id));
    }
    // Newest day first across both.
    const days = all.rows.map((r) => String(r.votedOn));
    expect([...days].sort().reverse()).toEqual(days);
    // Pages of 7 by keyset give the same rows in the same order.
    expect(await walk({ from: FROM, to: TO }, 7)).toEqual(ids);
  });

  it("filters by result and by date", async () => {
    const failed = await allFloorVotePage(web, { from: FROM, to: TO, result: "fail", limit: 100 });
    expect(failed.rows.length).toBeGreaterThan(0);
    expect(failed.rows.every((r) => r.result === "fail")).toBe(true);
    const march = await allFloorVotePage(web, { from: "1901-03-01", to: "1901-03-31", limit: 100 });
    expect(march.rows.every((r) => String(r.votedOn).startsWith("1901-03") || new Date(r.votedOn).getUTCMonth() === 2)).toBe(true);
  });

  it("finds a word in the motion, and a bill, either way the search reads", async () => {
    const rare = await allFloorVotePage(web, { from: FROM, to: TO, q: "zymurgic", limit: 100 });
    expect(rare.rows.map((r) => r.motion).sort()).toEqual([`Final passage ${t} ${a.abbr} 7 zymurgic`, `Final passage ${t} ${b.abbr} 7 zymurgic`].sort());
    // Words every roll call here has, under the date range.
    const common = await walk({ from: FROM, to: TO, q: `passage ${t}` }, 9);
    expect(common.length).toBe(39);
    expect(new Set(common).size).toBe(39);
  });

  it("answers a malformed cursor with an empty page, never an error (Codex finding 4)", async () => {
    for (const after of ["not-a-uuid", "00000000-0000-7000-8000-000000000000", "1901-02-30__3_00000000-0000-7000-8000-000000000000",
      "1901-02-10_1901-02-10T25:00:00.000000_3_00000000-0000-7000-8000-000000000000", "1901-02-10__99999999999_00000000-0000-7000-8000-000000000000",
      "1901-02-10__3_zz000000-0000-7000-8000-000000000000", "1901-02-10'--__3_00000000-0000-7000-8000-000000000000"]) {
      const page = await allFloorVotePage(web, { after });
      expect(page, after).toMatchObject({ rows: [], more: false, missing: true, next: null });
    }
  });

  it("keeps its place when the last roll call shown gets its time later (Codex finding 4)", async () => {
    const c = await admin();
    const session = (await c.query<{ id: string }>("select session_id as id from core.votes where id = $1", [a.voteId])).rows[0]!.id;
    const add = async (day: string, at: string | null, seq: number | null, key: string) =>
      (await c.query<{ id: string }>(
        `insert into core.votes (session_id, chamber_id, voted_on, voted_at, day_seq, motion, motion_kind, threshold, record_kind, result, source_key)
         values ($1, $2, $3, $4, $5, 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', $6) returning id`,
        [session, a.lower, day, at, seq, `k1044-${t}-cur-${key}`],
      )).rows[0]!.id;
    try {
      const A = await add("1901-08-15", "1901-08-15T12:00:00Z", 2, "a");
      const B = await add("1901-08-15", "1901-08-15T11:00:00Z", 1, "b");
      const C = await add("1901-08-15", null, null, "c");
      const D = await add("1901-08-14", "1901-08-14T10:00:00Z", 1, "d");
      const range = { from: "1901-08-01", to: "1901-08-31" };
      const first = await allFloorVotePage(web, { ...range, limit: 3 });
      expect(first.rows.map((r) => r.id)).toEqual([A, B, C]);
      // The normalizer fills C's time after the page was shown: it now sorts first on its day.
      await c.query("update core.votes set voted_at = '1901-08-15T13:00:00Z', day_seq = 3 where id = $1", [C]);
      const second = await allFloorVotePage(web, { ...range, limit: 3, after: first.next });
      expect(second.rows.map((r) => r.id)).toEqual([D]);
    } finally {
      await c.end();
    }
  });

  it("reads a broad search the same way as a narrow one (Codex finding 1)", async () => {
    for (const q of ["zymurgic", `passage ${t}`, a.bills[0]!.identifier]) {
      const narrow = await walk({ from: FROM, to: TO, q }, 9);
      const broad = await walk({ from: FROM, to: TO, q, searchFew: 0 }, 9);
      expect(broad, q).toEqual(narrow);
      expect(narrow.length, q).toBeGreaterThan(0);
    }
  });

  it("never matches a removed bill, however many other bills match (Codex finding 5)", async () => {
    const c = await admin();
    try {
      await c.query("update core.bills set title = title || ' quokkaword', removed_at = now() where id = $1", [b.bills[1]!.id]);
      for (const searchFew of [undefined, 0]) {
        const page = await allFloorVotePage(web, { from: FROM, to: TO, q: "quokkaword", limit: 100, searchFew });
        expect(page.rows, String(searchFew)).toEqual([]);
      }
    } finally {
      await c.query("update core.bills set removed_at = null where id = $1", [b.bills[1]!.id]);
      await c.end();
    }
  });
});

describe("how the page is read (K-1047, decision 0914)", () => {
  it("reads the list, a deep page and a common word from the one index in the list's order", async () => {
    // The plan of the page's own statement. A small test table can cost less read whole and sorted,
    // so those are priced out as a full table prices them: what is left must give the order itself.
    const plans: string[] = [];
    const spy = {
      query: async (text: string, values?: unknown[]) => {
        if (/^with page as/.test(text)) {
          const { rows } = await web.query(`explain ${text}`, values);
          plans.push(rows.map((r) => (r as Record<string, string>)["QUERY PLAN"]).join("\n"));
        }
        return web.query(text, values);
      },
    } as unknown as Client;
    const off = ["enable_seqscan", "enable_bitmapscan", "enable_sort"];
    for (const x of off) await web.query(`set ${x} = off`);
    try {
      const first = await allFloorVotePage(spy, { limit: 5 });
      await allFloorVotePage(spy, { limit: 5, after: first.next });
      await allFloorVotePage(spy, { limit: 5, q: `passage ${t}`, searchFew: 0 });
    } finally {
      for (const x of off) await web.query(`reset ${x}`);
    }
    expect(plans).toHaveLength(3);
    for (const plan of plans) expect(plan).toContain("votes_floor_newest");
  });

  it("knows a search that ran out of time from any other failure", () => {
    expect(outOfTime(Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" }))).toBe(true);
    expect(outOfTime(Object.assign(new Error("canceling statement due to user request"), { code: "57014" }))).toBe(false);
    expect(outOfTime(new Error("connection refused"))).toBe(false);
    expect(outOfTime(null)).toBe(false);
  });
});

describe("the page", () => {
  const page = readFileSync(join(__dirname, "../app/(public)/votes/page.tsx"), "utf8");
  const all = readFileSync(join(__dirname, "../app/(public)/votes/AllFloorVotes.tsx"), "utf8");
  it("offers All legislatures first in the legislature menu, in the site's wording", () => {
    expect(ALL_FLOOR_VOTES).toBe("all");
    expect(page).toContain('legislatures={[{ value: ALL_FLOOR_VOTES, label: "All legislatures" }, ...data.states');
    expect(all).toContain('legislatures={[{ value: ALL_FLOOR_VOTES, label: "All legislatures" }, ...data.states');
    expect(page).toMatch(/=== ALL_FLOOR_VOTES\) return <AllFloorVotes/);
  });
  it("pages the list of every legislature by keyset, with no count", () => {
    expect(all).toMatch(/after: data\.next/);
    expect(all).not.toMatch(/count\(|total/);
  });
});
