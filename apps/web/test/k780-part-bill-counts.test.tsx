// K-780 (decision 0736): a large structural part counted and listed its bills from every link
// under it on each request. `/law/ca/CA-+Cal._Gov._Code` read 52,910 + 55,786 links for 5,119
// bills in 1.24 s on a quiet database, and one cold load in eleven passed the web role's 2 s
// statement timeout. The loader now stores a large part's bills in core.statute_part_bills, and
// `statuteBills` reads them when the part has rows there. A part with no rows (every part before the
// first rebuild after deploy, and every small part) reads its links as before. This test seeds a
// part whose sections its cite does not text-prefix, links across two sessions, an unstored cite
// that only the cite's text prefix finds, a removed bill, and a sibling part's bill, then checks the
// same rows and `total` with and without the stored rows, for every session filter, page by page.
// Core rows are written as the superuser, standing in for the normalizer; reads go through
// kestrel_web.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CODES,
  statuteBills,
  statuteNode,
  type Code,
  type StatuteBill,
  type StatuteNode,
} from "@/lib/data/statutes";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
let web: Client;
let code: Code;
let older: string;
let newer: string;
/** Every bill the part's links name, the removed one included. */
let partBillIds: string[] = [];
/** The bill that changes only the sibling part. */
let siblingBillId: string;
/** A bill marked removed: the page leaves it out on both paths. */
let removedBillId: string;

// Two roots, so the part's root is never read as the whole code (decision 0721). The part,
// "Cal. Gov. Code T. 1", is no text prefix of its sections ("Cal. Gov. Code § 1"), as in
// California's real code, so only the stored ancestors name them.
const ROOT = "Cal. Code";
const OTHER_ROOT = "Cal. Const.";
const PART = "Cal. Gov. Code T. 1";
const DIV = "Cal. Gov. Code T. 1 Div. 1";
const SIBLING = "Cal. Gov. Code T. 2";
const GOV_1 = "Cal. Gov. Code § 1";
const GOV_2 = "Cal. Gov. Code § 2";
const GOV_9 = "Cal. Gov. Code § 9";
// No node holds this cite; only the part's text prefix ("Cal. Gov. Code T. 1.") finds its link.
const UNSTORED = "Cal. Gov. Code T. 1.5";

const NODES: [cite: string, level: string, parent: string | null][] = [
  [ROOT, "title", null],
  [OTHER_ROOT, "title", null],
  [PART, "title", ROOT],
  [DIV, "title", PART],
  [SIBLING, "title", ROOT],
  [GOV_1, "section", DIV],
  [GOV_2, "section", PART],
  [GOV_9, "section", SIBLING],
];

// The ancestors the loader stores for each link: parent first, up to the root.
const ANCESTORS: Record<string, string[]> = {
  [GOV_1]: [DIV, PART, ROOT],
  [GOV_2]: [PART, ROOT],
  [GOV_9]: [SIBLING, ROOT],
  [UNSTORED]: [],
};

async function addNode(cite: string, level: string, parent: string | null): Promise<void> {
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     values ($1, $2, $3, $4, $2, $2, 'https://x.test', 'https://x.test')`,
    [core.jurisdictionId, cite, level, parent],
  );
}

async function addSection(versionId: string, ordinal: number): Promise<string> {
  const s = await c.query<{ id: string }>(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
     values ($1, $2, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
    [versionId, ordinal],
  );
  return s.rows[0]!.id;
}

const versions = new Map<string, string>();
let ordinal = 100;

/** The bill's version (made once per bill) and a new section of it, so each link names both. */
async function versionSection(billId: string): Promise<[string, string]> {
  let versionId = versions.get(billId);
  if (!versionId) {
    if (billId === core.bills[0]!.id) {
      // The fixture's first bill already has a version (its roll call's).
      versionId = core.versionId;
    } else {
      const v = await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'v1', 'Original', 1, 'https://example.test/v.pdf') returning id`,
        [billId],
      );
      versionId = v.rows[0]!.id;
    }
    versions.set(billId, versionId);
  }
  return [versionId, await addSection(versionId, ordinal++)];
}

/** A link from `billId` to `cite` with the ancestors the loader stores. */
async function addLink(billId: string, cite: string): Promise<void> {
  const [versionId, sectionId] = await versionSection(billId);
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
     values ($1, $2, 'amends', $3, $4, $5, $6::text[])`,
    [core.jurisdictionId, cite, billId, versionId, sectionId, ANCESTORS[cite]!],
  );
}

async function addBill(
  session: string,
  n: number,
  lastActionOn: string,
): Promise<string> {
  return (
    await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4, $5, 'A bill', 'introduced', '2027-01-12', $6, '\\x00', now())
       returning id`,
      [core.jurisdictionId, session, core.lower, n, `HB ${n}`, lastActionOn],
    )
  ).rows[0]!.id;
}

/**
 * What store.refresh_part_bills writes for one part: each bill with a link that names the part
 * among its ancestors, or whose cite is the part's or extends it after a full stop or a space.
 * Removed bills stay in; the page leaves them out when it joins core.bills.
 */
async function storePart(cite: string): Promise<void> {
  await c.query(
    `insert into core.statute_part_bills (jurisdiction_id, cite, bill_id)
     select distinct $1, $2::text, l.bill_id from core.statute_bill_links l
      where l.jurisdiction_id = $1
        and (l.ancestors @> array[$2::text] or l.cite = $2
             or l.cite like $2 || '.%' or l.cite like $2 || ' %')
     on conflict do nothing`,
    [core.jurisdictionId, cite],
  );
}

async function unstore(): Promise<void> {
  await c.query("delete from core.statute_part_bills where jurisdiction_id = $1", [
    core.jurisdictionId,
  ]);
}

async function nodeAt(cite: string): Promise<StatuteNode> {
  return (await statuteNode(web, code, cite))!.at(-1)!;
}

type Page = { rows: StatuteBill[]; total: number };

/** Every page of `statuteBills` for one node and filter, carrying the cursor as the page does. */
async function pages(
  node: StatuteNode,
  sessionId: string | null,
  exclude: string | null,
  limit: number,
): Promise<Page[]> {
  const out: Page[] = [];
  let after: string | null = null;
  for (let n = 0; n < 20; n++) {
    const got = await statuteBills(web, code, node, limit, sessionId, after, exclude);
    out.push(got);
    if (got.rows.length < limit) break;
    after = got.rows.at(-1)!.billId;
  }
  return out;
}

const FILTERS = (): [string | null, string | null][] => [
  [null, null],
  [older, null],
  [newer, null],
  [null, newer],
  [null, older],
];

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  code = { ...CODES.wa!, abbr: `z${t}`, slugPrefix: "ZZ", jurisdictionId: j };
  older = (
    await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [j])
  ).rows[0]!.id;
  newer = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2029-2030', '2029-30 session', 'biennium', true, '2029-01-08') returning id`,
      [j],
    )
  ).rows[0]!.id;

  for (const [cite, level, parent] of NODES) await addNode(cite, level, parent);

  // HB 1 to 3 are the fixture's bills in the older session; HB 4 to 6 are the newer session's,
  // HB 7 is removed, and HB 8 changes only the sibling part.
  const hb4 = await addBill(newer, 4, "2027-03-01");
  const hb5 = await addBill(newer, 5, "2027-03-05");
  const hb6 = await addBill(newer, 6, "2027-03-05");
  removedBillId = await addBill(older, 7, "2027-03-09");
  await c.query("update core.bills set removed_at = now() where id = $1", [removedBillId]);
  siblingBillId = await addBill(older, 8, "2027-03-10");

  const [hb1, hb2, hb3] = core.bills.map((b) => b.id);
  const links: [billId: string, cite: string][] = [
    [hb1!, GOV_1],
    [hb1!, GOV_2], // one bill, two sections of the part: one row
    [hb2!, GOV_2],
    [hb3!, UNSTORED], // found only by the part's text prefix
    [hb4, GOV_1],
    [hb5, GOV_2],
    [hb6, UNSTORED],
    [hb6, GOV_9], // also changes the sibling: listed once, with only the part's cite
    [removedBillId, GOV_1],
    [siblingBillId, GOV_9],
  ];
  for (const [billId, cite] of links) await addLink(billId, cite);
  partBillIds = [hb1!, hb2!, hb3!, hb4, hb5, hb6, removedBillId];
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.statute_part_bills where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("a part's bills from stored rows", () => {
  it("lists the part's bills and none of its sibling's without stored rows", async () => {
    await unstore();
    const [page] = await pages(await nodeAt(PART), null, null, 50);
    const live = partBillIds.filter((id) => id !== removedBillId);
    expect(page!.rows.map((r) => r.billId).sort()).toEqual([...live].sort());
    expect(page!.total).toBe(live.length);
    // The bill that also changes the sibling shows only the part's cites.
    for (const row of page!.rows) expect(row.cites).not.toContain(GOV_9);
  });

  it("returns the same rows and total with and without them, page by page", async () => {
    for (const cite of [PART, DIV]) {
      const node = await nodeAt(cite);
      for (const [sessionId, exclude] of FILTERS()) {
        await unstore();
        const before = await pages(node, sessionId, exclude, 2);
        await storePart(PART);
        await storePart(DIV);
        const after = await pages(node, sessionId, exclude, 2);
        expect(after).toEqual(before);
      }
    }
    // The filters and the page size do split the rows, so the cursor is exercised.
    await unstore();
    const all = await pages(await nodeAt(PART), null, null, 2);
    expect(all.length).toBeGreaterThan(2);
  });

  it("reads the stored rows when the part has them", async () => {
    await unstore();
    await storePart(PART);
    // A stored row naming the sibling's bill is a witness: only the stored path can list it.
    await c.query(
      `insert into core.statute_part_bills (jurisdiction_id, cite, bill_id) values ($1, $2, $3)`,
      [core.jurisdictionId, PART, siblingBillId],
    );
    try {
      const got = await statuteBills(web, code, await nodeAt(PART), 50);
      expect(got.total).toBe(partBillIds.length); // six live part bills and the witness
      // The witness has no link under the part, so its row has no cite to list.
      expect(got.rows.map((r) => r.billId)).not.toContain(removedBillId);
    } finally {
      await unstore();
    }
  });

  it("keeps the links walk for a part with no stored rows", async () => {
    await unstore();
    await storePart(DIV);
    // DIV is stored, PART is not: PART counts its links live and still sees every bill.
    const got = await statuteBills(web, code, await nodeAt(PART), 50);
    expect(got.total).toBe(partBillIds.length - 1);
    await unstore();
  });

  it("sends one statement each for the count and the list, both with the walk", async () => {
    const texts: string[] = [];
    const capture = {
      query: async (text: string) => {
        texts.push(text);
        return { rows: [] };
      },
    } as unknown as Client;
    await statuteBills(capture, code, await nodeAt(PART), 10);
    expect(texts).toHaveLength(2);
    for (const text of texts) {
      expect(text).toContain("with recursive subtree");
      expect(text).toContain("from core.statute_part_bills");
      expect(text).toContain("ancestors @>");
    }
  });
});
