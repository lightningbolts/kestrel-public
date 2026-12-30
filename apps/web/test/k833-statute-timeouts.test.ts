// K-833 (decision 0754): three statute and source-line reads that passed the web role's 2 s
// statement timeout in production. Each must give exactly what the SQL it replaced gave, so that SQL
// is frozen below and run on the same seed, and each must read through an index, not a pass over
// the table. Core and ingest rows are written as the superuser; reads go through kestrel_web.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { latestRead } from "@/lib/data/public";
import { LEGISLATURE_FEEDS } from "@/lib/sources";
import { CODES, statuteBills, statuteNode, statuteReferenceEdges, type Code } from "@/lib/data/statutes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: Code;
let other: string; // a second legislature, whose rows must never leak into the first one's reads

// The tree: a title whose chapters' sections are text-prefixed by the chapter cite ("P 1" prefixes
// "P 1.2" and "P 1 (a)"), plus a removed chapter and one whose cite has a LIKE wildcard.
const NODES: [cite: string, parent: string | null, removed?: boolean][] = [
  ["P", null],
  ["P 1", "P"],
  ["P 2", "P"],
  ["P 10", "P"], // "P 1" is a text prefix of "P 10", but not before a full stop or a space
  ["P 3", "P", true], // removed: no edge names it
  ["P 1.2", "P 1"],
  ["P 2.1", "P 2"],
];

// [from, to]. Each rolls up to the chapters that are its cite or prefix it before "." or " ".
const REFS: [string, string][] = [
  ["P 1.2", "P 2.1"],
  ["P 1 (a)", "P 2"],
  ["P 1", "P 2.1.4"],
  ["P 1.2", "P 10.5"],
  ["P 10", "P 1.2"],
  ["P 2.1", "P 2"], // within one chapter: no edge
  ["P 3.1", "P 1"], // from a removed chapter: no edge
  ["P 1.2", "Q 5"], // to no chapter: no edge
  ["P 11.1", "P 2"], // "P 11.1" is under no chapter ("P 1" is not a prefix before "." or " ")
  ["P 2 (b)", "P 10 (c)"],
];

const FILLER = 6000;

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  code = { ...CODES.wa!, abbr: `z${t}`, slugPrefix: "ZZ", jurisdictionId: j };
  other = `ocd-jurisdiction/test:k833o-${t}/government`;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Other Legislature')`,
    [other, `Other ${t}`, `o${t}`],
  );
  for (const [cite, parent, removed] of NODES) {
    for (const jur of [j, other]) {
      await c.query(
        `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, removed_at)
         values ($1, $2, $3, $4, $2, $2, 'https://x.test', 'https://x.test', $5)`,
        [jur, cite, parent ? (parent === "P" ? "chapter" : "section") : "title", parent, removed ? new Date() : null],
      );
    }
  }
  for (const [from, to] of REFS) {
    await c.query(
      `insert into core.statute_references (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)
       values ($1, $2, $3, $1, 'cites')`,
      [j, from, to],
    );
  }
  // The other legislature cites across the same chapters; none of it may count for the first.
  await c.query(
    `insert into core.statute_references (jurisdiction_id, from_cite, to_cite, to_jurisdiction_id, kind)
     values ($1, 'P 1.2', 'P 2.1', $1, 'cites'), ($1, 'P 10', 'P 2', $1, 'cites')`,
    [other],
  );
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7)`,
    [core.versionId],
  );
  // Links: the state's first links by cite have no ancestors, so the `filled` probe must read past
  // them to the filled filler, as it does in a state whose first titles hold unstored cites.
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
     select $1, 'A ' || g, 'amends', $2, $3, s.id, '{}'
       from generate_series(1, 5) g, lateral (select id from core.bill_version_sections where version_id = $3 limit 1) s`,
    [j, core.bills[0]!.id, core.versionId],
  );
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
     select $1, 'T 9 ' || g, 'amends', $2, $3, s.id, array['P']
       from generate_series(1, $4::int) g, lateral (select id from core.bill_version_sections where version_id = $3 limit 1) s`,
    [j, core.bills[0]!.id, core.versionId, FILLER],
  );
  await c.query("analyze core.statute_nodes");
  await c.query("analyze core.statute_bill_links");
  await c.query("analyze core.statute_references");
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from ingest.runs where jurisdiction_id = any($1::text[])", [[j, other]]);
  await c.query("delete from core.statute_references where jurisdiction_id = any($1::text[])", [[j, other]]);
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = any($1::text[])", [[j, other]]);
  await c.query("delete from core.jurisdictions where id = $1", [other]);
  await c.end();
  await web.end();
  await cleanup(t);
});

/** Every SQL text a call sends, captured from a client that runs nothing. */
async function captured(run: (client: Client) => Promise<unknown>): Promise<string[]> {
  const sent: string[] = [];
  const client = {
    query: async (text: string) => {
      sent.push(text);
      return { rows: [] };
    },
  } as unknown as Client;
  await run(client);
  return sent;
}

/** The plan of `sql` for these values as a generic plan: the one a pooled prepared read reuses. */
async function genericPlan(sql: string, values: unknown[], noSeqScan = false): Promise<string> {
  await c.query("begin");
  try {
    await c.query("set local plan_cache_mode = force_generic_plan");
    // A test's tables are small enough that a scan is cheapest; this asks whether an index serves.
    if (noSeqScan) await c.query("set local enable_seqscan = off");
    await c.query(`prepare k833_plan as ${sql}`);
    const params = values
      .map((v) => (v === null ? "null" : Array.isArray(v) ? c.escapeLiteral(`{${v.join(",")}}`) : c.escapeLiteral(String(v))))
      .join(", ");
    const { rows } = await c.query<{ "QUERY PLAN": string }>(`explain (costs off) execute k833_plan(${params})`);
    return rows.map((r) => r["QUERY PLAN"]).join("\n");
  } finally {
    await c.query("rollback");
    await c.query("deallocate all");
  }
}

// ---- The SQL before K-833, frozen. ----

const OLD_EDGES = `select cf.cite as "from", ct.cite as "to", count(*)::int as count
         from core.statute_references r
         join core.statute_nodes cf
           on cf.jurisdiction_id = r.jurisdiction_id
          and cf.parent_cite = $2
          and cf.removed_at is null
          and (r.from_cite = cf.cite or r.from_cite like cf.cite || '.%' or r.from_cite like cf.cite || ' %')
         join core.statute_nodes ct
           on ct.jurisdiction_id = r.jurisdiction_id
          and ct.parent_cite = $2
          and ct.removed_at is null
          and (r.to_cite = ct.cite or r.to_cite like ct.cite || '.%' or r.to_cite like ct.cite || ' %')
        where r.jurisdiction_id = $1 and cf.cite <> ct.cite
        group by cf.cite, ct.cite
        order by count desc, cf.cite, ct.cite
        limit $3`;

const OLD_LATEST_READ = `select adapter, finished_at as "asOf" from ingest.runs
      where jurisdiction_id = $1 and kind = 'live' and status in ('succeeded', 'partial')
        and adapter = any($2::text[]) and finished_at is not null
        and ($3::timestamptz is null or finished_at <= $3)
      order by finished_at desc limit 1`;

describe("statuteReferenceEdges", () => {
  it("rolls references up to the same edges as before, for every parent and limit", async () => {
    let compared = 0;
    for (const parent of ["P", "P 1", "P 2", "P 3", "Q"]) {
      const node = (await statuteNode(web, code, parent))?.at(-1);
      if (!node) continue;
      for (const limit of [500, 2, 1]) {
        const want = (await web.query(OLD_EDGES, [code.jurisdictionId, parent, limit])).rows;
        expect({ parent, limit, edges: await statuteReferenceEdges(web, code, node, limit) }).toEqual({ parent, limit, edges: want });
        compared++;
      }
    }
    expect(compared).toBeGreaterThanOrEqual(9);
    // The seed reaches every rule: dotted and spaced descendants, a prefix that is not one before
    // "." or " ", a removed chapter, a reference within one chapter, and the other legislature.
    const node = (await statuteNode(web, code, "P"))!.at(-1)!;
    expect(await statuteReferenceEdges(web, code, node)).toEqual([
      { from: "P 1", to: "P 2", count: 3 },
      { from: "P 1", to: "P 10", count: 1 },
      { from: "P 10", to: "P 1", count: 1 },
      { from: "P 2", to: "P 10", count: 1 },
    ]);
  });

  it("finds each cite's chapter with no join to the chapters for the planner to misjudge", async () => {
    const node = (await statuteNode(web, code, "P"))!.at(-1)!;
    const [sql] = await captured((client) => statuteReferenceEdges(client, code, node));
    expect(sql).not.toMatch(/like/i);
    expect(sql).toMatch(/jsonb_object_agg/);
    // The children are read once, into the key set, and joined to nothing.
    const plan = await genericPlan(sql!, [code.jurisdictionId, "P", 500]);
    expect(plan.match(/ on statute_nodes(?=[\s)]|$)/g)).toHaveLength(1);
    expect(plan).toMatch(/jsonb_object_agg\(statute_nodes\.cite, true\)\) \?/);
  });
});

describe("statuteBills' filled probe", () => {
  it("stops at the state's first link with ancestors instead of scanning the table", async () => {
    const node = (await statuteNode(web, code, "P"))!.at(-1)!;
    const sent = await captured((client) => statuteBills(client, code, node));
    const walking = sent.filter((sql) => /with recursive subtree/.test(sql));
    expect(walking.length).toBeGreaterThan(0);
    for (const sql of walking) {
      expect(sql).not.toMatch(/not \(exists \(\s*select from core\.statute_bill_links f/);
      // The count sends four values; the list adds the cursor's slot, $5.
      const values = /\$5/.test(sql) ? [code.jurisdictionId, "P", null, null, null] : [code.jurisdictionId, "P", null, null];
      const plan = await genericPlan(sql, values);
      expect(plan).toMatch(/Limit\n\s+->  Index Scan using statute_bill_links_cite on statute_bill_links f\n/);
      expect(plan).not.toMatch(/Seq Scan on statute_bill_links f\n/);
    }
  });

  it("reads a filled code's part without the walk, with its bills", async () => {
    const node = (await statuteNode(web, code, "P"))!.at(-1)!;
    const got = await statuteBills(web, code, node);
    expect(got.total).toBe(1);
    expect(got.rows.map((r) => r.billId)).toEqual([core.bills[0]!.id]);
  });
});

describe("latestRead", () => {
  beforeAll(async () => {
    const j = core.jurisdictionId;
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version) values
       ('wa-wslws', $1, 'live', 'succeeded', '2026-12-01 10:00Z', '2026-12-01 10:05Z', 'test'),
       ('openstates', $1, 'live', 'partial', '2026-12-02 10:00Z', '2026-12-02 10:30Z', 'test'),
       ('wa-wslws', $1, 'live', 'failed', '2026-12-03 10:00Z', '2026-12-03 10:01Z', 'test'),
       ('wa-wslws', $1, 'backfill', 'succeeded', '2026-12-04 10:00Z', '2026-12-04 10:10Z', 'test'),
       ('wa-wslws', $1, 'live', 'running', '2026-12-05 10:00Z', null, 'test'),
       ('wa-governor-eo', $1, 'live', 'succeeded', '2026-12-06 10:00Z', '2026-12-06 10:01Z', 'test'),
       ('wa-wslws', $2, 'live', 'succeeded', '2026-12-07 10:00Z', '2026-12-07 10:01Z', 'test')`,
      [j, other],
    );
    // No analyze here: ingest.runs is shared by every test file, and a few rows' statistics would
    // change other files' plans (k720). The plan check below turns sequential scans off instead.
  });

  it("gives the same read as before, with and without a cutoff", async () => {
    const empty = `ocd-jurisdiction/test:k833none-${t}/government`;
    for (const jur of [core.jurisdictionId, other, empty]) {
      for (const before of [null, new Date("2026-12-02 10:29Z"), new Date("2026-12-01 10:04Z"), new Date("2026-12-09Z")]) {
        const want = (await web.query(OLD_LATEST_READ, [jur, LEGISLATURE_FEEDS, before])).rows[0] ?? null;
        expect({ jur, before, got: await latestRead(web, jur, { before }) }).toEqual({ jur, before, got: want });
      }
    }
    expect(await latestRead(web, core.jurisdictionId)).toEqual({
      adapter: "openstates",
      asOf: new Date("2026-12-02 10:30Z"),
    });
  });

  it("reads one runs_live_read entry per feed, never a walk of every run", async () => {
    const [sql] = await captured((client) => latestRead(client, core.jurisdictionId));
    const plan = await genericPlan(sql!, [core.jurisdictionId, LEGISLATURE_FEEDS, null], true);
    expect(plan).toMatch(/runs_live_read/);
    expect(plan).not.toMatch(/runs_finished/);
    expect(plan).not.toMatch(/Seq Scan on runs/);
  });
});
