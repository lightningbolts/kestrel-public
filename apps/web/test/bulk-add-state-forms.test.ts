// Bulk add resolves the state identifier forms of decision 0144 by the bill's own display
// identifier: Florida's `HB 1D`, Nebraska's `LB 1001A` (its own bill, not LB 1001), and
// Michigan's `HJR A`. The key parser does not read them, and the key match still comes first.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `bsf-${t}`;
let core: Core;
let owner: { id: string };
const ids: Record<string, string> = {};

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    const chamber = `k09-${t}-lower`;
    const special = await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2026D', '2026 special session D', 'special', true, '2026-12-01') returning id`,
      [core.jurisdictionId],
    );
    const regular = await c.query<{ session_id: string }>("select session_id from core.bills where id = $1", [
      core.bills[0]!.id,
    ]);
    for (const [session, type, n, identifier] of [
      [special.rows[0]!.id, "HB", 1, "HB 1D"],
      [regular.rows[0]!.session_id, "LB", 1001, "LB 1001"],
      [regular.rows[0]!.session_id, "LBA", 1001, "LB 1001A"],
      [regular.rows[0]!.session_id, "HJR", 1, "HJR A"],
    ] as const) {
      const r = await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, content_hash, changed_at)
         values ($1, $2, $3, $4, $5, $6, 'A state form', 'introduced', '\\x00', now()) returning id`,
        [core.jurisdictionId, session, chamber, type, n, identifier],
      );
      ids[identifier] = r.rows[0]!.id;
    }
  } finally {
    await c.end();
  }
  owner = await makeUser(t, "Rae");
  await makeWorkspace(owner.id, slug, "State forms firm");
}, 30_000);

afterAll(async () => {
  await cleanup(t);
});

describe("bulk add with state identifier forms", () => {
  it("resolves each form to its own bill", async () => {
    const added = await inWorkspace(owner.id, slug, async (tx) => {
      const list = await createList(tx, "Forms", null);
      const result = await addBills(tx, list, core.jurisdictionId, "HB 1D, lb1001a, HJR A, LB 1001, HB 1");
      const items = await tx.client.query<{ bill_id: string }>(
        "select bill_id from app.watchlist_items where watchlist_id = $1",
        [list],
      );
      return { result, billIds: items.rows.map((r) => r.bill_id) };
    });
    expect(added.result.unresolved).toEqual([]);
    expect(added.result.added).toEqual(["HB 1D", "LB 1001A", "HJR A", "LB 1001", "HB 1"]);
    // LB 1001A is Nebraska's appropriation bill, never LB 1001; plain HB 1 is the regular session's.
    expect(new Set(added.billIds)).toEqual(
      new Set([ids["HB 1D"], ids["LB 1001A"], ids["HJR A"], ids["LB 1001"], core.bills[0]!.id]),
    );
  });

  it("still leaves an identifier with no bill unresolved", async () => {
    const result = await inWorkspace(owner.id, slug, async (tx) => {
      const list = await createList(tx, "Misses", null);
      return addBills(tx, list, core.jurisdictionId, "HJR B, LB 9A, housing");
    });
    expect(result.unresolved).toEqual(["HJR B", "LB 9A", "housing"]);
  });
});
