import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { withPublic } from "@/lib/data/public";
import {
  groupOf,
  heldPeriods,
  newestBills,
  partCounts,
  stateRows,
  topicBills,
  topicCube,
  topicFulltext,
  topicHeadings,
  topicSections,
  windowOf,
  type Group,
  type StateFilters,
} from "@/lib/data/topicCompare";
import { searchBillText, textWindows, WINDOWS } from "@/lib/data/textSearch";
import { billsQuery, interpretTopic, type TopicPart } from "@/lib/topics/interpret";
import { admin, tag } from "./fixtures";

const t = tag();
const TODAY = "2026-12-22";
const suffix = t.slice(0, 3);
const abbrA = `a${suffix}`;
const abbrB = `b${suffix}`;
const abbrC = `c${suffix}`;
const idA = `ocd-jurisdiction/test:k951-${t}-a/government`;
const idB = `ocd-jurisdiction/test:k951-${t}-b/government`;
const idC = `ocd-jurisdiction/test:k951-${t}-c/government`;
const nameA = `Alpha ${t}`;
const nameB = `Beta ${t}`;
const nameC = `Gamma ${t}`;
const jurIds = [idA, idB, idC];

let c: Client;
let sAOpen: string;
let sAOver: string;
let sASpecial: string;
let sBOver: string;
let sBEnded: string;
let sBUndated: string;
let sBNoYear: string;
let sCOpen: string;
let sCOver: string;
let billA1: string;
let billA4: string;
let billA5: string;
let billBudget: string;

const SENTENCES = [
  "abortion",
  "How do different states handle AI?",
  "ai",
  "energy",
  "governance",
  "immigration in Texas and Ohio",
  "ice cream shop zoning laws",
  "ice cream and zoning",
  "food truck permits",
  "Airbnb rules",
  "right to repair",
  "vote by mail",
  '"public option" health',
  "cats or dogs",
  "or",
  "???",
  "'; drop table",
  "the",
  `${"word ".repeat(60)}`,
  "gun control vs. gun rights",
  "zoning",
  "Washington state data privacy",
  "West Virginia opioids",
  "OR psilocybin",
  '-abortion "public option" -or',
  "data privacy",
  "minimum wage",
  "property tax",
  "rent control",
  "climate change",
  "electric vehicles",
  "cannabis legalization",
  "paid sick leave",
  "school vouchers",
  "transgender care",
  "New York and West Virginia abortion",
  "Texas property tax and school funding",
  '"short-term rental" rules in Vermont',
  "cats, dogs, and birds",
  "AI or data privacy",
  "non-compete agreements",
  "daylight savings",
  "magic mushrooms",
  "book bans",
  "land use",
  "unemployment benefits",
  "prescription drug prices",
  "social media and children",
  "campaign finance",
  "West Virginia and Virginia hemp",
  "Washington, D.C. abortion",
  "FEDERAL PFAS regulations",
  "zoning in Oregon or Washington",
  "minimum wage and paid leave",
  "tattoo licensing",
  "food trucks, parking, and noise",
  "nuclear energy",
  "ice cream",
  "affordable housing",
];

const abortionQuery = interpretTopic("abortion");
const Q = abortionQuery.bills;
const HQ = abortionQuery.headings;

type SessionOpts = {
  jur: string;
  identifier: string;
  start: string | null;
  end?: string | null;
  parent?: string | null;
  kind?: "biennium" | "regular" | "special" | "congress";
};

async function addSession(o: SessionOpts): Promise<string> {
  const r = await c.query<{ id: string }>(
    `insert into core.sessions
       (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date, parent_id)
     values ($1, $2, $2, $3, true, $4, $5, $6)
     returning id`,
    [o.jur, o.identifier, o.kind ?? "biennium", o.start, o.end ?? null, o.parent ?? null],
  );
  return r.rows[0]!.id;
}

async function addChamber(id: string, jur: string, kind: string): Promise<void> {
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title)
     values ($1, $2, $3, $4, 'Member')`,
    [id, jur, kind, kind === "lower" ? "House" : kind === "upper" ? "Senate" : "Legislature"],
  );
}

let base = 1;
type BillOpts = {
  jur: string;
  session: string;
  chamber: string | null;
  stage: string;
  title: string;
  lastActionOn: string;
  classification?: string[];
  removed?: boolean;
  description?: string | null;
};

async function addBill(o: BillOpts): Promise<string> {
  const n = base++;
  const r = await c.query<{ id: string }>(
    `insert into core.bills
       (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
        identifier, title, description, classification, stage, introduced_on,
        last_action_on, content_hash, changed_at, removed_at)
     values ($1, $2, $3, 'HB', $4, $5, $6, $7, $8::text[], $9, $10, $11, $12, now(), $13)
     returning id`,
    [
      o.jur,
      o.session,
      o.chamber,
      n,
      `HB ${n}`,
      o.title,
      o.description ?? null,
      o.classification ?? [],
      o.stage,
      o.lastActionOn,
      o.lastActionOn,
      Buffer.from([n % 250]),
      o.removed ? new Date("2026-01-01T00:00:00Z") : null,
    ],
  );
  return r.rows[0]!.id;
}

async function addNode(
  jur: string,
  cite: string,
  level: string,
  parent: string | null,
  heading: string | null,
  options: { removed?: boolean; sortKey?: string } = {},
): Promise<void> {
  await c.query(
    `insert into core.statute_nodes
       (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url, removed_at)
     values ($1, $2, $3, $4, $5, $6, 'https://x.test', 'https://x.test', $7)`,
    [jur, cite, level, parent, options.sortKey ?? cite, heading, options.removed ? new Date() : null],
  );
}

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
       ($1, 'state', $4, $7, 'America/Los_Angeles', 'Alpha Legislature'),
       ($2, 'state', $5, $8, 'America/New_York', 'Beta Legislature'),
       ($3, 'state', $6, $9, 'America/Chicago', 'Gamma Legislature')`,
    [idA, idB, idC, nameA, nameB, nameC, abbrA, abbrB, abbrC],
  );
  await addChamber(`k951-${t}-a-lower`, idA, "lower");
  await addChamber(`k951-${t}-a-upper`, idA, "upper");
  await addChamber(`k951-${t}-b-lower`, idB, "lower");
  await addChamber(`k951-${t}-b-upper`, idB, "upper");
  await addChamber(`k951-${t}-c-unicameral`, idC, "unicameral");
  const aLower = `k951-${t}-a-lower`;
  const aUpper = `k951-${t}-a-upper`;
  const bLower = `k951-${t}-b-lower`;
  const bUpper = `k951-${t}-b-upper`;
  const cChamber = `k951-${t}-c-unicameral`;

  sAOver = await addSession({ jur: idA, identifier: "2023-2024", start: "2023-01-09", end: "2025-12-31" });
  sAOpen = await addSession({ jur: idA, identifier: "2025-2026", start: "2025-01-13" });
  sASpecial = await addSession({
    jur: idA,
    identifier: "2026-1st-special",
    start: "2026-01-05",
    kind: "special",
    parent: sAOver,
  });
  sBOver = await addSession({ jur: idB, identifier: "2023-2024", start: "2023-01-09" });
  sBEnded = await addSession({ jur: idB, identifier: "2025-2026", start: "2025-01-13", end: "2026-11-30" });
  sBUndated = await addSession({ jur: idB, identifier: "104th", start: null, kind: "regular" });
  sBNoYear = await addSession({ jur: idB, identifier: "57th-2nd-regular", start: "2025-02-01", kind: "regular" });
  sCOpen = await addSession({ jur: idC, identifier: "2025-2026", start: "2025-01-14" });
  sCOver = await addSession({ jur: idC, identifier: "2023-2024", start: "2023-01-09" });

  billA1 = await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aLower,
    stage: "enacted",
    title: "Abortion access act",
    lastActionOn: "2026-03-10",
  });
  await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aUpper,
    stage: "introduced",
    title: "Reproductive health privacy",
    lastActionOn: "2026-02-01",
  });
  await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aLower,
    stage: "vetoed",
    title: "Abortion restrictions",
    lastActionOn: "2026-04-01",
  });
  billA4 = await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aLower,
    stage: "to_executive",
    title: "Abortion appointment confirmation",
    classification: ["appointment"],
    lastActionOn: "2026-05-05",
  });
  billA5 = await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aLower,
    stage: "introduced",
    title: "Abortion removed from source",
    lastActionOn: "2026-01-01",
    removed: true,
  });
  await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aUpper,
    stage: "dead",
    title: "Abortion dead bill",
    lastActionOn: "2026-01-15",
  });
  billBudget = await addBill({
    jur: idA,
    session: sAOpen,
    chamber: aLower,
    stage: "introduced",
    title: "State budget",
    lastActionOn: "2026-02-20",
  });
  await addBill({
    jur: idA,
    session: sAOver,
    chamber: aLower,
    stage: "passed_origin",
    title: "Unborn child protection",
    lastActionOn: "2024-03-01",
  });
  await addBill({
    jur: idA,
    session: sAOver,
    chamber: aUpper,
    stage: "enacted",
    title: "Abortion enacted earlier",
    lastActionOn: "2024-05-01",
  });
  await addBill({
    jur: idA,
    session: sAOver,
    chamber: aLower,
    stage: "introduced",
    title: "Abortion old session",
    lastActionOn: "2024-02-01",
  });
  await addBill({
    jur: idA,
    session: sASpecial,
    chamber: aLower,
    stage: "in_committee",
    title: "Abortion special session",
    lastActionOn: "2026-06-01",
  });

  await addBill({
    jur: idB,
    session: sBOver,
    chamber: bUpper,
    stage: "vetoed",
    title: "Abortion veto",
    lastActionOn: "2024-04-01",
  });
  await addBill({
    jur: idB,
    session: sBOver,
    chamber: bLower,
    stage: "introduced",
    title: "Reproductive health old",
    lastActionOn: "2024-02-15",
  });
  await addBill({
    jur: idB,
    session: sBEnded,
    chamber: bLower,
    stage: "passed_committee",
    title: "Abortion access ended",
    lastActionOn: "2026-03-20",
  });
  await addBill({
    jur: idB,
    session: sBEnded,
    chamber: bUpper,
    stage: "enacted",
    title: "Abortion coverage",
    lastActionOn: "2026-04-10",
  });
  await addBill({
    jur: idB,
    session: sBUndated,
    chamber: bLower,
    stage: "introduced",
    title: "Abortion in undated session",
    lastActionOn: "2025-09-01",
  });
  await addBill({
    jur: idB,
    session: sBUndated,
    chamber: bUpper,
    stage: "dead",
    title: "Abortion dead undated",
    lastActionOn: "2025-10-01",
  });
  await addBill({
    jur: idB,
    session: sBNoYear,
    chamber: bUpper,
    stage: "introduced",
    title: "Abortion no year",
    lastActionOn: "2026-07-01",
  });

  await addBill({
    jur: idC,
    session: sCOpen,
    chamber: cChamber,
    stage: "introduced",
    title: "Abortion unicameral",
    lastActionOn: "2026-02-10",
  });
  await addBill({
    jur: idC,
    session: sCOpen,
    chamber: null,
    stage: "enacted",
    title: "Abortion no chamber",
    lastActionOn: "2026-08-08",
  });
  await addBill({
    jur: idC,
    session: sCOver,
    chamber: cChamber,
    stage: "passed_origin",
    title: "Resolution on health",
    description: "Reproductive health access",
    classification: ["resolution"],
    lastActionOn: "2024-06-01",
  });
  await addBill({
    jur: idC,
    session: sCOpen,
    chamber: cChamber,
    stage: "introduced",
    title: "Kratom regulation",
    lastActionOn: "2026-09-09",
  });

  await c.query(
    `insert into core.bill_actions
       (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
     values ($1, 1, '2026-03-10', $2, 'chamber', 'Signed by Governor', $3)`,
    [billA1, aLower, Buffer.from(`k951-${t}`)],
  );

  // Codes: A and B loaded, C missing. B's section count comes from ml.law_counts, A's from
  // core.statute_codes.section_count (the fallback when the ml job has not stored a row).
  for (const [abbr, jur, name, short, prefix, sections] of [
    [abbrA, idA, "Alpha Code", "AC", "AC", 5],
    [abbrB, idB, "Beta Code", "BC", "BC", 3],
  ] as const) {
    await c.query(
      `insert into core.statute_codes
         (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix, section_count)
       values ($1, $2, $3, $4, $5, 'test', 'America/New_York', 'https://x.test', $4, $6)`,
      [abbr, jur, name, short, prefix, sections],
    );
  }
  await c.query(
    `insert into ml.law_counts (jurisdiction_id, abbr, local_today, code_sections, counted_at)
     values ($1, $2, $3, 7, now())`,
    [idB, abbrB, TODAY],
  );
  await addNode(idA, "AC 1", "title", null, "Abortion and health", { sortKey: "001" });
  await addNode(idA, "AC 1.1", "chapter", "AC 1", "Abortion access", { sortKey: "001.001" });
  await addNode(idA, "AC 1.1.1", "section", "AC 1.1", "Abortion clinic licenses", { sortKey: "001.001.001" });
  await addNode(idA, "AC 1.1.2", "section", "AC 1.1", "Tax credits", { sortKey: "001.001.002" });
  await addNode(idA, "AC 1.1.3", "section", "AC 1.1", "Abortion removed", {
    sortKey: "001.001.003",
    removed: true,
  });
  await addNode(idA, "AC 1.1.4", "section", "AC 1.1", null, { sortKey: "001.001.004" });
  await addNode(idB, "BC 1", "section", null, "Abortion reporting");
  await addNode(idB, "BC 2", "title", null, "Health");
  await addNode(idB, "BC 2.1", "section", "BC 2", "Abortion removed B", { removed: true });
});

afterAll(async () => {
  if (!c) return;
  await c.query(
    `delete from ingest.jobs where kind = 'index_text'
       and payload ->> 'bill_id' in
         (select id::text from core.bills where jurisdiction_id = any($1::text[]))`,
    [jurIds],
  );
  await c.query(
    `delete from core.bill_actions where bill_id in
       (select id from core.bills where jurisdiction_id = any($1::text[]))`,
    [jurIds],
  );
  await c.query("delete from core.bills where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from core.statute_codes where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from ml.law_counts where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from core.sessions where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from core.chambers where jurisdiction_id = any($1::text[])", [jurIds]);
  await c.query("delete from core.jurisdictions where id = any($1::text[])", [jurIds]);
  await c.end();
});

describe.sequential("topic comparison reads (K-951)", () => {
  it("groups stages by session openness and windows by two-year periods", () => {
    expect(groupOf("enacted", false)).toBe("enacted");
    expect(groupOf("enacted", true)).toBe("enacted");
    expect(groupOf("introduced", true)).toBe("open");
    expect(groupOf("passed_origin", false)).toBe("ended");
    expect(groupOf("vetoed", true)).toBe("ended");
    expect(groupOf("dead", true)).toBe("ended");
    expect(windowOf({ startDate: "2025-01-13", identifier: "anything" })).toBe("2025-2026");
    expect(windowOf({ startDate: "2026-01-05", identifier: "2026-1st-special" })).toBe("2025-2026");
    expect(windowOf({ startDate: "2024-06-01", identifier: "x" })).toBe("2023-2024");
    expect(windowOf({ startDate: null, identifier: "2027-2028" })).toBe("2027-2028");
    expect(windowOf({ start_date: "2025-02-01", identifier: "57th-2nd-regular" })).toBe("2025-2026");
    expect(windowOf({ startDate: null, identifier: "104th" })).toBeNull();
  });

  it("returns cube cells for open, over, undated, unicameral, appointment, and removed bills", async () => {
    const cube = await withPublic((client) => topicCube(client, Q, TODAY));
    expect(cube.loaded.map((l) => l.abbr)).toEqual(expect.arrayContaining([abbrA, abbrB, abbrC]));
    expect(cube.loaded.find((l) => l.abbr === abbrA)).toMatchObject({
      abbr: abbrA,
      name: nameA,
      kind: "state",
      timeZone: "America/Los_Angeles",
    });
    expect(cube.windows).toEqual(["2025-2026", "2023-2024"]);

    const cell = (abbr: string, group: Group, window: string | null, chamber: string) =>
      cube.cells.find(
        (x) => x.abbr === abbr && x.group === group && x.window === window && x.chamber === chamber,
      );
    expect(cell(abbrA, "enacted", "2025-2026", "lower")).toMatchObject({ bills: 1, latest: "2026-03-10" });
    expect(cell(abbrA, "open", "2025-2026", "lower")).toMatchObject({ bills: 1, latest: "2026-05-05" });
    expect(cell(abbrA, "ended", "2025-2026", "lower")).toMatchObject({ bills: 2, latest: "2026-06-01" });
    expect(cell(abbrA, "ended", "2023-2024", "lower")).toMatchObject({ bills: 2, latest: "2024-03-01" });
    expect(cell(abbrB, "open", null, "lower")).toMatchObject({ bills: 1, latest: "2025-09-01" });
    expect(cell(abbrB, "ended", null, "upper")).toMatchObject({ bills: 1 });
    expect(cell(abbrB, "open", "2025-2026", "upper")).toMatchObject({ bills: 1, latest: "2026-07-01" });
    expect(cell(abbrC, "open", "2025-2026", "other")).toMatchObject({ bills: 1 });
    expect(cell(abbrC, "enacted", "2025-2026", "other")).toMatchObject({ bills: 1 });
    expect(cell(abbrC, "ended", "2023-2024", "other")).toMatchObject({ bills: 1 });

    const totals = (abbr: string) => {
      const r = { enacted: 0, open: 0, ended: 0 };
      for (const x of cube.cells.filter((y) => y.abbr === abbr)) r[x.group] += x.bills;
      return r;
    };
    expect(totals(abbrA)).toEqual({ enacted: 2, open: 2, ended: 5 });
    expect(totals(abbrB)).toEqual({ enacted: 1, open: 2, ended: 4 });
    expect(totals(abbrC)).toEqual({ enacted: 1, open: 1, ended: 1 });
  });

  it("names one bill of each legislature, one that says so in its title before a newer one that does not (K-1205)", async () => {
    await c.query("begin");
    try {
      await c.query("update core.bills set description = 'Also funds abortion coverage', last_action_on = '2026-12-01' where id = $1", [billBudget]);
      const mine = (await newestBills(c, "abortion")).filter((b) => [abbrA, abbrB].includes(b.abbr));
      expect(mine.map((b) => [b.abbr, b.title])).toEqual([[abbrA, "Abortion special session"], [abbrB, "Abortion no year"]]);
      expect(mine[0]!.path).toMatch(new RegExp(`^/bills/${abbrA}/`));
    } finally {
      await c.query("rollback");
    }
  });

  it("knows which two-year periods each legislature's bills are held for (K-1205)", async () => {
    const held = (await withPublic(heldPeriods)).filter((h) => h.abbr === abbrA || h.abbr === abbrB);
    expect(held).toEqual([
      { abbr: abbrA, window: "2023-2024" }, { abbr: abbrB, window: "2023-2024" },
      { abbr: abbrA, window: "2025-2026" }, { abbr: abbrB, window: "2025-2026" },
    ]);
  });

  it("counts headings, code sizes, and missing codes", async () => {
    const headings = await withPublic((client) => topicHeadings(client, HQ));
    expect(headings.counts).toEqual(
      expect.arrayContaining([
        { abbr: abbrA, headings: 3 },
        { abbr: abbrB, headings: 1 },
      ]),
    );
    expect(headings.counts.find((x) => x.abbr === abbrC)).toBeUndefined();
    expect(headings.codes).toEqual(
      expect.arrayContaining([
        { abbr: abbrA, sections: 5, headed: true },
        { abbr: abbrB, sections: 7, headed: true },
      ]),
    );
    expect(headings.missing).toContainEqual({ abbr: abbrC, name: nameC });

    // Counts agree with the sections list, and containers come before sections.
    for (const row of headings.counts) {
      const sections = await withPublic((client) =>
        topicSections(client, { q: HQ, abbr: row.abbr, page: 1, pageSize: 50 }),
      );
      expect(sections.total).toBe(row.headings);
      expect(sections.rows).toHaveLength(row.headings);
    }
    const sections = await withPublic((client) =>
      topicSections(client, { q: HQ, abbr: abbrA, page: 1, pageSize: 10 }),
    );
    expect(sections.rows.map((r) => r.kind)).toEqual(["title", "chapter", "section"]);
    expect(sections.rows.map((r) => r.cite)).toEqual(["AC 1", "AC 1.1", "AC 1.1.1"]);
    for (const row of sections.rows) {
      expect(row.href.startsWith(`/law/${abbrA}/`)).toBe(true);
    }
    const page2 = await withPublic((client) =>
      topicSections(client, { q: HQ, abbr: abbrA, page: 2, pageSize: 2 }),
    );
    expect(page2.total).toBe(3);
    expect(page2.rows.map((r) => r.cite)).toEqual(["AC 1.1.1"]);
    for (const missing of headings.missing) {
      const none = await withPublic((client) =>
        topicSections(client, { q: HQ, abbr: missing.abbr, page: 1, pageSize: 10 }),
      );
      expect(none.total).toBe(0);
    }
  });

  it("turns the cube into sorted state rows with filters and headings", async () => {
    const cube = await withPublic((client) => topicCube(client, Q, TODAY));
    const headings = await withPublic((client) => topicHeadings(client, HQ));
    const rows = stateRows(cube, headings, {}, "total");
    // Every loaded legislature gets a row, and other test files add their own to the shared
    // database, so the order is checked among this file's three.
    const own = <R extends { abbr: string }>(all: readonly R[]) =>
      all.filter((r) => [abbrA, abbrB, abbrC].includes(r.abbr));
    expect(rows.map((r) => r.abbr).sort()).toEqual(cube.loaded.map((l) => l.abbr).sort());
    const byAbbr = Object.fromEntries(rows.map((r) => [r.abbr, r]));
    expect(byAbbr[abbrA]).toMatchObject({
      abbr: abbrA,
      name: nameA,
      enacted: 2,
      open: 2,
      ended: 5,
      total: 9,
      latest: "2026-06-01",
      headings: 3,
    });
    expect(byAbbr[abbrB]).toMatchObject({ enacted: 1, open: 2, ended: 4, total: 7, headings: 1 });
    expect(byAbbr[abbrC]).toMatchObject({ enacted: 1, open: 1, ended: 1, total: 3, headings: null });
    expect(own(rows).map((r) => r.abbr)).toEqual([abbrA, abbrB, abbrC]);

    const windowed = stateRows(cube, headings, { window: "2023-2024" }, "total");
    expect(windowed.find((r) => r.abbr === abbrA)!.total).toBe(3);
    expect(windowed.find((r) => r.abbr === abbrB)!.total).toBe(2);
    const upper = stateRows(cube, headings, { chamber: "upper" }, "total");
    expect(upper.find((r) => r.abbr === abbrA)!.total).toBe(3);
    const open = stateRows(cube, headings, { status: "open" }, "total");
    expect(open.find((r) => r.abbr === abbrA)!.total).toBe(2);
    expect(open.find((r) => r.abbr === abbrB)!.total).toBe(2);
    expect(open.find((r) => r.abbr === abbrC)!.total).toBe(1);
    expect(open.find((r) => r.abbr === abbrA)!.enacted).toBe(2);

    const kratom = interpretTopic("kratom").bills;
    const kcube = await withPublic((client) => topicCube(client, kratom, TODAY));
    const krows = own(stateRows(kcube, headings, {}, "total"));
    expect(krows.map((r) => r.abbr)).toEqual([abbrC, abbrA, abbrB]);
    expect(krows[0]!.total).toBe(1);
    expect(krows[1]!.total).toBe(0);
    const byName = own(stateRows(kcube, headings, {}, "name"));
    expect(byName.map((r) => r.abbr)).toEqual([abbrA, abbrB, abbrC]);
  });

  it("makes topicBills agree with every stateRows sum, including appointments and removed bills", async () => {
    const cube = await withPublic((client) => topicCube(client, Q, TODAY));
    const headings = await withPublic((client) => topicHeadings(client, HQ));
    const groups: (Group | undefined)[] = [undefined, "enacted", "open", "ended"];
    const windows: (string | undefined)[] = [undefined, ...cube.windows];
    const chambers: (("lower" | "upper") | undefined)[] = [undefined, "lower", "upper"];

    await withPublic(async (client) => {
      for (const group of groups) {
        for (const window of windows) {
          for (const chamber of chambers) {
            const filters: StateFilters = {};
            if (group) filters.status = group;
            if (window) filters.window = window;
            if (chamber) filters.chamber = chamber;
            const rows = stateRows(cube, headings, filters, "total");
            for (const row of rows) {
              const page = await topicBills(client, {
                q: Q,
                abbr: row.abbr,
                group,
                window,
                chamber,
                page: 1,
                pageSize: 1,
                today: TODAY,
              });
              expect(
                page.total,
                `${row.abbr} group=${group ?? "all"} window=${window ?? "all"} chamber=${chamber ?? "all"}`,
              ).toBe(row.total);
            }
          }
        }
      }

      // The appointment is counted like any other bill, and a removed bill is never shown.
      const appts = await topicBills(client, {
        q: Q,
        abbr: abbrA,
        group: "open",
        window: "2025-2026",
        chamber: "lower",
        page: 1,
        pageSize: 10,
        today: TODAY,
      });
      expect(appts.total).toBe(1);
      expect(appts.rows[0]!.id).toBe(billA4);

      const all = await topicBills(client, {
        q: Q,
        abbr: abbrA,
        page: 1,
        pageSize: 50,
        today: TODAY,
      });
      expect(all.total).toBe(9);
      expect(all.rows.some((r) => r.id === billA5)).toBe(false);
      const signed = all.rows.find((r) => r.id === billA1);
      expect(signed).toMatchObject({
        identifier: "HB 1",
        title: "Abortion access act",
        stage: "enacted",
        group: "enacted",
        session: "2025-2026",
        lastActionOn: "2026-03-10",
        lastAction: "Signed by Governor",
      });
      expect(signed!.href).toBe(`/bills/${abbrA}/2025-2026/hb-1`);

      // Ordering puts a title match first.
      const ordered = await topicBills(client, {
        q: Q,
        abbr: abbrC,
        page: 1,
        pageSize: 10,
        today: TODAY,
      });
      expect(ordered.rows.map((r) => r.title)).toEqual([
        "Abortion no chamber",
        "Abortion unicameral",
        "Resolution on health",
      ]);
    });
  });

  it("runs every interpreted query from the table without a SQL error", async () => {
    await withPublic(async (client) => {
      for (const sentence of SENTENCES) {
        const topic = interpretTopic(sentence);
        await topicCube(client, topic.bills, TODAY);
        await topicHeadings(client, topic.headings);
        await partCounts((q) => topicCube(client, q), topic.parts);
        await topicBills(client, {
          q: topic.bills,
          abbr: abbrA,
          page: 1,
          pageSize: 1,
          today: TODAY,
        });
        if (topic.headings) {
          await topicSections(client, { q: topic.headings, abbr: abbrA, page: 1, pageSize: 1 });
        }
      }
    });
  });

  it("drops full-text hits whose bill also matches the main query", async () => {
    const addText = async (billId: string, text: string) => {
      const version = await c.query<{ id: string }>(
        `insert into core.bill_versions
           (bill_id, source_version_key, version_label, version_date, ordinal, url,
            text_sha256, text_object_key)
         values ($1, $2, 'Original', '2026-01-01', 1, 'https://example.test/text',
                 sha256(convert_to($3, 'UTF8')), 'text/test')
         returning id`,
        [billId, `k951-${t}-${billId}`, text],
      );
      await c.query(
        `insert into core.bill_text_search
           (version_id, chunk, bill_id, session_id, stage, version_date, ordinal, latest,
            text_sha256, chunker, char_start, char_end, doc)
         values ($1, 0, $2, $3, 'introduced', '2026-01-01', 1, true,
                 sha256(convert_to($4, 'UTF8')), 1, 0, $5, to_tsvector('english', $4))`,
        [version.rows[0]!.id, billId, sAOpen, text, text.length],
      );
    };
    await addText(billA1, "abortion access clinic");
    await addText(billBudget, "abortion budget line");
    const out = await withPublic((client) =>
      topicFulltext(client, { q: Q, mainQuery: Q }),
    );
    expect(out.hits.some((h) => h.billId === billBudget)).toBe(true);
    expect(out.hits.some((h) => h.billId === billA1)).toBe(false);
  });

  it("gives the same full-text bills with kept, old, or no window dates", async () => {
    const search = (since?: (string | null)[]) =>
      withPublic((client) => searchBillText({ client }, { q: Q, since }));
    const fresh = await search();
    expect(fresh.hits.length).toBeGreaterThan(0);
    const kept = await withPublic((client) => textWindows(client));
    expect(kept).toHaveLength(WINDOWS.length);
    for (const since of [kept, WINDOWS.map(() => "2001-01-01"), WINDOWS.map(() => "2999-01-01"), WINDOWS.map(() => null)])
      expect(await search(since)).toEqual(fresh);
  });

  it("counts bills per part alone", async () => {
    const part = (key: string, term: string): TopicPart => ({
      key,
      label: term,
      terms: [term],
      headings: [term],
      local: false,
      curated: false,
    });
    const counts = await withPublic((client) =>
      partCounts((q) => topicCube(client, q), [part("abortion", "abortion"), part("none", `zz${t}notopic`), part("empty", "")]),
    );
    expect(counts).toEqual([
      { key: "abortion", bills: 15 },
      { key: "none", bills: 0 },
      { key: "empty", bills: 0 },
    ]);
  });

  it("applies the page filters to partCounts so each count matches its page total", async () => {
    const part = interpretTopic("abortion").parts[0]!;
    const q = billsQuery([part]);
    const groups: (Group | undefined)[] = [undefined, "enacted", "open", "ended"];
    const windows: (string | undefined)[] = [undefined, "2025-2026", "2023-2024"];
    const chambers: (("lower" | "upper") | undefined)[] = [undefined, "lower", "upper"];
    await withPublic(async (client) => {
      const cube = await topicCube(client, q, TODAY);
      const seen = new Set<string>();
      for (const status of groups) {
        for (const window of windows) {
          for (const chamber of chambers) {
            const filters: StateFilters = {};
            if (status) filters.status = status;
            if (window) filters.window = window;
            if (chamber) filters.chamber = chamber;
            const total = stateRows(cube, { counts: [], codes: [] }, filters, "total").reduce(
              (n, r) => n + r.total,
              0,
            );
            const counts = await partCounts((q) => topicCube(client, q, TODAY), [part], filters);
            expect(
              counts,
              `status=${status ?? "all"} window=${window ?? "all"} chamber=${chamber ?? "all"}`,
            ).toEqual([{ key: part.key, bills: total }]);
            seen.add(`${status ?? "all"}|${window ?? "all"}|${chamber ?? "all"}`);
          }
        }
      }
      expect(seen.size).toBe(4 * 3 * 3);
    });
  });
});
