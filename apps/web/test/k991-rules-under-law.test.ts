// K-991 (decision 0880): the rules and filings under a law, matched by a byte range on an index,
// are the ones `like 'X.%'` found.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { loadStatuteRules } from "@/lib/data/rules";
import { admin } from "./fixtures";

const J = "ocd-jurisdiction/country:us/state:kj/government";
const CITES = ["RCW 49", "RCW 49.46", "RCW 49.46.020", "RCW 49.460", "RCW 49.460.010", "RCW 490.01", "RCW 49A.10", "RCW 49-1", "RCW 49/2", "RCW 5.1"];

type PlanNode = { "Index Name"?: string; "Index Cond"?: string; Plans?: PlanNode[] };

describe("the rules under a law", () => {
  let c: Client;
  beforeAll(async () => {
    c = await admin();
    await c.query("begin");
    await c.query(
      `insert into core.jurisdictions (id, name, abbr, kind, timezone, legislature_name)
       values ($1, 'Zed', 'kj', 'state', 'UTC', 'Zed Legislature') on conflict do nothing`,
      [J],
    );
    const { rows } = await c.query<{ column_name: string; data_type: string }>(
      `select column_name, data_type from information_schema.columns
        where table_schema = 'core' and table_name = 'rule_codes' and is_nullable = 'NO' and column_default is null`,
    );
    const known: Record<string, unknown> = { code: "kjac", jurisdiction_id: J, name: "Zed Administrative Code", short: "KJAC" };
    const names = rows.map((r) => r.column_name);
    const values = rows.map(
      (r) => known[r.column_name] ?? (r.data_type === "text" ? "x" : r.data_type.startsWith("timestamp") ? "2026-01-01" : 0),
    );
    await c.query(
      `insert into core.rule_codes (${names.join(", ")}) values (${names.map((_, i) => `$${i + 1}`).join(", ")})`,
      values,
    );
    for (const [i, cite] of CITES.entries()) {
      await c.query(
        `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind)
         values ('kjac', $1, $2, $3, $4)`,
        [`KJAC ${i}`, J, cite, i % 2 ? "authority" : "cites"],
      );
    }
    // Enough other laws that reading them all is not the cheap plan.
    await c.query(
      `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind)
       select 'kjac', 'KJAC f' || n, $1, 'RCW ' || (100 + n % 800) || '.' || n, 'cites' from generate_series(1, 20000) n`,
      [J],
    );
    // One filing per law, named by its document number, and one that names many other laws.
    const addFiling = async (number: string) =>
      (
        await c.query<{ id: string }>(
          `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, source_url, source_key, content_hash)
           values ($1, $2, 'proposed', 'PROPOSED RULES', 'https://x.test', 'kj-k991:' || $2, '\\x00') returning id`,
          [J, number],
        )
      ).rows[0]!.id;
    for (const [i, cite] of CITES.entries()) {
      await c.query(
        `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind) values ($1, $2, $3, $4)`,
        [await addFiling(`filing ${i}`), J, cite, i % 2 ? "authority" : "implements"],
      );
    }
    await c.query(
      `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind)
       select $1, $2, 'RCW ' || (100 + n % 800) || '.' || n, 'implements' from generate_series(1, 20000) n`,
      [await addFiling("filing of many"), J],
    );
    await c.query("analyze core.rule_statute_refs");
    await c.query("analyze core.rule_filing_statutes");
  });
  afterAll(async () => {
    await c.query("rollback");
    await c.end();
  });

  it.each([
    ["RCW 49", true],
    ["RCW 49.46", true],
    ["RCW 49.46.020", false],
    ["RCW 150", true],
    ["RCW 7", true],
  ] as const)("finds what the old match found under %s", async (cite, structural) => {
    const { rows } = await c.query<{ cite: string }>(
      `select cite from core.rule_statute_refs
        where statute_jurisdiction_id = $1 and (statute_cite = $2 or ($3 and statute_cite like $2 || '.%'))`,
      [J, cite, structural],
    );
    const found = await loadStatuteRules(c, J, "kj", cite, structural);
    expect(found.sections.map((s) => s.cite).sort()).toEqual(rows.map((r) => r.cite).sort());
    expect(found.sectionsTotal).toBe(rows.length);
    const filings = await c.query<{ n: string }>(
      `select distinct f.document_number as n
         from core.rule_filing_statutes rs join core.rule_filings f on f.id = rs.filing_id
        where rs.jurisdiction_id = $1 and (rs.cite = $2 or ($3 and rs.cite like $2 || '.%'))`,
      [J, cite, structural],
    );
    expect([...new Set(found.filings.map((f) => f.documentNumber))].sort()).toEqual(filings.rows.map((r) => r.n).sort());
    expect(found.filingsTotal).toBe(filings.rows.length);
  });

  it("reads the laws under a title through the new indexes", async () => {
    const asked: { text: string; values: unknown[] }[] = [];
    const spy = {
      query: (text: string, values: unknown[]) => {
        asked.push({ text, values });
        return c.query(text, values);
      },
    } as unknown as Parameters<typeof loadStatuteRules>[0];
    await loadStatuteRules(spy, J, "kj", "RCW 49", true);
    await c.query("set local enable_seqscan = off");
    for (const [table, index] of [
      ["core.rule_statute_refs", "rule_statute_refs_prefix"],
      ["core.rule_filing_statutes", "rule_filing_statutes_prefix"],
    ] as const) {
      const reads = asked.filter((q) => q.text.includes(`from ${table}`));
      expect(reads).toHaveLength(2);
      for (const q of reads) {
        const { rows } = await c.query(`explain (format json) ${q.text}`, q.values);
        // The range is what the index is searched by, not a filter over all of a state's rows.
        const conditions: string[] = [];
        const walk = (node: PlanNode) => {
          if (node["Index Name"] === index) conditions.push(node["Index Cond"] ?? "");
          node.Plans?.forEach(walk);
        };
        walk(rows[0]["QUERY PLAN"][0].Plan);
        expect(conditions.some((cond) => cond.includes("~>=~") && cond.includes("~<~"))).toBe(true);
      }
    }
  });
});
