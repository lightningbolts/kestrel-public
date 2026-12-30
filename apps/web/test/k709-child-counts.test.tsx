// K-709 (decision 0690): the law pages read each node's stored child count instead of counting its
// children on every page open (rule 25). A code whose counts were never filled (every one 0) is
// still counted live, so its pages stay right until `statutes child-counts` runs. Core rows are
// written as the superuser, standing in for the normalizer; reads go through kestrel_web.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { StatuteChildren } from "@/components/Statutes";
import {
  CODES,
  statuteChildren,
  statuteChildrenBatch,
  statuteNode,
  type Code,
  type StatuteNode,
} from "@/lib/data/statutes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let filled: Core;
let unfilled: Core;
let c: Client;
let web: Client;
let filledCode: Code;
let unfilledCode: Code;
let sessionId: string;

/**
 * One title, two chapters (one with three live sections and one removed, one empty). In the
 * filled code the stored counts differ from the live ones on purpose (the title says 7, the
 * chapter 9), so a page that shows them read the column and counted nothing.
 */
async function seed(j: string, counts: { title: number; chapter: number }): Promise<void> {
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, child_count, removed_at) values
     ($1, 'RCW 49', 'title', null, '0049', 'LABOR REGULATIONS', 'https://x.test/49', 'https://x.test/49', $2, null),
     ($1, 'RCW 49.46', 'chapter', 'RCW 49', '0049.46', 'MINIMUM WAGE', 'https://x.test/49.46', 'https://x.test/49.46', $3, null),
     ($1, 'RCW 49.48', 'chapter', 'RCW 49', '0049.48', 'WAGES', 'https://x.test/49.48', 'https://x.test/49.48', 0, null),
     ($1, 'RCW 49.46.010', 'section', 'RCW 49.46', '0049.46.010', 'Definitions.', 'https://x.test/010', 'https://x.test/010', 0, null),
     ($1, 'RCW 49.46.020', 'section', 'RCW 49.46', '0049.46.020', 'Minimum hourly wage.', 'https://x.test/020', 'https://x.test/020', 0, null),
     ($1, 'RCW 49.46.030', 'section', 'RCW 49.46', '0049.46.030', 'Repealed.', 'https://x.test/030', 'https://x.test/030', 0, now()),
     ($1, 'RCW 49.46.040', 'section', 'RCW 49.46', '0049.46.040', 'Exemptions.', 'https://x.test/040', 'https://x.test/040', 0, null)`,
    [j, counts.title, counts.chapter],
  );
}

async function node(code: Code, cite: string): Promise<StatuteNode> {
  return (await statuteNode(web, code, cite))!.at(-1)!;
}

/** The SQL text `statuteChildren` sends, captured from a client that runs nothing. */
async function childrenSql(code: Code, parent: StatuteNode | null): Promise<string> {
  let sql = "";
  const capture = {
    query: async (text: string) => {
      sql = text;
      return { rows: [] };
    },
  } as unknown as Client;
  await statuteChildren(capture, code, parent, sessionId);
  return sql;
}

/** The plan of `sql` for these values, as a generic plan: the one a pooled prepared read reuses. */
async function genericPlan(sql: string, values: unknown[], analyze = false): Promise<string> {
  await c.query("begin");
  try {
    await c.query("set local plan_cache_mode = force_generic_plan");
    await c.query(`prepare k709_children as ${sql}`);
    // EXPLAIN EXECUTE takes no bind parameters, so the values go in as quoted literals.
    const params = values.map((v) => (v === null ? "null" : c.escapeLiteral(String(v)))).join(", ");
    const options = analyze ? "analyze, costs off, timing off, summary off" : "costs off";
    const { rows } = await c.query<{ "QUERY PLAN": string }>(
      `explain (${options}) execute k709_children(${params})`,
    );
    return rows.map((r) => r["QUERY PLAN"]).join("\n");
  } finally {
    await c.query("rollback");
    // A prepared statement outlives the rollback; drop it so the next plan can prepare again.
    await c.query("deallocate all");
  }
}

beforeAll(async () => {
  [filled, unfilled] = [await makeCore(`${t}a`), await makeCore(`${t}b`)];
  filledCode = { ...CODES.wa!, jurisdictionId: filled.jurisdictionId };
  unfilledCode = { ...CODES.wa!, jurisdictionId: unfilled.jurisdictionId };
  c = await admin();
  web = await webClient();
  await seed(filled.jurisdictionId, { title: 7, chapter: 9 });
  await seed(unfilled.jurisdictionId, { title: 0, chapter: 0 });
  const s = await c.query<{ id: string }>(
    "select id from core.sessions where jurisdiction_id = $1",
    [filled.jurisdictionId],
  );
  sessionId = s.rows[0]!.id;
});

afterAll(async () => {
  for (const core of [filled, unfilled]) {
    await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [core.jurisdictionId]);
  }
  await c.end();
  await web.end();
  await cleanup(`${t}a`);
  await cleanup(`${t}b`);
});

describe("stored child counts", () => {
  it("lists the stored count, and the page shows it", async () => {
    const titles = await statuteChildren(web, filledCode, null, sessionId);
    expect(titles.map((n) => [n.cite, n.children])).toEqual([["RCW 49", 7]]);
    const chapters = await statuteChildren(web, filledCode, await node(filledCode, "RCW 49"), sessionId);
    expect(chapters.map((n) => [n.cite, n.children])).toEqual([
      ["RCW 49.46", 9],
      ["RCW 49.48", 0],
    ]);
    const html = renderToStaticMarkup(
      <StatuteChildren abbr="wa" nodes={chapters} label="Chapters of Title 49" />,
    );
    expect(html).toMatch(/data-label="Sections" class="num">9</);
    // The all-session path and Expand all read the same column.
    expect((await statuteChildren(web, filledCode, null)).map((n) => n.children)).toEqual([7]);
    const batch = await statuteChildrenBatch(web, filledCode, ["RCW 49"], sessionId);
    expect(batch.map((n) => [n.cite, n.children])).toEqual([
      ["RCW 49.46", 9],
      ["RCW 49.48", 0],
    ]);
  });

  it("counts live for a code whose counts were never filled, leaving out removed children", async () => {
    const titles = await statuteChildren(web, unfilledCode, null, sessionId);
    expect(titles.map((n) => [n.cite, n.children])).toEqual([["RCW 49", 2]]);
    const chapters = await statuteChildren(web, unfilledCode, await node(unfilledCode, "RCW 49"), sessionId);
    expect(chapters.map((n) => [n.cite, n.children])).toEqual([
      ["RCW 49.46", 3],
      ["RCW 49.48", 0],
    ]);
    expect((await statuteChildren(web, unfilledCode, null)).map((n) => n.children)).toEqual([2]);
    const batch = await statuteChildrenBatch(web, unfilledCode, ["RCW 49"], sessionId);
    expect(batch.map((n) => n.children)).toEqual([3, 0]);
  });

  it("plans no subquery per row, and never runs the live count for a filled code", async () => {
    const parent = await node(filledCode, "RCW 49");
    const sql = await childrenSql(filledCode, parent);
    const values = [filled.jurisdictionId, "RCW 49", sessionId];
    const plan = await genericPlan(sql, values);
    expect(plan).not.toMatch(/SubPlan/);
    // The fill check is one InitPlan for the whole query, not one per listed node.
    expect(plan).toMatch(/InitPlan/);
    const ran = await genericPlan(sql, values, true);
    expect(ran).not.toMatch(/SubPlan/);
    // The live count sits under a one-time filter that is false for a filled code.
    expect(ran).toMatch(/One-Time Filter: \(?NOT /);
    expect(ran).toMatch(/never executed/);
  });
});
