// K-615 (decision 0641, audit finding #3): the Law hub's bill total is the Bills page's total, so the
// two pages never print different numbers for "all bills". The stored counts include governor's
// appointments filed as bills; the Bills page leaves them out, and now so does the Law hub.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { loadLawHub } from "@/lib/data/lawHub";
import { countBills } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
const J = `ocd-jurisdiction/test:k615-${t}/government`;
let c: Client;
let web: Client;
let session = "";

beforeAll(async () => {
  c = await admin();
  web = await webClient();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'state', $1, $2, 'America/Los_Angeles', 'Test Legislature')`,
    [J, `q${t}`],
  );
  session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-26', 'biennium', true, '2025-01-01') returning id`,
      [J],
    )
  ).rows[0]!.id;
  for (const [n, kind] of [[1, ["bill"]], [2, ["appointment"]]] as const) {
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, classification,
                               stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, 'HB', $3::int, 'HB ' || $3::int, 'A bill', $4::text[], 'introduced', '2025-02-01', '2025-02-01', '\\x00', now())`,
      [J, session, n, kind],
    );
  }
  await c.query(
    `insert into ml.bill_counts (session_id, jurisdiction_id, bills, bill_types, counted_at, enacted)
     values ($1, $2, 2, array['appointment','bill'], now(), 0)`,
    [session, J],
  );
});

afterAll(async () => {
  await c.query("delete from ml.bill_counts where jurisdiction_id = $1", [J]);
  await c.query("delete from core.bills where jurisdiction_id = $1", [J]);
  await c.query("delete from core.sessions where jurisdiction_id = $1", [J]);
  await c.query("delete from core.jurisdictions where id = $1", [J]);
  await c.end();
  await web.end();
});

describe("the Law hub's bill total", () => {
  it("equals the unfiltered Bills page total, appointments left out of both", async () => {
    // Both totals from one snapshot: other test files add bills to the shared database while this
    // one runs, so two reads at two moments can differ (CI, PR 677).
    await web.query("begin isolation level repeatable read read only");
    try {
      const hub = await loadLawHub(web);
      const bills = await countBills(web, {});
      expect(hub.bills.total).toBe(bills);
    } finally {
      await web.query("rollback");
    }
  });
});
