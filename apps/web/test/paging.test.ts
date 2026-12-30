// Paging (K-28, design spec section 4): the keyset cursor walks every bill exactly once in bill
// order, bills with no action come last, a cursor naming no bill gives an empty page, and the
// in-memory pager clamps out-of-range pages.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { listBills, type BillListRow } from "@/lib/data/public";
import { keysetPage, pageNumber, slicePage, uuidCursor, withQuery } from "@/lib/paging";
import { admin, tag, webClient } from "./fixtures";

describe("page helpers", () => {
  it("reads page numbers and cursors defensively", () => {
    expect(pageNumber(undefined)).toBe(1);
    expect(pageNumber("3")).toBe(3);
    expect(pageNumber("0")).toBe(1);
    expect(pageNumber("-2")).toBe(1);
    expect(pageNumber("abc")).toBe(1);
    expect(uuidCursor("not-a-uuid")).toBeNull();
    expect(uuidCursor("0190F3C2-0000-7000-8000-000000000001")).toBe("0190f3c2-0000-7000-8000-000000000001");
  });

  it("slices a page and clamps a page past the end to the last page", () => {
    const rows = Array.from({ length: 250 }, (_, i) => i);
    expect(slicePage(rows, 1)).toMatchObject({ page: 1, pages: 3, first: 1, last: 100 });
    expect(slicePage(rows, 3)).toMatchObject({ page: 3, first: 201, last: 250 });
    expect(slicePage(rows, 9)).toMatchObject({ page: 3, first: 201, last: 250 });
    expect(slicePage([], 2)).toMatchObject({ page: 1, pages: 1, first: 0, last: 0 });
  });

  it("splits a size-plus-one fetch into a page and a next flag", () => {
    expect(keysetPage([1, 2, 3], 2)).toEqual({ rows: [1, 2], more: true });
    expect(keysetPage([1, 2], 2)).toEqual({ rows: [1, 2], more: false });
  });

  it("keeps other filters and drops cleared values in page links", () => {
    expect(withQuery("/bills", { q: "schools", state: undefined }, { after: "x" })).toBe("/bills?q=schools&after=x");
    expect(withQuery("/bills", { q: "schools", after: "x" }, { after: null })).toBe("/bills?q=schools");
    expect(withQuery("/bills", {}, {})).toBe("/bills");
  });
});

describe("bill list keyset paging", () => {
  const t = tag();
  // A title word no real bill uses, so the search returns only these bills.
  const word = `zqpaging${t.replace(/[^a-z0-9]/gi, "").toLowerCase()}`;
  let web: Client;
  let sessionId = "";
  // Two bills share a date, so the order needs the identifier tiebreak; two have no action.
  const bills: [string, number, string | null][] = [
    ["HB", 1, "2099-03-01"],
    ["HB", 2, "2099-03-05"],
    ["HB", 3, "2099-03-05"],
    ["SB", 4, null],
    ["HB", 5, "2099-02-01"],
    ["SB", 6, null],
    ["HB", 7, "2099-04-01"],
  ];
  const expected = ["HB 7", "HB 2", "HB 3", "HB 1", "HB 5", "SB 4", "SB 6"];

  beforeAll(async () => {
    web = await webClient();
    const c = await admin();
    try {
      // Washington comes from test/shared-fixtures-setup.ts; this file never creates or deletes it.
      const j = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'")).rows[0]!.id;
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, $2, $3, 'biennium', true, '2099-01-11') returning id`,
          [j, `page-${t}`, `Paging session ${t}`],
        )
      ).rows[0]!.id;
      for (const [type, n, on] of bills) {
        await c.query(
          `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                   last_action_on, content_hash, changed_at)
           values ($1, $2, $3, $4, $5, $6, 'introduced', $7, '\\x00', now())`,
          [j, sessionId, type, 80000 + n, `${type} ${n}`, `Concerning ${word}`, on],
        );
      }
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    await web?.end();
    const c = await admin();
    try {
      await c.query("delete from core.bills where session_id = $1", [sessionId]);
      await c.query("delete from core.sessions where id = $1", [sessionId]);
    } finally {
      await c.end();
    }
  });

  it("orders by latest action, then number, with no-action bills last", async () => {
    const rows = await listBills(web, { abbrs: ["wa"], q: word, limit: 50 });
    expect(rows.map((r) => r.identifier)).toEqual(expected);
  });

  it("walks every bill once, two at a time, across ties and nulls", async () => {
    const seen: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 10; i++) {
      const fetched: BillListRow[] = await listBills(web, { abbrs: ["wa"], q: word, limit: 3, after });
      const page = keysetPage(fetched, 2);
      seen.push(...page.rows.map((r) => r.identifier));
      if (!page.more) break;
      after = page.rows[page.rows.length - 1]!.id;
    }
    expect(seen).toEqual(expected);
  });

  it("gives an empty page for a cursor that names no bill", async () => {
    expect(await listBills(web, { abbrs: ["wa"], q: word, after: "00000000-0000-7000-8000-000000000000" })).toEqual([]);
  });
});
