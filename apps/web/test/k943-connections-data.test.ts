// K-943 (decision 0844): lobbying and rules in the connections explorer, against the real schema.
// Each new kind works as a center (organization, lobbyist, rulemaking, code section, agency), each
// new edge says which record proves it and links there, a busy bill is ranked and capped with an
// exact "+N more", the path finder links a bill to a low-ranked organization, and an unknown kind
// is refused.
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  findConnectionPath,
  isEntityKind,
  loadConnectionsGraph,
  type ConnectionEdge,
  type ConnectionsGraph,
} from "@/lib/data/connections";
import { admin, cleanup, makeCore, tag, webClient, type Core } from "./fixtures";
import { fillBillSummaries } from "./k976-summaries";

const US_ID = "ocd-jurisdiction/country:us/government";
const WA_ID = "ocd-jurisdiction/country:us/state:wa/government";

const t = tag();
let core: Core;
let root: Client;
let web: Client;
let createdUs = false;
let bill1 = "";
let bill2 = "";
let orgA = ""; // lobbied bill1 most, testified pro, hired pdc-<t>, lobbied the EPA
let orgC = ""; // testified con on bill1
const extraOrgs: string[] = []; // eleven more organizations that lobbied bill1 once
const FILER = `pdc-k943${t}`;
let agencyWa = "";
let agencyUs = "";
let rulemaking = "";
let filing = "";
let section = "";
let statute = "";
const code = `k943${t}`;
const sectionCite = "WAC 16-104-150";

const edgeTo = (g: ConnectionsGraph | null, key: string, kind?: ConnectionEdge["kind"]) =>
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
  bill1 = core.bills[0]!.id;
  bill2 = core.bills[1]!.id;

  const us = await root.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     select $1, 'federal', 'United States', 'us', 'America/New_York', 'Congress'
      where not exists (select 1 from core.jurisdictions where id = $1)`,
    [US_ID],
  );
  createdUs = (us.rowCount ?? 0) > 0;

  const org = async (name: string) =>
    (
      await root.query<{ id: string }>(
        `insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id`,
        [`${name} ${t}`],
      )
    ).rows[0]!.id;
  orgA = await org("Acme Growers Association");
  orgC = await org("Clean Water Coalition");
  for (let i = 0; i < 11; i++) extraOrgs.push(await org(`Extra Org ${String(i).padStart(2, "0")}`));

  // Lobbying rollups (decision 0840): orgA's reports name bill1 three times, eleven others once.
  await root.query(
    `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period,
       last_period_end, periods, filing_count, filings)
     values ($1, $2, $3, '2027-01-01', '2027-01-01', '2027-12-31', 1, 3, $4)`,
    [
      orgA,
      bill1,
      WA_ID,
      JSON.stringify([
        { start: "2027-03-01", end: "2027-03-31", filer: "Smith Firm", key: FILER, url: "https://pdc.example/report/3" },
        { start: "2027-02-01", end: "2027-02-28", filer: "Smith Firm", key: FILER, url: "https://pdc.example/report/2" },
        { start: "2027-01-01", end: "2027-01-31", filer: "Smith Firm", key: FILER, url: "https://pdc.example/report/1" },
      ]),
    ],
  );
  for (const id of extraOrgs) {
    await root.query(
      `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period,
         last_period_end, periods, filing_count, filings)
       values ($1, $2, $3, '2027-01-01', '2027-01-01', '2027-12-31', 1, 1, $4)`,
      [id, bill1, WA_ID, JSON.stringify([{ start: "2027-01-01", end: "2027-01-31", filer: "Other Firm", key: "pdc-k943other", url: "https://pdc.example/report/9" }])],
    );
  }
  await fillBillSummaries(root, [bill1, bill2]);
  await root.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis,
       reports, filers, bills, filer_list)
     values ($1, $2, '2027-01-01', '2027-12-31', $3, 5000, 'pdc-l2', 3, 1, 1, $4)`,
    [orgA, WA_ID, `Acme Growers Association ${t}`, JSON.stringify([{ key: FILER, name: "Smith Firm", amount: 5000, sub: false, self: false }])],
  );
  await root.query(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count,
       agencies, filings)
     values ($1, $2, $3, '2027-01-01', '2027-01-01', 3, 1, $4, $5)`,
    [
      orgA,
      `Acme Growers Association ${t}`,
      [WA_ID],
      JSON.stringify([{ j: "us", name: `Environmental Protection Agency K${t} (EPA)`, reports: 4 }]),
      JSON.stringify([{ j: "wa", start: "2027-03-01", end: "2027-03-31", filer: "Smith Firm", key: FILER, amount: 5000, url: "https://pdc.example/report/3", form: "L-2" }]),
    ],
  );
  await root.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     values ($1, $2, 'Smith Firm', '2027-01-01', '2027-01-01', 3, 1, $3)`,
    [FILER, WA_ID, JSON.stringify([{ billId: bill1, last: "2027-01-01", reports: 3 }])],
  );
  await root.query(
    `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients,
       compensation, reports, bills, client_list)
     values ($1, $2, '2027-01-01', '2027-12-31', 'Smith Firm', 1, 5000, 3, 1, $3)`,
    [FILER, WA_ID, JSON.stringify([{ orgId: orgA, name: `Acme Growers Association ${t}`, amount: 5000 }])],
  );

  // Testimony: orgA signed in pro twice, orgC con once (organizations only; rule 11).
  const session = await root.query<{ id: string }>("select session_id as id from core.bills where id = $1", [bill1]);
  const hearing = await root.query<{ id: string }>(
    `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
     values ($1, $2, $3, 'committee', '2027-02-03 10:00-08', 'held', $4, '\\x01') returning id`,
    [j, session.rows[0]!.id, core.lower, `k943-${t}-h`],
  );
  const item = await root.query<{ id: string }>(
    `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing') returning id`,
    [hearing.rows[0]!.id, bill1],
  );
  await root.query(
    `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, source_key) values
     ($1, $2, $3, 'pro', 'testify', $5), ($1, $2, $3, 'pro', 'position_only', $6), ($1, $2, $4, 'con', 'testify', $7)`,
    [item.rows[0]!.id, bill1, orgA, orgC, `k943-${t}-1`, `k943-${t}-2`, `k943-${t}-3`],
  );

  // Rules: a code, a section citing a statute, an agency, and a rulemaking whose filing amends the
  // section, rests on the statute, and follows from bill1.
  const st = await root.query<{ id: string }>(
    `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
     values ($1, '15.04.010', 'section', '15.04.010', 'Agricultural standards', 'https://example.gov/s', 'https://example.gov/s') returning id`,
    [j],
  );
  statute = st.rows[0]!.id;
  await root.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
     values ($1, $2, 'Test Administrative Code', 'WAC', 'wa-wac', 'America/Los_Angeles', 'https://example.gov/wac')`,
    [code, j],
  );
  const sec = await root.query<{ id: string }>(
    `insert into core.rule_nodes (code, cite, level, parent_cite, sort_key, heading, source_url, official_url)
     values ($1, $2, 'section', 'WAC 16-104', '016-104-150', 'Shell eggs, grades.', 'https://example.gov/w', 'https://example.gov/w') returning id`,
    [code, sectionCite],
  );
  section = sec.rows[0]!.id;
  await root.query(
    `insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind) values ($1, $2, $3, '15.04.010', 'authority')`,
    [code, sectionCite, j],
  );
  const ag = await root.query<{ id: string }>(
    `insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, 'Agriculture, Department of', $2) returning id`,
    [j, `department of agriculture k${t}`],
  );
  agencyWa = ag.rows[0]!.id;
  const agUs = await root.query<{ id: string }>(
    `insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, $2, $3) returning id`,
    [US_ID, `Environmental Protection Agency K${t}`, `environmental protection agency k${t}`],
  );
  agencyUs = agUs.rows[0]!.id;
  const rm = await root.query<{ id: string }>(
    `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on, first_filed_on)
     values ($1, $2, $3, 'Shell egg grades', 'proposed', '2027-04-01', '2027-04-01') returning id`,
    [j, `27-07-${t.slice(0, 3)}`, agencyWa],
  );
  rulemaking = rm.rows[0]!.id;
  const f = await root.query<{ id: string }>(
    `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id, title,
       filed_on, source_url, source_key, content_hash)
     values ($1, $2, 'proposed', 'PROPOSED RULES', $3, $4, 'Shell egg grades', '2027-04-01', 'https://example.gov/wsr', $5, '\\x01') returning id`,
    [j, `27-07-${t.slice(0, 3)}`, agencyWa, rulemaking, `wa-wsr:k943-${t}`],
  );
  filing = f.rows[0]!.id;
  await root.query(
    `insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, $2, $3, 'amends')`,
    [filing, code, sectionCite],
  );
  await root.query(
    `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind, statute_node_id) values ($1, $2, '15.04.010', 'authority', $3)`,
    [filing, j, statute],
  );
  await root.query(
    `insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'HB 1 (chapter 3, Laws of 2027)', 'session_law')`,
    [filing, bill1],
  );
});

afterAll(async () => {
  if (root) {
    const j = core.jurisdictionId;
    const orgs = [orgA, orgC, ...extraOrgs];
    await root.query("delete from core.rule_filings where id = $1", [filing]);
    await root.query("delete from core.rulemakings where id = $1", [rulemaking]);
    await root.query("delete from core.agencies where id = any($1::uuid[])", [[agencyWa, agencyUs]]);
    await root.query("delete from core.rule_statute_refs where code = $1", [code]);
    await root.query("delete from core.rule_nodes where code = $1", [code]);
    await root.query("delete from core.rule_codes where code = $1", [code]);
    await root.query("delete from core.statute_nodes where jurisdiction_id = $1", [j]);
    await root.query("delete from core.testimony where bill_id = $1", [bill1]);
    await root.query("delete from core.hearing_items where bill_id = $1", [bill1]);
    await root.query("delete from core.hearings where jurisdiction_id = $1", [j]);
    await root.query("delete from core.lobby_bill_summaries where bill_id = any($1::uuid[])", [[bill1, bill2]]);
    await root.query("delete from core.lobby_org_bills where org_id = any($1::uuid[])", [orgs]);
    await root.query("delete from core.lobby_org_periods where org_id = any($1::uuid[])", [orgs]);
    await root.query("delete from core.lobby_org_summaries where org_id = any($1::uuid[])", [orgs]);
    await root.query("delete from core.lobby_filer_summaries where filer_key = $1", [FILER]);
    await root.query("delete from core.lobby_filer_periods where filer_key = $1", [FILER]);
    await root.query("delete from core.orgs where id = any($1::uuid[])", [orgs]);
    if (createdUs) await root.query("delete from core.jurisdictions where id = $1", [US_ID]);
    await root.end();
  }
  if (web) await web.end();
  await cleanup(t);
});

describe("K-943 new kinds as a center", () => {
  it("knows the new kinds and refuses an unknown one", () => {
    for (const kind of ["organization", "lobbyist", "rule", "agency"]) expect(isEntityKind(kind)).toBe(true);
    expect(isEntityKind("widget")).toBe(false);
    expect(isEntityKind("Organization")).toBe(false);
  });

  it("centers an organization on its bills, testimony, lobbyists, and lobbied agencies", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "organization", orgA));
    expect(g!.center.key).toBe(`organization:${orgA}`);
    expect(g!.center.href).toBe(`/lobbying/orgs/${orgA}`);
    expect(edgeTo(g, `bill:${bill1}`, "lobbied")).not.toBeNull();
    expect(edgeTo(g, `bill:${bill1}`, "testified")).not.toBeNull();
    expect(edgeTo(g, `lobbyist:${FILER}`, "lobbyist_for")).not.toBeNull();
    expect(edgeTo(g, `agency:${agencyUs}`, "agency_lobbied")).not.toBeNull();
  });

  it("centers a lobbyist or firm on its clients and the bills it named", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "lobbyist", FILER));
    expect(g!.center.href).toBe(`/lobbying/lobbyists/${FILER}`);
    expect(g!.center.sublabel).toContain("Washington lobbyist or firm");
    const bill = edgeTo(g, `bill:${bill1}`, "lobbyist_bill");
    expect(bill!.proof).toEqual({ label: expect.stringContaining("Smith Firm"), href: "https://pdc.example/report/3" });
    expect(edgeTo(g, `organization:${orgA}`, "lobbyist_for")).not.toBeNull();
  });

  it("centers a rulemaking on its agency, statute, bill, and code section", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "rule", rulemaking));
    expect(g!.center.ruleType).toBe("rulemaking");
    expect(g!.center.href).toBe(`/rules/filings/${filing}`);
    for (const [key, kind] of [
      [`agency:${agencyWa}`, "agency_rule"],
      [`statute:${statute}`, "rule_statute"],
      [`bill:${bill1}`, "rule_bill"],
      [`rule:${section}`, "rule_section"],
    ] as const) {
      const edge = edgeTo(g, key, kind);
      expect(edge, kind).not.toBeNull();
      expect(edge!.proof!.href).toBe(`/rules/filings/${filing}`);
    }
    // A filing id opens the same rulemaking.
    const byFiling = await inTx(() => loadConnectionsGraph(web, "rule", filing));
    expect(byFiling!.center.key).toBe(`rule:${rulemaking}`);
  });

  it("centers a code section on the rulemaking that amends it and the statute it rests on", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "rule", section));
    expect(g!.center.ruleType).toBe("section");
    expect(g!.center.label).toBe(sectionCite);
    expect(g!.center.href).toBe(`/rules/${core.abbr}/WAC-16-104-150`);
    expect(edgeTo(g, `rule:${rulemaking}`, "rule_section")).not.toBeNull();
    const law = edgeTo(g, `statute:${statute}`, "section_statute");
    expect(law!.proof!.href).toBe(`/rules/${core.abbr}/WAC-16-104-150`);
  });

  it("centers an agency on its rulemakings, and a federal agency on the organizations that lobbied it", async () => {
    const wa = await inTx(() => loadConnectionsGraph(web, "agency", agencyWa));
    expect(wa!.center.label).toBe("Department of Agriculture");
    expect(wa!.center.href).toBe(`/rules/agencies/${agencyWa}`);
    expect(edgeTo(wa, `rule:${rulemaking}`, "agency_rule")).not.toBeNull();

    const us = await inTx(() => loadConnectionsGraph(web, "agency", agencyUs));
    const lobbied = edgeTo(us, `organization:${orgA}`, "agency_lobbied");
    expect(lobbied!.label).toBe("Named in 4 federal lobbying reports");
    expect(lobbied!.proof!.href).toBe(`/lobbying/orgs/${orgA}`);
  });

  it("adds rules to a statute's map", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "statute", statute));
    expect(edgeTo(g, `rule:${rulemaking}`, "rule_statute")).not.toBeNull();
    expect(edgeTo(g, `rule:${section}`, "section_statute")).not.toBeNull();
  });

  it("answers null for a record that does not exist", async () => {
    expect(await inTx(() => loadConnectionsGraph(web, "organization", "00000000-0000-7000-8000-000000000000"))).toBeNull();
    expect(await inTx(() => loadConnectionsGraph(web, "lobbyist", "nobody"))).toBeNull();
    expect(await inTx(() => loadConnectionsGraph(web, "rule", "not-a-uuid"))).toBeNull();
  });
});

describe("K-943 a bill's lobbying, testimony, and rules", () => {
  it("names each edge's proof and links to it", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bill1));
    const lobbied = edgeTo(g, `organization:${orgA}`, "lobbied");
    expect(lobbied!.label).toBe("Lobbied: 3 filings, latest 2027");
    expect(lobbied!.proof).toEqual({ label: "Smith Firm report, 2027", href: "https://pdc.example/report/3" });

    const pro = edgeTo(g, `organization:${orgA}`, "testified");
    expect(pro!.position).toBe("pro");
    expect(pro!.counts).toEqual({ pro: 2, con: 0, other: 0 });
    expect(pro!.label).toBe("Signed in: 2 people supported it");
    expect(pro!.proof!.href).toMatch(/#hearings$/);
    const con = edgeTo(g, `organization:${orgC}`, "testified");
    expect(con!.position).toBe("con");

    expect(edgeTo(g, `lobbyist:${FILER}`, "lobbyist_bill")).not.toBeNull();
    const rule = edgeTo(g, `rule:${rulemaking}`, "rule_bill");
    expect(rule!.label).toContain("HB 1 (chapter 3, Laws of 2027)");
    expect(rule!.proof!.href).toBe(`/rules/filings/${filing}`);
  });

  it("ranks lobbying organizations by filings and caps them with an exact count of the rest", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bill1));
    const lobbied = g!.edges.filter((e) => e.kind === "lobbied");
    expect(lobbied).toHaveLength(8);
    // The organization with the most filings ranks first.
    expect(lobbied[0]!.to).toBe(`organization:${orgA}`);
    const more = g!.more!.find((m) => m.edge === "lobbied");
    expect(more).toEqual(expect.objectContaining({ kind: "organization", shown: 8, total: 12 }));
    // No single new kind may take more than its quota of the map.
    expect(g!.nodes.filter((n) => n.kind === "organization").length).toBeLessThanOrEqual(8 + 6);
  });

  it("answers the bill page's panel with only the lobbying, testimony, and rules groups", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bill1, "state", { lobbyRulesOnly: true }));
    const kinds = new Set(g!.edges.map((e) => e.kind));
    expect([...kinds].sort()).toEqual(["lobbied", "lobbyist_bill", "rule_bill", "testified"]);
    expect(g!.scopeAvailable).toBe(false);
  });

  it("lists the lobbying and rules sources with their read times", async () => {
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bill1));
    const adapters = (g!.sources ?? []).map((s) => s.adapter);
    expect(adapters).toContain("wa-wsr");
  });
});

describe("K-943 path finder", () => {
  it("finds a direct link from a bill to an organization outside the bill's top eight", async () => {
    // An organization the busy bill's map leaves out (uuid v7 order within one millisecond is not
    // creation order, so it is found, not assumed).
    const g = await inTx(() => loadConnectionsGraph(web, "bill", bill1));
    const low = extraOrgs.find((id) => !g!.nodes.some((n) => n.key === `organization:${id}`))!;
    expect(low).toBeDefined();
    const path = await inTx(() =>
      findConnectionPath(web, { kind: "bill", id: bill1 }, { kind: "organization", id: low }),
    );
    expect(path!.found).toBe(true);
    expect(path!.steps).toHaveLength(2);
    expect(path!.steps[1]!.via!.kind).toBe("lobbied");
  });

  it("finds a two-hop path from a bill to an agency through a rulemaking", async () => {
    const path = await inTx(() =>
      findConnectionPath(web, { kind: "bill", id: bill1 }, { kind: "agency", id: agencyWa }),
    );
    expect(path!.found).toBe(true);
    expect(path!.steps.map((s) => s.node.kind)).toEqual(["bill", "rule", "agency"]);
  });

  it("reports no path between unrelated records without failing", async () => {
    const path = await inTx(() =>
      findConnectionPath(web, { kind: "bill", id: bill2 }, { kind: "lobbyist", id: FILER }),
    );
    expect(path!.found).toBe(false);
  });
});

describe("K-943 empty tables", () => {
  it("says plainly when a new kind's tables hold nothing yet", async () => {
    // A client that finds the agency and nothing else: every table it is asked about is empty.
    const fake = {
      query: async (sql: string) => {
        if (/from core\.agencies a/.test(sql) && /where a\.id = \$1/.test(sql)) {
          return { rows: [{ id: agencyWa, name: "Agriculture, Department of", jurisdictionId: core.jurisdictionId, stateName: "Test", parent: null, normalizedName: "x" }] };
        }
        if (/select exists \(select 1 from core\./.test(sql)) return { rows: [{ ok: false }] };
        return { rows: [] };
      },
    } as unknown as ClientBase;
    const g = await loadConnectionsGraph(fake, "agency", agencyWa);
    expect(g!.edges).toHaveLength(0);
    expect(g!.notes).toContain("No rule filings are stored yet, so this agency's rulemakings cannot show.");
  });
});
