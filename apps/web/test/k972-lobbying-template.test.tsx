// K-972 (decision 0869): /lobbying and its organization and lobbyist pages use the same template as
// the other law pages. Checked here: the shared search field and Filters rail (the class names
// /votes draws), every address (j, period, issue, q, page), filters that survive paging, a place
// added as data, empty states that tell the truth, a read time shown whenever one exists, and the
// detail pages' facts, bands, sources and pager. Rows are written to the scratch database of
// k972-lobby-setup.ts, beside the rollup it ran; the totals are checked in k972-lobbying-totals.
import { existsSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${LOBBY_DB}`;

const env = vi.hoisted(() => ({ ctx: null as object | null, store: new Map<string, string>(), lookups: [] as string[] }));
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!env.ctx) throw new Error("no Worker request");
    return { ctx: env.ctx, env: {} };
  },
}));
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    env.lookups.push(String(JSON.parse(key)[1]));
    if (!env.store.has(key)) env.store.set(key, await fill());
    return env.store.get(key)!;
  },
}));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const stateId = (abbr: string) => `ocd-jurisdiction/country:us/state:${abbr}/government`;
const READ = "2026-12-22T15:00:00Z";
type Search = Record<string, string>;
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/\s+/g, " ");

let db: Client;
const ids = {} as Record<"spender" | "plain" | "many" | "pdc", string>;

async function visit<P>(load: () => Promise<{ default: (p: P) => unknown }>, props: P) {
  env.lookups.length = 0;
  env.ctx = {};
  vi.resetModules();
  try {
    const mod = await load();
    const page = await mod.default(props);
    return { html: renderToStaticMarkup(page as React.ReactElement), lookups: [...env.lookups] };
  } finally {
    env.ctx = null;
  }
}
const overview = (sp: Search = {}) => visit(() => import("@/app/(public)/lobbying/page") as never, { searchParams: Promise.resolve(sp) });
const orgPage = (id: string, sp: Search = {}) =>
  visit(() => import("@/app/(public)/lobbying/orgs/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve(sp) });
const filerPage = (id: string, sp: Search = {}) =>
  visit(() => import("@/app/(public)/lobbying/lobbyists/[id]/page") as never, { params: Promise.resolve({ id }), searchParams: Promise.resolve(sp) });

const hasClass = (html: string, name: string) => new RegExp(`class="[^"]*\\b${name}\\b`).test(html);

beforeAll(async () => {
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${LOBBY_DB}` });
  await db.connect();
  const org = async (name: string) =>
    (await db.query<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id", [name])).rows[0]!.id;
  ids.spender = await org("Lead Spender 972");
  ids.plain = await org("Periods Only 972");
  ids.many = await org("Many Filings 972");
  // Places added as data: Oregon comes from the real rollup (k972-lobby-setup.ts); Nevada has a read
  // source and stored reports but no totals; Idaho a read source and nothing else; Montana's source
  // has not finished its first read.
  for (const [abbr, name] of [["nv", "Nevada"], ["id", "Idaho"], ["mt", "Montana"]] as const) {
    await db.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'state', $2, $3, 'America/Los_Angeles', $2 || ' Legislature') on conflict do nothing`,
      [stateId(abbr), name, abbr],
    );
  }
  await db.query(
    `insert into core.lobby_sources (jurisdiction_id, adapter, read_at) values
       ($1, 'nv-sos', $4), ($2, 'id-sos', $4), ($3, 'mt-coppr', null)
     on conflict (jurisdiction_id) do update set read_at = excluded.read_at`,
    [stateId("nv"), stateId("id"), stateId("mt"), READ],
  );
  await db.query(
    `insert into core.lobby_reports (jurisdiction_id, client_name_raw, lobbyist_name, period_start, period_end, compensation,
        source_key, filer_key, source_url, content_hash)
     values ($1, 'Client', 'Lobbyist', '2025-01-01', '2025-01-31', 10, 'k972-nv-1', 'nv-1', 'https://example.test/nv', 'x')`,
    [stateId("nv")],
  );
  // Washington 2096: one lead spender and 55 more on Health, so there are two pages of fifty.
  await db.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, issues)
     select case when n = 0 then $2::uuid else gen_random_uuid() end, $1, '2096-01-01', '2096-12-31',
            case when n = 0 then 'Lead Spender 972' else 'Filler 972 ' || lpad(n::text, 2, '0') end,
            1000000 - n, 'pdc-l2', 1, 1, 0, '{Health}'
       from generate_series(0, 55) n`,
    [WA, ids.spender],
  );
  await db.query(
    `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend, reports, orgs, filers, bills, issues, changes)
     values ($1, '2096-01-01', '2096-12-31', 55999000, 56, 58, 3, 0, $2::jsonb, $3::jsonb),
            ($4, '2096-07-01', '2096-09-30', 500, 1, 1, 1, 0, '[]', '{}'),
            ($5, '2096-01-01', '2096-12-31', 700, 1, 1, 1, 0, '[]', '{}')`,
    [WA, JSON.stringify([{ code: "Health", label: "Health", reports: 56 }]), JSON.stringify({ basis: "year-to-date", through: "2096-12-31", rows: [] }), US, stateId("or")],
  );
  await db.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, issues)
     values (gen_random_uuid(), $1, '2096-01-01', '2096-12-31', 'Oregon Spender 972', 700, 'state-reports', 1, 1, 0, '{}')`,
    [stateId("or")],
  );
  await db.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, issues)
     values (gen_random_uuid(), $1, '2096-07-01', '2096-09-30', 'Federal Spender 972', 500, 'lda-income', 1, 1, 0, '{}')`,
    [US],
  );
  // An org with periods and no summary row, and one whose summary lists 30 filings.
  await db.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, issues, filer_list)
     values ($1, $2, '2096-01-01', '2096-12-31', 'Periods Only 972', 300, 'pdc-l2', 1, 1, 0, '{}', '[]')`,
    [ids.plain, WA],
  );
  const filings = Array.from({ length: 30 }, (_, i) => ({
    j: "wa", start: `2096-${String((i % 12) + 1).padStart(2, "0")}-01`, end: `2096-${String((i % 12) + 1).padStart(2, "0")}-28`,
    filer: `Firm ${String(i + 1).padStart(2, "0")}`, key: "pdc-9721", amount: 100 + i, url: `https://my.pdc.wa.gov/l2/${9000 + i}`, form: "L-2", read: READ,
  }));
  await db.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, issues, filer_list)
     values ($1, $2, '2096-01-01', '2096-12-31', 'Many Filings 972', 900, 'pdc-l2', 30, 1, 0, '{}', '[]')`,
    [ids.many, WA],
  );
  await db.query(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, issues, agencies, positions, filings, bill_counts)
     values ($1, 'Many Filings 972', $2, '2096-01-01', '2096-01-01', 30, 0, '[]', '[]', '[]', $3::jsonb, '{}')`,
    [ids.many, [WA], JSON.stringify(filings)],
  );
  ids.pdc = "pdc-9721";
  await db.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills, issues, positions)
     values ('pdc-9721', $1, 'Firm 972', '2096-01-01', '2096-01-01', 30, 0, '[]', '[]', '[]')`,
    [WA],
  );
  await db.query(
    `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, compensation, reports, bills, client_list)
     select 'pdc-9721', $1, make_date(2096 - n, 1, 1), make_date(2096 - n, 12, 31), 'Firm 972', 1, 100 + n, 1, 0,
            jsonb_build_array(jsonb_build_object('orgId', $2::text, 'name', 'Many Filings 972', 'amount', 100 + n, 'expenses', null, 'sub', false, 'own', false, 'via', null, 'viaKey', null))
       from generate_series(0, 11) n`,
    [WA, ids.many],
  );
});

afterAll(async () => {
  await db.end();
});
beforeEach(() => env.store.clear());

describe("the shared search field and Filters rail", () => {
  it("uses the class names /votes draws, with no form or switch of its own", async () => {
    const { html } = await overview({ j: "wa" });
    const { FloorVoteFilterPanel } = await import("@/components/FloorVoteFilters");
    const { NO_FLOOR_VOTE_FILTERS } = await import("@/lib/vote-filters");
    const votes = renderToStaticMarkup(
      <FloorVoteFilterPanel
        state={undefined}
        filters={NO_FLOOR_VOTE_FILTERS}
        typed={{ from: "", to: "" }}
        errors={[]}
        legislatures={[]}
        currentState="wa"
        chambers={[]}
        sentence="x"
        clearHref={null}
      >
        <p />
      </FloorVoteFilterPanel>,
    );
    for (const name of ["bill-browse", "bill-filter-form", "bill-search", "bill-fold", "filter-fields", "list-panel", "list-head", "list-summary", "field", "label"]) {
      expect(hasClass(votes, name), `/votes has ${name}`).toBe(true);
      expect(hasClass(html, name), `/lobbying has ${name}`).toBe(true);
    }
    expect(html).toContain('role="search"');
    expect(html).toMatch(/<button class="btn" type="submit">Search<\/button>/);
    expect(html).toContain("<summary>Filters</summary>");
    expect(html).toMatch(/<input[^>]*name="q"/);
    for (const label of ["Jurisdiction", "Period", "Issue"]) expect(text(html)).toContain(label);
    expect(html).not.toContain("lobby-filters");
    expect(html).not.toContain("lobby-switch");
    expect(html).not.toContain("lobby-field");
  });

  it("chooses the jurisdiction from data: Washington, Congress, and every state with a source", async () => {
    const { html } = await overview({ j: "wa" });
    const menu = /name="j"[\s\S]*?<\/select>/.exec(html)?.[0] ?? "";
    for (const name of ["Washington", "Congress", "Oregon", "Nevada", "Idaho", "Montana"]) expect(menu).toContain(name);
  });

  it("is gone with its old form: LobbyFilterForm is deleted", () => {
    expect(existsSync(new URL("../components/lobbying/LobbyFilterForm.tsx", import.meta.url))).toBe(false);
  });
});

describe("every address works", () => {
  it("opens Washington on the current year, from one lookup", async () => {
    const { html, lookups } = await overview({ j: "wa" });
    expect(text(html)).toContain("Washington lobbying");
    expect(text(html)).toContain("reported lobbying in Washington in 2026");
    expect(lookups).toEqual(["lobby-overview-5"]);
    // An unfinished year can still be chosen.
    const chosen = await overview({ period: "2096" });
    expect(text(chosen.html)).toContain("$55,999,000");
    expect(text(chosen.html)).toContain("58 organizations reported lobbying in Washington in 2096");
  });

  it("takes j and period for Congress, a place added as data, and an older year", async () => {
    expect(text((await overview({ j: "us", period: "2096-q3" })).html)).toContain("Federal lobbying");
    expect(text((await overview({ j: "us", period: "2096-q3" })).html)).toContain("Q3 2096");
    const oregon = text((await overview({ j: "or", period: "2096" })).html);
    expect(oregon).toContain("Oregon lobbying");
    expect(oregon).toContain("Oregon Spender 972");
    expect(text((await overview({ period: "2025" })).html)).toContain("in 2025");
  });

  it("shows every place for an unknown j (K-1049)", async () => {
    const { AllLobbying } = await import("@/app/(public)/lobbying/AllLobbying");
    const page = (await import("@/app/(public)/lobbying/page")).default as unknown as (p: object) => Promise<React.ReactElement>;
    env.ctx = {};
    try {
      expect((await page({ searchParams: Promise.resolve({ j: "zz" }) })).type).toBe(AllLobbying);
    } finally {
      env.ctx = null;
    }
  });

  it("takes issue and q and says so in the sentence, with the box showing the name", async () => {
    const { html } = await overview({ period: "2096", issue: "Health", q: "Filler 972" });
    expect(text(html)).toMatch(/55 organizations .* in Washington in 2096 .*Health.*named like “Filler 972”/);
    expect(html).toContain('name="q" value="Filler 972"');
    expect(html).toContain("Clear filters");
  });

  it("keeps filters across pages, and page 1 carries no page", async () => {
    const f = { period: "2096", issue: "Health", q: "972" };
    const p1 = (await overview(f)).html;
    expect(p1).toContain('href="/lobbying?j=wa&amp;period=2096&amp;issue=Health&amp;q=972&amp;page=2#spenders"');
    const p2 = (await overview({ ...f, page: "2" })).html;
    expect(text(p2)).toContain("Organizations 51 to 56 of 56.");
    expect(p2).toContain('href="/lobbying?j=wa&amp;period=2096&amp;issue=Health&amp;q=972#spenders"');
    expect(p2).not.toMatch(/page=1/);
    // A page past the end shows the last one; without the issue, the two with no issue join it.
    expect(text((await overview({ ...f, page: "99" })).html)).toContain("Organizations 51 to 56 of 56.");
    expect(text((await overview({ period: "2096", q: "972", page: "2" })).html)).toContain("Organizations 51 to 58 of 58.");
  });

  it("keeps the CSV link with every filter, and a Congress page links Congress's", async () => {
    const { html } = await overview({ period: "2096", issue: "Health", q: "972" });
    expect(html).toContain('href="/lobbying/csv?j=wa&amp;period=2096&amp;issue=Health&amp;q=972"');
    expect((await overview({ j: "us", period: "2096-q3" })).html).toContain('href="/lobbying/csv?j=us&amp;period=2096-q3"');
  });

  it("links the issues on the page to the filtered list", async () => {
    expect((await overview({ period: "2096" })).html).toContain('href="/lobbying?j=wa&amp;period=2096&amp;issue=Health"');
  });

  it("offers the quick links and the figures beside the sentence", async () => {
    const words = text((await overview({ period: "2025" })).html);
    expect(words).toContain("Quick links:");
    expect(words).toContain("Largest spenders");
    expect(words).toContain("What changed");
    expect(words).toContain("Issues lobbied most");
    expect(words).toContain("Compensation and expenses reported");
  });
});

describe("an unfinished period does not mislead", () => {
  // The scratch rows end in December 2026, so these read as of that month, whatever the clock says.
  beforeAll(() => vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T20:00:00Z") }));
  afterAll(() => vi.useRealTimers());

  it("decides completeness from one filing calendar, per jurisdiction", async () => {
    const { filingDueOn, periodComplete } = await import("@/lib/data/lobbyingLabels");
    // Federal: LD-2s are due 20 days after the quarter, so the due day itself is still open.
    expect(filingDueOn("us", "2026-12-31")).toBe("2027-01-20");
    expect(periodComplete("us", "2026-12-31", "2027-01-20")).toBe(false);
    expect(periodComplete("us", "2026-12-31", "2027-01-21")).toBe(true);
    expect(periodComplete("us", "2026-09-30", "2026-12-22")).toBe(true);
    // Washington and any state without its own entry: 15 days after the year's last day.
    expect(filingDueOn("wa", "2026-12-31")).toBe("2027-01-15");
    // The first deadline of a Washington year is its January reports' (February 15); a federal quarter has one.
    const { firstDueOn, periodStarted, nextDue } = await import("@/lib/data/lobbyingLabels");
    expect(firstDueOn("wa", "2026-01-01", "2026-12-31")).toBe("2026-02-15");
    expect(firstDueOn("us", "2026-10-01", "2026-12-31")).toBe("2027-01-20");
    expect(periodStarted("wa", "2026-01-01", "2026-12-31", "2026-02-15")).toBe(false);
    expect(periodStarted("wa", "2026-01-01", "2026-12-31", "2026-02-16")).toBe(true);
    expect(periodStarted("wa", "2027-01-01", "2027-12-31", "2026-12-22")).toBe(false);
    expect(nextDue("wa", "2026-01-01", "2026-12-31", "2026-12-22")).toEqual({ label: "December", due: "2027-01-15" });
    expect(nextDue("wa", "2026-01-01", "2026-12-31", "2026-12-15")).toEqual({ label: "November", due: "2026-12-15" });
    expect(nextDue("us", "2026-10-01", "2026-12-31", "2026-12-22")).toEqual({ label: "Q4 2026", due: "2027-01-20" });
    expect(nextDue("wa", "2025-01-01", "2025-12-31", "2026-12-22")).toBeNull();
    expect(filingDueOn("or", "2026-12-31")).toBe("2027-01-15");
    expect(periodComplete("wa", "2025-12-31", "2026-01-16")).toBe(true);
    expect(periodComplete("wa", "2026-12-31", "2026-12-22")).toBe(false);
  });

  it("opens each place on its newest period with a reporting deadline fully passed", async () => {
    // Federal: the whole quarter must be due, so Q3 2026 (due Oct 20) and not Q4 2026 (due Jan 20, 2027).
    expect(text((await overview({ j: "us" })).html)).toContain("in Q3 2026");
    // Washington reports monthly: January 2026's was due February 15, so 2026 is open already.
    expect(text((await overview({ j: "wa" })).html)).toContain("in Washington in 2026");
    expect(text((await overview({ j: "or" })).html)).toContain("in Oregon in 2025");
  });

  it("says plainly that reports are still coming in, with the due date, and shows no what-changed list", async () => {
    const { html } = await overview({ j: "us", period: "2096-q3" });
    const words = text(html);
    expect(words).toContain("Reports are still coming in for this period. They are due by Oct 20, 2096");
    expect(words).toContain("can still grow");
    expect(words).not.toContain("What changed");
    expect(html).not.toContain('id="changes-h"');
    expect(words).toContain("Q3 2096 (in progress)");
    expect(text((await overview({ j: "us", period: "2026-q4" })).html)).not.toContain("What changed");
    // A finished period keeps it.
    expect(text((await overview({ period: "2025" })).html)).toContain("What changed");
  });

  it("keeps What changed for the Washington year in progress, says which months it compares and when the next reports are due", async () => {
    const words = text((await overview({ j: "wa" })).html);
    expect(words).toContain("2026 is still in progress. The next reports, for December, are due by Jan 15, 2027.");
    expect(words).toContain("What changed");
    expect(words).toContain("January to October 2026 against the same months of 2025");
    expect(words).toContain("Reports for the months after October are not in this comparison.");
    expect(words).not.toContain("Reports are still coming in for this period");
  });

  it("says the figures are for the whole period when a filter is on", async () => {
    const filtered = text((await overview({ period: "2096", q: "Filler 972 0" })).html);
    expect(filtered).toContain("These figures are for the whole period, not for the filtered list below.");
    expect(text((await overview({ period: "2096" })).html)).not.toContain("whole period, not");
  });

  it("gives the Counted from column its share and keeps the quick links apart from the first section", async () => {
    const fed = (await overview({ j: "us", period: "2025-q2" })).html;
    expect(fed).toContain('class="t lobby-table stack lobby-fed"');
    expect(fed).toContain('<th scope="col" class="lobby-basis">Counted from</th>');
    const css = (await import("node:fs")).readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
    expect(css).toMatch(/table\.lobby-fed th\.lobby-basis \{ width: 26%/);
    // The first section follows the quick links at the sections' own distance: only a section with
    // nothing before it starts flush.
    expect(css).toContain(".lobby-browse .list-panel > .section:first-child { margin-top: 0; }");
    const bills = (await import("node:fs")).readFileSync(new URL("../app/styles/bills.css", import.meta.url), "utf8");
    expect(bills).not.toMatch(/lobby-browse[^{]*first-of-type/);
  });
});

describe("the empty states tell the truth", () => {
  it("never says none are on file for a source that has been read: its reports may be stored", async () => {
    for (const j of ["nv", "id"]) {
      const words = text((await overview({ j })).html);
      expect(words).toMatch(/Kestrel has read (Nevada|Idaho)'s lobbying source, but its totals are not ready yet\./);
      expect(words).not.toContain("on file yet");
    }
  });

  it("says a source that has not finished its first read is still being read, and never that it has reports", async () => {
    const words = text((await overview({ j: "mt" })).html);
    expect(words).toContain("Kestrel has not finished reading Montana's lobbying reports yet.");
    expect(words).not.toMatch(/Kestrel has Montana lobbying reports/);
    expect(words).not.toContain("on file yet");
  });

  it("answers an empty place from the source and rollup tables, never by reading core.lobby_reports (no unbounded scan)", async () => {
    const { readOverview } = await import("@/lib/data/lobbyingPublic");
    const seen: string[] = [];
    const spy = { query: (sql: string, params?: unknown[]) => (seen.push(String(sql)), db.query(sql, params)) } as unknown as Client;
    const read = (place: string) => readOverview(spy, { place, period: null, q: null, issue: null, page: 1 }, "2026-12-22");
    for (const place of ["nv", "id", "mt"]) await read(place);
    expect(seen.length).toBeGreaterThanOrEqual(3);
    expect(seen.filter((q) => /lobby_reports/.test(q))).toEqual([]);
    // Washington is not empty. Its page looks for one report behind most of a listed total (decision
    // 0875): one read, of the listed organizations' reports in that one period, and no other.
    seen.length = 0;
    await read("wa");
    const reports = seen.filter((q) => /lobby_reports/.test(q));
    expect(reports).toHaveLength(1);
    expect(reports[0]).toContain("where p.org_id = any($1::uuid[]) and p.jurisdiction_id = $2 and p.period_start = $3::date");
    expect(reports[0]).toContain("where r.org_id = d.id and r.period_start between w.ps and w.pe and r.jurisdiction_id = w.jid");
  });

  it("says no organization matches when filters match nothing", async () => {
    const words = text((await overview({ period: "2096", q: "zzzz-nothing-972" })).html);
    expect(words).toContain("No organization matches these filters.");
    expect(words).not.toContain("on file yet");
  });
});

describe("a read time that exists is shown", () => {
  it("never says the read time is not recorded on the overview", async () => {
    await db.query("update core.lobby_sources set read_at = $2 where jurisdiction_id = any($1::text[])", [[WA, US, stateId("or")], READ]);
    for (const sp of [{ j: "wa" }, { j: "us", period: "2096-q3" }, { j: "or" }] as Search[]) {
      const { html } = await overview(sp);
      expect(text(html)).not.toMatch(/not recorded/);
      expect(text(html)).toMatch(/As of/);
    }
  });

  it("never says it on an organization with periods and no summary row", async () => {
    const { html } = await orgPage(ids.plain);
    expect(text(html)).not.toMatch(/not recorded/);
    expect(text(html)).toMatch(/As of/);
  });

  it("never says it on a lobbyist page", async () => {
    const { html } = await filerPage(ids.pdc);
    expect(text(html)).not.toMatch(/not recorded/);
  });
});

describe("the organization and lobbyist pages use the detail template", () => {
  const sections = (html: string) => [...html.matchAll(/<section\b.*?<\/section>/gs)].map((m) => m[0]);

  it("has a header, a facts list, alternating bands, and a source on every panel", async () => {
    for (const html of [(await orgPage(ids.many)).html, (await filerPage(ids.pdc)).html]) {
      expect(html).toContain('class="dash bands"');
      expect(html).toContain('<dl class="facts">');
      const all = sections(html);
      expect(all.length).toBeGreaterThan(2);
      // Every panel names its source and read time; the one exception is a sign-in panel with no
      // sign-ins, which has no read to cite and says so.
      for (const s of all) expect(s, s.slice(0, 120)).toMatch(/class="source|no committee sign-in records/);
      expect(html).toContain("/connections?kind=");
    }
  });

  it("pages a long table with the shared pager and keeps the page in the address", async () => {
    const one = (await orgPage(ids.many)).html;
    expect(text(one)).toContain("Filings 1 to 25 of 30.");
    expect(one).toContain(`href="/lobbying/orgs/${ids.many}?filings=2#filings"`);
    const two = (await orgPage(ids.many, { filings: "2" })).html;
    expect(text(two)).toContain("Filings 26 to 30 of 30.");
    expect(two).toContain(`href="/lobbying/orgs/${ids.many}#filings"`);
    expect(text((await orgPage(ids.many, { filings: "99" })).html)).toContain("Filings 26 to 30 of 30.");
    const periods = (await filerPage(ids.pdc)).html;
    expect(text(periods)).toContain("Years 1 to 6 of 12.");
    expect(periods).toContain('href="/lobbying/lobbyists/pdc-9721?periods=2#clients"');
  });

  it("reads one lookup each, as before", async () => {
    expect((await orgPage(ids.many)).lookups).toEqual(["lobby-org-3"]);
    expect((await filerPage(ids.pdc)).lookups).toEqual(["lobby-filer-3"]);
  });
});

describe("a state added as data works on every lobbying page and in the CSV", () => {
  const EVERGREEN = "00000000-0000-4972-8000-000000000001";
  const csv = async (qs: string) => {
    vi.resetModules();
    env.ctx = {};
    try {
      const { GET } = await import("@/app/(public)/lobbying/csv/route");
      const res = await (GET as unknown as (r: Request) => Promise<Response>)(new Request(`http://k.test/lobbying/csv${qs}`));
      return { res, body: await res.text() };
    } finally {
      env.ctx = null;
    }
  };

  it("opens an organization with Washington and Oregon reports, naming Oregon from the data", async () => {
    const { html } = await orgPage(EVERGREEN);
    const words = text(html);
    expect(words).toContain("Oregon");
    expect(words).toContain("Oregon, by year");
    expect(words).toContain("Washington, by year");
    // Issues and offices named in the Oregon reports, with the Oregon address.
    expect(html).toContain('href="/lobbying?j=or&amp;issue=Forestry"');
    expect(words).toMatch(/Legislature\s+Oregon, 2 reports/);
    // The lobbyist or firm links to its own page.
    expect(html).toContain('href="/lobbying/lobbyists/or-100"');
  });

  it("accounts for every report its facts count: the periods shown hold them all", async () => {
    const { html } = await orgPage(EVERGREEN);
    const facts = /<dl class="facts">.*?<\/dl>/s.exec(html)?.[0] ?? "";
    const claimed = Number(/(\d+) reports? names? it/.exec(text(facts))?.[1]);
    const shown = (await db.query<{ n: string }>(
      "select coalesce(sum(reports), 0) as n from core.lobby_org_periods where org_id = $1",
      [EVERGREEN],
    )).rows[0]!.n;
    expect(claimed).toBe(Number(shown));
    expect(claimed).toBeGreaterThan(0);
  });

  it("opens a lobbyist of the added state, from the source's own name", async () => {
    const { html } = await filerPage("or-100");
    const words = text(html);
    // Oregon has its own words now (decision 0890). A state with none is Colorado's in k978 and k995.
    expect(words).toContain("Oregon lobbyist or employer");
    expect(words).toContain("Evergreen Growers");
    expect(words).not.toMatch(/PDC|Public Disclosure|LDA/);
    expect(html).toContain('href="/connections?kind=lobbyist&amp;id=or-100"');
  });

  it("downloads Oregon's CSV without calling its spending Washington's L-2 reports", async () => {
    const { res, body } = await csv("?j=or&period=2025");
    expect(res.status).toBe(200);
    expect(body).toContain("Evergreen Growers");
    expect(body).toContain(",Its own reports,");
    expect(body).not.toMatch(/L-2/);
  });

  it("downloads the period the page opens on when none is named", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-22T20:00:00Z") });
    try {
      const fed = await csv("?j=us");
      expect(fed.res.headers.get("content-disposition")).toContain("kestrel-lobbying-us-2026-q3.csv");
      expect(text((await overview({ j: "us" })).html)).toContain("in Q3 2026");
      const wa = await csv("");
      expect(wa.res.headers.get("content-disposition")).toContain("kestrel-lobbying-wa-2026.csv");
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("the detail pages account for what they say", () => {
  it("says how many reports an organization has from its periods when its summary row is missing", async () => {
    const words = text((await orgPage(ids.plain)).html);
    expect(words).toContain("1 report names it as a client or filer");
    expect(words).not.toContain("None on file");
  });

  it("labels each pager's navigation by its table, and draws no landmark for a single page", async () => {
    const { LobbyPager, pageOf } = await import("@/components/lobbying/LobbyPaging");
    const rows = Array.from({ length: 60 }, (_, i) => i);
    const draw = (n: number, param: string, noun: { one: string; many: string }) =>
      renderToStaticMarkup(
        <LobbyPager path="/x" sp={{}} keys={["a", "b"]} param={param} anchor={param} noun={noun} slice={pageOf(rows.slice(0, n), {}, param, 25)} total={n} />,
      );
    const two = draw(60, "a", { one: "Filing", many: "Filings" });
    const three = draw(60, "b", { one: "Bill", many: "Bills" });
    expect(two).toContain('aria-label="Filings, pages"');
    expect(three).toContain('aria-label="Bills, pages"');
    const one = draw(10, "a", { one: "Filing", many: "Filings" });
    expect(one).not.toContain("<nav");
    expect(text(one)).toContain("Filings 1 to 10 of 10.");
  });
});
