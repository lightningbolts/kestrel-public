// K-758 (decision 0721): a code's only live root holds the same bills as the whole code, but its
// links are the whole code's links: California's "Cal. Code" names 255,852 links, and counting
// them through the ancestors GIN index took 3.9 s in production. Such a root now reads
// core.statute_code_bills exactly as the whole-code path does, so its bills and total stay the
// same and the page stays under the web role's 2 s statement timeout. A code with several roots
// keeps the walking path, and each root lists only its own bills. Core rows are written as the
// superuser, standing in for the normalizer; reads go through kestrel_web.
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
/** The bills under the first root, in link order: HB 1 to 3 and the second session's HB 4 and 5. */
let rootBillIds: string[] = [];
/** The bill that changes the second root, added once the code has two roots. */
let waterBillId: string;

// One root with two titles, and sections whose cites are no text prefix of the root:
// "Cal. Code" is no prefix of "Cal. Penal Code § 1", as in California's real code.
const ROOT = "Cal. Code";
const PENAL = "Cal. Penal Code";
const VEHICLE = "Cal. Veh. Code";
const PENAL_1 = "Cal. Penal Code § 1";
const PENAL_2 = "Cal. Penal Code § 2";
const VEHICLE_1 = "Cal. Veh. Code § 1";

// A second root, added later, so the code has two roots and keeps the walking path.
const WATER_ROOT = "Cal. Water Code";
const WATER = "Cal. Water Code Div. 1";
const WATER_1 = "Cal. Water Code § 1";

const NODES: [cite: string, level: string, parent: string | null][] = [
  [ROOT, "title", null],
  [PENAL, "title", ROOT],
  [VEHICLE, "title", ROOT],
  [PENAL_1, "section", PENAL],
  [PENAL_2, "section", PENAL],
  [VEHICLE_1, "section", VEHICLE],
];

// The ancestors the loader stores for each link: parent first, up to the root.
const ANCESTORS: Record<string, string[]> = {
  [PENAL_1]: [PENAL, ROOT],
  [PENAL_2]: [PENAL, ROOT],
  [VEHICLE_1]: [VEHICLE, ROOT],
};

async function addNode(
  cite: string,
  level: string,
  parent: string | null,
): Promise<void> {
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     values ($1, $2, $3, $4, $2, $2, 'https://x.test', 'https://x.test')`,
    [core.jurisdictionId, cite, level, parent],
  );
}

async function addSection(versionId: string): Promise<string> {
  const s = await c.query<{ id: string }>(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
    [versionId],
  );
  return s.rows[0]!.id;
}

/** A bill's newest version and its first section, so its link names both. */
async function addVersionSection(billId: string): Promise<[string, string]> {
  const v = await c.query<{ id: string }>(
    `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
     values ($1, 'v1', 'Original', 1, 'https://example.test/v.pdf') returning id`,
    [billId],
  );
  return [v.rows[0]!.id, await addSection(v.rows[0]!.id)];
}

/** A bill that changes `cite`, with the ancestors the loader stores, and its code-bills row. */
async function addBill(
  billId: string,
  cite: string,
  ancestors: string[],
  versionId: string,
  sectionId: string,
): Promise<void> {
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
     values ($1, $2, 'amends', $3, $4, $5, $6::text[])`,
    [core.jurisdictionId, cite, billId, versionId, sectionId, ancestors],
  );
  // What store.refresh_code_bills writes: one row per bill that changes the code, with the bill's
  // session.
  await c.query(
    `insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id)
     select $1, b.id, b.session_id from core.bills b where b.id = $2`,
    [core.jurisdictionId, billId],
  );
}

async function nodeAt(cite: string): Promise<StatuteNode> {
  return (await statuteNode(web, code, cite))!.at(-1)!;
}

/** Every page of `statuteBills` for one node and filter, carrying the cursor as the page does. */
async function pages(
  node: StatuteNode | null,
  sessionId: string | null,
  exclude: string | null,
  limit: number,
): Promise<{ rows: StatuteBill[]; total: number }[]> {
  const out: { rows: StatuteBill[]; total: number }[] = [];
  let after: string | null = null;
  for (let n = 0; n < 20; n++) {
    const got = await statuteBills(web, code, node, limit, sessionId, after, exclude);
    out.push(got);
    if (got.rows.length < limit) break;
    after = got.rows.at(-1)!.billId;
  }
  return out;
}

/**
 * The SQL texts `statuteBills` sends, from a client that runs nothing. `onlyRoot` is the answer the
 * single-root probe gets, so the same seed yields either path.
 */
async function sent(
  node: StatuteNode | null,
  onlyRoot: boolean,
): Promise<string[]> {
  const texts: string[] = [];
  const capture = {
    query: async (text: string) => {
      texts.push(text);
      return { rows: text.includes("as only") ? [{ only: onlyRoot }] : [] };
    },
  } as unknown as Client;
  await statuteBills(capture, code, node, 10, null);
  return texts.filter((text) => !text.includes("as only"));
}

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

  // Two more bills in a second session, so a session filter and a cursor page change the rows.
  const later: string[] = [];
  for (const [n, day] of [
    [4, "2027-03-01"],
    [5, "2027-03-05"],
  ] as const) {
    const bill = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4, $5, 'A bill', 'introduced', '2027-01-12', $6, '\\x00', now())
         returning id`,
        [j, newer, core.lower, n, `HB ${n}`, day],
      )
    ).rows[0]!.id;
    later.push(bill);
  }

  for (const [cite, level, parent] of NODES) await addNode(cite, level, parent);

  // HB 1 to 3 are the fixture's bills; HB 4 and 5 are the second session's. Each links to one
  // section of a title under the only root.
  const links: [billId: string, cite: string][] = [
    [core.bills[0]!.id, PENAL_1],
    [core.bills[1]!.id, PENAL_2],
    [core.bills[2]!.id, VEHICLE_1],
    [later[0]!, PENAL_1],
    [later[1]!, VEHICLE_1],
  ];
  for (const [i, [billId, cite]] of links.entries()) {
    // The fixture's first bill already has a version (its roll call's); the rest get their own.
    const [versionId, sectionId] =
      i === 0
        ? [core.versionId, await addSection(core.versionId)]
        : await addVersionSection(billId);
    await addBill(billId, cite, ANCESTORS[cite]!, versionId, sectionId);
  }
  rootBillIds = [core.bills[0]!.id, core.bills[1]!.id, core.bills[2]!.id, ...later];
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.statute_code_bills where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("a code with one root", () => {
  it("reads the same bills and total as the whole code, page by page", async () => {
    const root = await nodeAt(ROOT);
    // The root's cite is no text prefix of its sections, so only the stored ancestors name them.
    for (const [sessionId, exclude] of [
      [null, null],
      [older, null],
      [newer, null],
      [null, newer],
    ] as const) {
      const whole = await pages(null, sessionId, exclude, 2);
      expect(whole.flatMap((page) => page.rows).length).toBeGreaterThanOrEqual(2);
      expect(await pages(root, sessionId, exclude, 2)).toEqual(whole);
    }
  });

  it("sends the whole-code SQL, not the ancestors walk", async () => {
    const root = await nodeAt(ROOT);
    const once = await sent(root, true);
    expect(once).toEqual(await sent(null, false));
    expect(once.join("\n")).toContain("from core.statute_code_bills");
    expect(once.join("\n")).not.toContain("ancestors @>");
  });
});

describe("a code with two roots", () => {
  beforeAll(async () => {
    // The second root, its title and section, and one bill that changes it.
    await addNode(WATER_ROOT, "title", null);
    await addNode(WATER, "title", WATER_ROOT);
    await addNode(WATER_1, "section", WATER);
    waterBillId = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 6, 'HB 6', 'A bill', 'introduced', '2027-01-12', '2027-02-25', '\\x00', now())
         returning id`,
        [core.jurisdictionId, older, core.lower],
      )
    ).rows[0]!.id;
    const [versionId, sectionId] = await addVersionSection(waterBillId);
    await addBill(waterBillId, WATER_1, [WATER, WATER_ROOT], versionId, sectionId);
  });

  it("keeps the walking path, and each root lists only its own bills", async () => {
    const underRoot = (await statuteBills(web, code, await nodeAt(ROOT))).rows.map(
      (r) => r.billId,
    );
    const underWater = (await statuteBills(web, code, await nodeAt(WATER_ROOT))).rows.map(
      (r) => r.billId,
    );
    const whole = (await statuteBills(web, code, null)).rows.map((r) => r.billId);

    expect(underRoot.sort()).toEqual([...rootBillIds].sort());
    expect(underWater).toEqual([waterBillId]);
    expect(whole.sort()).toEqual([...rootBillIds, waterBillId].sort());
  });

  it("reads the root's links by their ancestors again", async () => {
    // The real database now has two live roots: the probe finds the other and the root walks.
    const { rows } = await web.query<{ only: boolean }>(
      `select not exists (
         select from core.statute_nodes r
          where r.jurisdiction_id = $1 and r.parent_cite is null
            and r.removed_at is null and r.cite <> $2) as only`,
      [core.jurisdictionId, ROOT],
    );
    expect(rows[0]!.only).toBe(false);
    const walk = (await sent(await nodeAt(ROOT), false)).join("\n");
    expect(walk).toContain("ancestors @>");
    expect(walk).not.toContain("from core.statute_code_bills");
  });
});
