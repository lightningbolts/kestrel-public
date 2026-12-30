// K-977 (decision 0874): the lobbying part of a bill's connections is bounded. An ordinary bill
// draws exactly what the unbounded queries drew (they are kept here as the reference); a busy bill
// reads at most 300 rollup rows, skips individual lobbyists past 200 LDA mentions, and says so.
// One shared entry per bill serves the graph and the bill page's panel, and a failed read is never
// stored. The new read's plan is checked on a bill with 3,000 organizations and 15,000 mentions.
import { mkdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** The data cache: one map, like unstable_cache with no expiry. A fill that throws stores nothing. */
const store = new Map<string, string>();
/** When set, a stored entry is "stale": it is returned at once and the fill runs behind it. */
let stale = false;
let refreshes: Promise<unknown>[] = [];
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    const held = store.get(key);
    if (held === undefined) {
      const text = await fill();
      store.set(key, text);
      return text;
    }
    if (stale) refreshes.push(fill().then((text) => store.set(key, text)));
    return held;
  },
}));

import { loadConnectionsGraph, loadFeaturedConnectionsGraph, type ConnectionsGraph } from "@/lib/data/connections";
import { BILL_MENTIONS_READ, BILL_ORGS_READ } from "@/lib/data/connectionsLobbyRules";
import { combineConnectionsGraphs, moreNote } from "@/lib/connections/graphView";
import { periodLabel, placeOfId } from "@/lib/data/lobbyingLabels";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";

const US_ID = "ocd-jurisdiction/country:us/government";
const WA_ID = "ocd-jurisdiction/country:us/state:wa/government";

const t = tag();
const base = 700_000_000 + (parseInt(t.slice(0, 5), 16) % 1_000_000) * 100;
let core: Core;
let root: Client;
let web: Client;
let waBill = "";
let usBill = "";
let busyBill = "";
let createdUs = false;

// --- the reference: billEdges' three lobbying queries before K-977 ----------------------------

const OLD_ORGS = `with top as (
   select org_id, jurisdiction_id, filing_count, last_period, filings->0 as newest, count(*) over () as total
     from core.lobby_org_bills
    where bill_id = $1
    order by filing_count desc, last_period desc, org_id
    limit $2
 )
 select top.org_id as "orgId", o.name, top.jurisdiction_id as j, top.filing_count as "filingCount",
        top.last_period::text as "lastPeriod", top.newest, top.total::int as total
   from top join core.orgs o on o.id = top.org_id
  order by top.filing_count desc, top.last_period desc, top.org_id`;

const OLD_FIRMS = `with k as (
   select f->>'key' as key, min(f->>'filer') as name, count(*)::int as n, max(f->>'start') as start,
          (array_agg(f->>'url' order by f->>'start' desc nulls last))[1] as url, min(lob.jurisdiction_id) as j
     from core.lobby_org_bills lob cross join lateral jsonb_array_elements(lob.filings) f
    where lob.bill_id = $1 and f->>'key' is not null
    group by f->>'key'
 )
 select key, name, n, url, start, j, (count(*) over ())::int as total from k
  order by n desc, start desc nulls last, key
  limit $2`;

const OLD_LOBBYISTS = `with m as (
   select filing_uuid, ordinal from core.lda_bill_mentions where bill_id = $1
 ), k as (
   select al.lobbyist_id, count(distinct f.filing_uuid)::int as n, max(f.period_start)::text as start,
          (array_agg(f.document_url order by f.posted_at desc, f.filing_uuid desc))[1] as url
     from m
     join core.lda_filings f on f.filing_uuid = m.filing_uuid and f.kind <> 'registration' and not exists (
       select 1 from core.lda_filings g
        where g.registrant_id = f.registrant_id and g.client_id = f.client_id
          and g.filing_year = f.filing_year and g.filing_period = f.filing_period
          and g.kind <> 'registration'
          and (g.posted_at, g.filing_uuid) > (f.posted_at, f.filing_uuid))
     join core.lda_activity_lobbyists al on al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal
    group by al.lobbyist_id
 )
 select 'lda-lobbyist-' || k.lobbyist_id as key, lb.name, k.n, k.url, k.start, $2::text as j,
        (count(*) over ())::int as total
   from k join core.lda_lobbyists lb on lb.id = k.lobbyist_id
  order by k.n desc, k.start desc nulls last, key
  limit $3`;

type Org = { orgId: string; name: string; j: string; filingCount: number; lastPeriod: string; newest: { url?: string; filer?: string; start?: string } | null; total: number };
type Filer = { key: string; name: string; n: number; url: string | null; start: string | null; j: string; total: number };

const period = (j: string, start: string | null | undefined) => {
  const place = placeOfId(j);
  return place && start ? periodLabel(place, start) : (start?.slice(0, 4) ?? "");
};
const plural = (n: number, word: string) => `${n} ${n === 1 ? word : `${word}s`}`;

/** What the lobbying part of the graph held before K-977, from the old queries. */
async function reference(billId: string) {
  const orgs = (await root.query<Org>(OLD_ORGS, [billId, 8])).rows;
  const firms = (await root.query<Filer>(OLD_FIRMS, [billId, 4])).rows;
  const lobbyists = (await root.query<Filer>(OLD_LOBBYISTS, [billId, US_ID, 4])).rows;
  const filers = [...firms, ...lobbyists]
    .sort((a, b) => b.n - a.n || (b.start ?? "").localeCompare(a.start ?? "") || a.key.localeCompare(b.key))
    .slice(0, 4);
  const edges = [
    ...orgs.map((r) => ({
      to: `organization:${r.orgId}`,
      node: r.name,
      kind: "lobbied",
      label: `Lobbied: ${plural(r.filingCount, "filing")}, latest ${period(r.j, r.lastPeriod)}`,
      proof: r.newest?.url
        ? `${r.newest.filer} report, ${period(r.j, r.newest.start)} ${r.newest.url}`
        : "Lobbying reports",
    })),
    ...filers.map((r) => ({
      to: `lobbyist:${r.key}`,
      node: r.name,
      kind: "lobbyist_bill",
      label: `Named it on ${plural(r.n, "report")}`,
      proof: `${r.name} report, ${period(r.j, r.start)} ${r.url}`,
    })),
  ];
  const more: string[] = [];
  const orgTotal = orgs[0]?.total ?? 0;
  if (orgTotal > orgs.length) more.push(`+${orgTotal - orgs.length} more organizations that lobbied on it, ranked by filings.`);
  const filerTotal = (firms[0]?.total ?? 0) + (lobbyists[0]?.total ?? 0);
  if (filerTotal > filers.length) more.push(`+${filerTotal - filers.length} more lobbyists and firms that named it.`);
  return { edges, more: more.join(" ") };
}

function drawn(g: ConnectionsGraph) {
  const byKey = new Map(g.nodes.map((n) => [n.key, n]));
  return g.edges
    .filter((e) => e.kind === "lobbied" || e.kind === "lobbyist_bill")
    .map((e) => ({
      to: e.to,
      node: byKey.get(e.to)!.label,
      kind: e.kind,
      label: e.label,
      proof: e.proof!.label === "Lobbying reports" ? "Lobbying reports" : `${e.proof!.label} ${e.proof!.href}`,
    }));
}

/** A client that notes the savepoint name of every read it runs. */
function recording(c: Client, fail?: string): { client: ClientBase; reads: string[] } {
  const reads: string[] = [];
  let read: string | null = null;
  const client = {
    query: async (sql: string, params?: unknown[]) => {
      const sp = /^savepoint (\w+)/.exec(sql);
      if (sp) read = sp[1]!;
      else if (/^(release|rollback to) savepoint/.test(sql)) read = null;
      else if (read && /^\s*(select|with)\b/i.test(sql)) {
        reads.push(read);
        if (read === fail) return c.query("select 1/0");
      }
      return c.query(sql, params);
    },
  } as unknown as ClientBase;
  return { client, reads };
}
const LOBBY_READS = ["conn_bill_lobby", "conn_bill_lda_lobbyists", "conn_lobby_sources"];

async function graph(billId: string, opts: { fail?: string; panel?: boolean } = {}) {
  const { client, reads } = recording(web, opts.fail);
  await web.query("begin");
  try {
    const g = await loadConnectionsGraph(client, "bill", billId, "state", { lobbyRulesOnly: opts.panel });
    // The transaction is still usable, whatever happened inside.
    await web.query("select 1");
    return { g: g!, reads };
  } finally {
    await web.query("rollback");
  }
}

// --- seed ------------------------------------------------------------------------------------

/** `count` organizations that lobbied `bill`, with ties in counts and periods and shared firms. */
async function seedOrgs(c: Client, bill: string, j: string, count: number, prefix: string) {
  await c.query(
    `insert into core.orgs (name, normalized_name)
     select $1 || ' org ' || lpad(g::text, 5, '0') || ' ' || $2, $1 || ' org ' || lpad(g::text, 5, '0') || ' ' || $2
       from generate_series(1, $3) g`,
    [prefix, t, count],
  );
  // Organization g: the newer half of the periods is g % 4; three filings at most per row, two
  // firms of nine, each filing its own start day so a firm's newest report is one record.
  await c.query(
    `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
     select o.id, $1, $2, '2027-01-01', make_date(2027, 1 + (o.g % 4)::int * 3, 1), '2027-12-31', 1, 1 + (o.g % 3)::int,
            (select jsonb_agg(jsonb_build_object(
                      'start', (date '2027-01-01' + (o.g * 3 + i)::int)::text,
                      'filer', 'Firm ' || ((o.g + i) % 9), 'key', $3 || ((o.g + i) % 9),
                      'url', 'https://example.gov/' || o.g || '-' || i) order by i desc)
               from generate_series(1, 1 + (o.g % 3)::int) i)
       from (select id, split_part(normalized_name, ' ', 3)::int as g from core.orgs
              where normalized_name like $4 || ' org % ' || $5) o`,
    [bill, j, j === US_ID ? `lda-registrant-${base}` : `pdc-k977${t}-`, prefix, t],
  );
}

/** LDA filings naming `bill`: `count` mentions, every fifth filing amended by a later one. */
async function seedMentions(c: Client, bill: string, count: number, salt: string, from: number) {
  await c.query(
    `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end,
       registrant_id, client_id, posted_at, document_url, content_hash)
     select md5($2 || g)::uuid, 'Q1', 'report', g % 5 = 0, false, 2025,
            'first_quarter', date '2025-01-01' + g % 3, '2025-03-31', $1 + 1 + k % 20, $1 + 1 + k % 20,
            timestamp '2025-04-01' + (g || ' minutes')::interval, 'https://lda.example/' || g, '\\x01'
       from (select g, case when g % 5 = 0 then g - 1 else g end + $4 as k from generate_series(1, $3) g) s`,
    [base, salt, count, from],
  );
  await c.query(`insert into core.lda_activities (filing_uuid, ordinal, issue_code) select md5($1 || g)::uuid, 1, 'ENV' from generate_series(1, $2) g`, [salt, count]);
  await c.query(
    `insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id)
     select md5($2 || g)::uuid, 1, $1 + 1 + g % 11 from generate_series(1, $3) g
     union all
     select md5($2 || g)::uuid, 1, $1 + 12 + g % 3 from generate_series(1, $3) g where g % 2 = 0`,
    [base, salt, count],
  );
  await c.query(
    `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id)
     select md5($1 || g)::uuid, 1, 119, 'HR', 1, 'H.R.1', $2 from generate_series(1, $3) g`,
    [salt, bill, count],
  );
}

async function seedLda(c: Client, clients: number) {
  await c.query(`insert into core.lda_registrants (id, name, content_hash) select $1 + g, 'Registrant ' || g, '\\x01' from generate_series(1, $2) g`, [base, clients]);
  await c.query(`insert into core.lda_clients (id, registrant_id, name, content_hash) select $1 + g, $1 + g, 'Client ' || g, '\\x01' from generate_series(1, $2) g`, [base, clients]);
  await c.query(`insert into core.lda_lobbyists (id, name, last_name, content_hash) select $1 + g, 'Lobbyist ' || g, 'L', '\\x01' from generate_series(1, 20) g`, [base]);
}

async function addUs(c: Client) {
  const made = await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
      where not exists (select 1 from core.jurisdictions where id = $1)`,
    [US_ID],
  );
  createdUs = (made.rowCount ?? 0) > 0;
}

beforeAll(async () => {
  core = await makeCore(t);
  root = await admin();
  web = await webClient();
  await addUs(root);
  [waBill, usBill, busyBill] = core.bills.map((b) => b.id) as [string, string, string];
  await seedLda(root, 20);
  await seedOrgs(root, waBill, WA_ID, 40, "wa");
  await seedOrgs(root, usBill, US_ID, 30, "us");
  await seedMentions(root, usBill, BILL_MENTIONS_READ, `k977-us-${t}`, 0);
  // The busy bill: 400 organizations. The 100 with the oldest periods have the most filings, so a
  // rank over all of them would put them first; the bounded read never takes them.
  await seedOrgs(root, busyBill, US_ID, 400, "busy");
  await root.query(
    `update core.lobby_org_bills x set last_period = '2025-01-01', filing_count = 50
      from core.orgs o where o.id = x.org_id and x.bill_id = $1
        -- Guarded: the planner may read every organization's name first, other tests' among them.
        and case when o.normalized_name like 'busy org %' then split_part(o.normalized_name, ' ', 3)::int <= 100 end`,
    [busyBill],
  );
  await seedMentions(root, busyBill, 300, `k977-busy-${t}`, 1000);
}, 120_000);

afterAll(async () => {
  if (root) {
    await root.query("delete from core.lobby_org_bills where bill_id in (select id from core.bills where jurisdiction_id = $1)", [core.jurisdictionId]);
    await root.query("delete from core.orgs where normalized_name like '% org % ' || $1", [t]);
    for (const table of ["lda_bill_mentions", "lda_activity_lobbyists", "lda_activities", "lda_filings"]) {
      await root.query(
        `delete from core.${table} where filing_uuid in (select filing_uuid from core.lda_filings where registrant_id between $1 and $1 + 20)`,
        [base],
      );
    }
    await root.query("delete from core.lda_lobbyists where id between $1 and $1 + 20", [base]);
    await root.query("delete from core.lda_clients where id between $1 and $1 + 20", [base]);
    await root.query("delete from core.lda_registrants where id between $1 and $1 + 20", [base]);
    if (createdUs) await root.query("delete from core.jurisdictions where id = $1", [US_ID]);
    await root.end();
  }
  if (web) await web.end();
  await cleanup(t);
});

beforeEach(() => {
  store.clear();
  stale = false;
  refreshes = [];
});

describe("an ordinary bill", () => {
  it.each([
    ["Washington rows", () => waBill],
    ["federal rows with amended filings and lobbyists", () => usBill],
  ])("draws what the old queries drew: %s", async (_name, bill) => {
    const want = await reference(bill());
    for (const panel of [false, true]) {
      store.clear();
      const { g } = await graph(bill(), { panel });
      expect(drawn(g)).toEqual(want.edges);
      expect(moreNote(g.more ?? [])).toBe(want.more);
      expect(g.notes).toBeUndefined();
      expect(g.noteLinks).toBeUndefined();
    }
    expect(want.edges.filter((e) => e.kind === "lobbied")).toHaveLength(8);
    expect(want.edges.filter((e) => e.kind === "lobbyist_bill")).toHaveLength(4);
  });

  it("links a firm's newest report, and never a missing link, when two share a start day", async () => {
    const tied = (await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       select jurisdiction_id, session_id, origin_chamber_id, bill_type, 978, 'HB 978', 'Tied filings', 'introduced', '\\x00', now()
         from core.bills where id = $1 returning id`,
      [waBill],
    )).rows[0]!.id;
    // The newest period is read first and has no link; the older one has two.
    const urls = [[null], ["https://example.gov/a", "https://example.gov/b"]];
    for (const [i, list] of urls.entries()) {
      await root.query(
        `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
         select id, $1, $2, '2027-01-01', $3::date, '2027-12-31', 1, 1, $4::jsonb
           from core.orgs where normalized_name = $5`,
        [tied, WA_ID, i ? "2027-01-01" : "2027-04-01",
         JSON.stringify(list.map((url) => ({ start: "2027-01-01", filer: "Tied firm", key: `pdc-k977${t}-tied`, url }))),
         `wa org 0000${i + 1} ${t}`],
      );
    }
    const { g } = await graph(tied);
    const firm = g.edges.filter((e) => e.kind === "lobbyist_bill");
    expect(firm).toHaveLength(1);
    expect(firm[0]!.proof!.href).toBe("https://example.gov/b");
  });
});

describe("a busy bill", () => {
  it("ranks the 300 that reported most recently, skips individual lobbyists, and says so", async () => {
    const { g, reads } = await graph(busyBill);
    expect(reads).toContain("conn_bill_lobby");
    expect(reads).not.toContain("conn_bill_lda_lobbyists");
    const want = await root.query<{ orgId: string }>(
      `with recent as (select * from core.lobby_org_bills where bill_id = $1 order by last_period desc, org_id limit $2)
       select org_id as "orgId" from recent order by filing_count desc, last_period desc, org_id limit 8`,
      [busyBill, BILL_ORGS_READ],
    );
    const lobbied = g.edges.filter((e) => e.kind === "lobbied");
    expect(lobbied.map((e) => e.to)).toEqual(want.rows.map((r) => `organization:${r.orgId}`));
    expect(lobbied.every((e) => e.filingCount! < 50)).toBe(true);
    expect(g.edges.filter((e) => e.kind === "lobbyist_bill")).toHaveLength(4);
    expect(g.nodes.some((n) => n.key.startsWith("lobbyist:lda-lobbyist-"))).toBe(false);

    const label = g.center.label;
    expect(g.notes).toEqual([
      `On ${label}, the organizations and firms shown are the ones with the most filings among the 300 that reported on it most recently, out of 400.`,
      `Individual lobbyists are left out of ${label}'s own results because it has too many reports.`,
    ]);
    expect(g.noteLinks).toEqual([{ label: `All organizations on the ${label} page`, href: `${g.center.href}#lobbying` }]);
    // The organization total is exact; the firm count is unknown, so there is none.
    expect(moreNote(g.more ?? [])).toBe("+392 more organizations that lobbied on it.");
  });

  it("keeps the words when the bill is opened by expanding it", async () => {
    const { g } = await graph(busyBill);
    const other: ConnectionsGraph = {
      center: { key: "person:x", id: "x", kind: "person", label: "Someone", sublabel: "", href: "/x" },
      nodes: [{ key: "person:x", id: "x", kind: "person", label: "Someone", sublabel: "", href: "/x" }, g.center],
      edges: [{ from: "person:x", to: g.center.key, kind: "sponsor", label: "Sponsor" }],
      asOf: g.asOf,
    };
    const combined = combineConnectionsGraphs(other, [g]);
    expect(combined.notes).toEqual(g.notes);
    expect(combined.noteLinks).toEqual(g.noteLinks);
    // Collapsed again: the words leave with the expansion.
    expect(combineConnectionsGraphs(other, []).notes).toBeUndefined();
  });

  it("keeps the words on the default map, when it is the featured bill", async () => {
    // The featured pick is the only read replaced: it answers with the busy bill.
    let picking = false;
    const client = {
      query: async (sql: string, params?: unknown[]) => {
        if (sql.startsWith("savepoint ")) picking = sql === "savepoint conn_featured_pick";
        else if (picking && /^\s*(select|with)\b/i.test(sql)) return { rows: [{ id: busyBill }] };
        return web.query(sql, params);
      },
    } as unknown as ClientBase;
    await web.query("begin");
    try {
      const g = await loadFeaturedConnectionsGraph(client);
      expect(g!.center.id).toBe(busyBill);
      expect(g!.notes).toHaveLength(2);
      expect(g!.noteLinks).toHaveLength(1);
    } finally {
      await web.query("rollback");
    }
  });

  it("with many mentions but few organizations, counts firms only", async () => {
    await seedMentions(root, waBill, BILL_MENTIONS_READ + 1, `k977-wa-${t}`, 2000);
    try {
      const { g, reads } = await graph(waBill);
      expect(reads).not.toContain("conn_bill_lda_lobbyists");
      expect(g.notes).toEqual([`Individual lobbyists are left out of ${g.center.label}'s own results because it has too many reports.`]);
      expect(moreNote(g.more ?? [])).toMatch(/ranked by filings\. \+5 more firms that named it\.$/);
    } finally {
      for (const table of ["lda_bill_mentions", "lda_activity_lobbyists", "lda_activities", "lda_filings"]) {
        await root.query(`delete from core.${table} where filing_uuid in (select md5($1 || g)::uuid from generate_series(1, 201) g)`, [`k977-wa-${t}`]);
      }
    }
  });
});

describe("one shared entry per bill", () => {
  it("serves the graph and the panel with no second lobbying read, empty bills included", async () => {
    const empty = (await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       select jurisdiction_id, session_id, origin_chamber_id, bill_type, 977, 'HB 977', 'No lobbying', 'introduced', '\\x00', now()
         from core.bills where id = $1 returning id`,
      [waBill],
    )).rows[0]!.id;
    for (const bill of [usBill, empty]) {
      const first = await graph(bill, { panel: true });
      expect(first.reads).toContain("conn_bill_lobby");
      const second = await graph(bill);
      expect(second.reads.filter((r) => LOBBY_READS.includes(r))).toEqual([]);
      expect(drawn(second.g)).toEqual(drawn(first.g));
      expect(second.g.sources).toEqual(first.g.sources);
    }
    expect(store.size).toBe(2);
  });

  it.each(["conn_bill_lobby", "conn_bill_lda_lobbyists"])("does not store a read that failed: %s", async (name) => {
    const broken = await graph(usBill, { fail: name });
    expect(store.size).toBe(0);
    // What did load is still drawn.
    expect(drawn(broken.g).some((e) => e.kind === "lobbied")).toBe(name !== "conn_bill_lobby");
    const next = await graph(usBill);
    expect(next.reads).toContain("conn_bill_lobby");
    expect(drawn(next.g)).toEqual((await reference(usBill)).edges);
    expect(store.size).toBe(1);
  });

  it("finishes a stale entry's refresh before the next query on the held connection", async () => {
    await graph(usBill);
    stale = true;
    const { reads } = await graph(usBill);
    expect(refreshes).toHaveLength(1);
    await Promise.all(refreshes);
    const refreshed = reads.indexOf("conn_bill_lobby");
    expect(refreshed).toBeGreaterThanOrEqual(0);
    expect(reads.indexOf("conn_bill_testimony")).toBeGreaterThan(reads.lastIndexOf("conn_lobby_sources"));
  });
});

type Plan = { "Node Type": string; "Relation Name"?: string; "Index Name"?: string; "Shared Hit Blocks": number; "Shared Read Blocks": number; "Actual Rows": number; Plans?: Plan[] };
const walk = (p: Plan): Plan[] => [p, ...(p.Plans ?? []).flatMap(walk)];

describe("the plan on a very large bill", () => {
  it("reads through lobby_org_bills_bill, under 2,000 blocks", async () => {
    const c = await admin();
    try {
      // Committed and vacuumed, as the rollup's tables are: an index-only count needs the
      // visibility map. afterAll removes it all.
      const huge = (await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
         select jurisdiction_id, session_id, origin_chamber_id, bill_type, g, 'HB ' || g, 'Plan bill', 'introduced', '\\x00', now()
           from core.bills, generate_series(5000, 5200) g where core.bills.id = $1 returning id`,
        [waBill],
      )).rows.map((r) => r.id);
      const bill = huge[0]!;
      // 3,000 organizations on one bill, among 60,000 rollup rows on 200 others.
      await seedOrgs(c, bill, US_ID, 3000, "plan");
      await c.query(
        `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
         select x.org_id, b.id, x.jurisdiction_id, x.first_period, x.last_period, x.last_period_end, x.periods, x.filing_count, x.filings
           from (select * from core.lobby_org_bills where bill_id = $1 limit 300) x, unnest($2::uuid[]) b(id)`,
        [bill, huge.slice(1)],
      );
      await seedMentions(c, bill, 15_000, `k977-plan-${t}`, 5000);
      for (const table of ["lobby_org_bills", "orgs", "lda_bill_mentions"]) await c.query(`vacuum analyze core.${table}`);

      let sql = "";
      let params: unknown[] = [];
      let seqScanOff = "";
      let read: string | null = null;
      const spy = {
        query: async (q: string, p?: unknown[]) => {
          const sp = /^savepoint (\w+)/.exec(q);
          const scan = /^set local enable_seqscan = (on|off)$/.exec(q);
          if (scan && read === "conn_bill_lobby" && scan[1] === "off") seqScanOff = q;
          if (sp) read = sp[1]!;
          else if (read === "conn_bill_lobby" && /^\s*with\b/.test(q)) [sql, params] = [q, p ?? []];
          return c.query(q, p);
        },
      } as unknown as ClientBase;
      const g = await loadConnectionsGraph(spy, "bill", bill);
      expect(g!.edges.filter((e) => e.kind === "lobbied")).toHaveLength(8);
      expect(g!.more!.find((m) => m.edge === "lobbied")!.total).toBe(3000);

      const explain = async (q: string, p: unknown[]) =>
        (await c.query<{ "QUERY PLAN": { Plan: Plan; "Execution Time": number }[] }>(`explain (analyze, buffers, format json) ${q}`, p)).rows[0]!["QUERY PLAN"][0]!;
      // Explained as it runs: with sequential scans off.
      expect(seqScanOff).not.toBe("");
      await c.query("begin");
      await c.query(seqScanOff);
      const after = await explain(sql, params);
      await c.query("rollback");
      const nodes = walk(after.Plan);
      expect(nodes.filter((n) => n["Node Type"] === "Seq Scan").map((n) => n["Relation Name"])).toEqual([]);
      expect(nodes.some((n) => n["Index Name"] === "lobby_org_bills_bill")).toBe(true);
      const blocks = after.Plan["Shared Hit Blocks"] + after.Plan["Shared Read Blocks"];
      if (blocks >= 2000) console.log(nodes.map((n) => `${n["Node Type"]} ${n["Relation Name"] ?? ""} ${n["Index Name"] ?? ""} rows ${n["Actual Rows"]} blocks ${n["Shared Hit Blocks"] + n["Shared Read Blocks"]} heap ${(n as { "Heap Fetches"?: number })["Heap Fetches"] ?? ""}`).join("\n"));
      expect(blocks).toBeLessThan(2000);

      const report = [["new read", after]] as [string, typeof after][];
      report.push(["old organizations", await explain(OLD_ORGS, [bill, 8])]);
      report.push(["old firms", await explain(OLD_FIRMS, [bill, 4])]);
      report.push(["old lobbyists", await explain(OLD_LOBBYISTS, [bill, US_ID, 4])]);
      const lines = report.map(([name, r]) => `${name}: rows ${r.Plan["Actual Rows"]}, ${r["Execution Time"].toFixed(1)} ms, ${r.Plan["Shared Hit Blocks"] + r.Plan["Shared Read Blocks"]} blocks`);
      try {
        const dir = join(homedir(), "kestrel-runs", "shots", "k977");
        mkdirSync(dir, { recursive: true });
        writeFileSync(join(dir, "plans.txt"), lines.join("\n") + "\n");
      } catch {
        // The report is for the pull request; the assertions above are the check.
      }
      console.log(lines.join("\n"));
    } finally {
      await c.end();
    }
  }, 300_000);
});
