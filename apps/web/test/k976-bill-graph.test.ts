// K-976 (decision 0873): a bill's connections come from its one stored row and say what the three
// reads they replace said: names, order, counts, "+N more" lines, and links. Seeds a Washington bill
// and a federal bill with ties at every cut, a merged organization, an amended filing, and an
// organization with no filing link, then checks a lobbyist's own graph and the direct edge the same way.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { loadConnectionsGraph, type ConnectionNode, type ConnectionsGraph } from "@/lib/data/connections";
import { directLobbyRuleEdge } from "@/lib/data/connectionsLobbyRules";
import { filerHref, orgHref, periodLabel, placeOfId } from "@/lib/data/lobbyingLabels";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";
import { fillBillSummaries, oldBillReads } from "./k976-summaries";

const US_ID = "ocd-jurisdiction/country:us/government";
const WA_ID = "ocd-jurisdiction/country:us/state:wa/government";
const t = tag();
const base = 700_000_000 + (parseInt(t.slice(0, 5), 16) % 1_000_000) * 100;
let core: Core;
let root: Client;
let web: Client;
let createdUs = false;
const orgs: string[] = [];
const keys: string[] = [];
let state = "";
let federal = "";
let quiet = "";

const uuid = (g: number) => `${String(base + g).padStart(8, "0").slice(-8)}-0976-4000-8000-000000000000`;

async function graph(id: string, kind: "bill" | "lobbyist" = "bill"): Promise<ConnectionsGraph> {
  await web.query("begin read only");
  try {
    return (await loadConnectionsGraph(web, kind, id))!;
  } finally {
    await web.query("rollback");
  }
}

/** The lobbying half of a bill's graph as the code before K-976 built it from its three reads. */
async function before(id: string) {
  const { orgs: lobbied, firms, lobbyists } = await oldBillReads(root, id);
  const words = (j: string, start: string | null | undefined) => (start && placeOfId(j) ? periodLabel(placeOfId(j)!, start) : (start?.slice(0, 4) ?? ""));
  const n = (k: number, w: string) => `${k} ${w}${k === 1 ? "" : "s"}`;
  const filers = [...firms, ...lobbyists]
    .sort((a, b) => b.n - a.n || (b.start ?? "").localeCompare(a.start ?? "") || a.key.localeCompare(b.key))
    .slice(0, 4);
  const total = (firms[0]?.total ?? 0) + (lobbyists[0]?.total ?? 0);
  return {
    organizations: lobbied.map((r) => ({
      key: `organization:${r.orgId}`,
      name: r.name,
      label: `Lobbied: ${n(r.filingCount, "filing")}, latest ${words(r.j, r.lastPeriod)}`,
      count: r.filingCount,
      proof: r.newest?.url
        ? { label: `${r.newest.filer ?? "Lobbying"} report${words(r.j, r.newest.start) ? `, ${words(r.j, r.newest.start)}` : ""}`, href: r.newest.url }
        : { label: "Lobbying reports", href: orgHref(r.orgId) },
    })),
    filers: filers.map((r) => ({
      key: `lobbyist:${r.key}`,
      name: r.name,
      label: `Named it on ${n(r.n, "report")}`,
      proof: r.url ? { label: `${r.name} report, ${words(r.j, r.start)}`, href: r.url } : { label: "Lobbying reports", href: filerHref(r.key) },
    })),
    more: [
      ...((lobbied[0]?.total ?? 0) > lobbied.length ? [{ edge: "lobbied", shown: lobbied.length, total: lobbied[0]!.total }] : []),
      ...(total > filers.length ? [{ edge: "lobbyist_bill", shown: filers.length, total }] : []),
    ],
  };
}

function after(g: ConnectionsGraph) {
  const names = new Map(g.nodes.map((x) => [x.key, x.label]));
  const other = (e: { from: string; to: string }) => (e.from === g.center.key ? e.to : e.from);
  const of = (kind: string) => g.edges.filter((e) => e.kind === kind);
  return {
    organizations: of("lobbied").map((e) => ({ key: other(e), name: names.get(other(e)), label: e.label, count: e.filingCount, proof: e.proof })),
    filers: of("lobbyist_bill").map((e) => ({ key: other(e), name: names.get(other(e)), label: e.label, proof: e.proof })),
    more: (g.more ?? []).filter((m) => m.edge === "lobbied" || m.edge === "lobbyist_bill").map(({ edge, shown, total }) => ({ edge, shown, total })),
  };
}

beforeAll(async () => {
  core = await makeCore(t);
  root = await admin();
  web = await webClient();
  state = core.bills[0]!.id;
  federal = core.bills[1]!.id;
  createdUs = ((await root.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
      where not exists (select 1 from core.jurisdictions where id = $1)`,
    [US_ID],
  )).rowCount ?? 0) > 0;
  quiet = (await root.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
     select jurisdiction_id, session_id, origin_chamber_id, bill_type, 9760, 'HB 9760', 'Quiet', 'introduced', '\\x00', now() from core.bills where id = $1 returning id`,
    [state],
  )).rows[0]!.id;
  for (let i = 0; i < 14; i++) {
    orgs.push((await root.query<{ id: string }>(
      `insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id`,
      [`Tied Org ${String(i).padStart(2, "0")} ${t}`],
    )).rows[0]!.id);
  }
  // Organization 13 was merged into 0 after its reports: the rollup keeps the bill's row under 0.
  await root.query("update core.orgs set merged_into = $1 where id = $2", [orgs[0], orgs[13]]);
  for (const [bill, j, prefix, year] of [[state, WA_ID, "pdc-T", 2027], [federal, US_ID, "lda-registrant-", 2025]] as const) {
    for (let i = 0; i < 13; i++) {
      // Two organizations lead; eleven tie on filings, and ten of those on the period as well.
      const count = i < 2 ? 3 : 1;
      const last = i === 5 ? `${year}-04-01` : `${year}-01-01`;
      const key = prefix === "pdc-T" ? `pdc-T${t}${i % 6}` : `${prefix}${base + (i % 6) + 1}`;
      if (!keys.includes(key)) keys.push(key);
      const filings = Array.from({ length: count }, (_, k) => ({
        start: k === 0 ? last : `${year - k}-01-01`, end: `${year}-12-31`, filer: `Firm ${i % 6}`, key,
        url: i === 7 ? null : `https://reports.example/${prefix}${i}-${k}`,
      }));
      await root.query(
        `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
         values ($1, $2, $3, $4, $5, $6, 1, $7, $8)`,
        [orgs[i], bill, j, `${year - 2}-01-01`, last, `${year}-12-31`, count, JSON.stringify(filings)],
      );
    }
  }
  // Federal lobbyists: 0 to 4 on two reports each (a tie at the cut), 5 on a report an amendment
  // replaced, which counts once and links the amendment.
  await root.query(`insert into core.lda_registrants (id, name, content_hash) values ($1, 'Firm 0', '\\x01')`, [base + 1]);
  await root.query(`insert into core.lda_clients (id, registrant_id, name, org_id, content_hash) values ($1, $1, 'Client', $2, '\\x01')`, [base + 1, orgs[0]]);
  await root.query(`insert into core.lda_lobbyists (id, name, last_name, content_hash) select $1::bigint + g, 'Lobbyist ' || g, 'L', '\\x01' from generate_series(0, 5) g`, [base]);
  const filings: [number, string, string, string, boolean][] = [
    [1, "first_quarter", "2025-01-01", "2025-04-10", false],
    [2, "second_quarter", "2025-04-01", "2025-07-10", false],
    [3, "second_quarter", "2025-04-01", "2025-08-10", true],
  ];
  for (const [g, period, start, posted, amendment] of filings) {
    await root.query(
      `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end,
         registrant_id, client_id, posted_at, document_url, content_hash)
       values ($1, 'Q', 'report', $2, false, 2025, $3, $4, $4::date + 89, $5, $5, $6, $7, '\\x01')`,
      [uuid(g), amendment, period, start, base + 1, posted, `https://lda.example/${t}/${g}`],
    );
    await root.query(`insert into core.lda_activities (filing_uuid, ordinal, issue_code) values ($1, 1, 'TAX')`, [uuid(g)]);
    await root.query(
      `insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id) select $1, 1, $2::bigint + g from generate_series(0, 5) g`,
      [uuid(g), base],
    );
    await root.query(
      `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id) values ($1, 1, 119, 'HR', 1, 'H.R.1', $2)`,
      [uuid(g), federal],
    );
  }
  await root.query("delete from core.lda_activity_lobbyists where filing_uuid = $1 and lobbyist_id = $2", [uuid(1), base + 5]);
  // The lobbyist's and the firm's own rows, as the rollup writes them.
  const lobbyist = `lda-lobbyist-${base}`;
  keys.push(lobbyist);
  for (const [key, reports] of [[lobbyist, 2], [`lda-registrant-${base + 1}`, 5]] as const) {
    await root.query(
      `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
       values ($1, $2, 'Filer', '2025-01-01', '2025-04-01', $3, 1, $4)`,
      [key, US_ID, reports, JSON.stringify([{ billId: federal, last: key === lobbyist ? "2025-04-01" : "2025-01-01", reports }])],
    );
    await root.query(
      `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills, client_list)
       select $1, $2, d, d + 89, 'Filer', 1, 1, 1, $3 from unnest(array['2025-01-01', '2025-04-01']::date[]) d`,
      [key, US_ID, JSON.stringify([{ orgId: orgs[0], name: "Client", viaKey: `lda-registrant-${base + 1}` }, { orgId: null, name: "Unmatched" }])],
    );
  }
  await fillBillSummaries(root, [state, federal]);
}, 60_000);

afterAll(async () => {
  if (root) {
    const uuids = [1, 2, 3].map(uuid);
    await root.query("delete from core.lobby_bill_summaries where bill_id = any($1::uuid[])", [[state, federal]]);
    await root.query("delete from core.lobby_org_bills where bill_id = any($1::uuid[])", [[state, federal]]);
    await root.query("delete from core.lobby_filer_summaries where filer_key = any($1)", [keys]);
    await root.query("delete from core.lobby_filer_periods where filer_key = any($1)", [keys]);
    await root.query("delete from core.lda_filings where filing_uuid = any($1::uuid[])", [uuids]);
    await root.query("delete from core.lda_lobbyists where id between $1 and $2", [base, base + 5]);
    await root.query("delete from core.lda_clients where id = $1", [base + 1]);
    await root.query("delete from core.lda_registrants where id = $1", [base + 1]);
    await root.query("update core.orgs set merged_into = null where id = any($1::uuid[])", [orgs]);
    await root.query("delete from core.orgs where id = any($1::uuid[])", [orgs]);
    if (createdUs) await root.query("delete from core.jurisdictions where id = $1", [US_ID]);
    await root.end();
  }
  if (web) await web.end();
  await cleanup(t);
});

describe("a bill's lobbying from its stored row", () => {
  it("says what the three reads said for a state bill, ties included", async () => {
    const want = await before(state);
    expect(want.organizations).toHaveLength(8);
    expect(want.filers).toHaveLength(4);
    expect(want.more).toEqual([{ edge: "lobbied", shown: 8, total: 13 }, { edge: "lobbyist_bill", shown: 4, total: 6 }]);
    expect(after(await graph(state))).toEqual(want);
  });

  it("says the same for a federal bill with individual lobbyists and an amended report", async () => {
    const want = await before(federal);
    expect(want.more).toEqual([{ edge: "lobbied", shown: 8, total: 13 }, { edge: "lobbyist_bill", shown: 4, total: 12 }]);
    const got = after(await graph(federal));
    expect(got).toEqual(want);
  });

  it("still shows the lobbying before the rollup has written the bill's row", async () => {
    await root.query("delete from core.lobby_bill_summaries where bill_id = any($1::uuid[])", [[state, federal]]);
    try {
      // Which of a firm's reports of one start day the old query linked was chance; the rest is exact.
      const unlinked = (g: Awaited<ReturnType<typeof before>>) => ({ ...g, filers: g.filers.map(({ key, name, label }) => ({ key, name, label })) });
      for (const bill of [state, federal]) {
        const got = await graph(bill);
        expect(unlinked(after(got) as never)).toEqual(unlinked(await before(bill)));
        expect(after(got).filers.every((f) => f.proof?.href.startsWith("https://"))).toBe(true);
        expect(got.notes).toBeUndefined();
      }
    } finally {
      await fillBillSummaries(root, [state, federal]);
    }
  });

  it("says nothing about a bill no report names, for a few index lookups", async () => {
    const reads: { text: string; params: unknown[] }[] = [];
    let read = "";
    const spy = {
      query: (text: string, params: unknown[]) => {
        read = /^savepoint (\w+)/.exec(text)?.[1] ?? read;
        if (/^conn_(bill_summary|bill_lobby|bill_lda_lobbyists|lobby_sources)$/.test(read) && /^\s*(select|with)\b/i.test(text)) reads.push({ text, params });
        return web.query(text, params);
      },
    };
    await web.query("begin read only");
    try {
      expect(after((await loadConnectionsGraph(spy as never, "bill", quiet))!)).toEqual({ organizations: [], filers: [], more: [] });
      expect(reads).toHaveLength(2);
      await web.query("set local enable_seqscan = off");
      let blocks = 0;
      for (const q of reads) {
        const plan = (await web.query(`explain (analyze, buffers, format json) ${q.text}`, q.params)).rows[0]["QUERY PLAN"][0].Plan;
        blocks += plan["Shared Hit Blocks"] + plan["Shared Read Blocks"];
      }
      expect(blocks).toBeLessThan(30);
    } finally {
      await web.query("rollback");
    }
  });
});

describe("a lobbyist's link to a bill", () => {
  const node = (kind: "bill" | "lobbyist", id: string): ConnectionNode => ({ key: `${kind}:${id}`, id, kind, label: "Filer", sublabel: "", href: "/x" });

  it("opens the newest counted report, the amendment and not the one it replaced", async () => {
    const id = `lda-lobbyist-${base}`;
    const [edge] = after(await graph(id, "lobbyist")).filers;
    expect(edge).toMatchObject({ label: "Named it on 2 reports", proof: { label: "Filer report, Q2 2025", href: `https://lda.example/${t}/3` } });
    const direct = await directLobbyRuleEdge(web, node("bill", federal), node("lobbyist", id));
    expect(direct).toMatchObject({ kind: "lobbyist_bill", label: "Named it on 2 reports", proof: edge!.proof });
  });

  it("opens the newest report that names the bill when one client hired the lobbyist through two firms", async () => {
    // The rollup's client list keeps one firm per client, the first: the second firm's report is newer.
    const id = `lda-lobbyist-${base}`;
    const uuid4 = uuid(4);
    await root.query(`insert into core.lda_registrants (id, name, content_hash) values ($1, 'Firm Two', '\\x01')`, [base + 2]);
    await root.query(`insert into core.lda_clients (id, registrant_id, name, org_id, content_hash) values ($1, $1, 'Client', $2, '\\x01')`, [base + 2, orgs[0]]);
    try {
      await root.query(
        `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end,
           registrant_id, client_id, posted_at, document_url, content_hash)
         values ($1, 'Q', 'report', false, false, 2025, 'second_quarter', '2025-04-01', '2025-06-30', $2, $2, '2025-09-10', $3, '\\x01')`,
        [uuid4, base + 2, `https://lda.example/${t}/4`],
      );
      await root.query(`insert into core.lda_activities (filing_uuid, ordinal, issue_code) values ($1, 1, 'TAX')`, [uuid4]);
      await root.query(`insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id) values ($1, 1, $2)`, [uuid4, base]);
      await root.query(
        `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id) values ($1, 1, 119, 'HR', 1, 'H.R.1', $2)`,
        [uuid4, federal],
      );
      // As the rollup counts them: two reports in the quarter, and one firm on the client list.
      await root.query("update core.lobby_filer_periods set reports = 2 where filer_key = $1 and period_start = '2025-04-01'", [id]);
      const [edge] = after(await graph(id, "lobbyist")).filers;
      expect(edge!.proof).toEqual({ label: "Filer report, Q2 2025", href: `https://lda.example/${t}/4` });
      const direct = await directLobbyRuleEdge(web, node("bill", federal), node("lobbyist", id));
      expect(direct!.proof).toEqual(edge!.proof);
    } finally {
      await root.query("update core.lobby_filer_periods set reports = 1 where filer_key = $1", [id]);
      await root.query("delete from core.lda_filings where filing_uuid = $1", [uuid4]);
      await root.query("delete from core.lda_clients where id = $1", [base + 2]);
      await root.query("delete from core.lda_registrants where id = $1", [base + 2]);
    }
  });

  it("is the same in a firm's graph and between the two", async () => {
    const id = `lda-registrant-${base + 1}`;
    const [edge] = after(await graph(id, "lobbyist")).filers;
    expect(edge).toMatchObject({ label: "Named it on 5 reports", proof: { label: "Filer report, Q1 2025", href: "https://reports.example/lda-registrant-0-0" } });
    const direct = await directLobbyRuleEdge(web, node("bill", federal), node("lobbyist", id));
    expect(direct).toMatchObject({ label: "Named it on 5 reports", proof: edge!.proof });
  });

  it("draws nothing between a bill and a firm that never named it", async () => {
    expect(await directLobbyRuleEdge(web, node("bill", quiet), node("lobbyist", `lda-registrant-${base + 1}`))).toBeNull();
  });
});
