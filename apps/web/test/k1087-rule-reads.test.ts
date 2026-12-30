// K-1087: two reads the rules pages repeat for every visitor. The time a register was last read comes
// from the adapter's own runs, however many other runs finished since; and which comment period of a
// rulemaking is the operative one comes from one ordering of its filings, with the same answer as the
// rule each filing is judged by everywhere else. The rows live in this test's own transaction.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { commentOperativeSql, loadRuleFiling, readTimes } from "@/lib/data/rules";
import { admin } from "./fixtures";

const WA = "ocd-jurisdiction/country:us/state:wa/government";
type Plan = { "Index Name"?: string; "Actual Rows"?: number; "Rows Removed by Filter"?: number; Plans?: Plan[] };
const nodes = (p: Plan): Plan[] => [p, ...(p.Plans ?? []).flatMap(nodes)];
let c: Client;

beforeAll(async () => {
  c = await admin();
  await c.query("begin");
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
      ($1, 'state', 'Washington', 'wa', 'America/Los_Angeles', 'Washington State Legislature') on conflict do nothing`,
    [WA],
  );
}, 60_000);
afterAll(async () => {
  await c.query("rollback");
  await c.end();
});

/** Files one rulemaking and returns its filings' ids by document number. */
async function rulemaking(key: string, stage: string, filings: [string, string, string | null, string | null][]) {
  const rm = await c.query<{ id: string }>(
    "insert into core.rulemakings (jurisdiction_id, key, stage, filing_count) values ($1, $2, $3, $4) returning id",
    [WA, key, stage, filings.length],
  );
  const ids: Record<string, string> = {};
  for (const [doc, kind, filed, closes] of filings) {
    const f = await c.query<{ id: string }>(
      `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, rulemaking_id, title, filed_on,
                                      comments_close_on, source_url, source_key, content_hash)
       values ($1, $2, $3, $3, $4, $2, $5, $6, 'https://example.test/', $2, '\\x00') returning id`,
      [WA, doc, kind, rm.rows[0]!.id, filed, closes],
    );
    ids[doc] = f.rows[0]!.id;
  }
  return ids;
}

describe("the operative comment period of a rulemaking", () => {
  it.each([
    ["a later deadline replaces an earlier one", "proposed", ["k1087a-2"], [
      ["k1087a-1", "proposed", "2098-01-05", "2098-02-01"], ["k1087a-2", "supplemental", "2098-02-05", "2098-03-01"], ["k1087a-3", "final", "2098-04-01", null]]],
    ["a withdrawal closes it", "proposed", [], [
      ["k1087b-1", "proposed", "2098-01-05", "2098-02-01"], ["k1087b-2", "withdrawal", "2098-01-20", null]]],
    ["a withdrawal's own deadline does not open one", "proposed", [], [
      ["k1087c-1", "proposed", "2098-01-05", "2098-02-01"], ["k1087c-2", "withdrawal", "2098-01-20", "2098-02-10"]]],
    ["a withdrawn rulemaking has none", "withdrawn", [], [["k1087d-1", "proposed", "2098-01-05", "2098-02-01"]]],
    ["of two filed on one day, the later number", "proposed", ["k1087e-2"], [
      ["k1087e-2", "proposed", "2098-01-05", "2098-02-09"], ["k1087e-1", "proposed", "2098-01-05", "2098-02-01"]]],
    ["a filing with no date is the earliest", "proposed", ["k1087f-1"], [
      ["k1087f-1", "proposed", "2098-01-05", "2098-02-01"], ["k1087f-2", "proposed", null, "2098-03-01"]]],
  ] as [string, string, string[], [string, string, string | null, string | null][]][])("%s", async (_, stage, open, filings) => {
    const ids = await rulemaking(filings[0]![0].slice(0, 6), stage, filings);
    const data = await loadRuleFiling(c, Object.values(ids)[0]!);
    const shown = data!.stageFilings.filter((f) => f.commentsOperative).map((f) => f.documentNumber);
    expect(data!.stageFilings).toHaveLength(filings.length);
    expect(shown).toEqual(open);
    const each = await c.query<{ doc: string }>(
      `select f.document_number as doc from core.rule_filings f where f.id = any($1::uuid[]) and ${commentOperativeSql("f")}`,
      [Object.values(ids)],
    );
    expect(each.rows.map((r) => r.doc)).toEqual(open);
  });
});

describe("the time a register was last read", () => {
  it("reads the adapter's own runs, not every run finished since", async () => {
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version) values
        ('wa-wsr', $1, 'live', 'succeeded', '2098-01-01T11:00:00Z', 't'), ('wa-wsr', null, 'live', 'partial', '2098-01-01T12:00:00Z', 't'),
        ('wa-wsr', $1, 'live', 'failed', '2098-01-01T13:00:00Z', 't'), ('wa-wac', $1, 'live', 'succeeded', '2098-01-01T09:00:00Z', 't')`,
      [WA],
    );
    await c.query(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       select 'k1087-other-' || g % 5, case when g % 3 > 0 then $1 end, 'live', 'succeeded', timestamptz '2098-02-01' + g * interval '1 minute', 't'
         from generate_series(1, 20000) g`,
      [WA],
    );
    await c.query("analyze ingest.runs");
    let sql = "";
    let values: unknown[] = [];
    const seen = { query: (q: string, v: unknown[]) => ((sql = q), (values = v), c.query(q, v)) } as unknown as Client;
    const reads = await readTimes(seen, WA, "wa", null);
    expect(reads.filings).toMatchObject({ adapter: "wa-wsr", asOf: new Date("2098-01-01T12:00:00Z") });
    expect(reads.code).toMatchObject({ adapter: "wa-wac", asOf: new Date("2098-01-01T09:00:00Z") });
    const plan = await c.query(`explain (analyze, format json) ${sql}`, values);
    const all = nodes(plan.rows[0]["QUERY PLAN"][0].Plan);
    expect(all.map((n) => n["Index Name"])).not.toContain("runs_finished");
    expect(Math.max(...all.map((n) => n["Rows Removed by Filter"] ?? 0))).toBeLessThan(2000);
  });
});
