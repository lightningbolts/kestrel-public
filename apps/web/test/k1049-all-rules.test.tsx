// K-1049 (decision 0918): /rules with "All legislatures" lists each code with its size and read times,
// says which is still loading, and lists the newest filings of every register, searched by title and
// date. The rows live in this test's own transaction, so no other test sees them.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

const held = vi.hoisted(() => ({ client: null as unknown, keys: [] as unknown[][] }));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: (key: unknown[], read: (c: unknown) => Promise<unknown>) => (held.keys.push(key), read(held.client)),
}));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/rules",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

import RulesIndexPage from "@/app/(public)/rules/page";
import { AllRules } from "@/app/(public)/rules/AllRules";
import { loadAllRules } from "@/lib/data/rulesAll";
import { parseRulesFilters } from "@/lib/data/rulesKinds";
import { admin, holdRulesIndex, RULES_INDEX_WAIT } from "./fixtures";

const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
const page = async (sp: Record<string, string>) => {
  const el = (await RulesIndexPage({ searchParams: Promise.resolve(sp) })) as React.ReactElement<Parameters<typeof AllRules>[0]>;
  return renderToStaticMarkup(el.type === AllRules ? await AllRules(el.props) : el);
};
const docs = (html: string) => [...html.matchAll(/data-label="Filing"[^>]*><a[^>]*>([^<]+)/g)].map((m) => m[1]);
let c: Client;

// One snapshot for every read, so a code another file adds or removes meanwhile cannot make two
// views of one page differ. Such a file can also touch a row this seed changes: Postgres then refuses
// the seed (40001), and it starts again on a new snapshot. The files that commit the register's runs
// hold the rules index while they do, so this one waits for it before its snapshot: a run one of them
// changed after that could not be set aside here, and one set aside here would keep them waiting (K-1206).
beforeAll(async () => {
  c = await admin();
  await holdRulesIndex(c);
  held.client = c;
  for (let left = 4; ; left--) {
    try {
      return await seed();
    } catch (error) {
      await c.query("rollback");
      if (left === 0 || (error as { code?: string }).code !== "40001") throw error;
    }
  }
}, RULES_INDEX_WAIT);
async function seed() {
  await c.query("begin isolation level repeatable read");
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
      ($1, 'state', 'Washington', 'wa', 'America/Los_Angeles', 'Washington State Legislature'), ($2, 'federal', 'United States', 'us', 'America/New_York', 'Congress')
     on conflict do nothing`,
    [WA, US],
  );
  await c.query("delete from core.rule_filing_sections where code in ('wac', 'cfr')");
  await c.query("delete from core.rule_codes where code in ('wac', 'cfr')");
  await c.query("update core.rule_filings set filed_on = date '1990-01-01' where jurisdiction_id = any($1::text[])", [[WA, US]]);
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count) values
      ('wac', $1, 'Washington Administrative Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://app.leg.wa.gov/wac/', 81234),
      ('cfr', $2, 'Code of Federal Regulations', 'CFR', 'us-cfr', 'America/New_York', 'https://www.ecfr.gov/', 221987)`,
    [WA, US],
  );
  // Runs left in the database by anything else: from here on only this file's own rows are changed.
  await c.query("update ingest.runs set adapter = 'k1049-other' where adapter = 'wa-wsr'");
  await c.query(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version) values
      ('wa-wac', $1, 'live', 'succeeded', '2098-12-22T10:00:00Z', 'k1049'), ('wa-wsr', $1, 'live', 'succeeded', '2098-12-22T11:00:00Z', 'k1049'),
      ('us-cfr', $2, 'live', 'partial', '2098-12-23T10:00:00Z', 'k1049'), ('us-fr', $2, 'live', 'succeeded', '2098-12-23T11:00:00Z', 'k1049')`,
    [WA, US],
  );
  // Filed by turns, so neither register's newest fifty is the newest fifty of both.
  await c.query(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, filed_on, published_on, source_url, source_key, content_hash)
     select case when g % 2 = 0 then $1 else $2 end, 'K1049-' || lpad(g::text, 3, '0'), case when g % 3 = 0 then 'final' else 'proposed' end, 'Rule',
            case when g = 90 then 'Zyzzyva orchards ' else 'Orchards ' end || g, date '2098-12-22' - g, date '2098-12-23' - g, 'https://example.test/' || g, 'k1049:' || g, 'x'
       from generate_series(1, 120) g`,
    [WA, US],
  );
}
afterAll(async () => {
  await c?.query("rollback");
  await c?.end();
});

describe("every legislature's rules", () => {
  it("is what the page opens on, first in the menu", async () => {
    const html = await page({});
    const menu = /<select[^>]*name="state"[\s\S]*?<\/select>/.exec(html)![0];
    expect(/<option[^>]*>([^<]*)/.exec(menu)![1]).toBe("All legislatures");
    expect(menu).toMatch(/<option value="all" selected/);
    expect(menu).toContain('<option value="wa">Washington</option>');
    expect(await page({ state: "all" })).toBe(html);
  });

  it("lists each code with its size and read times, and says which is still loading", async () => {
    const rows = [...(await page({})).matchAll(/<tr>(<td[\s\S]*?)<\/tr>/g)].map((m) => text(m[1]!)).filter((r) => /Code|Regulations/.test(r));
    const us = rows.find((r) => r.includes("Code of Federal Regulations"))!;
    const wa = rows.find((r) => r.includes("Washington Administrative Code"))!;
    expect(us).toContain("221,987");
    expect(us).toMatch(/Dec 23, 2098, 5:00 AM EST .*Dec 23, 2098, 6:00 AM EST/);
    expect(us).not.toContain("Still loading");
    expect(wa).toContain("81,234");
    expect(wa).toContain("Still loading: some chapters are missing.");
    expect(wa).toMatch(/Dec 22, 2098, 2:00 AM PST .*Dec 22, 2098, 3:00 AM PST/);
  });

  it("lists the newest fifty filings of both registers together, each with its legislature", async () => {
    const html = await page({});
    expect(docs(html)).toEqual(Array.from({ length: 50 }, (_, i) => `K1049-${String(i + 1).padStart(3, "0")}`));
    expect([...html.matchAll(/data-label="Legislature">([^<]+)/g)].slice(0, 3).map((m) => m[1])).toEqual(["United States", "Washington", "United States"]);
    expect(text(html)).toContain("The newest 50. Choose a legislature");
  });

  it("searches titles and dates in every register, by either way of reading", async () => {
    const rare = await page({ title: "Zyzzyva" });
    expect(docs(rare)).toEqual(["K1049-090"]);
    expect(text(rare)).toContain("1 filing matches these filters.");
    expect(text(await page({ title: "orchards" }))).toContain("The newest 50 filings that match these filters.");
    expect(docs(await page({ date: "2098-12-12" }))).toEqual(["K1049-010"]);
    expect(text(await page({ title: "Nosuchwordanywhere" }))).toContain("No rule filings match these filters.");
    const f = parseRulesFilters({ title: "orchards" }).filters;
    const [direct, walked] = [await loadAllRules(c, f), await loadAllRules(c, f, { searchFew: 3 })];
    expect(walked.filings.map((x) => x.documentNumber)).toEqual(direct.filings.map((x) => x.documentNumber));
    expect([walked.more, direct.more]).toEqual([true, true]);
  });

  it("hides the agency and the stage, which belong to one register", async () => {
    const html = await page({});
    expect(html).not.toContain('name="stage"');
    expect(html).not.toContain('name="agency"');
  });

  it("opens an old link that names no legislature on the one it meant, with its filters", async () => {
    const id = "00000000-0000-4000-8000-000000001049";
    for (const sp of [{ stage: "final" }, { agency: id }, { bill: id }, { page: "2" }, { title: "orchards", page: "2" }, { all: "1" }, { state: "", stage: "final" }] as Record<string, string>[]) {
      const at = JSON.stringify(sp);
      const old = await page(sp);
      expect(old, at).toBe(await page({ ...sp, state: "us" }));
      expect(old, at).toMatch(/<option value="us" selected/);
    }
    const final = docs(await page({ stage: "final" }));
    expect(final.length).toBeGreaterThan(0);
    for (const d of final) expect(Number(d!.slice(6)) % 6, d).toBe(3);
  });

  it("says a filter of one legislature needs one, when an address asks for it with all of them", async () => {
    const html = await page({ state: "all", stage: "final" });
    expect(html).toContain('id="rule-codes-h"');
    expect(text(html)).toContain("Choose a legislature to filter by agency, stage or bill.");
  });

  it("keeps the title and the date on every link to a legislature", async () => {
    const all = await page({ title: "orchards", date: "2098-12-12" });
    expect(all).toContain('href="/rules?state=wa&amp;title=orchards&amp;date=2098-12-12"');
    expect(all).toContain('href="/rules?state=us&amp;title=orchards&amp;date=2098-12-12"');
    // The list of legislatures on one legislature's page too; its agency and stage stay behind.
    const one = await page({ state: "wa", title: "orchards", date: "2098-12-12", stage: "final" });
    expect(one).toContain('href="/rules?title=orchards&amp;date=2098-12-12"');
    expect(one).toContain('href="/rules?state=us&amp;title=orchards&amp;date=2098-12-12"');
  });

  it("gives the same read time as the legislature's own page while a first load runs", async () => {
    await c.query("savepoint load");
    try {
      await c.query("update ingest.runs set adapter = 'k1049-other' where adapter = 'wa-wsr' and code_version = 'k1049'");
      // Stored last, and not the newest filing by date.
      await c.query("update core.rule_filings set changed_at = '2098-12-24T15:30:00Z' where source_key = 'k1049:60'");
      expect(text(await page({ state: "wa" }))).toContain("As of Dec 24, 2098, 7:30 AM PST");
      const row = [...(await page({})).matchAll(/<tr>(<td[\s\S]*?)<\/tr>/g)].map((m) => text(m[1]!)).find((r) => r.includes("Washington Administrative Code"))!;
      expect(row).toContain("Dec 24, 2098, 7:30 AM PST Still loading older filings.");
    } finally {
      await c.query("rollback to savepoint load");
    }
  });

  it("names a kind once when its label only repeats it", async () => {
    const { KindLabel, KindKey, StageLine } = await import("@/components/rules/RuleParts");
    const kind = (k: string, abbr: string, action: string | null = null) => text(renderToStaticMarkup(<KindLabel kind={k} abbr={abbr} action={action} />)).trim();
    expect(kind("final", "us")).toBe("Final rule");
    expect(kind("final", "us", "Final rule.")).toBe("Final rule.");
    expect(kind("withdrawal", "us")).toBe("Withdrawal");
    expect(kind("withdrawal", "wa")).toBe("Withdrawal");
    expect(kind("preproposal", "co")).toBe("Preproposal statement of inquiry");
    expect(kind("proposed", "wa")).toMatch(/^CR-102 \S/);
    expect(kind("proposed", "us")).toBe("Proposed rule Notice of proposed rulemaking");
    expect(text(renderToStaticMarkup(<KindKey abbr="us" />))).toContain("Final rule An agency adopts a rule.");
    const step = { id: "x", documentNumber: "1", kind: "withdrawal", title: null, action: null, filedOn: null, publishedOn: null, commentsCloseOn: null, commentsOperative: false, intendedAdoptionOn: null, effectiveOn: null };
    expect(text(renderToStaticMarkup(<StageLine rows={[step as never]} currentId="x" abbr="us" />)).match(/Withdrawal/g)).toHaveLength(1);
    // The stage menu too.
    expect(await page({ state: "us" })).toMatch(/<option value="final">Final rule<\/option>/);
  });

  it("offers All legislatures from one legislature's page too", async () => {
    const html = await page({ state: "wa" });
    expect(html).toMatch(/<select[^>]*name="state"[\s\S]*?<option value="all">All legislatures<\/option>[\s\S]*?<option value="wa" selected/);
    expect(html).toContain('name="stage"');
  });
});

describe("what the reads pass", () => {
  /** Rows of rule_filings each statement reads, kept or not. */
  async function rowsRead(run: (client: never) => Promise<unknown>): Promise<number> {
    let rows = 0;
    const walk = (n: { [k: string]: unknown }): void => {
      if (n["Relation Name"] === "rule_filings") rows += (Number(n["Actual Rows"]) + Number(n["Rows Removed by Filter"] ?? 0)) * Number(n["Actual Loops"]);
      for (const child of (n.Plans ?? []) as { [k: string]: unknown }[]) walk(child);
    };
    await run({
      query: async (sql: string, params: unknown[] = []) => {
        const { rows: plan } = await c.query(`explain (analyze, format json) ${sql}`, params);
        walk(plan[0]["QUERY PLAN"][0].Plan);
        return c.query(sql, params);
      },
    } as never);
    return rows;
  }

  it("is a few filings, for a word one register has often and the other never, and for the time of a first load", async () => {
    await c.query("savepoint big");
    try {
      await c.query(
        `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, title, filed_on, published_on, source_url, source_key, content_hash)
         select j, 'K1049B-' || g, 'final', 'Rule', case when j = $2 and g % 4 = 0 then 'Quokka habitat' else 'Roads' end, date '2097-12-22' - g / 4, date '2097-12-23' - g / 4, 'https://example.test/', 'k1049b:' || j || g, 'x'
           from unnest(array[$1, $2]) j, generate_series(1, 8000) g`,
        [WA, US],
      );
      await c.query("analyze core.rule_filings");
      // So few rows are cheapest to scan and sort; read them by the indexes, as the real tables are.
      await c.query("set local enable_seqscan = off");
      await c.query("set local enable_sort = off");
      const f = parseRulesFilters({ title: "quokka" }).filters;
      let shown: string[] = [];
      expect(await rowsRead(async (client) => (shown = (await loadAllRules(client, f, { searchFew: 100 })).filings.map((x) => x.documentNumber)))).toBeLessThan(1500);
      expect(shown).toHaveLength(50);
      expect(new Set(shown.map((d) => Number(d.slice(7)) % 4))).toEqual(new Set([0]));
      // A word that many filings have, none of them among the newest 5,000: still found.
      await c.query("update core.rule_filings set title = 'Numbat habitat' where source_key like 'k1049b:%' and jurisdiction_id = $1 and filed_on < date '2097-12-22' - 1500", [US]);
      const old = await loadAllRules(c as never, parseRulesFilters({ title: "numbat" }).filters, { searchFew: 100 });
      expect([old.filings.length, old.more, old.filings[0]!.filedOn]).toEqual([50, true, "2093-11-12"]);
      // A quiet register's matches reach back years, all within its walk. A busy one's walk stops at 100
      // days, just before 30 matches of its own that are newer than most of the quiet one's.
      await c.query("delete from core.rule_filings where source_key like 'k1049b:%' and jurisdiction_id = $1 and split_part(document_number, '-', 2)::int > 300", [US]);
      await c.query("update core.rule_filings set title = 'Wombat habitat', filed_on = date '2097-12-22' - 10 * split_part(document_number, '-', 2)::int where source_key like 'k1049b:%' and jurisdiction_id = $1", [US]);
      await c.query("update core.rule_filings set title = 'Wombat habitat' where source_key like 'k1049b:%' and jurisdiction_id = $1 and split_part(document_number, '-', 2)::int between 440 and 469", [WA]);
      const wombat = parseRulesFilters({ title: "wombat" }).filters;
      const [every, walked] = [await loadAllRules(c as never, wombat), await loadAllRules(c as never, wombat, { searchFew: 100, walk: 400 })];
      expect(every.filings.filter((x) => x.filedOn! > "2097-08-26" && x.filedOn! < "2097-09-05")).toHaveLength(31);
      expect(walked.filings.map((x) => x.documentNumber)).toEqual(every.filings.map((x) => x.documentNumber));
      await c.query("update ingest.runs set adapter = 'k1049-other' where adapter = 'wa-wsr' and code_version = 'k1049'");
      const { readTimes } = await import("@/lib/data/rules");
      expect(await rowsRead((client) => readTimes(client, WA, "wa", "wa-wac"))).toBeLessThan(2500);
    } finally {
      await c.query("rollback to savepoint big");
    }
  });
});
