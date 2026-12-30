// K-385 (decision 0448): the bill text search query and its passages, against the local
// database. Core rows are written as the superuser (AGENTS.md rule 2 keeps the normalizer the only
// writer in production): bills, versions, their sections (the stored text the bill text page
// prints), and index rows made with the same to_tsvector('english', ...) the indexer's insert
// uses (services/ingest/src/kestrel_ingest/text/search_index.py). Reads run as kestrel_web in a
// transaction, as readPublic gives them. Every searched word carries this file's random tag, so
// other rows in the shared database never match.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  PASSAGE_BYTES,
  START,
  STOP,
  clipBytes,
  searchBillText,
  textPassages,
  textQuery,
  type TextSearchOptions,
} from "@/lib/data/textSearch";
import { admin, tag, webClient } from "./fixtures";

const t = tag();
// Words no other text holds: a letter run with the tag in it is one token to the parser.
const w = (word: string) => `${word}${t}`;
const ESTUARY = w("estuary");
const HERON = w("heron");
const PELICAN = w("pelican");
const COMMON = w("common");
const ABSENT = w("absent");

const jurA = `ocd-jurisdiction/test:k385a-${t}/government`;
const jurB = `ocd-jurisdiction/test:k385b-${t}/government`;
const abbrA = `ka${t}`;
const abbrB = `kb${t}`;

type Made = { billId: string; versionIds: string[] };
const bills: Record<string, Made> = {};
let web: Client;

/** A bill with versions; each version's text becomes its sections and its index row. */
async function makeBill(
  c: Client,
  key: string,
  jur: string,
  sessionId: string,
  number: number,
  stage: string,
  texts: string[],
): Promise<void> {
  const b = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
     values ($1, $2, 'HB', $3, $4, $5, $6, '\\x00', now()) returning id`,
    [jur, sessionId, number, `HB ${number}`, `Test bill ${key}`, stage],
  );
  const billId = b.rows[0]!.id;
  const versionIds: string[] = [];
  for (const [i, text] of texts.entries()) {
    const v = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, version_date, ordinal, url, text_sha256, text_object_key)
       values ($1, $2, $3, $4, $5, $6, sha256(convert_to($7, 'UTF8')), 'text/test') returning id`,
      [billId, `v${i}`, i === 0 ? "Original" : "Substitute", `2027-0${i + 1}-15`, i + 1, `https://example.test/${t}/${key}/${i}`, text],
    );
    const versionId = v.rows[0]!.id;
    versionIds.push(versionId);
    // One section holding the whole text (char_start 0), as a resolution with no numbered sections.
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Text', 'none', $2, 0, $3)`,
      [versionId, text, text.length],
    );
    await c.query(
      `insert into core.bill_text_search (version_id, chunk, bill_id, session_id, stage, version_date, ordinal, latest,
                                          text_sha256, chunker, char_start, char_end, doc)
       values ($1, 0, $2, $3, $4, $5, $6, $7, sha256(convert_to($8, 'UTF8')), 1, 0, $9, to_tsvector('english', $8))`,
      [versionId, billId, sessionId, stage, `2027-0${i + 1}-15`, i + 1, i === texts.length - 1, text, text.length],
    );
  }
  bills[key] = { billId, versionIds };
}

async function search(o: TextSearchOptions) {
  await web.query("begin");
  try {
    return await searchBillText({ client: web }, o);
  } finally {
    await web.query("commit");
  }
}

async function passages(q: string, hits: Parameters<typeof textPassages>[2]) {
  await web.query("begin");
  try {
    return await textPassages({ client: web }, q, hits);
  } finally {
    await web.query("commit");
  }
}

const filler = (n: number) => Array.from({ length: n }, (_, i) => `The department shall report item ${i}.`).join(" ");

beforeAll(async () => {
  const c = await admin();
  try {
    for (const [jur, abbr] of [
      [jurA, abbrA],
      [jurB, abbrB],
    ] as const) {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jur, `Test ${abbr}`, abbr],
      );
    }
    const session = async (jur: string, identifier: string) =>
      (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, $2, $2, 'biennium', true, '2027-01-11') returning id`,
          [jur, identifier],
        )
      ).rows[0]!.id;
    const a27 = await session(jurA, "2027-2028");
    const a25 = await session(jurA, "2025-2026");
    const b27 = await session(jurB, "2027-2028");
    // Bill "two": the original names the estuary five times, the substitute once.
    await makeBill(c, "two", jurA, a27, 1, "passed_origin", [
      `${filler(3)} The ${ESTUARY} ${ESTUARY} ${ESTUARY} ${ESTUARY} ${ESTUARY} restoration account. ${COMMON}`,
      `${filler(3)} A ${ESTUARY} grant program for the ${HERON} rookery. ${COMMON}`,
    ]);
    // A long text: the match sits far from the start, past any passage bound.
    await makeBill(c, "long", jurA, a25, 2, "enacted", [
      `${filler(400)} Brown ${PELICAN} nesting sites are protected under this act. ${filler(400)} ${COMMON}`,
    ]);
    await makeBill(c, "other", jurB, b27, 3, "in_committee", [`${filler(2)} ${ESTUARY} cleanup. ${COMMON}`]);
    // Paging: 22 more bills holding the common word.
    for (let i = 0; i < 22; i++) {
      await makeBill(c, `p${i}`, jurB, b27, 100 + i, "introduced", [`${filler(1)} ${COMMON} number ${i}.`]);
    }
  } finally {
    await c.end();
  }
  web = await webClient();
});

afterAll(async () => {
  const c = await admin();
  try {
    const ids = Object.values(bills).map((b) => b.billId);
    await c.query("delete from core.bills where jurisdiction_id = any($1::text[])", [[jurA, jurB]]);
    await c.query("delete from core.sessions where jurisdiction_id = any($1::text[])", [[jurA, jurB]]);
    await c.query("delete from core.jurisdictions where id = any($1::text[])", [[jurA, jurB]]);
    // The trigger on core.bill_versions queued an index_text job for each bill.
    await c.query("delete from ingest.jobs where kind = 'index_text' and payload ->> 'bill_id' = any($1::text[])", [ids]);
  } finally {
    await c.end();
  }
  await web?.end();
});

describe("textQuery", () => {
  it("collapses spaces, drops control characters and caps the length", () => {
    expect(textQuery('  "metric\u0000 tons"\n fuel ')).toBe('"metric tons" fuel');
    expect(textQuery(null)).toBe("");
    expect(textQuery("x".repeat(500))).toHaveLength(200);
  });
});

describe("searchBillText", () => {
  it("finds a word, a quoted phrase, and nothing for a word no text holds", async () => {
    const r = await search({ q: ESTUARY, versions: "all" });
    expect(new Set(r.hits.map((h) => h.billId))).toEqual(new Set([bills.two!.billId, bills.other!.billId]));
    const phrase = await search({ q: `"${ESTUARY} grant"`, versions: "all" });
    expect(phrase.hits.map((h) => h.versionId)).toEqual([bills.two!.versionIds[1]]);
    expect((await search({ q: `"grant ${ESTUARY}"`, versions: "all" })).hits).toEqual([]);
    expect((await search({ q: ABSENT, versions: "all" })).total).toBe(0);
    expect((await search({ q: `${ESTUARY} ${ABSENT}`, versions: "all" })).hits).toEqual([]);
    expect((await search({ q: `${ESTUARY} -${HERON}`, versions: "all" })).hits.map((h) => h.billId)).toContain(
      bills.other!.billId,
    );
  });

  it("finds nothing for stop words alone", async () => {
    expect(await search({ q: "the of and" })).toMatchObject({ hits: [], total: 0, more: false });
  });

  it("returns a bill once: its newest version with latest, its best-matching with all", async () => {
    const latest = await search({ q: ESTUARY, abbr: abbrA });
    expect(latest.hits).toHaveLength(1);
    expect(latest.hits[0]).toMatchObject({ billId: bills.two!.billId, versionId: bills.two!.versionIds[1], latest: true });
    const all = await search({ q: ESTUARY, abbr: abbrA, versions: "all" });
    expect(all.hits).toHaveLength(1);
    // The original names the word five times, so it matches best.
    expect(all.hits[0]).toMatchObject({ billId: bills.two!.billId, versionId: bills.two!.versionIds[0], latest: false });
    expect(all.hits[0]!.path).toBe(`/bills/${abbrA}/2027-2028/hb-1`);
  });

  it("filters by legislature, session and stage", async () => {
    const ids = async (o: Partial<TextSearchOptions>) =>
      (await search({ q: COMMON, versions: "all", pageSize: 50, ...o })).hits.map((h) => h.billId).sort();
    expect(await ids({ abbr: abbrA })).toEqual([bills.long!.billId, bills.two!.billId].sort());
    expect(await ids({ abbr: abbrA.toUpperCase(), session: "2025-2026" })).toEqual([bills.long!.billId]);
    expect(await ids({ abbr: abbrA, session: "1999-2000" })).toEqual([]);
    expect(await ids({ stages: ["enacted"] })).toEqual([bills.long!.billId]);
    expect(await ids({ abbr: abbrB, stages: ["in_committee", "passed_origin"] })).toEqual([bills.other!.billId]);
  });

  it("pages stably: pages do not overlap, cover every bill, and repeat the same", async () => {
    const seen: string[] = [];
    let total = 0;
    for (let page = 1; page <= 4; page++) {
      const r = await search({ q: COMMON, page, pageSize: 7 });
      total = r.total;
      expect(r.more).toBe(false);
      expect(r.hits.length).toBe(Math.max(0, Math.min(7, 25 - (page - 1) * 7)));
      seen.push(...r.hits.map((h) => h.billId));
      expect((await search({ q: COMMON, page, pageSize: 7 })).hits).toEqual(r.hits);
    }
    expect(total).toBe(25);
    expect(new Set(seen).size).toBe(25);
    const past = await search({ q: COMMON, page: 9, pageSize: 7 });
    expect(past).toMatchObject({ hits: [], total: 25 });
  });
});

describe("textPassages", () => {
  it("marks the matched word in context, within the byte bound", async () => {
    const r = await search({ q: PELICAN });
    const got = await passages(PELICAN, r.hits);
    const p = got.get(bills.long!.versionIds[0]!);
    expect(p?.text).toContain(`${START}${PELICAN}${STOP}`);
    expect(p?.text).toMatch(/nesting/);
    expect(new TextEncoder().encode(p!.text).length).toBeLessThanOrEqual(PASSAGE_BYTES);
  });

  it("marks each word of a phrase", async () => {
    const q = `"${ESTUARY} grant program"`;
    const r = await search({ q, versions: "all" });
    const p = (await passages(q, r.hits)).get(bills.two!.versionIds[1]!);
    expect(p?.text).toContain(`${START}${ESTUARY}${STOP} ${START}grant${STOP} ${START}program${STOP}`);
    expect(new TextEncoder().encode(p!.text).length).toBeLessThanOrEqual(PASSAGE_BYTES);
  });

  it("gives no passage for a text with no match", async () => {
    const v = bills.long!.versionIds[0]!;
    const got = await passages(HERON, [{ versionId: v, charStart: 0, charEnd: 100_000 }]);
    expect(got.get(v)).toBeNull();
  });
});

describe("clipBytes", () => {
  it("cuts at a word under the bound and closes an open mark", () => {
    const s = `alpha beta ${START}gamma${STOP} delta épsilon ${"word ".repeat(200)}`;
    const { text, clipped } = clipBytes(s, 40);
    expect(clipped).toBe(true);
    expect(new TextEncoder().encode(text).length).toBeLessThanOrEqual(37);
    expect(clipBytes("short", 40)).toEqual({ text: "short", clipped: false });
    const open = clipBytes(`${START}${"y".repeat(60)}`, 30).text;
    expect(open.startsWith(START) && open.endsWith(STOP)).toBe(true);
    expect(new TextEncoder().encode(open).length).toBeLessThanOrEqual(27);
  });
});
