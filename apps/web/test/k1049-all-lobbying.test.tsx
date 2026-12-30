// K-1049 (decision 0918): /lobbying with "All legislatures" lists every place with totals, each with its
// own figures and never a sum of them, and the newest reports of each; a name searches every place. An
// organization of several places cites them in one line with each source inside. The rows are the
// recorded states' through the real loaders and rollup (k978-state-setup.ts).
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { STATES_DB } from "./k978-state-setup";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${STATES_DB}`;
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  usePathname: () => "/lobbying",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
}));

type Search = Record<string, string>;
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
const draw = async (mod: Promise<{ default: unknown }>, props: object) =>
  renderToStaticMarkup((await ((await mod).default as (p: never) => Promise<React.ReactElement>)(props as never)));
/** The page, with the one async part it hands over to drawn too. */
const overview = async (sp: Search) => {
  const page = (await import("@/app/(public)/lobbying/page")).default as unknown as (p: object) => Promise<React.ReactElement<{ q: string | null }>>;
  const el = await page({ searchParams: Promise.resolve(sp) });
  const { AllLobbying } = await import("@/app/(public)/lobbying/AllLobbying");
  return renderToStaticMarkup(el.type === AllLobbying ? await AllLobbying(el.props) : el);
};
const section = (html: string, id: string) => new RegExp(`<section class="section" aria-labelledby="${id}">[\\s\\S]*?</section>`).exec(html)?.[0] ?? "";
const rowsOf = (html: string) => [...html.matchAll(/<tr>(<td[\s\S]*?)<\/tr>/g)].map((m) => m[1]!);

let db: Client;
/** One Congress report as lda_store.py stores it, tied to its filing: the scratch rows have only the filing. */
const LD2 = "00000000-0000-4972-8000-0000000a0007";
const unseed = async () => {
  await db.query("update core.lda_filings set report_id = null where filing_uuid = $1", [LD2]);
  await db.query("delete from core.lobby_reports where source_key = 'k1049:us'");
};
beforeAll(async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-24T18:00:00Z") });
  db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${STATES_DB}` });
  await db.connect();
  await unseed();
  await db.query(
    `with r as (
       insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end, compensation, source_key, content_hash)
       select 'ocd-jurisdiction/country:us/government', c.org_id, 'Beacon Energy', 'Firm One LLP', f.period_start, f.period_end, f.income, 'k1049:us', 'x'
         from core.lda_filings f join core.lda_clients c on c.id = f.client_id where f.filing_uuid = $1 returning id)
     update core.lda_filings set report_id = r.id from r where filing_uuid = $1`,
    [LD2],
  );
}, 60_000);
afterAll(async () => {
  vi.useRealTimers();
  await unseed();
  await db?.end();
});

describe("every place's lobbying", () => {
  it("is what the page opens on, first in the menu, with a row for each place that has totals", async () => {
    const html = await overview({});
    const menu = /<select[^>]*name="j"[\s\S]*?<\/select>/.exec(html)![0];
    expect(/<option[^>]*>([^<]*)/.exec(menu)![1]).toBe("All legislatures");
    expect(menu).toMatch(/<option value="all" selected/);
    const { rows } = await db.query<{ name: string; abbr: string }>(
      "select j.name, j.abbr from core.jurisdictions j where exists (select 1 from core.lobby_jurisdiction_periods p where p.jurisdiction_id = j.id) order by 1",
    );
    const shown = rowsOf(section(html, "places-h")).map((r) => /href="\/lobbying\?j=(\w\w)"[^>]*>([^<]+)/.exec(r)!.slice(1));
    expect(shown.map(([abbr]) => abbr).sort()).toEqual(rows.map((r) => r.abbr).sort());
    expect(shown.slice(0, 2)).toEqual([["wa", "Washington"], ["us", "Congress"]]);
    expect(text(html)).toContain(`Lobbying reports from ${rows.length} places.`);
  });

  it("gives each place the figures and read time of its own page, and no sum of them", async () => {
    const html = await overview({});
    const table = section(html, "places-h");
    const { rows } = await db.query<{ abbr: string; reports: number; orgs: number; spend: number }>(
      `select j.abbr, sum(p.reports)::int as reports, sum(p.orgs)::int as orgs, sum(p.spend)::float8 as spend
         from core.lobby_jurisdiction_periods p join core.jurisdictions j on j.id = p.jurisdiction_id group by 1`,
    );
    const seen: number[][] = [];
    for (const r of rowsOf(table)) {
      const abbr = /j=(\w\w)/.exec(r)![1]!;
      const own = text(await overview({ j: abbr }));
      const cell = (label: string) => text(new RegExp(`data-label="${label}">([\\s\\S]*?)</td>`).exec(r)![1]!).trim();
      expect(own, abbr).toContain(`${cell("Reports")} `);
      expect(own, abbr).toContain(`${cell("Organizations")} Organization`);
      const amount = text(/lobby-all-total">([^<]*)/.exec(r)![1]!);
      expect(own, abbr).toContain(amount);
      expect(cell("As of"), abbr).toMatch(/^\w{3} \d+, 20\d\d, .* [A-Z]{2,4}$/);
      expect(own, abbr).toContain(cell("As of"));
      seen.push(["Reports", "Organizations"].map((l) => Number(cell(l).replace(/,/g, ""))));
    }
    expect(seen).toHaveLength(rows.length);
    // No figure on the page is the sum of the column.
    const figures = new Set((text(html).match(/\d[\d,]*/g) ?? []).map((n) => Number(n.replace(/,/g, ""))));
    for (const i of [0, 1]) expect(figures.has(seen.reduce((n, s) => n + s[i]!, 0))).toBe(false);
    expect(text(table)).toContain("There is no total for all of them: each place reports different things for a different period.");
  });

  it("lists the newest reports of each place, with the report and the organization linked", async () => {
    const newest = section(await overview({}), "newest-h");
    const rows = rowsOf(newest);
    const per = new Map<string, number>();
    for (const r of rows) {
      const place = /data-label="Legislature">([^<]+)/.exec(r)![1]!;
      per.set(place, (per.get(place) ?? 0) + 1);
      expect(r).toMatch(/href="\/lobbying\/orgs\/[0-9a-f-]{36}"/);
    }
    expect([...per.keys()].sort()).toEqual(["Colorado", "Congress", "Illinois", "Oregon", "Texas", "Washington"]);
    expect(Math.max(...per.values())).toBeLessThanOrEqual(2);
    expect(newest).toContain(`href="https://lda.gov/filings/${LD2}/"`);
    expect(text(newest)).toContain("October 2026");
    expect(text(newest)).toMatch(/\$[\d,]+ to \$[\d,]+/);
  });

  it("reads a removed report, a lobbyist's own funds and a month not begun nowhere", async () => {
    const { readAllLobbying } = await import("@/lib/data/lobbyingAll");
    await db.query("begin");
    try {
      const add = (key: string, start: string, end: string, extra: string, value: string) =>
        db.query(
          `insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end, source_key, filer_key, content_hash${extra ? `, ${extra}` : ""})
           select jurisdiction_id, org_id, 'c', $1, $2::date, $3::date, $1, filer_key, 'x'${extra ? `, ${value}` : ""} from core.lobby_reports
            where filer_key like 'co-%' and org_id is not null limit 1`,
          [key, start, end],
        );
      await add("k1049 removed", "2026-12-01", "2026-12-31", "removed_at", "now()");
      await add("k1049 own funds", "2026-12-01", "2026-12-31", "own_funds", "true");
      await add("k1049 next month", "2027-01-01", "2027-01-31", "", "");
      await add("k1049 newest", "2026-12-01", "2026-12-31", "", "");
      const filers = (await readAllLobbying(db as never, null, new Date("2026-12-24T18:00:00Z"))).newest.map((r) => r.filer);
      expect(filers.filter((f) => f.startsWith("k1049"))).toEqual(["k1049 newest"]);
    } finally {
      await db.query("rollback");
    }
  });

  it("hides the period and the issue, which belong to one place", async () => {
    const html = await overview({});
    expect(html).not.toContain('name="period"');
    expect(html).not.toContain('name="issue"');
    expect(await overview({ j: "co" })).toContain('name="period"');
  });

  it("asks in two statements", async () => {
    const { readAllLobbying } = await import("@/lib/data/lobbyingAll");
    for (const q of [null, "Growers"]) {
      let asked = 0;
      const client = { query: (...a: unknown[]) => (asked++, (db.query as (...x: unknown[]) => unknown)(...a)) };
      await readAllLobbying({ query: client.query.bind(db) } as never, q);
      expect(asked).toBe(2);
    }
  });
});

describe("a name searched in every place", () => {
  it("finds organizations wherever they report, and names the places", async () => {
    const html = await overview({ q: "evergreen" });
    const rows = rowsOf(section(html, "matches-h"));
    expect(rows.map((r) => text(r).replace(/\s+/g, " ").trim())).toEqual(expect.arrayContaining([expect.stringMatching(/^Evergreen Growers Washington, Congress, .*Oregon$/)]));
    expect(text(html)).toContain("named like “evergreen”.");
    expect(html).toMatch(/href="\/lobbying"[^>]*>Clear filters/);
    expect(section(html, "places-h")).toBe("");
  });

  it("says so when nothing matches, or the name is too short to look up", async () => {
    expect(text(await overview({ q: "zzzz-nothing" }))).toContain("No organization is named like “zzzz-nothing”.");
    // The name index holds runs of three letters or digits; a name with none would read all of it.
    const { readAllLobbying } = await import("@/lib/data/lobbyingAll");
    for (const q of ["ev", "---", "%%%", "a b c d", "AT&T", "3M Co"]) {
      expect(text(await overview({ q })), q).toContain("Type at least 3 letters or digits in a row, or choose one legislature.");
      let asked = 0;
      await readAllLobbying({ query: (...a: unknown[]) => (asked++, (db.query as (...x: unknown[]) => unknown).apply(db, a)) } as never, q);
      expect(asked, q).toBe(1);
    }
    expect(text(await overview({ q: "7-Eleven" }))).toContain("No organization is named like");
  });
});

describe("the address", () => {
  it("keeps an old link's period or issue Washington's, and every other link its place", async () => {
    const { lobbyHref, pagePlace } = await import("@/lib/data/lobbyingLabels");
    expect([{}, { j: "all" }, { j: "" }, { j: "co" }, { j: "wa" }, { period: "2025" }, { issue: "Health" }, { j: "all", period: "2025" }, { q: "Evergreen", page: "2" }, { page: "1" }, { j: "co", page: "2" }, { j: "all", page: "2" }, { q: "Evergreen" }].map((s) => pagePlace(s))).toEqual(["all", "all", "all", "co", "wa", "wa", "wa", "all", "wa", "wa", "co", "all", "all"]);
    expect(lobbyHref({ place: "wa", period: null, issue: null, q: null })).toBe("/lobbying?j=wa");
    expect(lobbyHref({ place: "all", period: null, issue: null, q: "x y" })).toBe("/lobbying?q=x+y");
    expect(text(await overview({ period: "2025" }))).toContain("Washington lobbying");
    expect(text(await overview({ q: "Evergreen", page: "2" }))).toContain("Washington lobbying");
  });

  it("shows every place for one that has no lobbying data", async () => {
    expect(text(await overview({ j: "zz" }))).toContain("By legislature");
  });
});

describe("an organization of several places", () => {
  it("cites them in one line a section, with each place's own source and time inside", async () => {
    const id = (await db.query<{ id: string }>("select org_id as id from core.lobby_org_periods group by 1 having count(distinct jurisdiction_id) >= 3 limit 1")).rows[0]!.id;
    const html = await draw(import("@/app/(public)/lobbying/orgs/[id]/page"), { params: Promise.resolve({ id }), searchParams: Promise.resolve({}) });
    const heads = html.match(/<div class="section-head">[\s\S]*?<\/h2>[\s\S]*?(?=<dl|<p class="(?:empty|note)"|<div class="(?:lobby-place|scroll-x|lobby-two)")/g)!;
    const several = heads.filter((h) => h.includes("source-list"));
    expect(several.length).toBeGreaterThanOrEqual(5);
    for (const h of several) {
      expect(h.match(/As of /g)).toHaveLength(1);
      expect(h).toMatch(/View all 3 sources/);
      const inside = [...h.matchAll(/<li>([^<]*)<\/li>/g)].map((m) => text(m[1]!));
      expect(inside).toHaveLength(3);
      expect(inside).toContainEqual(expect.stringMatching(/^Washington: the Public Disclosure Commission's lobbying records, as of .*20\d\d/));
      expect(inside).toContainEqual(expect.stringMatching(/^Congress: LDA\.gov, retrieved .*20\d\d/));
    }
    expect(html).not.toContain("lobby-sources");
  });
});
