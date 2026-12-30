// K-756 (decision 0720): a structural part whose sections are not text-prefixed by its own cite
// lists its bills by the links' stored ancestor cites, not by walking every node under it.
// California's "Cal. Code" root holds 161,750 nodes and the old walk passed the web role's 2 s
// statement timeout. Until the first rebuild after deploy every ancestors array is empty, so the
// page must still fall back to the walk and show the same bills. Core rows are written as the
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

// One root with two chapters, and sections whose cites share no text with their root:
// "Cal. Code" is no prefix of "Cal. Penal Code § 1", as in California's real code.
const ROOT = "Cal. Code";
const PENAL = "Cal. Penal Code";
const VEHICLE = "Cal. Veh. Code";
const PENAL_1 = "Cal. Penal Code § 1";
const PENAL_2 = "Cal. Penal Code § 2";
const VEHICLE_1 = "Cal. Veh. Code § 1";

const NODES: [cite: string, level: string, parent: string | null][] = [
  [ROOT, "title", null],
  [PENAL, "chapter", ROOT],
  [VEHICLE, "chapter", ROOT],
  [PENAL_1, "section", PENAL],
  [PENAL_2, "section", PENAL],
  [VEHICLE_1, "section", VEHICLE],
];

// The ancestors the loader stores for each link, parent first up to the root.
const ANCESTORS: Record<string, string[]> = {
  [PENAL_1]: [PENAL, ROOT],
  [PENAL_2]: [PENAL, ROOT],
  [VEHICLE_1]: [VEHICLE, ROOT],
};

let versions: string[] = [];
let sections: string[] = [];

async function setAncestors(value: Record<string, string[]>): Promise<void> {
  await c.query("update core.statute_bill_links set ancestors = '{}' where jurisdiction_id = $1", [
    core.jurisdictionId,
  ]);
  for (const [cite, ancestors] of Object.entries(value)) {
    await c.query(
      `update core.statute_bill_links set ancestors = $3::text[]
        where jurisdiction_id = $1 and cite = $2`,
      [core.jurisdictionId, cite, ancestors],
    );
  }
}

async function node(cite: string): Promise<StatuteNode> {
  return (await statuteNode(web, code, cite))!.at(-1)!;
}

async function bills(cite: string): Promise<{ ids: string[]; total: number }> {
  const got = await statuteBills(web, code, await node(cite));
  return {
    ids: got.rows.map((r: StatuteBill) => r.billId).sort(),
    total: got.total,
  };
}

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  code = { ...CODES.wa!, abbr: `z${t}`, slugPrefix: "ZZ", jurisdictionId: j };

  // One version and one section per bill, so each link names its own.
  versions = [core.versionId];
  sections = [];
  for (const version of versions) {
    const s = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
      [version],
    );
    sections.push(s.rows[0]!.id);
  }
  for (const id of core.bills.slice(1).map((b) => b.id)) {
    const v = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v1', 'Original', 1, 'https://example.test/v.pdf') returning id`,
      [id],
    );
    versions.push(v.rows[0]!.id);
    const s = await c.query<{ id: string }>(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
      [v.rows[0]!.id],
    );
    sections.push(s.rows[0]!.id);
  }

  for (const [cite, level, parent] of NODES) {
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
       values ($1, $2, $3, $4, $2, $2, 'https://x.test', 'https://x.test')`,
      [j, cite, level, parent],
    );
  }
  for (const [i, cite] of [PENAL_1, PENAL_2, VEHICLE_1].entries()) {
    await c.query(
      `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id)
       values ($1, $2, 'amends', $3, $4, $5)`,
      [j, cite, core.bills[i]!.id, versions[i], sections[i]],
    );
  }
  await setAncestors(ANCESTORS);
});

afterAll(async () => {
  const j = core.jurisdictionId;
  await c.query("delete from core.statute_bill_links where jurisdiction_id = $1", [j]);
  await c.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
  await c.end();
  await web.end();
  await cleanup(t);
});

describe("statuteBills under a part whose cite is no prefix of its sections", () => {
  it("reads the stored ancestors, never the subtree, and keeps siblings apart", async () => {
    const root = await bills(ROOT);
    const penal = await bills(PENAL);
    const vehicle = await bills(VEHICLE);
    // Root: all three bills under either chapter.
    expect(root.total).toBe(3);
    expect(root.ids).toEqual(core.bills.map((b) => b.id).sort());
    // The penal chapter: its two sections, not the vehicle chapter's bill.
    expect(penal.total).toBe(2);
    expect(penal.ids).toEqual([core.bills[0]!.id, core.bills[1]!.id].sort());
    expect(penal.ids).not.toContain(core.bills[2]!.id);
    // The sibling chapter: only its own section.
    expect(vehicle).toEqual({ ids: [core.bills[2]!.id], total: 1 });
  });

  it("gives the same bills through the walk while ancestors are still empty", async () => {
    const filled = {
      root: await bills(ROOT),
      penal: await bills(PENAL),
      vehicle: await bills(VEHICLE),
    };
    await setAncestors({});
    const empty = {
      root: await bills(ROOT),
      penal: await bills(PENAL),
      vehicle: await bills(VEHICLE),
    };
    expect(empty).toEqual(filled);
    // A third call after the fill is put back reads the same too.
    await setAncestors(ANCESTORS);
    expect({
      root: await bills(ROOT),
      penal: await bills(PENAL),
      vehicle: await bills(VEHICLE),
    }).toEqual(filled);
  });
});
