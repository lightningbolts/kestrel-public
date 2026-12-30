// K-713 (decision 0693): a statute section page costs a few index lookups. resolveCite finds a
// state's slug through an index on the cite's last word, and statuteBills for a node with no live
// child (or a removed one) reads its links by cite without walking the tree. Every result must stay
// exactly what it was, so the SQL these replaced is frozen below and run on the same seed. Core rows
// are written as the superuser, standing in for the normalizer; reads go through kestrel_web.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { billAfter } from "@/lib/paging";
import {
  CODES,
  resolveCite,
  statuteBills,
  statuteNode,
  type Code,
  type StatuteBill,
  type StatuteNode,
} from "@/lib/data/statutes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: Code;
let sessionA: string;
let sessionB: string;
const billIds: string[] = [];

// The tree. Its cites have spaces, as most states' and the U.S. Code's do, plus dotted and
// LIKE-wildcard cases. `removed` marks a node the source stopped listing.
const NODES: [cite: string, level: string, parent: string | null, removed?: boolean][] = [
  ["101", "title", null], // a cite that is its own tail: resolveCite puts it first
  ["T 1", "title", null],
  ["T 1 ch. 2", "chapter", "T 1"],
  ["T 1 101", "section", "T 1 ch. 2"], // a leaf
  ["T 1 102", "section", "T 1 ch. 2", true], // a removed leaf
  ["T 1 103", "section", "T 1 ch. 2"], // a section with a live child: not a leaf
  ["T 1 103 (a)", "section", "T 1 103"],
  ["T 1 104", "section", "T 1 ch. 2"], // its only child is removed: a leaf
  ["T 1 104.1", "section", "T 1 104", true],
  ["T 1 ch. 3", "chapter", "T 1", true], // removed, with a live child: the walk never starts
  ["T 1 301", "section", "T 1 ch. 3"],
  ["T 1 ch. 4", "chapter", "T 1"], // a chapter with no children
  ["T 1 A_B", "section", "T 1 ch. 2"], // LIKE wildcards in the cite
  ["T 1 A%", "section", "T 1 ch. 2"],
  ["T 2", "title", null],
  ["T 2 101", "section", "T 2"], // the same tail as "T 1 101", one character shorter cite
  ["U 101", "section", "T 2"],
];

// Links: [cite, kind, bill index]. Bills 0-2 are in session A, 3 in session B, 4 is removed.
const LINKS: [string, string, number][] = [
  ["T 1 101", "amends", 0],
  ["T 1 101", "amends", 3],
  ["T 1 101", "amends", 4],
  ["T 1 101.5", "amends", 1], // under a dotted prefix, not stored
  ["T 1 101 (b)", "amends", 2], // under a spaced prefix, not stored
  ["T 1 1010", "amends", 1], // not under "T 1 101"
  ["T 1 102", "repeals", 0],
  ["T 1 103 (a)", "amends", 1],
  ["T 1 103", "amends", 3],
  ["T 1 104.1", "amends", 2],
  ["T 1 301", "amends", 0],
  ["T 1 ch. 3", "adds", 3],
  ["T 1 AxB.5", "amends", 1], // LIKE "T 1 A_B.%" matches it
  ["T 1 A_B", "amends", 2],
  ["T 1 A%.x", "amends", 0],
  ["T 1 A%zz", "amends", 3], // LIKE "T 1 A% %" does not match it; "T 1 A%.%" does not either
  ["T 1 ch. 4", "adds", 0],
  ["T 2 101", "amends", 1],
];

// Filler, so the planner sees a state's worth of rows and picks the plan it would in production.
const FILLER = 6000;

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  code = { ...CODES.wa!, abbr: `z${t}`, slugPrefix: "ZZ", jurisdictionId: j };
  sessionA = (await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [j]))
    .rows[0]!.id;
  sessionB = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
      [j],
    )
  ).rows[0]!.id;
  billIds.push(...core.bills.map((b) => b.id));
  for (const [n, session, removed] of [
    [4, sessionB, false],
    [5, sessionA, true],
  ] as const) {
    const r = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at, removed_at)
       values ($1, $2, $3, 'HB', $4, $5, 'More', 'introduced', '2025-01-14', $6, '\\x00', now(), $7) returning id`,
      [j, session, core.lower, n, `HB ${n}`, `2025-0${n}-01`, removed ? new Date() : null],
    );
    billIds.push(r.rows[0]!.id);
  }
  // Two bills share a last action date, so the cursor's tie-break is exercised.
  await c.query("update core.bills set last_action_on = '2027-03-01' where id = any($1::uuid[])", [
    [billIds[1], billIds[2]],
  ]);
  // One version per bill (bill 0 has the fixture's), two sections each.
  const versions: string[] = [core.versionId];
  for (const id of billIds.slice(1)) {
    const v = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v1', 'Original', 1, 'https://example.test/v.pdf') returning id`,
      [id],
    );
    versions.push(v.rows[0]!.id);
  }
  const sections: string[][] = [];
  for (const v of versions) {
    const s = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end) values
       ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7), ($1, 2, 'Sec. 2.', 'amend', 'Sec. 2.', 7, 14) returning id`,
      [v],
    );
    sections.push(s.rows.map((r) => r.id));
  }
  for (const [cite, level, parent, removed] of NODES) {
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, removed_at)
       values ($1, $2, $3, $4, $2, $2, 'https://x.test', 'https://x.test', $5)`,
      [j, cite, level, parent, removed ? new Date() : null],
    );
  }
  for (const [i, [cite, kind, bill]] of LINKS.entries()) {
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, $2, $3, $4, $5, $6)`,
      [j, cite, kind, billIds[bill], versions[bill], sections[bill]![i % 2]],
    );
  }
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     select $1, 'T 9 ' || g, 'section', 'T 2', 'T 9 ' || g, null, 'https://x.test', 'https://x.test'
       from generate_series(1, $2::int) g`,
    [j, FILLER],
  );
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
     select $1, 'T 9 ' || g, 'amends', $2, $3, $4 from generate_series(1, $5::int) g`,
    [j, billIds[0], versions[0], sections[0]![0], FILLER],
  );
  await c.query("analyze core.statute_nodes");
  await c.query("analyze core.statute_bill_links");
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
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
async function genericPlan(sql: string, values: unknown[]): Promise<string> {
  await c.query("begin");
  try {
    await c.query("set local plan_cache_mode = force_generic_plan");
    await c.query(`prepare k713_plan as ${sql}`);
    // EXPLAIN EXECUTE takes no bind parameters, so the values go in as quoted literals.
    const params = values.map((v) => (v === null ? "null" : c.escapeLiteral(String(v)))).join(", ");
    const { rows } = await c.query<{ "QUERY PLAN": string }>(`explain (costs off) execute k713_plan(${params})`);
    return rows.map((r) => r["QUERY PLAN"]).join("\n");
  } finally {
    await c.query("rollback");
    await c.query("deallocate all");
  }
}

async function nodeOf(cite: string): Promise<StatuteNode> {
  return (await statuteNode(web, code, cite))!.at(-1)!;
}

// ---- The SQL before K-713, frozen. ----

const OLD_RESOLVE = `select cite from core.statute_nodes
      where jurisdiction_id = $1 and removed_at is null
        and (cite = $2 or right(cite, length($2) + 1) = ' ' || $2)
      order by (cite = $2) desc, length(cite), cite
      limit 1`;

const BILL_PATH_SQL = `'/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number`;
const KIND_ORDER = ["amends", "repeals", "recodifies", "adds"];

async function oldStatuteBills(
  client: Client,
  cite: string,
  limit: number,
  sessionId: string | null,
  after: string | null,
  excludeSessionId: string | null,
): Promise<{ rows: StatuteBill[]; total: number }> {
  const params = [code.jurisdictionId, cite, sessionId, excludeSessionId, after];
  const subtree = `with recursive subtree as (
      select n.cite from core.statute_nodes n
       where n.jurisdiction_id = $1 and n.cite = $2 and n.removed_at is null
      union all
      select c.cite from core.statute_nodes c
        join subtree on c.parent_cite = subtree.cite
       where c.jurisdiction_id = $1 and c.removed_at is null)`;
  const under = `($2::text is null or l.cite = $2 or l.cite like $2 || '.%' or l.cite like $2 || ' %'
                 or l.cite in (select cite from subtree))`;
  const matched = `select l.* from core.statute_bill_links l
                    where l.jurisdiction_id = $1 and ${under}`;
  const limitSql = Math.max(1, Math.min(limit, 500));
  const countSql = `${subtree}
       select count(distinct m.bill_id)::int as n
         from (${matched}) m
         join core.bills b on b.id = m.bill_id and b.removed_at is null
        where ($3::uuid is null or b.session_id = $3)
          and ($4::uuid is null or b.session_id <> $4)`;
  const pickedSql = `${subtree},
       m as (${matched}),
       picked as (
         select b.id from core.bills b
          where b.removed_at is null and ($3::uuid is null or b.session_id = $3)
            and ($4::uuid is null or b.session_id <> $4)
            and exists (select from m where m.bill_id = b.id)
            and ($5::uuid is null or ${billAfter("b", 5, "latest")})
          order by b.last_action_on desc nulls last, b.identifier, b.id
          limit ${limitSql})`;
  const counted = await client.query<{ n: number }>(countSql, params.slice(0, 4));
  const listed = await client.query<StatuteBill & { kinds: string[] | null; cites: string[] | null }>(
    `${pickedSql}
       select b.id as "billId", b.identifier, b.title, s.identifier as session, ${BILL_PATH_SQL} as path,
              array_agg(distinct m.kind) as kinds,
              array_agg(distinct m.cite) as cites,
              (array_agg(v.version_label order by v.ordinal desc, x.ordinal))[1] as "versionLabel",
              (array_agg(x.heading order by v.ordinal desc, x.ordinal))[1] as heading,
              (array_agg(v.id::text order by v.ordinal desc, x.ordinal))[1] as "versionId",
              (array_agg(x.ordinal order by v.ordinal desc, x.ordinal))[1] as "sectionOrdinal",
              to_char(b.last_action_on, 'YYYY-MM-DD') as "lastActionOn", b.stage
         from picked p
         join m on m.bill_id = p.id
         join core.bills b on b.id = p.id
         join core.sessions s on s.id = b.session_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.bill_versions v on v.id = m.version_id
         join core.bill_version_sections x on x.id = m.section_id
        group by b.id, s.identifier, j.abbr
        order by b.last_action_on desc nulls last, b.identifier, b.id`,
    params,
  );
  const rows = listed.rows.map((r) => ({
    ...r,
    kinds: [...(r.kinds ?? [])].sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b)),
    cites: r.cites ?? [],
  }));
  return { rows, total: counted.rows[0]?.n ?? 0 };
}

describe("resolveCite", () => {
  const TAILS = ["101", "ch. 2", "2", "1 101", "(a)", "103 (a)", "A_B", "A%", "102", "301", "zzz", "101 ", " 101", "T 1 101", "T 9 17"];

  it("gives the same cite as before for every tail", async () => {
    for (const tail of TAILS) {
      const old = await web.query<{ cite: string }>(OLD_RESOLVE, [code.jurisdictionId, tail]);
      const want = old.rows[0]?.cite ?? null;
      expect([tail, await resolveCite(web, code, `ZZ-${encodeURIComponent(tail)}`)]).toEqual([tail, want]);
    }
    // The exact cite first, then the shorter cite: "101", then "U 101", "T 1 101", "T 2 101".
    expect(await resolveCite(web, code, "ZZ-101")).toBe("101");
    // "T 1 102" is removed, so "102" never resolves to it (the filler "T 9 102" is live).
    expect(await resolveCite(web, code, "ZZ-102")).not.toBe("T 1 102");
  });

  it("finds the cite through the tail index, not a scan of the state's nodes", async () => {
    const [sql] = await captured((client) => resolveCite(client, code, "ZZ-101"));
    const plan = await genericPlan(sql!, [code.jurisdictionId, "101"]);
    expect(plan).toMatch(/Index (Only )?Scan using statute_nodes_cite_tail|Bitmap Index Scan on statute_nodes_cite_tail/);
    expect(plan).toMatch(/Index Cond: .*split_part/);
    expect(plan).not.toMatch(/Seq Scan on statute_nodes/);
  });
});

describe("statuteBills", () => {
  it("knows, with the node, whether it has a live child", async () => {
    const leaf = async (cite: string) => (await nodeOf(cite)).leaf;
    expect(await leaf("T 1 101")).toBe(true);
    expect(await leaf("T 1 102")).toBe(true);
    expect(await leaf("T 1 104")).toBe(true); // its only child is removed
    expect(await leaf("T 1 ch. 4")).toBe(true);
    expect(await leaf("T 1 103")).toBe(false);
    expect(await leaf("T 1 ch. 3")).toBe(false); // removed, but its child is live
    // The stored child_count is 0 on every node here (an unfilled code); it decides nothing.
    expect(await leaf("T 1 ch. 2")).toBe(false);
    expect(await leaf("T 1")).toBe(false);
    // Only the asked-for node carries the flag; its parents do not.
    const path = (await statuteNode(web, code, "T 1 101"))!;
    expect(path.slice(0, -1).map((n) => n.leaf ?? null)).toEqual([null, null]);
  });

  // Several hundred pairs of reads, one after another: a busy test machine needs more than 30 seconds.
  it("lists exactly the bills the old SQL did, for every node and every page option", async () => {
    const cites = NODES.map(([cite]) => cite);
    let compared = 0;
    for (const cite of cites) {
      const node = await nodeOf(cite);
      const all = await oldStatuteBills(web, cite, 200, null, null, null);
      const cursors: (string | null)[] = [null, ...all.rows.map((r) => r.billId)];
      for (const [limit, sessionId, exclude] of [
        [200, null, null],
        [200, sessionA, null],
        [200, sessionB, null],
        [200, null, sessionA],
        [1, null, null],
        [2, sessionA, null],
      ] as const) {
        for (const after of cursors) {
          const want = await oldStatuteBills(web, cite, limit, sessionId, after, exclude);
          const got = await statuteBills(web, code, node, limit, sessionId, after, exclude);
          expect({ cite, limit, sessionId, exclude, after, ...got }).toEqual({
            cite,
            limit,
            sessionId,
            exclude,
            after,
            ...want,
          });
          compared++;
        }
      }
    }
    expect(compared).toBeGreaterThan(100);
    // The seed reaches every rule: the stored leaf, the dotted and spaced prefixes, removed bills,
    // and LIKE's wildcards.
    const leaf = await oldStatuteBills(web, "T 1 101", 200, null, null, null);
    expect(leaf.rows.map((r) => r.identifier).sort()).toEqual(["HB 1", "HB 2", "HB 3", "HB 4"]);
    expect((await oldStatuteBills(web, "T 1 A_B", 200, null, null, null)).rows.map((r) => r.identifier).sort()).toEqual(["HB 2", "HB 3"]);
  }, 120_000);

  it("reads a leaf's links by cite with no recursive walk", async () => {
    const node = await nodeOf("T 1 101");
    const sent = await captured((client) => statuteBills(client, code, node, 200, sessionA));
    expect(sent).toHaveLength(2);
    const values = [code.jurisdictionId, "T 1 101", sessionA, null, null];
    for (const [i, sql] of sent.entries()) {
      expect(sql).not.toMatch(/recursive/i);
      const plan = await genericPlan(sql, i === 0 ? values.slice(0, 4) : values);
      expect(plan).not.toMatch(/Recursive Union|WorkTable Scan/);
      // The links come from index lookups on the cite, not a pass over the state's links.
      expect(plan).toMatch(/statute_bill_links_cite_prefix/);
      expect(plan).not.toMatch(/Seq Scan on statute_bill_links/);
    }
  });

  it("still walks the tree for a node with a live child", async () => {
    for (const cite of ["T 1 ch. 2", "T 1 103"]) {
      const sent = await captured(async (client) => statuteBills(client, code, await nodeOf(cite)));
      expect(sent.every((sql) => /with recursive subtree/.test(sql))).toBe(true);
    }
  });
});
