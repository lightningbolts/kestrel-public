// K-1029 review: the bill page's read counts nothing without a bound. The panel's skeleton needs at
// most five rows per group, so the detail returns lobbying's stored count and at most seven sign-ins
// and rulemakings, however many a bill has (42 organizations signed in on this one).
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, tag } from "./fixtures";
import { removeShapedBill, seedShapedBill, type ShapedBill } from "./k1029-seed";

const t = tag();
let root: Client;
let bill: ShapedBill | null = null;

beforeAll(async () => {
  root = await admin();
  bill = await seedShapedBill(root, t);
  const item = await root.query<{ id: string }>("select hearing_item_id as id from core.testimony where bill_id = $1 limit 1", [bill.id]);
  for (let i = 0; i < 30; i++) {
    const o = await root.query<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [`Signer ${i}`, `k1029 ${t} x${i}`]);
    await root.query(
      `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key) values ($1, $2, $3, 'pro', 'position_only', 1, $4)`,
      [item.rows[0]!.id, bill.id, o.rows[0]!.id, `k1029-${t}-x${i}`],
    );
  }
}, 60_000);

afterAll(async () => {
  if (root) {
    await removeShapedBill(root, t, bill);
    await root.end();
  }
  await cleanup(t);
});

describe("the bill detail's counts for the panel", () => {
  it("are the stored lobbying count and at most seven of the rest", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { billDetail } = await import("@/lib/data/bills");
    const d = await withPublic(async (client) => billDetail({ client } as never, bill!.id));
    expect(d?.lobbyRulesCounts).toEqual({ lobbied: 45, signed: 7, rules: 0 });
  });
});
