// K-988 (decision 0879): the law tree returns the same first rows as reading the whole code, and
// reads only a bounded share of it.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { statuteSubtree, type StatuteNode } from "@/lib/data/statutes";
import { admin } from "./fixtures";

const J = "ocd-jurisdiction/country:us/state:kg/government";
const code = { abbr: "kg", jurisdictionId: J, name: "Test Code" } as unknown as Parameters<typeof statuteSubtree>[1];
const node = (cite: string) => ({ cite, level: "title" }) as unknown as StatuteNode;

/** The first `limit` rows the slow way: every part of both levels, then the sort. */
const WHOLE = `
  with recursive sub as (
    select n.id, n.cite, n.sort_key, 0 as distance from core.statute_nodes n
     where n.jurisdiction_id = $1 and n.parent_cite is not distinct from $2 and n.removed_at is null
    union all
    select c.id, c.cite, c.sort_key, s.distance + 1 from core.statute_nodes c
      join sub s on s.cite = c.parent_cite
     where c.jurisdiction_id = $1 and s.distance < $3 - 1 and c.removed_at is null)
  select cite, distance from sub order by sort_key, cite limit $4`;

describe("the law tree", () => {
  let c: Client;
  beforeAll(async () => {
    c = await admin();
    await c.query("begin");
    await c.query(
      "insert into core.jurisdictions (id, name, abbr, kind, timezone, legislature_name) values ($1, 'Zed', 'kg', 'state', 'UTC', 'Zed Legislature') on conflict do nothing",
      [J],
    );
    const add = (sql: string) =>
      c.query(
        `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, depth, removed_at)
         ${sql}`,
        [J],
      );
    // 60 chapters of 300 sections. Every seventh chapter's sections sort by themselves, out of the
    // tree's order, as in Maryland and Nevada. Some parts are removed, and some keys are shared.
    await add(`select $1, 'C' || t, 'chapter', null, lpad(t::text, 4, '0'), 'Chapter ' || t, 'x', 'x', 0,
                      case when t = 5 then now() end from generate_series(1, 60) t`);
    await add(`select $1, 'C' || t || '-' || s, 'section', 'C' || t,
                      case when t % 7 = 0 then lpad(((s * 37) % 61)::text, 4, '0') || '.' || t
                           else lpad(t::text, 4, '0') || '.' || lpad((s / 2)::text, 4, '0') end,
                      'Section ' || s, 'x', 'x', 1, case when s % 11 = 0 then now() end
                 from generate_series(1, 60) t, generate_series(1, 300) s`);
    await add(`select $1, 'C2-1' || '.' || s, 'section', 'C2-1', '0002.0000.' || lpad(s::text, 3, '0'), 'Part ' || s, 'x', 'x', 2, null
                 from generate_series(1, 20) s`);
    await c.query("analyze core.statute_nodes");
  });
  afterAll(async () => {
    await c.query("rollback");
    await c.end();
  });

  it.each([
    [null, 2, 700],
    [null, 2, 50],
    [null, 2, 30_000],
    [null, 1, 700],
    [null, 1, 10],
    [null, 3, 700],
    [null, 3, 30_000],
    ["C2", 2, 700],
    ["C2", 2, 40],
    ["C14", 2, 100],
    ["C2-1", 2, 700],
    ["C3-1", 2, 700],
  ] as const)("matches the whole read under %s, %i levels, %i rows", async (parent, levels, limit) => {
    const { rows: whole } = await c.query<{ cite: string; distance: number }>(WHOLE, [J, parent, levels, limit + 1]);
    const tree = await statuteSubtree(c, code, parent === null ? null : node(parent), levels, null, limit);
    expect(tree.rows.map((r) => [r.cite, r.distance])).toEqual(whole.slice(0, limit).map((r) => [r.cite, r.distance]));
    expect(tree.capped).toBe(whole.length > limit);
  });

  it("reads a bounded share of the sections", async () => {
    let asked: { text: string; values: unknown[] } | undefined;
    const spy = {
      query: (text: string, values: unknown[]) => {
        asked = { text, values };
        return c.query(text, values);
      },
    } as unknown as Parameters<typeof statuteSubtree>[0];
    await statuteSubtree(spy, code, null, 2, null, 700);
    // The test table is small enough to scan or merge whole; production reads it through its indexes.
    await c.query("set local enable_seqscan = off");
    await c.query("set local enable_mergejoin = off");
    await c.query("set local enable_hashjoin = off");
    const { rows } = await c.query(`explain (analyze, format json) ${asked!.text}`, asked!.values);
    let read = 0;
    const walk = (p: Record<string, unknown>) => {
      if (p["Relation Name"] === "statute_nodes") {
        read += (Number(p["Actual Rows"]) + Number(p["Rows Removed by Filter"] ?? 0)) * Number(p["Actual Loops"]);
      }
      for (const child of (p.Plans as Record<string, unknown>[] | undefined) ?? []) walk(child);
    };
    walk((rows[0] as { "QUERY PLAN": { Plan: Record<string, unknown> }[] })["QUERY PLAN"][0]!.Plan);
    // 18,060 parts stand under the code.
    expect(read).toBeLessThan(7_000);
  });
});
