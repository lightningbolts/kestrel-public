// K-424 (decision 0482): bill text search reads a window of the newest chunks first and checks a
// phrase on its capped candidates only. Against the local database: 40 versions of 3 bills, each
// version 60 chunks (2,400 rows), dated a day apart; every chunk holds this file's two tagged
// words apart, and one chunk of every fifth version holds them as a phrase. Core rows are written
// as the superuser (rule 2 keeps the normalizer the writer in production); reads run as
// kestrel_web in a transaction, as readPublic gives them.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CANDIDATES,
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
const jur = `ocd-jurisdiction/test:k424-${t}/government`;
const abbr = `kq${t}`;
const VERSIONS = 40;
const CHUNKS = 60;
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
    for (let b = 0; b < 3; b++) {
      const r = await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
         values ($1, $2, 'HB', $3, $4, 'K-424 test bill', 'introduced', '\\x00', now()) returning id`,
        [jur, sessionId, b + 1, `HB ${b + 1}`],
      );
      billIds.push(r.rows[0]!.id);
    }
    // Version i of bill i % 3, dated 2027-02-01 plus i days; each the latest of nothing but the last
    // three, so the "all versions" and "latest" reads differ.
    await c.query(
      `with v as (
         insert into core.bill_versions (bill_id, source_version_key, version_label, version_date, ordinal, url,
                                         text_sha256, text_object_key)
         select ($1::uuid[])[i % 3 + 1], 'v' || i, 'Version ' || i, date '2027-02-01' + i, i + 1,
                'https://example.test/' || $2 || '/' || i, sha256(convert_to($2 || i, 'UTF8')), 'text/test'
           from generate_series(0, $3 - 1) i
         returning id, bill_id, version_date, ordinal, text_sha256)
       insert into core.bill_text_search (version_id, chunk, bill_id, session_id, stage, version_date, ordinal, latest,
                                          text_sha256, chunker, char_start, char_end, doc)
       select v.id, n, v.bill_id, $4, 'introduced', v.version_date, v.ordinal, v.ordinal > $3 - 3, v.text_sha256, 1,
              n * 100, n * 100 + 99,
              to_tsvector('english', case when n = 7 and v.ordinal % 5 = 0
                                          then $5 || ' ' || $6 || ' and the rest'
                                          else $5 || ' some words between ' || $6 end)
         from v, generate_series(0, $7 - 1) n`,
      [billIds, t, VERSIONS, sessionId, ALPHA, BETA, CHUNKS],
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

/** The statement's parameters, with the first dates of windows of `windows` chunks. */
async function params(q: string, latest = false, windows: readonly number[] = WINDOWS) {
  const p = (await web.query(PARSE_SQL, [textQuery(q), windows, abbr, null])).rows[0] as {
    q: string;
    phrase: boolean;
    loose: string;
    sessions: string[] | null;
    since: (string | null)[];
  };
  return { phrase: p.phrase, values: [p.loose, p.q, p.sessions, latest, [], 0, 25, p.since] };
}

type Node = {
  "Node Type": string;
  Filter?: string;
  "Join Filter"?: string;
  "Index Cond"?: string;
  "Recheck Cond"?: string;
  Output?: string[];
  "Actual Rows": number;
  "Actual Loops": number;
  "Rows Removed by Filter"?: number;
  "Rows Removed by Join Filter"?: number;
  Plans?: Node[];
};

function nodes(n: Node): Node[] {
  return [n, ...(n.Plans ?? []).flatMap(nodes)];
}

async function explain(sql: string, values: unknown[]): Promise<Node[]> {
  await web.query("begin");
  try {
    await web.query("set local enable_seqscan = off");
    await web.query("set local cpu_tuple_cost = 1");
    const r = await web.query(`explain (analyze, verbose, format json) ${sql}`, values);
    return nodes((r.rows[0]["QUERY PLAN"] as { Plan: Node }[])[0]!.Plan);
  } finally {
    await web.query("commit");
  }
}

async function rows(sql: string, values: unknown[]) {
  await web.query("begin");
  try {
    await web.query("set local enable_seqscan = off");
    await web.query("set local cpu_tuple_cost = 1");
    return (await web.query(sql, values)).rows;
  } finally {
    await web.query("commit");
  }
}

describe("the phrase step", () => {
  it("checks the phrase on at most PHRASE_CANDIDATES chunks, never through the GIN index", async () => {
    // 2,400 chunks hold both words: more than the cap.
    expect(VERSIONS * CHUNKS).toBeGreaterThan(PHRASE_CANDIDATES);
    const { phrase, values } = await params(`"${ALPHA} ${BETA}"`);
    expect(phrase).toBe(true);
    const plan = await explain(searchSql(true), values);
    // The node that evaluates the phrase (<->) on a stored tsvector.
    const checks = plan.filter((n) => JSON.stringify(n.Output ?? []).includes("<->") || `${n.Filter ?? ""}${n["Join Filter"] ?? ""}`.includes("<->"));
    expect(checks.length).toBeGreaterThan(0);
    for (const n of checks) {
      const examined = (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0) + (n["Rows Removed by Join Filter"] ?? 0)) * n["Actual Loops"];
      expect(examined).toBeLessThanOrEqual(PHRASE_CANDIDATES);
    }
    // No index condition or recheck carries the phrase operator (<->).
    for (const n of plan) expect(`${n["Index Cond"] ?? ""}${n["Recheck Cond"] ?? ""}`).not.toContain("<->");
  });

  it("finds the phrase among the newest PHRASE_CANDIDATES chunks holding its words", async () => {
    await web.query("begin");
    const r = await searchBillText({ client: web }, { q: `"${ALPHA} ${BETA}"`, abbr, versions: "all" }).finally(() =>
      web.query("commit"),
    );
    // The newest PHRASE_CANDIDATES chunks run from version 39 down, chunks 0 to 59 each; the phrase
    // is chunk 7 of versions 4, 9, 14, ... 39, so a version counts when its chunk 7 is within the
    // cap. Each bill's best is its newest.
    const best = new Map<number, number>();
    for (let i = VERSIONS - 1; i >= 0; i--) {
      if (i % 5 === 4 && (VERSIONS - 1 - i) * CHUNKS + 8 <= PHRASE_CANDIDATES && !best.has(i % 3)) best.set(i % 3, i);
    }
    expect(best.size).toBeGreaterThan(0);
    expect(r.total).toBe(best.size);
    expect(r.more).toBe(false);
    expect(r.hits.map((h) => h.versionLabel).sort()).toEqual([...best.values()].map((i) => `Version ${i}`).sort());
  });
});

describe("the windows", () => {
  it("give the answer the whole index gives, above and below the cap", async () => {
    for (const [q, latest] of [
      [ALPHA, false],
      [`${ALPHA} ${BETA}`, false],
      [ALPHA, true],
      [`"${ALPHA} ${BETA}"`, false],
      [`"${ALPHA} ${BETA}"`, true],
    ] as const) {
      // One window holding nothing: the whole index answers.
      const { phrase, values } = await params(q, latest, [10_000_000]);
      const whole = await rows(searchSql(phrase, 1), values);
      expect(whole.length).toBeGreaterThan(0);
      // Windows small enough that the first falls short of the cap and a later one holds it, one
      // too small, one larger than the table, and production's.
      for (const windows of [[CANDIDATES / 2, CANDIDATES * 2, CANDIDATES * 8], [10], [5_000], WINDOWS]) {
        const w = await params(q, latest, windows);
        expect(await rows(searchSql(phrase, windows.length), w.values)).toEqual(whole);
      }
    }
  });

  it("read only the window's chunks when the window holds the cap", async () => {
    // The newest 1,250 chunks hold CANDIDATES matches, so the heap reads those (and the rest of
    // the window's first day), not all 2,400 matching chunks.
    const { values } = await params(ALPHA, false, [CANDIDATES + 250]);
    const plan = await explain(searchSql(false, 1), values);
    const heap = plan.filter(
      (n) => n["Node Type"] === "Bitmap Heap Scan" && `${n["Recheck Cond"] ?? ""}${n.Filter ?? ""}`.includes("@@"),
    );
    const read = heap.map((n) => (n["Actual Rows"] + (n["Rows Removed by Filter"] ?? 0)) * n["Actual Loops"]);
    expect(read.length).toBeGreaterThan(0);
    expect(read.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(CANDIDATES + 250 + CHUNKS);
  });
});
