// K-618: the unfiltered /bills total takes appointments off the stored counts. Counting them with
// the coalesce'd test read every bill (1.9 seconds in production against the 2-second statement
// timeout), so a cold /bills failed with "This page did not load". The WHERE form reads the
// bills_classification index and counts the same rows.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { appointmentSql, appointmentWhereSql } from "@/lib/data/billLabel";
import { admin } from "./fixtures";

let c: Client;

beforeAll(async () => {
  c = await admin();
});

afterAll(async () => {
  await c.end();
});

describe("counting appointments", () => {
  it("counts the same bills as the coalesce'd test", async () => {
    const count = async (test: string) =>
      (await c.query<{ n: number }>(`select count(*)::int as n from core.bills b where b.removed_at is null and ${test}`)).rows[0]!.n;
    expect(await count(appointmentWhereSql("b"))).toBe(await count(appointmentSql("b")));
  });

  it("can read the classification index", async () => {
    await c.query("begin");
    try {
      // A few thousand bills, a handful of them appointments, so the planner has real numbers.
      const j = `ocd-jurisdiction/test:k618-${Date.now()}/government`;
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', $1, 'k618', 'America/Los_Angeles', 'Test Legislature')`,
        [j],
      );
      const session = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01') returning id`,
          [j],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, classification,
                                 stage, introduced_on, last_action_on, content_hash, changed_at)
         select $1, $2, 'HB', n, 'HB ' || n, 'A bill',
                case when n % 500 = 0 then array['appointment'] else array['bill'] end,
                'introduced', '2025-02-01', '2025-02-01', '\\x00', now()
           from generate_series(1, 5000) n`,
        [j, session],
      );
      await c.query("analyze core.bills");
      const plan = (
        await c.query<{ "QUERY PLAN": string }>(
          `explain select count(*) from core.bills b where b.removed_at is null and ${appointmentWhereSql("b")}`,
        )
      ).rows.map((r) => r["QUERY PLAN"]).join("\n");
      expect(plan).toContain("bills_classification");
      expect(plan).not.toMatch(/Seq Scan on bills/);
    } finally {
      await c.query("rollback");
    }
  });

  it("is what the bill totals use", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../lib/data/public.ts", import.meta.url), "utf8");
    expect(src).not.toMatch(/and \$\{appointmentSql\(/);
    expect(src.match(/\$\{appointmentWhereSql\("b"\)\}/g)).toHaveLength(2);
  });
});
