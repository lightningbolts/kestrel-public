// K-60: the executive order list and detail reads (decision 0071). Core rows are written as the
// superuser, standing in for the normalizer; reads go through the kestrel_web role, so the grants
// are tested too.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  hasOrderFilters,
  orderDetail,
  orderJurisdictions,
  orderList,
  orderMatch,
  orderNumberOf,
  orderPath,
  orderQuery,
  parseOrderFilters,
  statusLabel,
} from "@/lib/data/orders";
import { PUBLIC_ROUTES } from "@/lib/route";
import { sourcePhrase } from "@/lib/sources";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
// A territory, so the reads (which skip test 'city' jurisdictions) see it. Two letters, for ?j=.
const J = `ocd-jurisdiction/test:k60-${t}/government`;
const EMPTY = `ocd-jurisdiction/test:k60-${t}-empty/government`;
// Not z and a letter: two browser tests pick such a code by chance (K-1054).
const ABBR = "bq";
const EMPTY_ABBR = "bx";
let c: Client;
let web: Client;
let runId: string;

beforeAll(async () => {
  c = await admin();
  // A run that crashed before its cleanup leaves its two jurisdictions behind.
  await c.query(
    `delete from core.executive_orders where jurisdiction_id in (select id from core.jurisdictions where abbr = any($1) and kind = 'territory')`,
    [[ABBR, EMPTY_ABBR]],
  );
  await c.query("delete from core.jurisdictions where abbr = any($1) and kind = 'territory'", [[ABBR, EMPTY_ABBR]]);
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', 'Test Isles', $2, 'America/Los_Angeles', 'Test Legislature'),
            ($3, 'territory', 'Empty Isles', $4, 'America/Los_Angeles', 'Empty Legislature')`,
    [J, ABBR, EMPTY, EMPTY_ABBR],
  );
  const run = await c.query<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
     values ('wa-governor-eo', $1, 'live', 'succeeded', '2026-11-20T18:00:00Z', 'test') returning id`,
    [J],
  );
  runId = run.rows[0]!.id;
  const rows: [string, string, string, string, string | null][] = [
    ["26-07", "Washington Climate Leadership", "2026-10-02", "in_effect", "Full text of 26-07.\n\nSecond paragraph."],
    ["26-06", "Wildfire Season Readiness", "2026-08-14", "rescinded", null],
    ["25-01", "Agency Accountability", "2025-01-15", "superseded", null],
    ["05-03", "Old Order on Ferries", "2005-03-01", "expired", null],
  ];
  for (const [number, title, signed, status, text] of rows) {
    await c.query(
      `insert into core.executive_orders (jurisdiction_id, number, title, signed_on, issued_by, status, source_status,
                                          source_url, text_url, full_text, content_hash, changed_at, last_run_id)
       values ($1, $2, $3, $4, 'Test Governor', $5, $6, $7, $7, $8, '\\x00', now(), $9)`,
      [J, number, title, signed, status, status === "in_effect" ? "Active" : null, `https://example.test/${number}.pdf`, text, runId],
    );
  }
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
  await c.query("delete from core.executive_orders where jurisdiction_id = any($1)", [[J, EMPTY]]);
  await c.query("delete from core.jurisdictions where id = any($1)", [[J, EMPTY]]);
  await c.query("delete from ingest.runs where id = $1", [runId]);
  await c.end();
});

const filters = (q: Record<string, string | string[]>) => parseOrderFilters(q).filters;

describe("executive order filters", () => {
  it("reads the query string and drops junk", () => {
    const { filters: f, errors } = parseOrderFilters({ j: "WA", status: "rescinded", from: "2026-01-01", sort: "oldest", page: "2" });
    expect(f).toEqual({ q: "", j: ["wa"], status: ["rescinded"], from: "2026-01-01", to: null, sort: "oldest", page: 2 });
    expect(errors).toEqual([]);
    const junk = parseOrderFilters({ j: "<script>", status: "gone", sort: "random", to: "soon" });
    expect(junk.filters).toEqual({ q: "", j: [], status: [], from: null, to: null, sort: "newest", page: 1 });
    expect(junk.errors).toEqual(["“soon” is not a date. Use YYYY-MM-DD."]);
    expect(orderQuery(junk.filters)).toEqual({ q: undefined, j: undefined, status: undefined, from: undefined, to: undefined, sort: undefined, page: undefined });
  });

  it("reads several values of a filter, comma-separated or repeated, and drops junk and repeats", () => {
    const f = filters({ j: "US, wa,,wa,<b>", status: "in_effect,gone,EXPIRED" });
    expect(f.j).toEqual(["us", "wa"]);
    expect(f.status).toEqual(["in_effect", "expired"]);
    expect(filters({ j: ["us", "wa"], status: ["rescinded", "expired,in_effect"] })).toMatchObject({
      j: ["us", "wa"],
      status: ["rescinded", "expired", "in_effect"],
    });
    expect(orderQuery(f)).toEqual({ q: undefined, j: "us,wa", status: "in_effect,expired", from: undefined, to: undefined, sort: undefined, page: undefined });
    expect(orderQuery(filters({ j: "wa" })).j).toBe("wa");
    expect(hasOrderFilters(filters({}))).toBe(false);
    expect(hasOrderFilters(filters({ status: "expired" }))).toBe(true);
    expect(hasOrderFilters(filters({ j: "us,wa" }))).toBe(true);
  });

  it("reads a search, collapsing spaces and capping its length (decision 0598)", () => {
    expect(filters({ q: "  climate   leadership " }).q).toBe("climate leadership");
    expect(filters({ q: "x".repeat(300) }).q).toHaveLength(100);
    expect(orderQuery(filters({ q: "ferries" })).q).toBe("ferries");
    expect(hasOrderFilters(filters({ q: "ferries" }))).toBe(true);
  });

  it("finds the order number in a search, with or without an EO prefix", () => {
    for (const q of ["26-07", "EO 26-07", "e.o. 26-07", "Executive Order No. 26-07", "#26-07", "eo26-07"]) expect(orderNumberOf(q)).toBe("26-07");
    expect(orderNumberOf("14439")).toBe("14439");
    expect(orderNumberOf("HB 1000")).toBeNull();
    expect(orderNumberOf("wildfire")).toBeNull();
  });

  it("matches the number exactly or every word in the title, with parameters numbered from the given place", () => {
    expect(orderMatch("wildfire season", 3)).toEqual({ sql: "((o.title ilike $3 and o.title ilike $4))", params: ["%wildfire%", "%season%"] });
    expect(orderMatch("26-07", 1)).toEqual({ sql: "(o.number = $2 or (o.title ilike $1))", params: ["%26-07%", "26-07"] });
    expect(orderMatch("100%", 1).params).toEqual(["%100\\%%"]);
  });

  it("labels statuses in plain words", () => {
    expect(statusLabel("in_effect")).toBe("In effect");
    expect(statusLabel("rescinded")).toBe("Rescinded");
  });
});

describe("executive order reads", () => {
  it("lists one jurisdiction's orders newest first, with the source and as-of time", async () => {
    const { rows, total } = await orderList(web, filters({ j: ABBR }));
    expect(total).toBe(4);
    expect(rows.map((r) => r.number)).toEqual(["26-07", "26-06", "25-01", "05-03"]);
    expect(rows[0]!.adapter).toBe("wa-governor-eo");
    expect(rows[0]!.asOf?.toISOString()).toBe("2026-11-20T18:00:00.000Z");
    expect(sourcePhrase(rows[0]!.adapter, rows[0]!.asOf)).toContain("from the Washington Governor's executive order list");
  });

  it("filters by status and the date signed, and sorts", async () => {
    expect((await orderList(web, filters({ j: ABBR, status: "rescinded" }))).rows.map((r) => r.number)).toEqual(["26-06"]);
    const range = await orderList(web, filters({ j: ABBR, from: "2025-01-01", to: "2026-08-14", sort: "oldest" }));
    expect(range.rows.map((r) => r.number)).toEqual(["25-01", "26-06"]);
    const byTitle = await orderList(web, filters({ j: ABBR, sort: "title" }));
    expect(byTitle.rows[0]!.title).toBe("Agency Accountability");
  });

  it("treats several values of one filter as any of them, and the filters as all of them", async () => {
    const two = await orderList(web, filters({ j: ABBR, status: "rescinded,expired" }));
    expect(two.rows.map((r) => r.number)).toEqual(["26-06", "05-03"]);
    // Both test jurisdictions, one of them empty; no other jurisdiction's orders come in.
    const both = await orderList(web, filters({ j: `${ABBR},${EMPTY_ABBR}`, sort: "oldest" }));
    expect(both.total).toBe(4);
    expect(new Set(both.rows.map((r) => r.abbr))).toEqual(new Set([ABBR]));
    // A filter on each: status and date narrow the jurisdictions' orders.
    const narrowed = await orderList(web, filters({ j: [ABBR, EMPTY_ABBR], status: "in_effect,superseded", from: "2025-06-01" }));
    expect(narrowed.rows.map((r) => r.number)).toEqual(["26-07"]);
    expect((await orderList(web, filters({ j: EMPTY_ABBR, status: "in_effect,expired" }))).total).toBe(0);
  });

  it("searches by number or by words in the title, alongside the other filters (decision 0598)", async () => {
    expect((await orderList(web, filters({ j: ABBR, q: "EO 26-06" }))).rows.map((r) => r.number)).toEqual(["26-06"]);
    expect((await orderList(web, filters({ j: ABBR, q: "season WILDFIRE" }))).rows.map((r) => r.number)).toEqual(["26-06"]);
    expect((await orderList(web, filters({ j: ABBR, q: "wildfire ferries" }))).total).toBe(0);
    expect((await orderList(web, filters({ j: ABBR, q: "order", status: "expired" }))).rows.map((r) => r.number)).toEqual(["05-03"]);
  });

  it("says a covered jurisdiction has no orders, and lists it with a count of zero", async () => {
    const places = await orderJurisdictions(web);
    expect(places.find((p) => p.abbr === ABBR)?.orders).toBe(4);
    expect(places.find((p) => p.abbr === EMPTY_ABBR)?.orders).toBe(0);
    expect((await orderList(web, filters({ j: EMPTY_ABBR }))).total).toBe(0);
  });

  it("reads one order with its text and source link", async () => {
    const o = await orderDetail(web, ABBR, "26-07");
    expect(o).toMatchObject({
      title: "Washington Climate Leadership",
      signedOn: "2026-10-02",
      status: "in_effect",
      sourceStatus: "Active",
      sourceUrl: "https://example.test/26-07.pdf",
      fullText: "Full text of 26-07.\n\nSecond paragraph.",
    });
    expect(await orderDetail(web, ABBR, "99-99")).toBeNull();
    expect(orderPath(ABBR, "26-07")).toBe(`/executive-orders/${ABBR}/26-07`);
  });

  it("gives the web role no write on the table", async () => {
    await expect(web.query("delete from core.executive_orders where jurisdiction_id = $1", [J])).rejects.toThrow(/permission denied/);
  });

  it("makes both pages public", () => {
    expect(PUBLIC_ROUTES).toContain("/executive-orders");
    expect(PUBLIC_ROUTES).toContain("/executive-orders/[state]/[number]");
  });
});
