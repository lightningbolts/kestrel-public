// K-1037 (decision 0907): search puts the right bill first. One test per problem of the task that
// is this branch's (K-1040, decision 0910, does the bill list's part of 2, and 3 and 4):
// 1. exact bill numbers rank Congress and each legislature's current session ahead of a session not
//    begun, and older sessions last, the same in Best match and in global search, paging cleanly;
// 2. in global search, a title whose match is past its one line shows the part holding it, and a
//    bill whose title holds no word names the field that matched;
// 5. a bill number with words finds that bill first, then word matches;
// 6. global search's word candidates are the newest matches and an exact title, not any 400.
// Review round (2026-12-24): a word as written is tested while candidates are gathered, in the
// number-with-words path, and on the short title; a future Congress ranks after current sessions;
// /bills reads a number with words by the same rule as global search.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DIALOG_TITLE_CHARS, excerptSegments } from "@/components/SearchDialog";
import { exactPlace } from "@/lib/data/billPlace";
import { countBills, listBills, listBillsInOrder } from "@/lib/data/public";
import { searchAll, splitBillNumber } from "@/lib/data/search";
import type { SearchItem } from "@/lib/search";
import { admin, tag } from "./fixtures";
import { US_ID } from "./shared-fixtures-setup";

const t = tag();
const letters = (s: string) => s.replace(/[0-9]/g, (d) => "abcdefghij"[Number(d)]!);
// Words no other test's bill holds, so each search finds only this file's bills.
const W = `qy${letters(t)}`;
const W6 = `qx${letters(t)}`;
// Bill numbers no other test file uses.
const N = 90000 + (parseInt(t.slice(0, 4), 16) % 9000);
const N2 = N + 1;
const N3 = N + 2;
// A made-up word pair that stems alike, as "housing" and "house" do: X + "ing" and X + "e".
const X = `qw${letters(t)}ord`;
// Two legislatures of this file's own: makeCore's session begins 2027-01-11 and would turn A's
// current session into an older one on that day.
const A_ID = `ocd-jurisdiction/test:k1037a-${t}/government`;
const A_ABBR = `v${t}`;
const B_ID = `ocd-jurisdiction/test:k1037b-${t}/government`;
let c: Client;
const sessions: Record<string, string> = {};
const ids: Record<string, string> = {};

async function session(key: string, jur: string, kind: string, startOffset: number) {
  const r = await c.query<{ id: string }>(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, $2, $2, $3, true, current_date + $4::int) returning id`,
    [jur, `k1037-${t}-${key}`, kind, startOffset],
  );
  sessions[key] = r.rows[0]!.id;
}

async function bill(
  key: string,
  jur: string,
  sessionKey: string,
  f: { type?: string; n: number; title: string; short?: string; description?: string; subjects?: string[]; acted: number },
) {
  const type = f.type ?? "HB";
  const r = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, short_title,
                             description, subjects, stage, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'in_committee', current_date + $10::int, '\\x00', now()) returning id`,
    [jur, sessions[sessionKey], type, f.n, `${type} ${f.n}`, f.title, f.short ?? null, f.description ?? null, f.subjects ?? [], f.acted],
  );
  ids[key] = r.rows[0]!.id;
}

const billItems = (groups: Awaited<ReturnType<typeof searchAll>>): (SearchItem & { match?: unknown })[] =>
  groups.find((g) => g.kind === "bills")?.items ?? [];

beforeAll(async () => {
  c = await admin();
  const A = A_ID;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', $2, $3, 'America/Chicago', 'Test Legislature'), ($4, 'city', $5, $6, 'America/Chicago', 'Test Legislature')`,
    [A_ID, `Test A ${t}`, A_ABBR, B_ID, `Test B ${t}`, `u${t}`],
  );
  // Legislature A: an older session, the current one, and one that begins in 20 days (prefiled).
  await session("a-old", A, "biennium", -1400);
  await session("a-cur", A, "biennium", -700);
  await session("a-next", A, "biennium", 20);
  await session("b-cur", B_ID, "biennium", -300);
  await session("us-old", US_ID, "congress", -1500);
  await session("us-cur", US_ID, "congress", -10);
  await session("us-next", US_ID, "congress", 10);
  await bill("a-next", A, "a-next", { n: N, title: `Concerning ports ${W}`, acted: -1 });
  await bill("a-cur", A, "a-cur", { n: N, title: `Concerning roads ${W}`, acted: -30 });
  await bill("a-old", A, "a-old", { n: N, title: `Concerning rails ${W}`, acted: -800 });
  await bill("b-cur", B_ID, "b-cur", { n: N, title: `Concerning canals ${W}`, acted: -60 });
  await bill("us-cur", US_ID, "us-cur", { n: N, title: `Concerning bridges ${W}`, acted: -90 });
  await bill("us-old", US_ID, "us-old", { n: N, title: `Concerning tunnels ${W}`, acted: -900 });
  // Review 4: a Congress that begins in 10 days ranks after every current session.
  await bill("us-next", US_ID, "us-next", { n: N, title: `Concerning ferries ${W}`, acted: -2 });
  // Review 1: 450 of the newest bills hold only X + "e"; one older bill holds X + "ing".
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, last_action_on,
                             content_hash, changed_at)
     select $1, $2, 'SB', 60000 + g, 'SB ' || (60000 + g), 'Concerning ' || $3 || 'e matters ' || g, 'in_committee',
            current_date, '\\x00', now()
       from generate_series(1, 450) g`,
    [A, sessions["a-cur"], X],
  );
  await bill("lit", A, "a-cur", { type: "SB", n: 59999, title: `Concerning ${X}ing programs`, acted: -400 });
  // Review 2: HB N3 holds X + "e" in one legislature and X + "ing" in another.
  await bill("n3-e", A, "a-cur", { n: N3, title: `Concerning ${X}e rules ${W}`, acted: -1 });
  await bill("n3-ing", B_ID, "b-cur", { n: N3, title: `Concerning ${X}ing grants ${W}`, acted: -50 });
  // Review 3: the words as written only in the short title, which is the query exactly.
  await bill("short", A, "a-old", { type: "SB", n: 59998, title: `To amend the ${X}e statutes`, short: `${X}ing Act`, acted: -800 });
  // Problem 2: a long title with its match at the end, and a match only in the description.
  await bill("desc", A, "a-cur", {
    n: N + 10,
    title: `Concerning the administration of public lands ${W}`,
    description: `Allows counties to lease ${W6}qq grazing parcels for wildfire breaks.`,
    acted: -5,
  });
  // Problem 5: H.R. N2 of the current Congress, known by its short title, and a bill with the words.
  await bill("hr", US_ID, "us-cur", {
    type: "HR",
    n: N2,
    title: `To provide for reconciliation pursuant to title II ${W}`,
    short: `One Big Beautiful Bill Act ${W}`,
    acted: -3,
  });
  await bill("words", A, "a-cur", { n: N + 30, title: `One big beautiful ${W}qq bridge act`, acted: -4 });
  // Problem 6: 450 old bills with the word, then an exact title, then the newest bill, last in the heap.
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, last_action_on,
                             content_hash, changed_at)
     select $1, $2, 'SB', 50000 + g, 'SB ' || (50000 + g), 'Concerning ' || $3 || ' matters ' || g, 'in_committee',
            date '2001-01-01' + g, '\\x00', now()
       from generate_series(1, 450) g`,
    [A, sessions["a-old"], W6],
  );
  await bill("exact-title", A, "a-old", { type: "SB", n: 49999, title: W6, acted: -5000 });
  await bill("newest", A, "a-cur", { type: "SB", n: 49998, title: `Concerning ${W6} studies`, acted: 0 });
  await c.query("analyze core.bills");
}, 60_000);

afterAll(async () => {
  await c.query("delete from core.bills where session_id = any($1::uuid[]) or jurisdiction_id = any($2::text[])", [Object.values(sessions), [A_ID, B_ID]]);
  await c.query("delete from core.sessions where id = any($1::uuid[])", [Object.values(sessions)]);
  await c.query("delete from core.jurisdictions where id = any($1::text[])", [[A_ID, B_ID]]);
  await c.end();
});

describe("1. exact bill numbers", () => {
  // Congress and each legislature's current session, newest action first; then a session not
  // begun; then older sessions, Congress first.
  const expected = ["us-cur", "a-cur", "b-cur", "us-next", "a-next", "us-old", "a-old"];

  it("ranks Best match by the shared rule and pages without a repeat or a gap", async () => {
    const seen: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 10; i++) {
      const page: Awaited<ReturnType<typeof listBillsInOrder>> = await listBillsInOrder(c, {
        q: `HB ${N}`,
        sort: "best",
        limit: 2,
        after,
      });
      expect(page.order).toBe("best");
      seen.push(...page.rows.map((r) => r.id));
      if (page.rows.length < 2) break;
      after = page.rows[page.rows.length - 1]!.id;
    }
    const names = Object.fromEntries(Object.entries(ids).map(([k, v]) => [v, k]));
    expect(seen.map((id) => names[id])).toEqual(expected);
  });

  it("gives a row read without its place the same place from its rows", () => {
    const today = "2026-12-23";
    const place = (abbr: string, start: string | null, newest?: string) => exactPlace({ abbr, sessionStart: start }, newest, today);
    expect(place("us", "2026-12-13", "2026-12-13")).toBe(6);
    expect(place("tx", "2025-01-14", "2025-01-14")).toBe(5);
    expect(place("us", "2027-01-03", "2026-12-13")).toBe(4);
    expect(place("tx", "2027-01-12", "2025-01-14")).toBe(3);
    expect(place("us", "2023-01-03", "2026-12-13")).toBe(2);
    expect(place("tx", "2023-01-10", "2025-01-14")).toBe(1);
    expect(place("tx", null, "2025-01-14")).toBe(5);
    // Review 4: a Congress not begun ranks after a state's current session.
    expect(place("us", "2027-01-03", "2026-12-13")).toBeLessThan(place("tx", "2025-01-14", "2025-01-14"));
  });

  it("orders global search the same way, with the reader's state first", async () => {
    const names = Object.fromEntries(Object.entries(ids).map(([k, v]) => [v, k]));
    const plain = billItems(await searchAll(c, `HB ${N}`)).map((b) => names[b.id]);
    expect(plain).toEqual(expected.slice(0, 6));
    const home = billItems(await searchAll(c, `HB ${N}`, { home: A_ABBR })).map((b) => names[b.id]);
    expect(home).toEqual(["a-cur", "a-next", "a-old", "us-cur", "b-cur", "us-next"]);
  });
});

describe("2. the part of the title that matched, in global search", () => {
  const segments = [
    { text: "An act relating to the administration of public lands and the ", match: false },
    { text: "grazing", match: true },
    { text: " of livestock", match: false },
  ];

  it("starts at a word a few words before the first match, with an ellipsis", () => {
    expect(segments[0]!.text.length).toBeGreaterThan(DIALOG_TITLE_CHARS);
    const cut = excerptSegments(segments, 2);
    expect(cut[0]).toEqual({ text: "… and the ", match: false });
    expect(cut.slice(1)).toEqual(segments.slice(1));
    expect(excerptSegments(segments, 0)[0]).toEqual({ text: "… ", match: false });
    // A match at the start, or no match, is left alone.
    expect(excerptSegments(segments.slice(1), 2)).toEqual(segments.slice(1));
    const none = [{ text: "No match here", match: false }];
    expect(excerptSegments(none, 2)).toEqual(none);
  });

  it("names the field that matched in global search when the title has none", async () => {
    const item = billItems(await searchAll(c, `${W6}qq`)).find((b) => b.id === ids.desc);
    expect(item?.match).toMatchObject({ label: "Description" });
    const m = item!.match as { runs: { text: string; hit: boolean }[] };
    expect(m.runs.some((r) => r.hit && r.text.toLowerCase().startsWith(`${W6}qq`))).toBe(true);
  });
});

describe("5. a bill number with words", () => {
  it("reads a number at the start or the end", () => {
    expect(splitBillNumber("hr 1 one big beautiful")).toMatchObject({ rest: "one big beautiful" });
    expect(splitBillNumber("one big beautiful hr 1")).toMatchObject({ rest: "one big beautiful" });
    expect(splitBillNumber("H.R.1 one big beautiful")).toMatchObject({ rest: "one big beautiful" });
    expect(splitBillNumber("property tax 2025")).toBeNull();
    expect(splitBillNumber("hr 1")).toBeNull();
  });

  it.each([`hr ${N2} one big beautiful`, `one big beautiful HR ${N2}`])("finds the bill first, then word matches: %s", async (q) => {
    const items = billItems(await searchAll(c, q));
    expect(items[0]?.id).toBe(ids.hr);
    expect(items.map((b) => b.id)).toContain(ids.words);
  });
});

describe("6. newest word matches and an exact title", () => {
  it("puts the exact title first and keeps the newest match among 452", async () => {
    const items = billItems(await searchAll(c, W6));
    expect(items[0]?.id).toBe(ids["exact-title"]);
    expect(items[1]?.id).toBe(ids.newest);
  });
});

describe("review findings", () => {
  const names = () => Object.fromEntries(Object.entries(ids).map(([k, v]) => [v, k]));

  it("uses a word pair that stems alike", async () => {
    const r = await c.query<{ a: string; b: string }>(
      "select strip(to_tsvector('english', $1))::text as a, strip(to_tsvector('english', $2))::text as b",
      [`${X}ing`, `${X}e`],
    );
    expect(r.rows[0]!.a).toBe(r.rows[0]!.b);
  });

  it("1. finds the word as written when the newest 400 stem matches hold only its stem-mate", async () => {
    const items = billItems(await searchAll(c, `${X}ing`));
    expect(items.map((i) => i.id)).toContain(ids.lit);
    expect(items.every((i) => i.title.toLowerCase().includes(`${X}ing`))).toBe(true);
  });

  it("2. does not count a stem-mate as the words of a number with words", async () => {
    const items = billItems(await searchAll(c, `HB ${N3} ${X}ing`));
    expect(items[0]?.id).toBe(ids["n3-ing"]);
    expect(items.map((i) => i.id)).not.toContain(ids["n3-e"]);
  });

  it("3. reads the words as written in the short title", async () => {
    const items = billItems(await searchAll(c, `${X}ing Act`));
    expect(items[0]?.id).toBe(ids.short);
  });

  it("5. /bills reads a number with words as global search does", async () => {
    const q = `hr ${N2} one big beautiful`;
    const global = billItems(await searchAll(c, q)).map((i) => names()[i.id]);
    const best = await listBillsInOrder(c, { q, sort: "best", limit: 20 });
    expect(best.order).toBe("best");
    expect(names()[best.rows[0]!.id]).toBe("hr");
    expect(global[0]).toBe("hr");
    // The same bills, as the list's other words find them too.
    const latest = await listBills(c, { q, limit: 50 });
    expect(latest.map((r) => names()[r.id])).toEqual(expect.arrayContaining(["hr", "words"]));
    expect(await countBills(c, { q })).toBe(latest.length);
    expect(new Set(best.rows.map((r) => r.id))).toEqual(new Set(latest.map((r) => r.id)));
  });
});
