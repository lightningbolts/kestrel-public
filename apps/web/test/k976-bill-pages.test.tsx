// K-976 (decision 0873): every organization that lobbied on a bill is reachable, 25 to a page, with
// no repeat and no gap; the page number is checked; and one page reads only its own rows.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** The data cache: one map, like unstable_cache with no expiry. */
const store = new Map<string, string>();
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    if (!store.has(key)) store.set(key, await fill());
    return store.get(key)!;
  },
}));

import { loadBillLobbying } from "@/lib/data/lobbyingLoads";
import { BILL_ORGS_PAGE, readBillLobbying, type BillLobbying } from "@/lib/data/lobbyingPublic";
import { admin, tag, webClient } from "./fixtures";
import { removeBusyBill, seedBusyBill, type BusyBill } from "./k976-seed";

const t = tag();
const ORGS = 263;
const PAGES = 11;
let root: Client;
let web: Client;
let bill: BusyBill | null = null;

beforeAll(async () => {
  root = await admin();
  web = await webClient();
  bill = await seedBusyBill(root, t, ORGS);
}, 60_000);

afterAll(async () => {
  if (root) {
    await removeBusyBill(root, t, bill);
    await root.end();
  }
  if (web) await web.end();
});

beforeEach(() => store.clear());

async function get(query = ""): Promise<{ status: number; body: BillLobbying; cache: string | null }> {
  vi.resetModules();
  const { GET } = await import("@/app/(public)/lobbying/bills/[id]/route");
  const res = await GET(new Request(`http://k.test/lobbying/bills/${bill!.id}${query}`), { params: Promise.resolve({ id: bill!.id }) });
  return { status: res.status, body: (await res.json()) as BillLobbying, cache: res.headers.get("cache-control") };
}

describe("the organizations on a busy bill", () => {
  it("walks every page to exactly the table's organizations, in one order", async () => {
    const seen: { id: string; last: string }[] = [];
    for (let page = 1; page <= PAGES; page++) {
      const got = (await readBillLobbying(web, bill!.id, page))!;
      expect(got).toMatchObject({ total: ORGS, page, size: BILL_ORGS_PAGE });
      expect(got.orgs).toHaveLength(page < PAGES ? BILL_ORGS_PAGE : ORGS - (PAGES - 1) * BILL_ORGS_PAGE);
      for (const o of got.orgs) expect(o.filings).toHaveLength(o.filingCount);
      seen.push(...got.orgs.map((o) => ({ id: o.orgId, last: o.last })));
    }
    const table = await root.query<{ id: string; last: string }>(
      `select org_id as id, last_period::text as last from core.lobby_org_bills where bill_id = $1 order by last_period desc, org_id`,
      [bill!.id],
    );
    expect(table.rows).toHaveLength(ORGS);
    expect(seen).toEqual(table.rows);
  });

  it("answers the asked page, shows the last one for a page past the end, and refuses junk", async () => {
    expect((await get()).body.page).toBe(1);
    const third = await get("?page=3");
    expect(third.body.page).toBe(3);
    const last = await get(`?page=${PAGES}`);
    const past = await get("?page=999");
    expect(past.status).toBe(200);
    expect(past.body.page).toBe(PAGES);
    expect(past.body.orgs).toEqual(last.body.orgs);
    // Only a page's own address may be kept by a public cache: there is no end of made-up ones.
    for (const own of [third, last]) expect(own.cache).toContain("public");
    expect(past.cache).toBe("no-store");
    for (const junk of ["0", "-1", "1.5", "abc", "1e3", "", "9999999", "2%20or%201"]) expect((await get(`?page=${junk}`)).status, junk).toBe(400);
  });

  it("counts the rows when the rollup has not written the bill's row yet", async () => {
    await root.query("begin");
    try {
      await root.query("delete from core.lobby_bill_summaries where bill_id = $1", [bill!.id]);
      expect(await readBillLobbying(root, bill!.id, 2)).toMatchObject({ total: ORGS, page: 2 });
    } finally {
      await root.query("rollback");
    }
  });

  // The rollup commits a bill's organizations before its summary, so the summary can be behind.
  it.each([25, 400])("counts the rows themselves when the bill's row still says %i organizations", async (behind) => {
    await root.query("begin");
    try {
      await root.query("update core.lobby_bill_summaries set orgs = $2 where bill_id = $1", [bill!.id, behind]);
      const second = (await readBillLobbying(root, bill!.id, 2))!;
      expect(second).toMatchObject({ total: ORGS, page: 2 });
      expect(second.orgs).toHaveLength(BILL_ORGS_PAGE);
      const last = (await readBillLobbying(root, bill!.id, 16))!;
      expect(last).toMatchObject({ total: ORGS, page: PAGES });
      expect(last.orgs).toHaveLength(ORGS - (PAGES - 1) * BILL_ORGS_PAGE);
    } finally {
      await root.query("rollback");
    }
  });

  it("never mixes two orders of the list unnoticed when the rollup writes between two pages", async () => {
    const ids = (d: BillLobbying | null) => d!.orgs.map((o) => o.orgId);
    const first = await loadBillLobbying(bill!.id, 1);
    const second = await loadBillLobbying(bill!.id, 2);
    expect(second!.version).toBe(first!.version);
    // An organization of page 2 reports again and moves to the front; the 25th becomes the 26th.
    const promoted = second!.orgs[3]!;
    await root.query("update core.lobby_org_bills set last_period = '2096-07-01' where bill_id = $1 and org_id = $2", [bill!.id, promoted.orgId]);
    try {
      // A page asked for only now is from the new list, and says so.
      const third = await loadBillLobbying(bill!.id, 3);
      expect(third!.version).not.toBe(first!.version);
      // Once page 1 is read again, the old page 2 is not given with it.
      for (const key of [...store.keys()]) if (JSON.parse(store.get(key)!).value.page === 1) store.delete(key);
      const again = await loadBillLobbying(bill!.id, 1);
      const next = await loadBillLobbying(bill!.id, 2);
      expect(ids(again)[0]).toBe(promoted.orgId);
      expect(next!.version).toBe(again!.version);
      expect(ids(next)[0]).toBe(ids(first)[24]);
      expect(new Set([...ids(again), ...ids(next)]).size).toBe(2 * BILL_ORGS_PAGE);
    } finally {
      await root.query("update core.lobby_org_bills set last_period = $3 where bill_id = $1 and org_id = $2", [bill!.id, promoted.orgId, promoted.last]);
    }
    expect((await readBillLobbying(web, bill!.id, 1))!.version).toBe(first!.version);
  });

  it("counts and reads one page in one statement, through the bill's index and 25 rows by key", async () => {
    const sql: { text: string; params: unknown[] }[] = [];
    const client = { query: (text: string, params: unknown[]) => (sql.push({ text, params }), web.query(text, params)) };
    await readBillLobbying(client as never, bill!.id, PAGES);
    const page = sql.find((q) => q.text.includes("lobby_org_bills"))!;
    expect(sql.filter((q) => q.text.includes("lobby_org_bills"))).toHaveLength(1);
    // The plan must not hang on what other test files left in the table or its statistics. Alone, or
    // unknown to them, this bill's rows cost the same through any of the table's three indexes. So its
    // organizations get twenty more bills each, as real ones have, and the table is analyzed: then
    // the key is the cheapest way to one organization's row on one bill. All of it is rolled back.
    await root.query("begin");
    try {
      await root.query(
        `with more as (
           insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage,
             introduced_on, last_action_on, content_hash, changed_at)
           select jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number + g, 'SB ' || base_number + g, title, stage,
                  introduced_on, last_action_on, content_hash, changed_at
             from core.bills, generate_series(1, 20) g where id = $1
           returning id)
         insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
         select ob.org_id, more.id, ob.jurisdiction_id, ob.first_period, ob.last_period, ob.last_period_end, ob.periods, ob.filing_count, ob.filings
           from core.lobby_org_bills ob, more where ob.bill_id = $1`,
        [bill!.id],
      );
      await root.query("analyze core.lobby_org_bills");
      const plan = JSON.stringify((await root.query(`explain (format json) ${page.text}`, page.params)).rows);
      expect(plan).toContain("lobby_org_bills_pkey");
      expect(plan).toContain("lobby_org_bills_bill");
    } finally {
      await root.query("rollback");
    }
    expect(page.params).toEqual([bill!.id, 25, PAGES]);
  });

  it("keeps the section's first answer on the server a placeholder of the same height as before", async () => {
    const { BillLobbying: Section } = await import("@/components/lobbying/BillLobbying");
    const html = renderToStaticMarkup(<Section billId={bill!.id} abbr="wa" />);
    expect(html).toContain("lobby-wait");
    expect(html).not.toContain("pager");
  });
});
