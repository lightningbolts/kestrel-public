// K-429 (decision 0487): bill text search ranks at most CANDIDATES chunks and checks a phrase on at
// most PHRASE_CANDIDATES, the caps chosen so a cold search stays under a second. Against the local
// database: VERSIONS versions of BILLS bills, CHUNKS chunks each, dated a day apart, more chunks
// than either cap. Every chunk holds this file's two tagged words apart (never as a phrase). The
// versions outside the newest CANDIDATES chunks name the first word five times, so they would rank
// above the newest ones if the ranking ever read them. Core rows are written as the superuser (rule
// 2 keeps the normalizer the writer in production); reads run as kestrel_web in a transaction.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CANDIDATES,
  MAX_PAGE_SIZE,
  PARSE_SQL,
  PHRASE_CANDIDATES,
  WINDOWS,
  searchBillText,
  searchSql,
  textQuery,
} from "@/lib/data/textSearch";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const ALPHA = `alpha${t}`;
const BETA = `beta${t}`;
const jur = `ocd-jurisdiction/test:k429-${t}/government`;
const abbr = `kr${t}`;
const BILLS = 40;
const CHUNKS = 4;
// More chunks than either cap, by a margin.
const VERSIONS = Math.ceil((2 * Math.max(CANDIDATES, PHRASE_CANDIDATES)) / CHUNKS) + 10;
// The versions whose chunks are among the newest CANDIDATES: every one from FIRST_NEW on.
const FIRST_NEW = VERSIONS - Math.ceil(CANDIDATES / CHUNKS);
const billIds: string[] = [];
let web: Client;

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
      [jur, `Test ${abbr}`, abbr],
    );
    const s = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027-2028', '2027-2028', 'biennium', true, '2027-01-11') returning id`,
      [jur],
    );
    const sessionId = s.rows[0]!.id;
    const b = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       select $1, $2, 'HB', n, 'HB ' || n, 'K-429 test bill', 'introduced', '\\x00', now()
         from generate_series(1, $3) n order by n returning id`,
      [jur, sessionId, BILLS],
    );
    billIds.push(...b.rows.map((r) => r.id));
    // Version i of bill i % BILLS, dated 2027-02-01 plus i days.
    await c.query(
      `with v as (
         insert into core.bill_versions (bill_id, source_version_key, version_label, version_date, ordinal, url,
                                         text_sha256, text_object_key)
         select ($1::uuid[])[i % $8 + 1], 'v' || i, 'Version ' || i, date '2027-02-01' + i, i + 1,
                'https://example.test/' || $2 || '/' || i, sha256(convert_to($2 || i, 'UTF8')), 'text/test'
           from generate_series(0, $3 - 1) i
         returning id, bill_id, version_date, ordinal, text_sha256)
       insert into core.bill_text_search (version_id, chunk, bill_id, session_id, stage, version_date, ordinal, latest,
                                          text_sha256, chunker, char_start, char_end, doc)
       select v.id, n, v.bill_id, $4, 'introduced', v.version_date, v.ordinal, false, v.text_sha256, 1,
              n * 100, n * 100 + 99,
              to_tsvector('english', repeat($5 || ' ', case when v.ordinal - 1 < $9 then 5 else 1 end)
                                     || 'some words between ' || $6)
         from v, generate_series(0, $7 - 1) n`,
      [billIds, t, VERSIONS, sessionId, ALPHA, BETA, CHUNKS, BILLS, FIRST_NEW],
    );
    await c.query("analyze core.bill_text_search");
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.bills where jurisdiction_id = $1", [jur]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [jur]);
    await c.query("delete from core.jurisdictions where id = $1", [jur]);
    await c.query("delete from ingest.jobs where kind = 'index_text' and payload ->> 'bill_id' = any($1::text[])", [billIds]);
  } finally {
    await c.end();
  }
  await web?.end();
});

type Node = {
  Output?: string[];
  Filter?: string;
  "Join Filter"?: string;
  "Actual Rows": number;
  "Actual Loops": number;
  "Rows Removed by Filter"?: number;
  "Rows Removed by Join Filter"?: number;
  Plans?: Node[];
};

const nodes = (n: Node): Node[] => [n, ...(n.Plans ?? []).flatMap(nodes)];
const examined = (n: Node) =>
  (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0) + (n["Rows Removed by Join Filter"] ?? 0)) * n["Actual Loops"];

/** The plan searchBillText's statement runs for `q`, with the settings it makes. */
async function plan(q: string): Promise<Node[]> {
  await web.query("begin");
  try {
    await web.query("set local enable_seqscan = off");
    await web.query("set local cpu_tuple_cost = 1");
    const p = (await web.query(PARSE_SQL, [textQuery(q), [...WINDOWS], abbr, null])).rows[0] as {
      q: string;
      phrase: boolean;
      loose: string;
      sessions: string[] | null;
      since: (string | null)[];
    };
    const r = await web.query(`explain (analyze, verbose, format json) ${searchSql(p.phrase)}`, [
      p.loose,
      p.q,
      p.sessions,
      false,
      [],
      0,
      MAX_PAGE_SIZE,
      p.since,
    ]);
    return nodes((r.rows[0]["QUERY PLAN"] as { Plan: Node }[])[0]!.Plan);
  } finally {
    await web.query("commit");
  }
}

describe("the caps", () => {
  it("are the values decision 0487 measured, and leave room for a full page", () => {
    expect(CANDIDATES).toBe(100);
    expect(PHRASE_CANDIDATES).toBe(100);
    expect(WINDOWS[0]).toBe(2 * CANDIDATES);
    expect(CANDIDATES).toBeGreaterThanOrEqual(MAX_PAGE_SIZE);
    expect(VERSIONS * CHUNKS).toBeGreaterThan(PHRASE_CANDIDATES);
  });

  it("rank at most CANDIDATES chunks and check a phrase on at most PHRASE_CANDIDATES", async () => {
    for (const q of [ALPHA, `${ALPHA} ${BETA}`, `"${ALPHA} ${BETA}"`]) {
      const p = await plan(q);
      const rank = p.filter((n) => JSON.stringify(n.Output ?? []).includes("ts_rank_cd"));
      expect(rank.length).toBeGreaterThan(0);
      // The node that computes the rank, and every node under it that reads a row for it.
      for (const n of rank) expect(examined(n)).toBeLessThanOrEqual(CANDIDATES);
      expect(Math.max(...rank.map(examined))).toBe(q.startsWith('"') ? 0 : CANDIDATES);
      const checks = p.filter(
        (n) =>
          JSON.stringify(n.Output ?? []).includes("<->") || `${n.Filter ?? ""}${n["Join Filter"] ?? ""}`.includes("<->"),
      );
      if (q.startsWith('"')) {
        // The phrase is never present, so every loose candidate is checked: exactly the cap.
        expect(checks.length).toBeGreaterThan(0);
        for (const n of checks) expect(examined(n)).toBeLessThanOrEqual(PHRASE_CANDIDATES);
        expect(Math.max(...checks.map(examined))).toBe(PHRASE_CANDIDATES);
      } else {
        expect(checks).toEqual([]);
      }
    }
  });
});

describe("a search with more matches than the cap", () => {
  it("ranks the newest CANDIDATES chunks, fills the first page and says there are more", async () => {
    await web.query("begin");
    const r = await searchBillText(
      { client: web },
      { q: ALPHA, abbr, versions: "all", pageSize: MAX_PAGE_SIZE },
    ).finally(() => web.query("commit"));
    // The newest CANDIDATES chunks are every chunk of versions FIRST_NEW on; their bills.
    const newest = Array.from({ length: VERSIONS - FIRST_NEW }, (_, k) => FIRST_NEW + k);
    const bills = new Set(newest.map((i) => i % BILLS));
    expect(r.more).toBe(true);
    expect(r.total).toBe(bills.size);
    expect(r.hits).toHaveLength(MAX_PAGE_SIZE);
    // The older versions rank higher (five matches), so a hit from one means the cap was passed.
    for (const h of r.hits) expect(Number(h.versionLabel.split(" ")[1])).toBeGreaterThanOrEqual(FIRST_NEW);
    // Each bill's best chunk is its newest version's first (equal rank, newest first).
    const newestOf = new Map<number, number>();
    for (const i of newest) newestOf.set(i % BILLS, i);
    const want = [...newestOf.values()].map((i) => `Version ${i}`).sort();
    const all: string[] = [];
    for (let page = 1; ; page++) {
      await web.query("begin");
      const p = await searchBillText(
        { client: web },
        { q: ALPHA, abbr, versions: "all", pageSize: MAX_PAGE_SIZE, page },
      ).finally(() => web.query("commit"));
      if (p.hits.length === 0) break;
      expect(p.more).toBe(true);
      all.push(...p.hits.map((h) => h.versionLabel));
    }
    expect(all.sort()).toEqual(want);
  });
});
