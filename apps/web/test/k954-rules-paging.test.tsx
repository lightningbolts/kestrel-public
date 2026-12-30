// K-954: the rules pages show true totals, page new filings in the address, disclose every cut
// list with a link to the rest, name the latest stored filing while a first load is running, and
// say a never-loaded source's filings are not loaded yet instead of claiming none are open.
import type { Client } from "pg";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

const rec = vi.hoisted(() => ({ keys: [] as unknown[][] }));
vi.mock("@/lib/cache", async (orig) => {
  const actual = await orig<typeof import("@/lib/cache")>();
  return {
    ...actual,
    sharedRead: ((key: readonly unknown[], read: (c: unknown) => Promise<unknown>, opts?: unknown) => {
      rec.keys.push([...key]);
      return (actual.sharedRead as (...a: unknown[]) => Promise<unknown>)(key, read, opts);
    }) as typeof actual.sharedRead,
  };
});
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  permanentRedirect: (to: string) => {
    throw new Error(`permanentRedirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/rules",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: () => ({ get: () => undefined }), headers: async () => new Headers() }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import RulesIndexPage from "@/app/(public)/rules/page";
import RuleAgencyPage from "@/app/(public)/rules/agencies/[id]/page";
import RuleNodePage from "@/app/(public)/rules/[state]/[cite]/page";
import { loadRuleNode, loadRulesForBill } from "@/lib/data/rules";
import { admin, cleanup, tag, holdRulesIndex, RULES_INDEX_WAIT } from "./fixtures";

const t = tag();
const QK = `ocd-jurisdiction/test:k954-${t}/government`;
const QY = `ocd-jurisdiction/test:k954-empty-${t}/government`;
const QK_ABBR = "qk";
const QY_ABBR = "qy";
const QK_CODE = "qkcode";
const QY_CODE = "qycode";

type SP = Record<string, string | string[] | undefined>;
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
function section(markup: string, id: string): string {
  const from = markup.indexOf(`id="${id}"`);
  if (from < 0) return "";
  const end = markup.indexOf("<section", from + 10);
  return markup.slice(from, end < 0 ? markup.length : end);
}
const sp = (q: SP = {}) => ({ searchParams: Promise.resolve(q) });
const params = <T,>(p: T) => ({ params: Promise.resolve(p) });

let c: Client;
let runWac: string;
let runWsr: string;
let ag: string;
let billId: string;

async function wipe() {
  const ids = [QK, QY];
  await c.query(`delete from core.rule_filings where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from core.rulemakings where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from core.rule_nodes where code = any($1::text[])`, [[QK_CODE, QY_CODE]]);
  await c.query(`delete from core.rule_texts where code = any($1::text[])`, [[QK_CODE, QY_CODE]]);
  await c.query(`delete from core.rule_statute_refs where code = any($1::text[])`, [[QK_CODE, QY_CODE]]);
  await c.query(`delete from core.rule_filing_sections where code = any($1::text[])`, [[QK_CODE, QY_CODE]]);
  await c.query(`delete from core.rule_codes where code = any($1::text[])`, [[QK_CODE, QY_CODE]]);
  await c.query(`delete from core.agencies where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from ingest.runs where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from core.bills where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from core.sessions where jurisdiction_id = any($1::text[])`, [ids]);
  await c.query(`delete from core.jurisdictions where id = any($1::text[])`, [ids]);
}

beforeAll(async () => {
  c = await admin();
  await holdRulesIndex(c);
  await wipe();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', 'Testland', $2, 'America/Los_Angeles', 'Testland Legislature'),
            ($3, 'city', 'United States', $4, 'America/New_York', 'Test Congress')`,
    [QK, QK_ABBR, QY, QY_ABBR],
  );
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count, loaded_at)
     values ($1, $2, 'Testland Code', 'QK', 'wa-wac', 'America/Los_Angeles', 'https://example.test/qk', 1, '2026-12-22T10:00:00Z'),
            ($3, $4, 'Test Federal Code', 'QY', 'wa-wac', 'America/New_York', 'https://example.test/qy', 0, '2026-12-22T10:00:00Z')`,
    [QK_CODE, QK, QY_CODE, QY],
  );
  runWac = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-wac', $1, 'live', 'succeeded', '2026-12-22T10:00:00Z', 'test') returning id`,
      [QK],
    )
  ).rows[0]!.id;
  runWsr = (
    await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
       values ('wa-wsr', $1, 'live', 'succeeded', '2026-12-22T11:00:00Z', 'test') returning id`,
      [QK],
    )
  ).rows[0]!.id;
  ag = (
    await c.query<{ id: string }>(
      `insert into core.agencies (jurisdiction_id, name, normalized_name, code_titles, source_url, last_run_id)
       values ($1, 'Agriculture, Department of', 'department of agriculture', '{1}', null, $2) returning id`,
      [QK, runWsr],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.rule_filings (jurisdiction_id, document_number, issue, kind, source_kind, agency_id,
          title, filed_on, published_on, comments_close_on, source_url, source_key, content_hash, changed_at, last_run_id)
     select $1, 'K954-' || lpad(g::text, 3, '0'), '26-24',
            case when g % 2 = 0 then 'proposed' else 'final' end, 'RULE', $2,
            case when g % 3 = 0 then 'Grape filing ' || g else 'Other rule ' || g end,
            date '2026-01-01' + g, date '2026-01-02' + g, date '2027-01-15',
            'https://example.test/filing/' || g, 'qk-wsr:k954-' || g, decode('00', 'hex'),
            timestamptz '2026-12-22 20:30:00+00', $3
       from generate_series(1, 225) g`,
    [QK, ag, runWsr],
  );
  await c.query(
    `insert into core.rule_hearings (filing_id, ordinal, held_on, starts_at, place)
     select f.id, 1, date '2027-01-10', time '10:00', 'Room 1'
       from core.rule_filings f where f.jurisdiction_id = $1`,
    [QK],
  );
  await c.query(
    `insert into core.rule_filing_sections (filing_id, code, cite, action, caption)
     select f.id, $2, 'QK 1-1-1', 'amends', 'Changed text'
       from core.rule_filings f where f.jurisdiction_id = $1`,
    [QK, QK_CODE],
  );
  await c.query(
    `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, status, disposition,
          source_url, official_url, depth, section_count, child_count, last_run_id)
     values ($1, 'QK 1', 'title', null, '0001', 'Test title', 'current', null, 'https://example.test/qk/1',
             'https://example.test/qk/1', 0, 1, 1, $2),
            ($1, 'QK 1-1', 'chapter', 'QK 1', '0001-0001', 'Test chapter', 'current', null, 'https://example.test/qk/1-1',
             'https://example.test/qk/1-1', 1, 1, 1, $2),
            ($1, 'QK 1-1-1', 'section', 'QK 1-1', '0001-0001-0001', 'Test section', 'current', null,
             'https://example.test/qk/1-1-1', 'https://example.test/qk/1-1-1', 2, 0, 0, $2)`,
    [QK_CODE, runWac],
  );
  // A bill named by 55 filings, for loadRulesForBill's 50-row cut (item 3).
  const sessionId = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2027', '2027 session', 'regular', true, '2027-01-11') returning id`,
      [QK],
    )
  ).rows[0]!.id;
  billId = (
    await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
             introduced_on, content_hash, changed_at)
       values ($1, $2, 'HB', 954, 'HB 954', 'Concern testing', 'introduced', '2027-01-12',
               decode('00', 'hex'), now()) returning id`,
      [QK, sessionId],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.rule_filing_bills (filing_id, bill_id, cited, how)
     select f.id, $2, 'HB 954', 'session_law'
       from core.rule_filings f
      where f.jurisdiction_id = $1 and f.document_number between 'K954-001' and 'K954-055'`,
    [QK, billId],
  );
}, RULES_INDEX_WAIT);

afterAll(async () => {
  await wipe();
  await c.end();
  await cleanup(t);
});

describe("new filings true totals and paging", () => {
  it("shows the true total and pages 50 at a time in the address, with every filter and search", async () => {
    const page1 = await html(RulesIndexPage(sp({ state: QK_ABBR })));
    expect(page1).toContain("225 filings on file for Testland.");
    expect(section(page1, "new-filings")).toContain("225 filings");
    expect(page1).not.toContain("200 filings on file");
    expect(section(page1, "new-filings")).toContain("Filings 1 to 50 of 225.");
    expect(section(page1, "new-filings")).toContain("K954-225");
    expect(section(page1, "new-filings")).not.toContain("K954-175");
    expect(section(page1, "new-filings")).toMatch(/href="\/rules\?state=qk&amp;page=2"[^>]*>Next page/);

    const page2 = await html(RulesIndexPage(sp({ state: QK_ABBR, page: "2" })));
    expect(section(page2, "new-filings")).toContain("Filings 51 to 100 of 225.");
    expect(section(page2, "new-filings")).toContain("K954-175");
    expect(section(page2, "new-filings")).not.toContain("K954-225");
    expect(section(page2, "new-filings")).toMatch(/href="\/rules\?state=qk&amp;page=3"[^>]*>Next page/);

    const filtered = await html(RulesIndexPage(sp({ state: QK_ABBR, stage: "proposed", page: "2" })));
    expect(filtered).toContain("112 filings match these filters.");
    expect(section(filtered, "new-filings")).toContain("Filings 51 to 100 of 112.");
    expect(section(filtered, "new-filings")).toContain("stage=proposed");
    expect(section(filtered, "new-filings")).toMatch(/href="\/rules\?state=qk&amp;stage=proposed&amp;page=3"/);

    const searched = await html(RulesIndexPage(sp({ state: QK_ABBR, title: "Grape", page: "2" })));
    expect(searched).toContain("75 filings match these filters.");
    expect(section(searched, "new-filings")).toContain("Filings 51 to 75 of 75.");
    expect(section(searched, "new-filings")).toContain("title=Grape");
    expect(section(searched, "new-filings")).toContain("Grape filing");

    const byAgency = await html(RulesIndexPage(sp({ state: QK_ABBR, agency: ag, page: "2" })));
    expect(section(byAgency, "new-filings")).toContain("Filings 51 to 100 of 225.");
    expect(section(byAgency, "new-filings")).toContain(`agency=${ag}`);
  });

  it("clamps a page number past the end to the last page, never an error", async () => {
    const past = await html(RulesIndexPage(sp({ state: QK_ABBR, page: "999" })));
    expect(section(past, "new-filings")).toContain("Filings 201 to 225 of 225.");
    expect(section(past, "new-filings")).toContain("K954-025");
    expect(section(past, "new-filings")).not.toContain("K954-026");
    const empty = await html(RulesIndexPage(sp({ state: QK_ABBR, date: "2020-01-02", page: "9" })));
    expect(empty).toContain("No rule filings match these filters.");
    expect(empty).not.toContain("Something went wrong");
  });

  it("uses a key for the page and filter, so paging never reuses another page", async () => {
    rec.keys.length = 0;
    await html(RulesIndexPage(sp({ state: QK_ABBR, page: "2" })));
    expect(rec.keys).toHaveLength(1);
    expect(rec.keys[0]).toEqual(expect.arrayContaining(["rules-index", "qk", 2]));
    rec.keys.length = 0;
    await html(RulesIndexPage(sp({ state: QK_ABBR, title: "Grape", page: "2" })));
    expect(rec.keys[0]).toEqual(expect.arrayContaining(["qk", "Grape", 2]));
  });
});

describe("every cut list says so and links to the rest", () => {
  it("discloses open comments and hearings beyond 200 and shows all on the link", async () => {
    const page = await html(RulesIndexPage(sp({ state: QK_ABBR })));
    expect(page).toContain("Showing the first 200 of 225 open comment periods.");
    expect(page).toContain("Showing the first 200 of 225 hearings.");
    expect(page).toContain("all=1");
    expect(section(page, "open-comments")).not.toContain("K954-225");
    const all = await html(RulesIndexPage(sp({ state: QK_ABBR, all: "1" })));
    expect(all).not.toContain("Showing the first 200");
    expect(section(all, "open-comments")).toContain("K954-225");
  });

  it("discloses a cut on the agency page with the true count and links to all rules", async () => {
    const page = await html(RuleAgencyPage(params({ id: ag })));
    expect(page).toContain("225 filings");
    expect(page).toContain("Showing the first 200 of 225 filings.");
    expect(page).toContain(`/rules?state=qk&amp;agency=${ag}`);
    expect(page).toContain("Showing the first 200 of 225 open comment periods.");
    expect(page).toContain("Showing the first 200 of 225 hearings.");
  });

  it("discloses a cut section's filings with the true total and shows all on the link", async () => {
    const page = await html(RuleNodePage({ ...params({ state: QK_ABBR, cite: "QK-1-1-1" }), ...sp() }));
    expect(page).toContain("225 filings");
    expect(page).toContain("Showing the first 200 of 225 filings.");
    expect(page).toContain("all=1#rule-filings");
    const all = await html(RuleNodePage({ ...params({ state: QK_ABBR, cite: "QK-1-1-1" }), ...sp({ all: "1" }) }));
    expect(all).not.toContain("Showing the first 200");
    expect(all).toContain("K954-001");
  });

  it("reads only the filing fields the section's table prints (K-1194)", async () => {
    const node = await loadRuleNode(c, QK_ABBR, "QK-1-1-1");
    expect(node!.filings).toHaveLength(200);
    for (const f of node!.filings) {
      expect(Object.keys(f).sort()).toEqual([
        "action", "actions", "agencyId", "agencyName", "documentNumber", "filedOn", "id", "kind",
        "sectionCites", "sourceKind", "title",
      ]);
    }
  });

  it("returns the true bill filing total with the first 50 rows", async () => {
    const data = await loadRulesForBill(c, billId);
    expect(data.total).toBe(55);
    expect(data.rows).toHaveLength(50);
  });
});

describe("read times while a first load is running", () => {
  it("uses the latest stored filing and says older filings are still loading", async () => {
    await c.query(`update ingest.runs set status = 'running', finished_at = null where id = $1`, [runWsr]);
    try {
      const page = await html(RulesIndexPage(sp({ state: QK_ABBR })));
      expect(page).toContain("As of Dec 22, 2026");
      expect(page).toContain("Still loading older filings.");
      expect(page).not.toContain("last read time not recorded");
    } finally {
      await c.query(`update ingest.runs set status = 'succeeded', finished_at = '2026-12-22T11:00:00Z' where id = $1`, [runWsr]);
    }
    const done = await html(RulesIndexPage(sp({ state: QK_ABBR })));
    expect(done).toContain("As of Dec 22, 2026");
    expect(done).not.toContain("Still loading older filings.");
  });
});

describe("a source that has never been loaded", () => {
  it("says the filings are not loaded yet instead of claiming none are open", async () => {
    const page = await html(RulesIndexPage(sp({ state: QY_ABBR })));
    expect(page).toContain("not loaded yet");
    expect(page).not.toContain("No open comment periods for United States.");
    expect(page).not.toContain("No upcoming rule hearings for United States.");
    expect(page).not.toContain("0 filings on file for United States.");
    expect(page).not.toContain("No rule filings match these filters.");
  });
});
