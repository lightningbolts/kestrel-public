// K-943 (decision 0844): every new connections read is indexed. Seeds a large set (tens of
// thousands of lobbying rollup, testimony, and rules rows) inside one transaction that is rolled
// back, runs each new center and the pickers' rules search through a recording client, and checks
// the `explain` plan of every query the new code ran: none may scan a large table in full.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath, loadConnectionsGraph, type ConnectionNode, type EntityKind } from "@/lib/data/connections";
import { directLobbyRuleEdge, searchRuleEntities } from "@/lib/data/connectionsLobbyRules";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";
import { fillBillSummaries } from "./k976-summaries";

const US_ID = "ocd-jurisdiction/country:us/government";
const BIG = new Set([
  "orgs", "bills", "testimony", "lobby_org_bills", "lobby_bill_summaries", "lobby_org_periods", "lobby_org_summaries",
  "lobby_filer_periods", "lobby_filer_summaries", "agencies", "rulemakings", "rule_filings",
  "rule_filing_sections", "rule_filing_statutes", "rule_filing_bills", "rule_nodes",
  "rule_statute_refs", "statute_nodes", "hearing_items", "lda_filings", "lda_activities",
  "lda_activity_lobbyists", "lda_bill_mentions", "lda_lobbyists", "lobby_reports", "lobby_bill_links",
]);

// The savepoint names of the new reads, taken from the module itself so a new read is never missed.
const NEW_READS = new Set(
  [...readFileSync(join(__dirname, "..", "lib/data/connectionsLobbyRules.ts"), "utf8").matchAll(/"(conn_[a-z_]+)"/g)]
    .map((m) => m[1]!)
    .filter((name) => name !== "conn_empty" && name !== "conn_pick_timeout" && name !== "conn_pick_words"),
);

type Logged = { sql: string; params: unknown[]; read: string | null; noSeqScan: boolean };

function recording(c: Client): { client: ClientBase; log: Logged[] } {
  const log: Logged[] = [];
  let read: string | null = null;
  let noSeqScan = false;
  const client = {
    query: async (sql: string, params?: unknown[]) => {
      const sp = /^savepoint (\w+)/.exec(sql);
      if (sp) read = sp[1]!;
      else if (/^(release|rollback to) savepoint/.test(sql)) read = null;
      else if (/^set local enable_seqscan = (on|off)$/.test(sql)) noSeqScan = sql.endsWith("off");
      else if (/^\s*(select|with)\b/i.test(sql)) log.push({ sql, params: params ?? [], read, noSeqScan });
      return c.query(sql, params);
    },
  } as unknown as ClientBase;
  return { client, log };
}

type PlanNode = { "Node Type": string; "Relation Name"?: string; Plans?: PlanNode[] };
function seqScans(node: PlanNode, out: string[] = []): string[] {
  if (node["Node Type"] === "Seq Scan" && node["Relation Name"]) out.push(node["Relation Name"]);
  for (const child of node.Plans ?? []) seqScans(child, out);
  return out;
}
function nodeTypes(node: PlanNode, out: string[] = []): string[] {
  out.push(node["Relation Name"] ? `${node["Node Type"]} ${node["Relation Name"]}` : node["Node Type"]);
  for (const child of node.Plans ?? []) nodeTypes(child, out);
  return out;
}

const t = tag();
let core: Core;
let c: Client;
const ids = {
  bill: "",
  quietOrg: "",
  busyOrg: "",
  stateOrg: "",
  filer: "pdc-p1",
  ldaLobbyist: "",
  ldaFirm: "",
  rulemaking: "",
  section: "",
  agencyUs: "",
  statute: "",
};

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  await c.query("begin");
  const j = core.jurisdictionId;
  const code = `p${t}`;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
      where not exists (select 1 from core.jurisdictions where id = $1)`,
    [US_ID],
  );
  const session = (await c.query<{ id: string }>("select session_id as id from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.id;
  // 3,000 bills, 20,000 organizations.
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
     select $1, $2, $3, 'SB', g, 'SB ' || g, 'Plan bill ' || g, 'introduced', '\\x00', now() from generate_series(1000, 3999) g`,
    [j, session, core.lower],
  );
  await c.query(
    `insert into core.orgs (name, normalized_name) select 'Plan Org ' || g || ' ' || $1, 'plan org ' || g || ' ' || $1 from generate_series(1, 20000) g`,
    [t],
  );
  await c.query(`create temp table pb on commit drop as select id, row_number() over (order by id) as n from core.bills where jurisdiction_id = $1`, [j]);
  await c.query(`create temp table po on commit drop as select id, row_number() over (order by id) as n from core.orgs where normalized_name like 'plan org % ' || $1`, [t]);
  // 60,000 lobbying rows: 300 organizations across 200 bills.
  await c.query(
    `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
     select o.id, b.id, $1, '2027-01-01', '2027-01-01', '2027-12-31', 1, 1 + (o.n % 7)::int,
            jsonb_build_array(jsonb_build_object('start', '2027-01-01', 'filer', 'Firm ' || (o.n % 500), 'key', 'pdc-p' || (o.n % 500), 'url', 'https://pdc.example/' || o.n))
       from (select * from po where n <= 300) o cross join (select * from pb where n <= 200) b`,
    ["ocd-jurisdiction/country:us/state:wa/government"],
  );
  // A state whose reports state positions (K-978): 20 organizations on 1,000 other bills, one report
  // each, with the position where the rollup stores it.
  await c.query(
    `with pair as (
       select o.id as org, b.id as bill, o.n as o, b.n as b, 'plan-pos-' || $2 || '-' || o.n || '-' || b.n as key, x.bill_type, x.base_number, s.identifier
         from (select * from po where n between 301 and 320) o
         cross join (select * from pb where n between 201 and 1200) b
         join core.bills x on x.id = b.id join core.sessions s on s.id = x.session_id
     ), r as (
       insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end, source_key, positions)
       select $1, org, 'Plan', 'Firm', '2027-01-01', '2027-01-31', key,
              jsonb_build_array(jsonb_build_object('session', identifier, 'type', bill_type, 'number', base_number, 'position', 'support', 'as_written', 'Supporting'))
         from pair
     ), l as (
       insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
       select org, bill, '2027-01-01', 'report', jsonb_build_object('reports', jsonb_build_array(jsonb_build_object('source_key', key))) from pair
     )
     insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings, positions)
     select org, bill, $1, '2027-01-01', '2027-01-01', '2027-12-31', 1, 1, '[]',
            '[{"position": "support", "words": ["Supporting"], "last": "2027-01-01", "reports": 1}]' from pair`,
    [j, t],
  );
  await c.query(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, agencies, filings)
     select o.id, 'Plan Org ' || o.n, '{x}', '2027-01-01', '2027-01-01', 3, 1,
            jsonb_build_array(jsonb_build_object('j', 'us', 'name', 'Plan Agency ' || (o.n % 1000) || ' ' || $1 || ' (PA)', 'reports', 2)),
            '[]'
       from po o`,
    [t],
  );
  await c.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, basis, reports, filers, bills, filer_list)
     select o.id, 'x', '2027-01-01', '2027-12-31', 'Plan Org', 'pdc-l2', 1, 1, 1,
            jsonb_build_array(jsonb_build_object('key', 'pdc-p' || (o.n % 500), 'name', 'Firm', 'amount', 100))
       from po o`,
  );
  await c.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     select 'pdc-p' || g, 'x', 'Firm ' || g, '2027-01-01', '2027-01-01', 1, 1,
            (select jsonb_agg(jsonb_build_object('billId', b.id, 'reports', 1)) from pb b where b.n between 1 + g % 100 and 20 + g % 100)
       from generate_series(1, 5000) g`,
  );
  await c.query(
    `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills, client_list)
     select 'pdc-p' || g, 'x', make_date(2020 + g % 7, 1, 1), make_date(2020 + g % 7, 12, 31), 'Firm', 1, 1, 1,
            (select jsonb_agg(jsonb_build_object('orgId', o.id, 'name', 'Org')) from po o where o.n between 1 + g % 300 and 5 + g % 300)
       from generate_series(1, 5000) g`,
  );
  // 60,000 sign-ins on 200 hearing items.
  const hearing = await c.query<{ id: string }>(
    `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
     values ($1, $2, $3, 'committee', now(), 'held', $4, '\\x01') returning id`,
    [j, session, core.lower, `plan-${t}`],
  );
  await c.query(
    `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)
     select $1, b.n, b.id, 'public_hearing' from pb b where b.n <= 2000`,
    [hearing.rows[0]!.id],
  );
  await c.query(
    `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, source_key)
     select hi.id, hi.bill_id, o.id, (array['pro','con','other'])[1 + g % 3], 'testify', 'plan-' || $1 || '-' || g
       from generate_series(1, 60000) g
       join core.hearing_items hi on hi.hearing_id = $2 and hi.ordinal = 1 + g % 2000
       join po o on o.n = 1 + g % 20000`,
    [t, hearing.rows[0]!.id],
  );
  // Rules: 40,000 agencies (more than any real count, so the planner's choice at scale shows), 20,000 rulemakings, 40,000 filings and their links, 30,000 sections.
  await c.query(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
     select $1, '1.' || g, 'section', '1.' || g, 'Plan statute', 'https://example.gov', 'https://example.gov' from generate_series(1, 10000) g`,
    [j],
  );
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
     values ($1, $2, 'Plan Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://example.gov')`,
    [code, j],
  );
  await c.query(
    `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     select $1, 'WAC 1-' || g, 'section', 'WAC 1', lpad(g::text, 6, '0'), 'Plan section', 'https://example.gov', 'https://example.gov'
       from generate_series(1, 30000) g`,
    [code],
  );
  await c.query(
    `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind)
     select $1, 'WAC 1-' || g, $2, '1.' || (1 + g % 10000), 'authority' from generate_series(1, 30000) g`,
    [code, j],
  );
  await c.query(
    `insert into core.agencies (jurisdiction_id, name, normalized_name)
     select case when g <= 1000 then $2 else $1 end,
            case when g <= 1000 then 'Plan Agency ' || (g - 1) || ' ' || $3 else 'Board of ' || md5(g::text) end,
            case when g <= 1000 then 'plan agency ' || (g - 1) || ' ' || $3 else 'board of ' || md5(g::text) || ' ' || $3 end
       from generate_series(1, 40000) g`,
    [j, US_ID, t],
  );
  await c.query(`create temp table pa on commit drop as select id, row_number() over (order by id) as n from core.agencies where normalized_name like '% ' || $1`, [t]);
  await c.query(
    `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on)
     select $1, 'rm-' || g, a.id, 'Plan rulemaking ' || g, 'proposed', '2027-01-01'::date + (g % 300)
       from generate_series(1, 20000) g join pa a on a.n = 1 + g % 40000`,
    [j],
  );
  await c.query(`create temp table pr on commit drop as select id, row_number() over (order by key) as n from core.rulemakings where jurisdiction_id = $1`, [j]);
  await c.query(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, rulemaking_id, title, filed_on, published_on, source_url, source_key, content_hash)
     select $1, 'd-' || g, 'proposed', 'PROPOSED RULES', r.id, 'Rules on ' || md5(g::text), '2027-01-01'::date + (g % 300),
            '2027-01-01'::date + (g % 300), 'https://example.gov', 'wa-wsr:plan-' || $2 || '-' || g, '\\x01'
       from generate_series(1, 40000) g join pr r on r.n = 1 + g % 20000`,
    [j, t],
  );
  await c.query(`create temp table pf on commit drop as select id, row_number() over (order by document_number) as n from core.rule_filings where jurisdiction_id = $1`, [j]);
  await c.query(
    `insert into core.rule_filing_sections (filing_id, code, cite, action)
     select f.id, $1, 'WAC 1-' || (1 + f.n % 30000), 'amends' from pf f`,
    [code],
  );
  await c.query(
    `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind, statute_node_id)
     select f.id, $1, s.cite, 'authority', s.id
       from pf f join core.statute_nodes s on s.jurisdiction_id = $1 and s.cite = '1.' || (1 + f.n % 10000)`,
    [j],
  );
  await c.query(
    `insert into core.rule_filing_bills (filing_id, bill_id, cited, how)
     select f.id, b.id, 'SB', 'session_law' from pf f join pb b on b.n = 1 + f.n % 3000 where f.n <= 10000`,
  );
  // Federal LDA filings (K-943 review, finding 3): 2,000 registrants and clients, 30,000 filings in
  // 15,000 report keys (every key amended once), each with one activity, a lobbyist, and a bill.
  const base = 900_000_000 + (parseInt(t.slice(0, 5), 16) % 1_000_000) * 10;
  await c.query(
    `insert into core.lda_registrants (id, name, content_hash) select $1 + g, 'Firm ' || md5(g::text), '\x01' from generate_series(1, 2000) g`,
    [base],
  );
  await c.query(
    `insert into core.lda_clients (id, registrant_id, name, content_hash) select $1 + g, $1 + g, 'Client ' || g, '\x01' from generate_series(1, 2000) g`,
    [base],
  );
  await c.query(
    `insert into core.lda_lobbyists (id, name, last_name, content_hash) select $1 + g, 'Lobbyist ' || md5(g::text), 'L', '\x01' from generate_series(1, 4000) g`,
    [base],
  );
  await c.query(
    `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end,
       registrant_id, client_id, posted_at, document_url, content_hash)
     select md5($2 || g)::uuid, 'Q1', 'report', g > 15000, false, 2020 + (g % 15000) / 2000,
            (array['first_quarter','second_quarter','third_quarter','fourth_quarter'])[1 + (g % 15000) % 4],
            '2025-01-01', '2025-03-31', $1 + 1 + (g % 15000) % 2000, $1 + 1 + (g % 15000) % 2000,
            timestamp '2025-04-01' + (g || ' minutes')::interval, 'https://lda.example/' || g, '\x01'
       from generate_series(1, 30000) g`,
    [base, t],
  );
  await c.query(`insert into core.lda_activities (filing_uuid, ordinal, issue_code) select md5($1 || g)::uuid, 1, 'ENV' from generate_series(1, 30000) g`, [t]);
  await c.query(
    `insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id) select md5($2 || g)::uuid, 1, $1 + 1 + g % 4000 from generate_series(1, 30000) g`,
    [base, t],
  );
  await c.query(
    `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id)
     select md5($1 || g)::uuid, 1, 119, 'HR', g, 'H.R.' || g, b.id from generate_series(1, 30000) g join pb b on b.n = 1 + g % 3000`,
    [t],
  );
  ids.ldaLobbyist = `lda-lobbyist-${base + 1 + 1 % 4000}`;
  await c.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     values ($1, $2, 'Lobbyist', '2025-01-01', '2025-01-01', 8, 8,
             (select jsonb_agg(jsonb_build_object('billId', b.id, 'reports', 1, 'last', case when b.n < 4 then '2025-01-01' end))
                from pb b where b.n in (2, 3, 4)))`,
    [ids.ldaLobbyist, US_ID],
  );
  // The same lobbyist's quarter, and its firm with the same bills (K-976): one bill with no newest
  // period each, so the reads that go back over every period run too.
  ids.ldaFirm = `lda-registrant-${base + 2}`;
  await c.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     select $1, jurisdiction_id, 'Firm', first_period, last_period, reports, bill_count, bills
       from core.lobby_filer_summaries where filer_key = $2`,
    [ids.ldaFirm, ids.ldaLobbyist],
  );
  await c.query(
    `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills, client_list)
     select k, $3, '2025-01-01', '2025-03-31', 'Firm', 5, 1, 1,
            (select jsonb_agg(jsonb_build_object('orgId', o.id, 'name', 'Org', 'viaKey', $1::text)) from po o where o.n <= 5)
       from unnest(array[$1, $2]) k`,
    [ids.ldaFirm, ids.ldaLobbyist, US_ID],
  );
  // The bills' stored rows (K-976): one written from the seeded filings, the rest only for size.
  await c.query(
    `insert into core.lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists) select id, 'x', 1, 0, 0 from pb where n > 1`,
  );
  await fillBillSummaries(c, [(await c.query<{ id: string }>("select id from pb where n = 1")).rows[0]!.id]);
  for (const table of BIG) await c.query(`analyze core.${table}`);

  ids.bill = (await c.query<{ id: string }>("select id from pb where n = 1")).rows[0]!.id;
  ids.busyOrg = (await c.query<{ id: string }>("select id from po where n = 1")).rows[0]!.id;
  ids.stateOrg = (await c.query<{ id: string }>("select id from po where n = 301")).rows[0]!.id;
  ids.quietOrg = (await c.query<{ id: string }>("select id from po where n = 299")).rows[0]!.id;
  ids.rulemaking = (await c.query<{ id: string }>("select id from pr where n = 2")).rows[0]!.id;
  ids.section = (await c.query<{ id: string }>("select id from core.rule_nodes where code = $1 and cite = 'WAC 1-3'", [code])).rows[0]!.id;
  ids.agencyUs = (await c.query<{ id: string }>("select id from core.agencies where normalized_name = 'plan agency 1 ' || $1", [t])).rows[0]!.id;
  ids.statute = (await c.query<{ id: string }>("select id from core.statute_nodes where jurisdiction_id = $1 and cite = '1.2'", [j])).rows[0]!.id;
}, 300_000);

afterAll(async () => {
  if (c) {
    await c.query("rollback");
    await c.end();
  }
  await cleanup(t);
});

describe("K-943 query plans on a large set", () => {
  it("reads every new query through an index", async () => {
    const { client, log } = recording(c);
    const graphs = [
      await loadConnectionsGraph(client, "bill", ids.bill),
      await loadConnectionsGraph(client, "organization", ids.busyOrg),
      await loadConnectionsGraph(client, "lobbyist", ids.filer),
      await loadConnectionsGraph(client, "rule", ids.rulemaking),
      await loadConnectionsGraph(client, "rule", ids.section),
      await loadConnectionsGraph(client, "agency", ids.agencyUs),
      await loadConnectionsGraph(client, "statute", ids.statute),
    ];
    for (const g of graphs) expect(g).not.toBeNull();
    // A state's organization: the positions its reports state are read by key (K-978).
    const state = await loadConnectionsGraph(client, "organization", ids.stateOrg);
    expect(state!.edges.find((e) => e.kind === "lobbied")?.stated).toBe("Supporting");
    // The busy bill is ranked and capped.
    expect(graphs[0]!.more?.find((m) => m.edge === "lobbied")?.total).toBe(300);
    const path = await findConnectionPath(client, { kind: "bill", id: ids.bill }, { kind: "organization", id: ids.quietOrg });
    expect(path!.found).toBe(true);
    // Names as varied as real ones: a fragment of one seeded filing title and one board's name.
    const fragment = (n: number) => (c.query<{ m: string }>("select substr(md5($1::text), 3, 12) as m", [n]).then((r) => r.rows[0]!.m));
    // Two letters (finding 4) match only prefixes and whole words.
    for (const q of [await fragment(123), "WAC 1-12", await fragment(4321), "of", "pl"]) await searchRuleEntities(client, q);
    // A federal lobbyist as a center (finding 3).
    expect(await loadConnectionsGraph(client, "lobbyist", ids.ldaLobbyist)).not.toBeNull();
    expect(await loadConnectionsGraph(client, "lobbyist", ids.ldaFirm)).not.toBeNull();
    // Every pair the path finder reads directly (finding 7), each past its quotas or not linked.
    const node = (kind: EntityKind, id: string, extra: Partial<ConnectionNode> = {}): ConnectionNode =>
      ({ key: `${kind}:${id}`, id, kind, label: kind, sublabel: "", href: "/x", ...extra });
    const rm = node("rule", ids.rulemaking, { ruleType: "rulemaking" });
    const sec = node("rule", ids.section, { ruleType: "section" });
    for (const [a, b] of [
      [node("bill", ids.bill), rm],
      [node("bill", ids.bill), node("lobbyist", ids.ldaLobbyist)],
      [node("bill", ids.bill), node("lobbyist", ids.filer)],
      [node("bill", ids.bill), node("lobbyist", ids.ldaFirm)],
      [rm, node("agency", ids.agencyUs)],
      [rm, node("statute", ids.statute)],
      [rm, sec],
      [sec, node("statute", ids.statute)],
      [node("organization", ids.busyOrg), node("lobbyist", ids.filer)],
      [node("organization", ids.busyOrg), node("agency", ids.agencyUs)],
    ] as const) {
      await directLobbyRuleEdge(client, { ...a }, { ...b });
    }
    // A pair with no lobbying row reads the sign-ins next.
    const lone = (await c.query<{ id: string }>("select id from pb where n = 2500")).rows[0]!.id;
    await directLobbyRuleEdge(
      client,
      { key: `bill:${lone}`, id: lone, kind: "bill", label: "SB", sublabel: "", href: "/b" },
      { key: `organization:${ids.busyOrg}`, id: ids.busyOrg, kind: "organization", label: "Org", sublabel: "", href: "/o" },
    );

    // The same bill before the rollup has written its row (K-976): K-977's bounded read answers.
    await c.query("delete from core.lobby_bill_summaries where bill_id = $1", [ids.bill]);
    const bounded = await loadConnectionsGraph(client, "bill", ids.bill);
    expect(bounded!.more?.find((m) => m.edge === "lobbied")?.total).toBe(300);

    const newQueries = log.filter((q) => q.read === null || NEW_READS.has(q.read));
    const seen = new Set(newQueries.map((q) => q.read).filter(Boolean));
    // Every new read ran at least once (the empty-table checks aside, which this set never needs).
    for (const name of NEW_READS) expect(seen.has(name), name).toBe(true);

    const report: string[] = [];
    const failures: string[] = [];
    for (const q of newQueries) {
      // A read the code runs with sequential scans off is explained the same way.
      if (q.noSeqScan) await c.query("set local enable_seqscan = off");
      const { rows } = await c.query<{ "QUERY PLAN": { Plan: PlanNode }[] }>(`explain (format json) ${q.sql}`, q.params);
      if (q.noSeqScan) await c.query("set local enable_seqscan = on");
      const plan = rows[0]!["QUERY PLAN"][0]!.Plan;
      const scans = seqScans(plan).filter((r) => BIG.has(r));
      report.push(`${q.read ?? "center"}: ${nodeTypes(plan).filter((n) => / /.test(n)).join("; ")}`);
      if (scans.length) failures.push(`${q.read ?? "center"} scans ${scans.join(", ")}:\n${q.sql}`);
    }
    try {
      const dir = join(homedir(), "kestrel-runs", "shots", "K-943");
      mkdirSync(dir, { recursive: true });
      writeFileSync(join(dir, "plans.txt"), [...new Set(report)].join("\n") + "\n");
    } catch {
      // The report is a convenience for the pull request; the assertion below is the check.
    }
    expect(failures).toEqual([]);
  }, 120_000);
});
