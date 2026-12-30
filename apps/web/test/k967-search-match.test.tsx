// K-967 Done when (items 1 and 2, decision 0866): a search result shows why it matched, and Best
// match ranks a search. Marks cover a title match, a description-only match, a stemmed match
// ("prescriptions" marks "Prescription"), and HTML in a title stays escaped. Best match is offered
// only with search words, and paging through it neither repeats nor skips a bill; past SORT_LIMIT
// it reads latest action first.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { MarkedText, MatchLine, markedRuns } from "@/components/SearchMatch";
import { filterHref, parseBillFilters, sortOptions } from "@/lib/bill-filters";
import { listBillsInOrder, MARK_END, MARK_START, searchMarks, SORT_LIMIT } from "@/lib/data/public";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
// A word no other test's bill holds, so each search here finds only this file's bills. Letters
// only, so Postgres keeps it as one word.
const W = `qz${t.replace(/[0-9]/g, (d) => "abcdefghij"[Number(d)]!)}`;
let c: Client;
let core: Core;
const ids: Record<string, string> = {};
const wa = { sessions: [] as string[], bills: [] as string[] };

async function bill(key: string, n: number, f: { title: string; short?: string; description?: string; subjects?: string[]; on?: string }) {
  const s = await c.query<{ session_id: string; origin_chamber_id: string }>(
    "select session_id, origin_chamber_id from core.bills where id = $1",
    [core.bills[0]!.id],
  );
  const r = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, short_title, description, subjects, stage, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, 'HB', $4, $5, $6, $7, $8, $9, 'in_committee', $10, '\\x00', now()) returning id`,
    [
      core.jurisdictionId,
      s.rows[0]!.session_id,
      s.rows[0]!.origin_chamber_id,
      n,
      `HB ${n}`,
      f.title,
      f.short ?? null,
      f.description ?? null,
      f.subjects ?? [],
      f.on ?? "2027-02-01",
    ],
  );
  ids[key] = r.rows[0]!.id;
}

beforeAll(async () => {
  c = await admin();
  core = await makeCore(t);
  await bill("title", 101, { title: `Concerning prescription drug prices ${W}` });
  await bill("description", 102, {
    title: `Concerning acupuncture coverage ${W}`,
    description: "Requires health plans to cover acupuncture when a prescription is written by a physician.",
  });
  await bill("subjects", 103, {
    title: `Concerning dispensing organizations ${W}`,
    subjects: ["Prescriptions", "Pharmacy", "Prescription drug pricing", "Insurance"],
  });
  await bill("long", 106, {
    title: `Concerning coverage studies ${W}`,
    description: `${"word ".repeat(500)}prescription ${"word ".repeat(500)}`,
  });
  await bill("far", 107, {
    title: `Concerning coverage studies far ${W}`,
    description: `Requires health plans to cover acupuncture. ${"The commissioner shall study access and report to the legislature. ".repeat(20)}A prescription is required for coverage.`,
  });
  await bill("html", 104, { title: `<b>Prescription</b> & <script>alert(1)</script> ${W}` });
  await bill("short", 105, {
    title: `An act relating to prescriptions of controlled substances ${W}`,
    short: `Controlled substances ${W}`,
  });
  // Ties on rank and date, so the id must break them.
  for (let i = 0; i < 5; i++) await bill(`tie${i}`, 200 + i, { title: `Concerning ${W} matters`, on: "2027-03-01" });
  // Washington bills for a bill-number search: ESSB 5001 names the stored SB 5001 (rule 6).
  const waJ = "ocd-jurisdiction/country:us/state:wa/government";
  for (let i = 0; i < 3; i++) {
    const sid = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, $2, 'K-967 session', 'biennium', true, '2025-01-13') returning id`,
        [waJ, `k967-${t}-${i}`],
      )
    ).rows[0]!.id;
    wa.sessions.push(sid);
    const bid = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                 title, stage, last_action_on, content_hash, changed_at)
         values ($1, $2, 'wa-upper', 'SB', 5001, 'SB 5001', $3, 'in_committee', '2027-02-01', '\\x00', now()) returning id`,
        [waJ, sid, `Concerning ferry vessel procurement ${t} ${i}`],
      )
    ).rows[0]!.id;
    wa.bills.push(bid);
  }
  const rival = (
    await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, stage, last_action_on, content_hash, changed_at)
       values ($1, $2, 'wa-upper', 'HB', 9999, 'HB 9999', 'Concerning ESSB 5001 reports', 'in_committee', '2027-02-01', '\\x00', now()) returning id`,
      [waJ, wa.sessions[0]],
    )
  ).rows[0]!.id;
  wa.bills.push(rival);
}, 60_000);

afterAll(async () => {
  await c.query(`delete from core.bills where title like $1`, [`%${W}%`]);
  await c.query("delete from core.bills where id = any($1::uuid[])", [wa.bills]);
  await c.query("delete from core.sessions where id = any($1::uuid[])", [wa.sessions]);
  await c.end();
  await cleanup(t);
});

describe("why a result matched", () => {
  it("marks the matched words in the title by the search's own stems", async () => {
    const marks = await searchMarks(c, [ids.title!], `prescriptions ${W}`);
    const m = marks.get(ids.title!)!;
    expect(m.snippet).toBeNull();
    expect(markedRuns(m.title!).filter((r) => r.hit).map((r) => r.text)).toEqual(["prescription", W]);
  });

  it("shows a short description excerpt starting a few words before the match", async () => {
    const m = (await searchMarks(c, [ids.description!], "prescription")).get(ids.description!)!;
    expect(m.title).toBeNull();
    expect(m.snippet?.field).toBe("description");
    expect(m.snippet?.text).toContain(`${MARK_START}prescription${MARK_END}`);
    // The excerpt keeps only a few words before the bold match, so it fits the two-line clamp.
    const before = (m.snippet!.text.split(MARK_START)[0] ?? "").trim().split(/\s+/).filter(Boolean);
    expect(before.length).toBeGreaterThan(0);
    expect(before.length).toBeLessThanOrEqual(3);
    expect(m.snippet!.text).not.toMatch(/^Requires health plans to cover acupuncture/);
    const html = renderToStaticMarkup(<MatchLine snippet={m.snippet!} />);
    expect(html).toContain('<b class="match">prescription</b>');
    expect(html).toContain("Description:");
  });

  it("names the subjects when only a subject matched, and the full title behind a short one", async () => {
    const marks = await searchMarks(c, [ids.subjects!, ids.short!], "prescription");
    expect(marks.get(ids.subjects!)!.snippet).toMatchObject({ field: "subjects" });
    expect(markedRuns(marks.get(ids.subjects!)!.snippet!.text).find((r) => r.hit)?.text).toBe("Prescriptions");
    expect(marks.get(ids.subjects!)!.snippet!.text).not.toMatch(/Pharmacy|Insurance/);
    expect(marks.get(ids.short!)!.title).toBeNull();
    expect(marks.get(ids.short!)!.snippet).toMatchObject({ field: "title" });
  });

  it("keeps HTML in a title escaped", async () => {
    const m = (await searchMarks(c, [ids.html!], "prescription")).get(ids.html!)!;
    const html = renderToStaticMarkup(<MarkedText text={m.title!} />);
    expect(html).toContain('&lt;b&gt;<b class="match">Prescription</b>&lt;/b&gt;');
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain("<script>");
  });

  it("never marks a word the search leaves out", async () => {
    const m = (await searchMarks(c, [ids.title!], `${W} -prescription`)).get(ids.title!)!;
    expect(markedRuns(m.title!).filter((r) => r.hit).map((r) => r.text)).toEqual([W]);
  });

  it("bounds a long description to a short excerpt around the match", async () => {
    const m = (await searchMarks(c, [ids.long!], "prescription")).get(ids.long!)!;
    expect(m.snippet?.field).toBe("description");
    expect(m.snippet!.text.length).toBeLessThan(500);
    expect(markedRuns(m.snippet!.text).find((r) => r.hit)?.text).toBe("prescription");
  });

  it("keeps at least one bold word in the visible excerpt when two search words are far apart", async () => {
    const m = (await searchMarks(c, [ids.far!], "prescription acupuncture")).get(ids.far!)!;
    expect(m.title).toBeNull();
    expect(m.snippet?.field).toBe("description");
    const runs = markedRuns(m.snippet!.text);
    const first = runs.findIndex((r) => r.hit);
    expect(first).toBeGreaterThanOrEqual(0);
    // The excerpt is one 8-word fragment and starts at most three words before its match, so the
    // bold word sits inside the two-line clamp the page shows.
    const before = runs
      .slice(0, first)
      .map((r) => r.text)
      .join(" ")
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    expect(before.length).toBeLessThanOrEqual(3);
    expect(m.snippet!.text.trim().split(/\s+/).length).toBeLessThanOrEqual(9);
    expect(["prescription", "acupuncture"]).toContain(runs[first]!.text.replace(/[.,;:]$/, ""));
    const html = renderToStaticMarkup(<MatchLine snippet={m.snippet!} />);
    expect(html).toMatch(/<b class="match">(prescription|acupuncture)<\/b>/);
  });

  it("splits marked text into plain and matched runs", () => {
    expect(markedRuns(`a${MARK_START}b${MARK_END}c`)).toEqual([
      { text: "a", hit: false },
      { text: "b", hit: true },
      { text: "c", hit: false },
    ]);
  });
});

describe("Best match", () => {
  it("is offered only with search words", () => {
    expect(sortOptions("").map((o) => o.value)).not.toContain("best");
    expect(sortOptions("tax").map((o) => o.value)).toContain("best");
    expect(parseBillFilters({ sort: "best" }).filters.sort).toBe("latest");
    expect(parseBillFilters({ sort: "best", q: "tax" }).filters.sort).toBe("best");
    expect(parseBillFilters({ q: "tax" }).filters.sort).toBe("latest");
    // Clearing the search words drops Best match from the address too.
    const best = parseBillFilters({ sort: "best", q: "tax" }).filters;
    expect(filterHref(best, { q: null })).toBe("/bills");
    expect(filterHref(best, { q: "housing" })).toBe("/bills?q=housing&sort=best");
  });

  it("ranks a title match first and pages without repeating or skipping a bill", async () => {
    const q = `${W} prescription`;
    const all = await listBillsInOrder(c, { q, sort: "best", limit: 100 });
    expect(all.order).toBe("best");
    // Every word in the shown title first; the short title holds no "prescription".
    expect(all.rows.slice(0, 2).map((r) => r.id).sort()).toEqual([ids.title!, ids.html!].sort());
    const everyBill = await listBillsInOrder(c, { q: W, sort: "best", limit: 100 });
    const seen: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 20; i++) {
      const page: Awaited<ReturnType<typeof listBillsInOrder>> = await listBillsInOrder(c, { q: W, sort: "best", after, limit: 3 });
      expect(page.order).toBe("best");
      seen.push(...page.rows.map((r) => r.id));
      if (page.rows.length < 3) break;
      after = page.rows[page.rows.length - 1]!.id;
    }
    expect(seen).toEqual(everyBill.rows.map((r) => r.id));
    expect(new Set(seen).size).toBe(Object.keys(ids).length);
  });

  it("puts a bill-number match first, marks it, and pages without repeats or skips", async () => {
    const all = await listBillsInOrder(c, { q: "ESSB 5001", sort: "best", limit: 100 });
    expect(all.order).toBe("best");
    expect(all.rows.slice(0, 3).map((r) => r.identifier)).toEqual(["SB 5001", "SB 5001", "SB 5001"]);
    expect(all.rows[3]!.title).toBe("Concerning ESSB 5001 reports");
    const rival = all.rows[3]!.id;
    const marks = await searchMarks(c, [all.rows[0]!.id, rival], "ESSB 5001");
    expect(marks.get(all.rows[0]!.id)!.number).toBe(true);
    expect(marks.get(rival)!.number).toBe(false);
    const seen: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 10; i++) {
      const page = await listBillsInOrder(c, { q: "ESSB 5001", sort: "best", after, limit: 1 });
      if (page.rows.length === 0) break;
      seen.push(page.rows[0]!.id);
      after = page.rows[0]!.id;
    }
    expect(seen).toEqual(all.rows.map((r) => r.id));
  });

  it("bounds ts_headline, materializes the cursor, and leaves latest action's queries alone", async () => {
    const seen: { text: string; values: unknown[] }[] = [];
    const recorded: Client = new Proxy(c, {
      get(target, prop, receiver) {
        if (prop !== "query") return Reflect.get(target, prop, receiver);
        return (text: string, values?: unknown[]) => {
          seen.push({ text, values: values ?? [] });
          return target.query(text, values);
        };
      },
    });
    // Latest action, one legislature only: one rows query and no count.
    await listBillsInOrder(recorded, { abbrs: [core.abbr], sort: "latest", limit: 3 });
    expect(seen).toHaveLength(1);
    expect(seen[0]!.text).not.toContain("best_");
    expect(seen[0]!.text).toContain("order by coalesce(b.last_action_on");
    seen.length = 0;
    // A filtered latest list runs the same count then rows pair as before K-967.
    await listBillsInOrder(recorded, { abbrs: [core.abbr], q: W, sort: "latest", limit: 3 });
    expect(seen).toHaveLength(2);
    expect(seen[0]!.text).toContain("limit 2001");
    expect(seen[1]!.text).not.toContain("best_");
    seen.length = 0;
    // Best match counts only when it sorts, and its cursor is one materialized row.
    await listBillsInOrder(recorded, { abbrs: [core.abbr], q: W, sort: "best", after: ids.title, limit: 3 });
    expect(seen).toHaveLength(2);
    expect(seen[1]!.text).toContain("cur as materialized");
    expect(seen[1]!.text).toContain("cross join cur");
    seen.length = 0;
    await searchMarks(recorded, [ids.description!], "prescription");
    expect(seen).toHaveLength(1);
    expect(seen[0]!.text).toContain("left(b.description, 4000)");
    expect(seen[0]!.text).toContain("unnest(b.subjects)");
  });

  it("reads latest action first past SORT_LIMIT, on every page alike", async () => {
    const big = `${W}big`;
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, stage, last_action_on, content_hash, changed_at)
       select b.jurisdiction_id, b.session_id, b.origin_chamber_id, 'SB', g, 'SB ' || g, $2 || ' ' || g,
              'introduced', date '2027-01-01' + (g % 50), '\\x00', now()
         from core.bills b, generate_series(1, $3::int) g where b.id = $1`,
      [core.bills[0]!.id, `Concerning ${big}`, SORT_LIMIT + 1],
    );
    try {
      const first = await listBillsInOrder(c, { q: big, sort: "best", limit: 10 });
      expect(first.order).toBe("latest");
      const latest = await listBillsInOrder(c, { q: big, sort: "latest", limit: 10 });
      expect(first.rows.map((r) => r.id)).toEqual(latest.rows.map((r) => r.id));
      // A later page holds fewer bills after its cursor, and still reads the same order.
      const deep = await listBillsInOrder(c, { q: big, sort: "best", after: first.rows[9]!.id, limit: 10 });
      expect(deep.order).toBe("latest");
    } finally {
      await c.query("delete from core.bills where title like $1", [`%${big}%`]);
    }
  }, 60_000);
});
