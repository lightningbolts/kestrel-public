// K-939 (decision 0840): the public lobbying pages render from seeded rollup rows, answer 404 for a
// junk address, say so when there is no data, and wait on at most three cache lookups. The bill
// pages' Lobbying section reads its rows from its own route after the page loads; the CSV, the
// search group, and the testimony links are checked here too.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, tag } from "./fixtures";

// The page asks who is reading, for its Follow button: here, nobody signed in (K-1225).
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined }), headers: async () => new Headers() }));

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
const t = tag();
const ids = {} as Record<"wa" | "us" | "merged" | "merged2" | "quiet" | "both" | "billWa" | "billOther" | "session" | "otherJ", string>;
let saved: { jurisdiction_id: string; adapter: string; read_at: Date | null }[] = [];
let org: (name: string, merged?: string | null) => Promise<string>;
let createdUs = false;
const READ = new Date("2026-12-22T15:00:00Z");

type Search = Record<string, string>;
const text = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");

async function visit<P>(load: () => Promise<{ default: (p: P) => unknown; generateMetadata: (p: P) => Promise<unknown> }>, props: P) {
  env.lookups.length = 0;
  env.ctx = {};
  vi.resetModules();
  const mod = await load();
  try {
    const [, page] = await Promise.all([mod.generateMetadata(props), mod.default(props)]);
    return { html: renderToStaticMarkup(page as React.ReactElement), lookups: [...env.lookups] };
  } finally {
    env.ctx = null;
  }
}
const overview = (sp: Search = {}) =>
  visit(() => import("@/app/(public)/lobbying/page") as never, { searchParams: Promise.resolve(sp) });
const orgPage = (id: string) =>
  visit(() => import("@/app/(public)/lobbying/orgs/[id]/page") as never, { params: Promise.resolve({ id }) });
const filerPage = (id: string) =>
  visit(() => import("@/app/(public)/lobbying/lobbyists/[id]/page") as never, { params: Promise.resolve({ id }) });

async function seedUs() {
  const c = await admin();
  try {
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, income,
         expenses, reports, filers, bills, issues, filer_list)
       values ($1, $2, '2096-07-01', '2096-09-30', $3, 500000, 'lda-expenses', 50000, 500000, 2, 2, 1, '{TAX}',
         $4::jsonb)`,
      [ids.us, US, `Beacon ${t}`, JSON.stringify([{ key: "lda-registrant-9101", name: `Beacon ${t}`, amount: 500000, sub: false, self: true }])],
    );
    await c.query(
      `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count,
         bill_counts, issues, agencies, positions, filings)
       values ($1, $2, $3, '2096-07-01', '2096-07-01', 2, 1, '{"us": 1}', $4::jsonb, $5::jsonb, $6::jsonb, $7::jsonb)`,
      [
        ids.us,
        `Beacon ${t}`,
        [US],
        JSON.stringify([{ j: "us", code: "TAX", label: "Taxation/Internal Revenue Code", reports: 2 }]),
        JSON.stringify([{ j: "us", name: "SENATE", reports: 2 }]),
        JSON.stringify([{ key: "lda-lobbyist-9102", name: "Pat Doe", position: "Chief of Staff, Rep. Smith", last: "2096-07-01" }]),
        JSON.stringify([{ j: "us", start: "2096-07-01", end: "2096-09-30", filer: `Beacon ${t}`, key: "lda-registrant-9101", amount: 500000, url: "https://lda.gov/filings/x/", form: "Q3", read: READ }]),
      ],
    );
    await c.query(
      `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend, reports, orgs, filers,
         bills, issues, changes)
       values ($1, '2096-07-01', '2096-09-30', 500000, 2, 1, 2, 1, $2::jsonb, $3::jsonb)`,
      [
        US,
        JSON.stringify([{ code: "TAX", label: "Taxation/Internal Revenue Code", reports: 2 }]),
        JSON.stringify({ basis: "quarter", through: "2096-09-30", rows: [{ orgId: ids.us, name: `Beacon ${t}`, now: 500000, before: null }] }),
      ],
    );
    await c.query(
      `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count,
         bills, issues, positions)
       values ('lda-lobbyist-9102', $1, 'Pat Doe', '2096-07-01', '2096-07-01', 1, 0, '[]', '[]', $2::jsonb)`,
      [US, JSON.stringify(["Chief of Staff, Rep. Smith"])],
    );
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers,
         bills, issues)
       select gen_random_uuid(), $1, '2096-07-01', '2096-09-30', 'Filler ' || n, 1000 + n, 'lda-income', 1, 1, 0, '{TAX}'
         from generate_series(1, 55) n`,
      [US],
    );
    await c.query(
      `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills,
         client_list)
       values ('lda-lobbyist-9102', $1, '2096-07-01', '2096-09-30', 'Pat Doe', 1, 1, 0, $2::jsonb)`,
      [US, JSON.stringify([{ orgId: ids.us, name: `Beacon ${t}`, amount: null, expenses: null, sub: false, own: false, via: `Beacon ${t}`, viaKey: "lda-registrant-9101" }])],
    );
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  const c = await admin();
  try {
    org = async (name: string, merged: string | null = null) =>
      (await c.query<{ id: string }>("insert into core.orgs (name, normalized_name, merged_into) values ($1, lower($1), $2) returning id", [name, merged])).rows[0]!.id;
    ids.wa = await org(`Evergreen ${t}`);
    ids.us = await org(`Beacon ${t}`);
    ids.merged = await org(`Evergreen North ${t}`, ids.wa);
    ids.quiet = await org(`Quiet Group ${t}`);
    ids.both = await org(`Both Places ${t}`);
    const us = await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
        where not exists (select 1 from core.jurisdictions where id = $1)`,
      [US],
    );
    createdUs = us.rowCount === 1;
    ids.session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering) values ($1, '2095-2096', '2095-96 ${t}', 'biennium', true) returning id`,
        [WA],
      )
    ).rows[0]!.id;
    ids.billWa = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
         values ($1, $2, 'HB', 9391, 'HB 9391', 'Concerning lobbying tests', 'introduced', 'x', now()) returning id`,
        [WA, ids.session],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, income, expenses,
         employer_total, reports, filers, bills, issues, filer_list)
       values ($1, $2, '2096-01-01', '2096-12-31', $3, 21600, 'pdc-l2', 21000, 600, 25000, 5, 3, 1, '{Health}', $4::jsonb)`,
      [ids.wa, WA, `Evergreen ${t}`, JSON.stringify([{ key: "pdc-9201", name: "Firm P", amount: 20000, sub: false, self: false }, { key: "pdc-9202", name: "Sub S", amount: 6000, sub: true, self: false }])],
    );
    await c.query(
      `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, issues,
         agencies, positions, filings, bill_counts)
       values ($1, $2, $3, '2096-01-01', '2096-01-01', 5, 1, $4::jsonb, '[]', '[]', $5::jsonb, '{"wa": 1}')`,
      [
        ids.wa,
        `Evergreen ${t}`,
        [WA],
        JSON.stringify([{ j: "wa", code: "Health", label: "Health", reports: 5 }]),
        JSON.stringify([{ j: "wa", start: "2096-01-01", end: "2096-01-31", filer: "Firm P", key: "pdc-9201", amount: 10500, url: "https://my.pdc.wa.gov/l2/501", form: "L-2", read: READ }]),
      ],
    );
    await c.query(
      `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods,
         filing_count, filings)
       values ($1, $2, $3, '2096-01-01', '2096-01-01', '2096-01-31', 1, 7, $4::jsonb)`,
      [ids.wa, ids.billWa, WA, JSON.stringify([
        { start: "2096-03-01", end: "2096-03-31", filer: "Lobbyist Q", key: "pdc-9203", url: "https://my.pdc.wa.gov/l2/701" },
        ...[6, 5, 4, 3, 2].map((m) => ({ start: `2096-0${m}-01`, end: `2096-0${m}-28`, filer: "Firm P", key: "pdc-9201", url: `https://my.pdc.wa.gov/l2/50${m}` })).slice(0, 5),
        { start: "2096-01-01", end: "2096-01-31", filer: "Firm P", key: "pdc-9201", url: "https://my.pdc.wa.gov/l2/501" },
      ])],
    );
    await c.query(
      `insert into core.lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend, reports, orgs, filers, bills,
         issues, changes)
       values ($1, '2096-01-01', '2096-12-31', 21850, 5, 1, 3, 1, $2::jsonb, $3::jsonb),
              ($1, '2001-01-01', '2001-12-31', 100, 1, 1, 1, 0, '[]', '{}')`,
      [WA, JSON.stringify([{ code: "Health", label: "Health", reports: 5 }]), JSON.stringify({ basis: "year-to-date", through: "2096-03-31", rows: [] })],
    );
    // An org lobbying in both places: 22 Washington bills behind its Washington chart, 3 federal.
    await c.query(
      `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills)
       values ($1, $2, '2096-01-01', '2096-12-31', $4, 900, 'pdc-l2', 1, 1, 22),
              ($1, $3, '2096-07-01', '2096-09-30', $4, 800, 'lda-income', 1, 1, 3)`,
      [ids.both, WA, US, `Both Places ${t}`],
    );
    await c.query(
      `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, bill_counts)
       values ($1, $2, $3, '2096-01-01', '2096-07-01', 2, 25, '{"wa": 22, "us": 3}')`,
      [ids.both, `Both Places ${t}`, [US, WA]],
    );
    // Sign-ins: one as Evergreen (oppose), and three people as an org merged into an org that was
    // merged into Evergreen (support), two levels down.
    ids.merged2 = await org(`Evergreen South ${t}`, ids.merged);
    const hearing = (
      await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, starts_at, source_key, content_hash)
         values ($1, $2, '2096-02-01T18:00:00Z', $3, 'x') returning id`,
        [WA, ids.session, `k939-${t}`],
      )
    ).rows[0]!.id;
    const item = (
      await c.query<{ id: string }>(
        `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing') returning id`,
        [hearing, ids.billWa],
      )
    ).rows[0]!.id;
    await c.query(
      `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key)
       values ($1, $2, $3, 'pro', 'testify', 3, $5), ($1, $2, $4, 'con', 'position_only', 1, $6)`,
      [item, ids.billWa, ids.merged2, ids.wa, `k939-${t}-1`, `k939-${t}-2`],
    );
    // The sources' read times, restored after.
    saved = (await c.query("select jurisdiction_id, adapter, read_at from core.lobby_sources")).rows;
    await c.query(
      `insert into core.lobby_sources (jurisdiction_id, adapter, read_at) values ($1, 'wa-pdc', $3), ($2, 'us-lda', $3)
       on conflict (jurisdiction_id) do update set read_at = excluded.read_at`,
      [WA, US, READ],
    );
    await c.query(
      `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count,
         bills, issues, positions)
       values ('pdc-9201', $1, 'Firm P', '2095-01-01', '2096-01-01', 3, 1, $2::jsonb, $3::jsonb, '[]')`,
      [WA, JSON.stringify([{ billId: ids.billWa, last: "2096-01-01", reports: 1 }]), JSON.stringify([{ code: "Health", label: "Health", reports: 2 }])],
    );
    await c.query(
      `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, compensation,
         expenses, reports, bills, client_list)
       values ('pdc-9201', $1, '2096-01-01', '2096-12-31', 'Firm P', 2, 20000, 750, 2, 1, $2::jsonb)`,
      [WA, JSON.stringify([
        { orgId: ids.wa, name: `Evergreen ${t}`, amount: 20000, expenses: 500, sub: false, own: false, via: null, viaKey: null },
        { orgId: null, name: "Firm P", amount: null, expenses: 250, sub: false, own: true, via: null, viaKey: null },
      ])],
    );
    await c.query(
      `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, compensation,
         reports, bills, client_list)
       values ('pdc-9201', $1, '2095-01-01', '2095-12-31', 'Firm P', 1, 9000, 1, 0, $2::jsonb)`,
      [WA, JSON.stringify([{ orgId: ids.wa, name: `Evergreen ${t}`, amount: 9000, expenses: null, sub: false, own: false, via: null, viaKey: null }])],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.lobby_org_periods where name like 'Filler %'");
    await c.query("delete from core.testimony where source_key like $1", [`k939-${t}-%`]);
    await c.query("delete from core.hearings where source_key = $1", [`k939-${t}`]);
    await c.query("delete from core.lobby_sources");
    for (const r of saved) {
      await c.query("insert into core.lobby_sources (jurisdiction_id, adapter, read_at) values ($1, $2, $3)", [r.jurisdiction_id, r.adapter, r.read_at]);
    }
    const orgs = [ids.wa, ids.us, ids.merged, ids.merged2, ids.quiet, ids.both];
    for (const table of ["lobby_org_bills", "lobby_org_periods", "lobby_org_summaries"]) {
      await c.query(`delete from core.${table} where org_id = any($1::uuid[])`, [orgs]);
    }
    await c.query("delete from core.lobby_filer_periods where filer_key in ('pdc-9201', 'lda-lobbyist-9102')");
    await c.query("delete from core.lobby_filer_summaries where filer_key in ('pdc-9201', 'lda-lobbyist-9102')");
    await c.query("delete from core.lobby_jurisdiction_periods where period_start >= '2096-01-01' or period_start = '2001-01-01'");
    await c.query("delete from core.bills where session_id = $1", [ids.session]);
    await c.query("delete from core.sessions where id = $1", [ids.session]);
    await c.query("delete from core.orgs where id = any($1::uuid[])", [[ids.merged2]]);
    await c.query("delete from core.orgs where id = any($1::uuid[])", [[ids.merged]]);
    await c.query("delete from core.orgs where id = any($1::uuid[])", [[ids.wa, ids.us, ids.quiet, ids.both]]);
    if (createdUs) await c.query("delete from core.jurisdictions where id = $1 and not exists (select 1 from core.sessions where jurisdiction_id = $1)", [US]);
  } finally {
    await c.end();
  }
});

beforeEach(() => env.store.clear());

describe("before any federal rollup", () => {
  it("says so when a legislature has no data, from one lookup", async () => {
    const { html, lookups } = await overview({ j: "us" });
    // K-972: a read source may have reports waiting to be added up, so no page says none are on file.
    expect(text(html)).toContain("Kestrel has read the federal lobbying source, but its totals are not ready yet.");
    expect(text(html)).not.toContain("on file yet");
    expect(lookups.length).toBeLessThanOrEqual(3);
  });

  it("never says there are no reports while a loaded source waits for its first rollup (K-957)", async () => {
    const c = await admin();
    try {
      await c.query("update core.lobby_sources set read_at = null where jurisdiction_id = any($1::text[])", [[WA, US]]);
      const overviewWords = text((await overview({ j: "us" })).html);
      expect(overviewWords).toContain("Kestrel has not finished reading the federal lobbying reports yet.");
      expect(overviewWords).not.toContain("on file yet");
      const orgWords = text((await orgPage(ids.quiet)).html);
      expect(orgWords).toContain("Kestrel has not finished adding up its lobbying reports yet.");
      expect(orgWords).toContain("Not added up yet.");
      expect(orgWords).not.toContain("No lobbying report names");
      expect(orgWords).not.toContain("No lobbyist or firm reported");
      expect(orgWords).not.toContain("No filing is on file");
    } finally {
      await c.query("update core.lobby_sources set read_at = $2 where jurisdiction_id = any($1::text[])", [[WA, US], READ]);
      await c.end();
    }
  });
});

describe("the lobbying overview", () => {
  it("renders Washington's totals, spenders, and issues from the rollups, from at most three lookups", async () => {
    // 2096 can never be complete, so it is chosen (K-972: with no choice the page opens on 2001).
    const { html, lookups } = await overview({ period: "2096" });
    const words = text(html);
    expect(words).toContain("Washington lobbying");
    expect(words).toContain("$21,850");
    expect(words).toContain(`Evergreen ${t}`);
    expect(html).toContain(`href="/lobbying/orgs/${ids.wa}"`);
    // One basis for every Washington row: said once in the note, not on each row.
    expect(words).not.toContain("Counted from");
    expect(words).toContain("Spending is what lobbyists reported for the organization");
    expect(words).toContain("can still grow");
    expect(html).toContain('href="/lobbying?j=wa&amp;period=2096&amp;issue=Health"');
    expect(html).toContain('href="/lobbying/csv?j=wa&amp;period=2096"');
    expect(words).toContain("the Public Disclosure Commission");
    expect(words).not.toMatch(/\b(supported|opposed)\b/);
    expect(lookups).toEqual(["lobby-overview-5"]);
  });

  it("keeps filters in the address and says when nothing matches", async () => {
    const { html } = await overview({ j: "wa", q: "zzzz-nothing" });
    expect(text(html)).toContain("No organization matches these filters.");
    expect(html).toContain('name="q" value="zzzz-nothing"');
  });
});

describe("with federal rows", () => {
  beforeAll(seedUs);

  it("renders Congress with the LDA.gov citation, the read date, and the Office of Public Records sentence", async () => {
    const { html } = await overview({ j: "us", period: "2096-q3" });
    const words = text(html);
    expect(words).toContain("Federal lobbying");
    expect(words).toContain("$500,000");
    expect(words).toContain("Its own LD-2 expenses");
    expect(words).toContain("Counted from");
    expect(words).toContain("retrieved from LDA.gov");
    expect(words).toContain("The Senate Office of Public Records cannot vouch for the data or analyses derived from these data after the data have been retrieved from LDA.gov.");
    expect(words).toContain("Q3 2096");
    expect(html).not.toMatch(/seal/i);
  });

  it("renders an organization in Congress with covered positions", async () => {
    const { html, lookups } = await orgPage(ids.us);
    const words = text(html);
    expect(words).toContain("Covered positions");
    expect(words).toContain("Chief of Staff, Rep. Smith");
    expect(html).toContain('href="/lobbying/lobbyists/lda-lobbyist-9102"');
    expect(words).toContain("The Senate Office of Public Records cannot vouch");
    expect(lookups.length).toBeLessThanOrEqual(3);
  });

  it("renders a federal lobbyist's clients through their firm", async () => {
    const { html } = await filerPage("lda-lobbyist-9102");
    expect(text(html)).toContain("Federal lobbyist");
    expect(html).toContain('href="/lobbying/lobbyists/lda-registrant-9101"');
    expect(html).toContain(`href="/lobbying/orgs/${ids.us}"`);
  });
});

describe("an organization's page", () => {
  it("renders spending, its lobbyists, the bills its reports name, and its filings, from one lookup", async () => {
    const { html, lookups } = await orgPage(ids.wa);
    const words = text(html);
    expect(words).toContain(`Evergreen ${t}`);
    expect(words).toContain("$21,600");
    // Fewer than 20 bills: a table, with the employer's own L-3 total beside, never added.
    expect(html).not.toContain("lobby-bars");
    expect(words).toContain("Employer's own L-3 total");
    expect(words).toContain("$25,000");
    expect(html).toContain('href="/lobbying/lobbyists/pdc-9201"');
    expect(words).toContain("subcontracted");
    expect(html).toContain('href="/bills/wa/2095-2096/hb-9391"');
    expect(words).toContain("does not say whether the organization supported or opposed");
    expect(html).toContain('href="https://my.pdc.wa.gov/l2/501"');
    expect(words).toContain("January 2096");
    expect(html).toContain('href="https://my.pdc.wa.gov/l2/701"');
    expect(lookups).toEqual(["lobby-org-3"]);
  });

  it("sends a merged organization to the one it was merged into", async () => {
    const error = await orgPage(ids.merged).then(
      () => null,
      (e: { digest?: string }) => e,
    );
    expect(error?.digest).toMatch(new RegExp(`^NEXT_REDIRECT;[a-z]+;/lobbying/orgs/${ids.wa};308;`));
  });

  it("says so for an organization with no lobbying", async () => {
    const { html } = await orgPage(ids.quiet);
    expect(text(html)).toContain("No lobbying report names this organization.");
    expect(text(html)).toContain("No lobbyist or firm reported for it.");
  });

  it("never shows another state's rows as Washington's (K-957)", async () => {
    const c = await admin();
    const elsewhere = `ocd-jurisdiction/country:us/state:k957-${t}/government`;
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', 'Elsewhere', $2, 'America/Los_Angeles', 'Elsewhere Legislature')`,
        [elsewhere, `z${t}`],
      );
      await c.query(
        `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, income,
           expenses, reports, filers, bills, issues, filer_list)
         values ($1, $2, '2095-01-01', '2095-12-31', 'Elsewhere', 7654321, 'state-reports', 0, 0, 1, 1, 0, '{}', '[]')`,
        [ids.wa, elsewhere],
      );
      expect(text((await orgPage(ids.wa)).html)).not.toContain("7,654,321");
    } finally {
      await c.query("delete from core.lobby_org_periods where org_id = $1 and jurisdiction_id = $2", [ids.wa, elsewhere]);
      await c.query("delete from core.jurisdictions where id = $1", [elsewhere]);
      await c.end();
    }
  });

  it("answers 404 for a junk or unknown id", async () => {
    await expect(orgPage("not-an-id")).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
    await expect(orgPage("00000000-0000-4000-8000-000000000939")).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
  });
});

describe("a lobbyist's page", () => {
  it("renders its clients by period, own funds, and bills, from one lookup", async () => {
    const { html, lookups } = await filerPage("pdc-9201");
    const words = text(html);
    expect(words).toContain("Washington lobbyist or firm");
    expect(words).toContain("$20,000 in all");
    expect(words).toContain("own funds");
    expect(html).toContain(`href="/lobbying/orgs/${ids.wa}"`);
    expect(html).toContain('href="/bills/wa/2095-2096/hb-9391"');
    expect(lookups).toEqual(["lobby-filer-3"]);
  });

  it("answers 404 for a junk or unknown address", async () => {
    for (const id of ["nobody", "pdc-", "lda-lobbyist-abc", "lda-registrant-0", "pdc-9999999"]) {
      await expect(filerPage(id)).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
    }
  });
});

describe("the bill pages' Lobbying section", () => {
  const get = async (id: string) => {
    vi.resetModules();
    const { GET } = await import("@/app/(public)/lobbying/bills/[id]/route");
    return GET(new Request(`http://k.test/lobbying/bills/${id}`), { params: Promise.resolve({ id }) });
  };

  it("lists the organizations whose reports name the bill, with links to the filings", async () => {
    const res = await get(ids.billWa);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.place).toBe("wa");
    expect(body.total).toBe(1);
    expect(body.orgs[0]).toMatchObject({ orgId: ids.wa, name: `Evergreen ${t}`, filingCount: 7 });
    expect(body.orgs[0].filings[0].url).toBe("https://my.pdc.wa.gov/l2/701");
  });

  it("answers 400 for a junk id and 404 for an unknown bill", async () => {
    expect((await get("junk")).status).toBe(400);
    expect((await get("00000000-0000-4000-8000-000000000939")).status).toBe(404);
  });

  it("renders a placeholder on the server, and nothing outside Washington and Congress", async () => {
    const { BillLobbying } = await import("@/components/lobbying/BillLobbying");
    const html = renderToStaticMarkup(<BillLobbying billId={ids.billWa} abbr="wa" />);
    expect(html).toContain('id="lobbying"');
    expect(html).toContain('aria-busy="true"');
    expect(html).toContain("lobby-wait");
    expect(renderToStaticMarkup(<BillLobbying billId={ids.billWa} abbr="tx" />)).toBe("");
  });
});

describe("the CSV of the list", () => {
  it("downloads the filtered list with a header, and 404 when there is nothing", async () => {
    vi.resetModules();
    const { GET } = await import("@/app/(public)/lobbying/csv/route");
    const res = await GET(new Request("http://k.test/lobbying/csv?period=2096"));
    expect(res.status).toBe(200);
    expect(res.headers.get("content-disposition")).toContain("kestrel-lobbying-wa-2096.csv");
    const csv = await res.text();
    const lines = csv.trim().split("\r\n");
    expect(lines[0]).toBe("Organization,Kestrel page,Period,Spending,Counted from,Reports,Lobbyists or firms,Bills");
    expect(lines.some((l) => l.startsWith(`Evergreen ${t},`) && l.includes(",2096,21600.00,"))).toBe(true);
    expect((await GET(new Request("http://k.test/lobbying/csv?period=2090"))).status).toBe(404);
  });

  it("neutralizes a cell a spreadsheet would run as a formula", async () => {
    const { spendersCsv } = await import("@/lib/data/lobbyingPublic");
    const csv = spendersCsv("wa", "2096-01-01", [{ orgId: ids.wa, name: "=HYPERLINK(1)", spend: 1, spendLow: null, spendHigh: null, noAmount: null, basis: "pdc-l2", income: 1, expenses: 0, employerTotal: null, reports: 1, filers: 1, bills: 0 }], "https://k.test");
    expect(csv).toContain("'=HYPERLINK(1)");
  });
});

describe("links both ways", () => {
  it("search finds organizations and lobbyists with reports", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { searchAll } = await import("@/lib/data/search");
    const groups = await withPublic((client) => searchAll(client, `evergreen ${t}`));
    const lobbying = groups.find((g) => g.kind === "lobbying");
    expect(lobbying?.label).toBe("Lobbying");
    expect(lobbying?.items[0]).toMatchObject({ href: `/lobbying/orgs/${ids.wa}`, context: "Lobbying in Washington" });
  });

  it("is in the navigation, the footer, the sitemap, and the public route list", async () => {
    const { PUBLIC_NAV } = await import("@/components/PublicNav");
    const { FOOTER_COLUMNS } = await import("@/components/SiteFooter");
    const { SITEMAP_PATHS } = await import("@/lib/site");
    const { PUBLIC_ROUTES } = await import("@/lib/route");
    expect(PUBLIC_NAV.flatMap((e) => (e.kind === "group" ? e.items.map((i) => i.href) : [e.href]))).toContain("/lobbying");
    expect(FOOTER_COLUMNS.flatMap((c) => c.links.map(([href]) => href))).toContain("/lobbying");
    expect(SITEMAP_PATHS).toContain("/lobbying");
    for (const r of ["/lobbying", "/lobbying/orgs/[id]", "/lobbying/lobbyists/[id]", "/lobbying/bills/[id]", "/lobbying/csv"]) {
      expect(PUBLIC_ROUTES).toContain(r);
    }
  });

  it("links an organization's name in Who signed in to its lobbying page", async () => {
    const { WhoSignedIn } = await import("@/components/WhoSignedIn");
    const hearing = {
      itemId: "i1",
      committeeName: "Health Care",
      chamberName: null,
      day: "2096-02-01",
      orgs: [{ org: `Evergreen ${t}`, position: "pro" as const, mode: "testify" as const, people: 1 }],
      individuals: [],
      orgIds: { [`Evergreen ${t}`]: ids.wa },
    };
    const html = renderToStaticMarkup(<WhoSignedIn hearings={[hearing]} timeZone="America/Los_Angeles" empty="" read={null} />);
    expect(html).toContain(`href="/lobbying/orgs/${ids.wa}"`);
    // An entry cached before the ids existed still renders, as plain text.
    const old = renderToStaticMarkup(<WhoSignedIn hearings={[{ ...hearing, orgIds: undefined }]} timeZone="America/Los_Angeles" empty="" read={null} />);
    expect(old).toContain(`<td>Evergreen ${t}</td>`);
  });
});

describe("review fixes", () => {
  beforeAll(async () => {
    // Federal rows, if the earlier describe has not added them in this run.
    const c = await admin();
    try {
      const n = await c.query("select 1 from core.lobby_org_summaries where org_id = $1", [ids.us]);
      if (!n.rowCount) await seedUs();
    } finally {
      await c.end();
    }
  });

  it("keeps every filter on each pager link, Congress included (finding 7)", async () => {
    const { lobbyHref } = await import("@/lib/data/lobbyingLabels");
    for (const place of ["wa", "us"] as const) {
      for (const period of [null, place === "us" ? "2096-07-01" : "2096-01-01"]) {
        for (const issue of [null, "TAX"]) {
          for (const q of [null, "Acme & Sons"]) {
            const href = lobbyHref({ place, period, issue, q }, { page: "2" });
            expect(href.split("?")).toHaveLength(2);
            const sp = new URL(href, "http://k.test").searchParams;
            expect(sp.get("j")).toBe(place);
            expect(sp.get("period")).toBe(period ? (place === "us" ? "2096-q3" : "2096") : null);
            expect(sp.get("issue")).toBe(issue);
            expect(sp.get("q")).toBe(q);
            expect(sp.get("page")).toBe("2");
          }
        }
      }
    }
    const { html } = await overview({ j: "us", issue: "TAX" });
    expect(html).toContain('href="/lobbying?j=us&amp;issue=TAX&amp;page=2#spenders"');
    expect(html).not.toMatch(/href="[^"]*\?[^"]*\?page=/);
  });

  it("shows the filters in its fields when they change (finding 8, K-972)", async () => {
    // The search box and the menus are keyed by their values, so a move to other filters shows them.
    const a = (await overview({ j: "wa", q: "Evergreen" })).html;
    expect(a).toContain('name="q" value="Evergreen"');
    const b = (await overview({ issue: "Health" })).html;
    expect(b).toContain('name="q" value=""');
    expect(b).toMatch(/<option value="Health" selected/);
    expect((await overview({ j: "wa" })).html).toMatch(/<option value="" selected[^>]*>Every issue/);
  });

  it("makes every filing that names a bill reachable, in words that match (finding 9)", async () => {
    const { BillLobbyingTable } = await import("@/components/lobbying/BillLobbying");
    const res = await (await import("@/app/(public)/lobbying/bills/[id]/route")).GET(
      new Request(`http://k.test/lobbying/bills/${ids.billWa}`),
      { params: Promise.resolve({ id: ids.billWa }) },
    );
    const data = await res.json();
    const html = renderToStaticMarkup(<BillLobbyingTable place="wa" data={data} />);
    for (const n of [701, 506, 505, 504, 503, 502, 501]) expect(html).toContain(`href="https://my.pdc.wa.gov/l2/${n}"`);
    expect(text(html)).toContain("Show all 7 filings");
    expect(text(html)).not.toMatch(/\d+ more/);
    const org = text((await orgPage(ids.wa)).html);
    expect(org).toContain("Show all 7 filings");
  });

  it("draws each jurisdiction's chart from its own bill count (finding 10)", async () => {
    const { html } = await orgPage(ids.both);
    expect(html.match(/class="lobby-bars"/g) ?? []).toHaveLength(1);
  });

  it("gives each period of a lobbyist's clients its own row group (finding 11)", async () => {
    const { html } = await filerPage("pdc-9201");
    const groups = html.match(/<tbody>[\s\S]*?<\/tbody>/g) ?? [];
    const first = html.indexOf("lobby-clients");
    expect(html.slice(first).match(/<tbody>/g)?.length).toBeGreaterThanOrEqual(2);
    for (const g of groups.filter((x) => x.includes('scope="rowgroup"'))) expect(g.match(/scope="rowgroup"/g)).toHaveLength(1);
  });

  it("counts sign-ins down the whole merge chain and links each figure to its bills (finding 6, owner)", async () => {
    const { html } = await orgPage(ids.wa);
    const words = text(html);
    expect(html).toContain('href="#signins-pro"');
    expect(html).toContain('href="#signins-con"');
    expect(words).toContain("Support, 3 people");
    expect(html).toMatch(/id="signins-pro"[\s\S]*href="\/bills\/wa\/2095-2096\/hb-9391"/);
    expect(words).not.toContain("No source is recorded yet.");
  });

  it("says plainly when an organization has no sign-in records (owner)", async () => {
    const words = text((await orgPage(ids.quiet)).html);
    expect(words).toContain("Kestrel has no committee sign-in records that name this organization.");
    expect(words).not.toContain("No source is recorded yet.");
  });

  it("works out a period's deadline when read, and the as-of time from the sources table (finding 4)", async () => {
    const past = text((await overview({ period: "2001" })).html);
    expect(past).not.toContain("can still grow");
    const now = text((await overview({ period: "2096" })).html);
    expect(now).toContain("can still grow");
    // With no choice the page opens on the latest complete period, here 2001 (K-972).
    expect(text((await overview({ j: "wa" })).html)).not.toContain("can still grow");
    expect(now).toContain("As of Dec 22, 2026");
  });
});
