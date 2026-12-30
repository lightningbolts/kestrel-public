// K-454 (decision 0512): a re-read job's rows take their freshness from the live feed they re-read,
// and the MCP bill text does not open with a screen of empty lines.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { runAsOfSql } from "@/lib/data/public";
import { sliceText } from "@/lib/mcp/tools";
import { admin, tag } from "./fixtures";

describe("MCP bill text gaps", () => {
  const sections = [
    { charStart: 315, charEnd: 400, body: "Section 1. The act takes effect." },
    { charStart: 400, charEnd: 520, body: "Section 2. Severability." },
  ];

  it("reads the title block no section holds as nothing at the start", () => {
    const text = sliceText(sections, 0, 520);
    expect(text.startsWith("Section 1.")).toBe(true);
    expect(text).not.toMatch(/\n{3,}/);
  });

  it("reads a long gap between or after sections as one blank line at most", () => {
    const text = sliceText(sections, 330, 520);
    expect(text).not.toMatch(/\n{3,}/);
    expect(text).toContain("effect.\n\nSection 2.");
    expect(text.endsWith("Severability.\n\n")).toBe(true);
  });
});

describe("re-read rows' source time", () => {
  const t = tag();
  const J = `k454-${t}`;
  let c: Client;
  const runIds: number[] = [];

  beforeAll(async () => {
    c = await admin();
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'city', $1, $2, 'America/New_York', 'Test Legislature')`,
      [J, `v${t}`],
    );
    for (const [adapter, finished] of [
      ["congress-renormalize", "2030-01-01T10:00Z"],
      ["govinfo-billstatus", "2030-01-05T10:00Z"],
    ] as const) {
      const r = await c.query<{ id: number }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
         values ($1, $2, 'live', 'succeeded', $3::timestamptz - interval '1 minute', $3, 'k454') returning id`,
        [adapter, J, finished],
      );
      runIds.push(Number(r.rows[0]!.id));
    }
  });

  afterAll(async () => {
    await c.query(`delete from ingest.runs where id = any($1::bigint[])`, [runIds]);
    await c.query(`delete from core.jurisdictions where id = $1`, [J]);
    await c.end();
  });

  it("dates a row the re-read wrote by its live feed's newest run", async () => {
    const { rows } = await c.query<{ asOf: Date }>(`select ${runAsOfSql("$1::text", "$2::text")} as "asOf"`, ["congress-renormalize", J]);
    expect(rows[0]!.asOf.getTime()).toBeGreaterThanOrEqual(Date.parse("2030-01-05T10:00Z"));
  });

  it("leaves every other adapter on its own runs", async () => {
    const { rows } = await c.query<{ asOf: Date | null }>(`select ${runAsOfSql("$1::text", "$2::text")} as "asOf"`, ["k454-none", J]);
    expect(rows[0]!.asOf).toBeNull();
  });
});
