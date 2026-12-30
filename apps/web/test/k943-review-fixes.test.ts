// K-943 review (decision 0844): each finding of the outside review that held, as a test that failed
// before its fix. Links open the rules pages that exist (2); a federal lobbyist reaches a bill and
// proves it with its own filing (3); a rule's proof is the filing that cites the bill (5); sign-ins
// count people (6); the path finder reads every new pair directly (7); quotas count only live
// records (8); a filer's "+N more" uses its exact bill count (12).
import { existsSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { findConnectionPath, loadConnectionsGraph, type ConnectionsGraph } from "@/lib/data/connections";
import { ruleAgencyPath, ruleFilingPath, rulePath } from "@/lib/data/rulesKinds";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";
import { fillBillSummaries } from "./k976-summaries";

const US_ID = "ocd-jurisdiction/country:us/government";
const t = tag();
const n = parseInt(t.slice(0, 6), 16); // a numeric id base for the LDA rows
let core: Core;
let root: Client;
let web: Client;
let createdUs = false;
const code = `r${t}`;
const ids = {
  agency: "",
  rmCites: "", // a rulemaking whose proposal cites bill1 and whose newer final rule does not
  proposal: "",
  final: "",
  rmBusy: "", // cites nine bills; bill1 ranks ninth
  rmSections: "", // names nine sections; only the ninth is live
  liveSection: "",
  statute: "",
  org: "",
  lobbyistKey: `lda-lobbyist-${n + 7}`,
  latestUrl: `https://lda.example/${t}/latest`,
  oldUrl: `https://lda.example/${t}/old`,
  filer: `pdc-rv${t}`,
};
const bills: string[] = []; // bill1 is bills[0]
const edge = (g: ConnectionsGraph | null, key: string, kind?: string) =>
  g?.edges.find((e) => (e.to === key || e.from === key) && (!kind || e.kind === kind)) ?? null;

async function inTx<T>(run: () => Promise<T>): Promise<T> {
  await web.query("begin");
  try {
    return await run();
  } finally {
    await web.query("rollback");
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  root = await admin();
  web = await webClient();
  const j = core.jurisdictionId;
  const session = (await root.query<{ id: string }>("select session_id as id from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.id;
  bills.push(...core.bills.map((b) => b.id));
  for (let i = 10; i < 17; i++) {
    bills.push((await root.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       values ($1, $2, $3, 'SB', $4, $5, 'Review bill', 'introduced', '\\x00', now()) returning id`,
      [j, session, core.lower, i, `SB ${i}`],
    )).rows[0]!.id);
  }
  // A rulemaking ranks its bills newest action first: every bill but bill1 acted later, so bill1
  // ranks ninth among the nine the busy rulemaking cites.
  await root.query("update core.bills set last_action_on = '2027-12-01' where id = any($1::uuid[])", [bills.slice(1)]);
  createdUs = ((await root.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
      where not exists (select 1 from core.jurisdictions where id = $1)`,
    [US_ID],
  )).rowCount ?? 0) > 0;

  ids.agency = (await root.query<{ id: string }>(
    `insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, 'Ecology, Department of', $2) returning id`,
    [j, `department of ecology ${t}`],
  )).rows[0]!.id;
  const rm = async (key: string, stageOn: string) =>
    (await root.query<{ id: string }>(
      `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on) values ($1, $2, $3, 'Rule ' || $2, 'final', $4) returning id`,
      [j, `${key}-${t}`, ids.agency, stageOn],
    )).rows[0]!.id;
  const filing = async (rulemaking: string, num: string, kind: string, filed: string) =>
    (await root.query<{ id: string }>(
      `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id, title, filed_on, source_url, source_key, content_hash)
       values ($1, $2, $3, 'X', $4, $5, 'Filing', $6, 'https://example.gov/f', 'wa-wsr:' || $2, '\\x01') returning id`,
      [j, `${num}-${t}`, kind, ids.agency, rulemaking, filed],
    )).rows[0]!.id;

  // (5) The proposal cites bill1; the newer final rule does not.
  ids.rmCites = await rm("cites", "2027-06-01");
  ids.proposal = await filing(ids.rmCites, "p1", "proposed", "2027-03-01");
  ids.final = await filing(ids.rmCites, "p2", "final", "2027-06-01");
  await root.query(`insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'HB 1', 'session_law')`, [ids.proposal, bills[0]]);

  // (7) bill1 has seven rulemakings (its quota is six; the busy one is oldest, so seventh) and the
  // busy rulemaking cites nine bills (its quota is eight; bill1 sorts ninth).
  for (let i = 0; i < 5; i++) {
    const other = await rm(`other${i}`, `2027-0${i + 1}-15`);
    const f = await filing(other, `o${i}`, "final", `2027-0${i + 1}-15`);
    await root.query(`insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'HB 1', 'session_law')`, [f, bills[0]]);
  }
  ids.rmBusy = await rm("busy", "2026-01-01");
  const busyFiling = await filing(ids.rmBusy, "b1", "final", "2026-01-01");
  for (const b of bills.slice(0, 9)) {
    await root.query(`insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'cited', 'session_law')`, [busyFiling, b]);
  }

  // (8) A rulemaking that names nine sections; only the ninth by cite is a live code node.
  await root.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url) values ($1, $2, 'Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://example.gov')`,
    [code, j],
  );
  ids.rmSections = await rm("sections", "2025-01-01");
  const secFiling = await filing(ids.rmSections, "s1", "final", "2025-01-01");
  for (let i = 1; i <= 9; i++) {
    await root.query(`insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, $2, $3, 'amends')`, [secFiling, code, `WAC 1-0${i}`]);
  }
  for (let i = 1; i <= 8; i++) {
    await root.query(
      `insert into core.rule_nodes (code, cite, level, sort_key, source_url, official_url, removed_at) values ($1, $2, 'section', $2, 'u', 'u', now())`,
      [code, `WAC 1-0${i}`],
    );
  }
  ids.liveSection = (await root.query<{ id: string }>(
    `insert into core.rule_nodes (code, cite, level, sort_key, heading, source_url, official_url) values ($1, 'WAC 1-09', 'section', 'WAC 1-09', 'Live', 'u', 'u') returning id`,
    [code],
  )).rows[0]!.id;
  // The reverse: a statute that nine sections cite; only the ninth is live.
  ids.statute = (await root.query<{ id: string }>(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url) values ($1, '9.9.9', 'section', '9.9.9', 'Law', 'u', 'u') returning id`,
    [j],
  )).rows[0]!.id;
  for (let i = 1; i <= 9; i++) {
    await root.query(`insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind) values ($1, $2, $3, '9.9.9', 'authority')`, [code, `WAC 1-0${i}`, j]);
  }

  // (3) A federal lobbyist on two filings for one report key: the older one, superseded, names
  // bill2; the newest names bill1. Only the newest counts, as the rollup counts it.
  ids.org = (await root.query<{ id: string }>(`insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id`, [`Review Org ${t}`])).rows[0]!.id;
  await root.query(`insert into core.lda_registrants (id, name, content_hash) values ($1, 'Review Firm', '\\x01')`, [n]);
  await root.query(`insert into core.lda_clients (id, registrant_id, name, org_id, content_hash) values ($1, $1, 'Review Org', $2, '\\x01')`, [n, ids.org]);
  await root.query(`insert into core.lda_lobbyists (id, name, last_name, content_hash) values ($1, 'Pat Lee', 'Lee', '\\x01')`, [n + 7]);
  for (const [uuidTail, posted, url, bill] of [
    ["000000000001", "2027-04-20", ids.oldUrl, bills[1]],
    ["000000000002", "2027-05-01", ids.latestUrl, bills[0]],
  ] as const) {
    const fid = `${t}-0000-7000-8000-${uuidTail}`;
    await root.query(
      `insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period, period_start, period_end,
         registrant_id, client_id, posted_at, document_url, content_hash)
       values ($1, 'Q1', 'report', false, false, 2027, 'first_quarter', '2027-01-01', '2027-03-31', $2, $2, $3, $4, '\\x01')`,
      [fid, n, posted, url],
    );
    await root.query(`insert into core.lda_activities (filing_uuid, ordinal, issue_code) values ($1, 1, 'ENV')`, [fid]);
    await root.query(`insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id) values ($1, 1, $2)`, [fid, n + 7]);
    await root.query(
      `insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type, base_number, mention, bill_id) values ($1, 1, 120, 'HR', 1, 'H.R.1', $2)`,
      [fid, bill],
    );
  }
  await root.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     values ($1, $2, 'Pat Lee', '2027-01-01', '2027-01-01', 1, 1, $3)`,
    [ids.lobbyistKey, US_ID, JSON.stringify([{ billId: bills[0], last: "2027-01-01", reports: 1 }])],
  );

  // (6) One organization's one sign-in row stands for 25 people.
  const hearing = await root.query<{ id: string }>(
    `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
     values ($1, $2, $3, 'committee', now(), 'held', $4, '\\x01') returning id`,
    [j, session, core.lower, `rv-${t}`],
  );
  const items: string[] = [];
  for (const [ord, b] of [[1, bills[0]], [2, bills[1]]] as const) {
    items.push((await root.query<{ id: string }>(
      `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, $2, $3, 'public_hearing') returning id`,
      [hearing.rows[0]!.id, ord, b],
    )).rows[0]!.id);
  }
  // bill1: one row of 25 people pro. bill2: two rows of one person each.
  await root.query(
    `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key) values
     ($1, $2, $5, 'pro', 'testify', 25, $6), ($3, $4, $5, 'con', 'testify', 1, $7), ($3, $4, $5, 'con', 'written', 1, $8)`,
    [items[0], bills[0], items[1], bills[1], ids.org, `rv-${t}-1`, `rv-${t}-2`, `rv-${t}-3`],
  );

  // (12) A filer whose rollup lists ten bills but names 800.
  await root.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     values ($1, 'x', 'Busy Firm', '2027-01-01', '2027-01-01', 900, 800, $2)`,
    [ids.filer, JSON.stringify(bills.slice(0, 10).map((b) => ({ billId: b, last: "2027-01-01", reports: 1 })))],
  );
  await fillBillSummaries(root, [bills[0]!, bills[1]!]);
}, 120_000);

afterAll(async () => {
  if (root) {
    const j = core.jurisdictionId;
    await root.query("delete from core.lobby_bill_summaries where bill_id = any($1::uuid[])", [bills]);
    await root.query("delete from core.testimony where org_id = $1", [ids.org]);
    await root.query("delete from core.hearing_items where hearing_id in (select id from core.hearings where jurisdiction_id = $1)", [j]);
    await root.query("delete from core.hearings where jurisdiction_id = $1", [j]);
    await root.query("delete from core.lda_bill_mentions where filing_uuid in (select filing_uuid from core.lda_filings where registrant_id = $1)", [n]);
    await root.query("delete from core.lda_activity_lobbyists where lobbyist_id = $1", [n + 7]);
    await root.query("delete from core.lda_activities where filing_uuid in (select filing_uuid from core.lda_filings where registrant_id = $1)", [n]);
    await root.query("delete from core.lda_filings where registrant_id = $1", [n]);
    await root.query("delete from core.lda_lobbyists where id = $1", [n + 7]);
    await root.query("delete from core.lda_clients where id = $1", [n]);
    await root.query("delete from core.lda_registrants where id = $1", [n]);
    await root.query("delete from core.lobby_filer_summaries where filer_key = any($1::text[])", [[ids.lobbyistKey, ids.filer]]);
    await root.query("delete from core.orgs where id = $1", [ids.org]);
    await root.query("delete from core.rule_filings where jurisdiction_id = $1", [j]);
    await root.query("delete from core.rulemakings where jurisdiction_id = $1", [j]);
    await root.query("delete from core.agencies where jurisdiction_id = $1", [j]);
    await root.query("delete from core.rule_statute_refs where code = $1", [code]);
    await root.query("delete from core.rule_nodes where code = $1", [code]);
    await root.query("delete from core.rule_codes where code = $1", [code]);
    await root.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
    if (createdUs) await root.query("delete from core.jurisdictions where id = $1", [US_ID]);
    await root.end();
  }
  if (web) await web.end();
  await cleanup(t);
});

describe("K-943 review 2: links open the rules pages", () => {
  it("builds every rules link with the rules pages' own helpers, and each names a page that exists", async () => {
    const rm = await inTx(() => loadConnectionsGraph(web, "rule", ids.rmSections));
    const section = rm!.nodes.find((x) => x.key === `rule:${ids.liveSection}`)!;
    expect(section.href).toBe(rulePath(core.abbr, "WAC 1-09"));
    expect(rm!.center.href).toBe(ruleFilingPath(rm!.edges[0]!.proof!.href.split("/").pop()!));
    const agency = rm!.nodes.find((x) => x.kind === "agency")!;
    expect(agency.href).toBe(ruleAgencyPath(ids.agency));
    const app = join(__dirname, "..", "app", "(public)", "rules");
    for (const route of ["[state]/[cite]/page.tsx", "filings/[id]/page.tsx", "agencies/[id]/page.tsx"]) {
      expect(existsSync(join(app, route)), route).toBe(true);
    }
  });
});

describe("K-943 review 3: federal lobbyists", () => {
  it("puts a federal lobbyist on the bill its newest filing names, proved by that filing", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bills[0]!));
    const e = edge(g, `lobbyist:${ids.lobbyistKey}`, "lobbyist_bill");
    expect(e).not.toBeNull();
    expect(e!.proof!.href).toBe(ids.latestUrl);
    // The superseded filing's bill is not the lobbyist's.
    const old = await inTx(() => loadConnectionsGraph(web, "bill", bills[1]!));
    expect(edge(old, `lobbyist:${ids.lobbyistKey}`)).toBeNull();
  });

  it("proves a federal lobbyist's bill with its own filing, not its page", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "lobbyist", ids.lobbyistKey));
    expect(edge(g, `bill:${bills[0]}`, "lobbyist_bill")!.proof!.href).toBe(ids.latestUrl);
  });
});

describe("K-943 review 5: a rule's proof is the filing that cites the bill", () => {
  it("links the proposal that cites the bill, not the newer final rule", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bills[0]!));
    expect(edge(g, `rule:${ids.rmCites}`, "rule_bill")!.proof!.href).toBe(ruleFilingPath(ids.proposal));
  });
});

describe("K-943 review 6: sign-ins count people", () => {
  it("says 25 people for one row of 25, and ranks by people", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bills[0]!));
    const e = edge(g, `organization:${ids.org}`, "testified")!;
    expect(e.counts).toEqual({ pro: 25, con: 0, other: 0 });
    expect(e.label).toBe("Signed in: 25 people supported it");
    const org = await inTx(() => loadConnectionsGraph(web, "organization", ids.org));
    const signed = org!.edges.filter((x) => x.kind === "testified");
    expect(signed[0]!.to).toBe(`bill:${bills[0]}`);
    expect(signed[1]!.label).toBe("Signed in: 2 people opposed it");
  });
});

describe("K-943 review 7: direct pairs beyond the quotas", () => {
  it("finds a bill and a rulemaking that each rank past the other's quota", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bills[0]!));
    expect(edge(g, `rule:${ids.rmBusy}`)).toBeNull();
    const r = await inTx(() => loadConnectionsGraph(web, "rule", ids.rmBusy));
    expect(edge(r, `bill:${bills[0]}`)).toBeNull();
    const path = await inTx(() => findConnectionPath(web, { kind: "bill", id: bills[0]! }, { kind: "rule", id: ids.rmBusy }));
    expect(path!.found).toBe(true);
    expect(path!.steps).toHaveLength(2);
    expect(path!.steps[1]!.via!.kind).toBe("rule_bill");
  });
});

describe("K-943 review 8: quotas count live records", () => {
  it("shows the one live section after eight removed ones, with no false more", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "rule", ids.rmSections));
    expect(g!.edges.filter((e) => e.kind === "rule_section").map((e) => e.to)).toEqual([`rule:${ids.liveSection}`]);
    expect(g!.more?.find((m) => m.edge === "rule_section")).toBeUndefined();
  });

  it("does the same from the statute's side", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "statute", ids.statute));
    expect(g!.edges.filter((e) => e.kind === "section_statute").map((e) => e.to)).toEqual([`rule:${ids.liveSection}`]);
    expect(g!.more?.find((m) => m.edge === "section_statute")).toBeUndefined();
  });
});

describe("K-943 review 12: a filer's exact bill count", () => {
  it("counts the rest from bill_count, not the capped list", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "lobbyist", ids.filer));
    const more = g!.more!.find((m) => m.edge === "lobbyist_bill")!;
    expect(more.total).toBe(800);
    expect(more.total - more.shown).toBe(800 - more.shown);
    expect(more.shown).toBe(10);
  });
});
