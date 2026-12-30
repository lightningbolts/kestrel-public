// The K-958 browser test's own small legislature: one busy legislator, one busy bill, and one record
// of every other kind, with votes, lobbying, sign-ins, laws, and rules. Written to the dashboards'
// scratch database, which the run drops, in a legislature no other test reads.
import type { Client } from "pg";

const J = "ocd-jurisdiction/test:k958/government";
const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";

const NAMES = [
  "Dana Whitfield", "Marcus Oyelaran", "Priya Raman", "Helen Castellanos", "Tomas Lindqvist", "Grace Nakamura",
  "Owen Fitzgerald", "Ruth Abernathy", "Samir Haddad", "Lucia Montenegro", "Peter Vandenberg", "Naomi Okonkwo",
  "Walter Prescott", "Joan Kirkpatrick", "Dale Hutchinson", "Rebecca Stanfield", "Curtis McAllister", "Linda Bergstrom",
  "Howard Pennington", "Theresa Galloway", "Vernon Whitaker", "Shirley Donovan", "Russell Thornton", "Carol Eastwood",
];
const TITLES = [
  "Concerning residential tenant protections and rent notices", "Concerning clean energy siting", "Concerning school construction levies",
  "Concerning wildfire preparedness on private land", "Concerning water right permits", "Concerning apprenticeship utilization",
  "Concerning behavioral health crisis response", "Concerning licensing of child care providers", "Concerning ferry workforce development",
  "Concerning salmon habitat restoration", "Concerning broadband in rural counties", "Concerning property tax relief for seniors",
];
const ORGS = [
  "Rental Housing Association", "Tenants Union", "Association of Realtors", "Low Income Housing Alliance", "Building Industry Association",
  "State Labor Council", "Association of Counties", "Farm Bureau", "Environmental Council", "Conservation Action", "Public Utility Districts Association",
  "League of Women Voters",
];

const FIRMS = ["Harbor Strategies", "Cedar and Main", "Northline Public Affairs"];

export type Seeded = Record<"person" | "bill" | "organization" | "lobbyist" | "rulemaking" | "section" | "agency" | "statute" | "committee" | "silent", string>;

export async function seedVotesMap(c: Client): Promise<Seeded> {
  const one = async (sql: string, params: unknown[]) => (await c.query<{ id: string }>(sql, params)).rows[0]!.id;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'city', 'Cascadia', 'zk', 'America/Los_Angeles', 'Cascadia Legislature')`,
    [J],
  );
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'federal', 'United States', 'us', 'America/New_York', 'Congress') on conflict (id) do nothing`,
    [US],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
      ('k958-lower', $1, 'lower', 'House of Representatives', 'Representative', 98), ('k958-upper', $1, 'upper', 'Senate', 'Senator', 49)`,
    [J],
  );
  const session = await one(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
    [J],
  );
  const bills: string[] = [];
  const versions: string[] = [];
  for (let i = 0; i < TITLES.length; i++) {
    bills.push(await one(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, 'k958-lower', 'HB', $3, 'HB ' || $3::int, $4, 'passed_origin', '2026-01-12', '2026-03-03', '\\x00', now()) returning id`,
      [J, session, 1200 + i * 37, TITLES[i]],
    ));
    versions.push(await one(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url) values ($1, 'v1', 'Original', 1, 'https://example.gov/1.pdf') returning id`,
      [bills[i]],
    ));
  }
  const bill = bills[0]!;
  const people: string[] = [];
  const district = async (n: number) => one(
    `insert into core.districts (chamber_id, plan_year, valid_from, code, name, geom, centroid)
     values ('k958-lower', 2022, '2022-01-01', $1, 'District ' || $1, 'SRID=4326;MULTIPOLYGON(((-120 47,-119 47,-119 48,-120 47)))', 'SRID=4326;POINT(-119.5 47.5)') returning id`,
    [String(n)],
  );
  for (let i = 0; i < NAMES.length; i++) {
    const [given, family] = NAMES[i]!.split(" ") as [string, string];
    people.push(await one("insert into core.people (full_name, sort_name) values ($1, $2) returning id", [NAMES[i], `${family}, ${given}`]));
    await c.query(
      "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date) values ($1, 'k958-lower', $2, $3, '2025-01-13')",
      [people[i], await district(i + 1), i < 12 ? "Democratic" : "Republican"],
    );
  }
  const silent = await one("insert into core.people (full_name, sort_name) values ('Edith Marlowe', 'Marlowe, Edith') returning id", []);
  await c.query("insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, 'k958-upper', 'Democratic', '2025-01-13')", [silent]);
  const me = people[0]!;

  // Votes: every bill has a floor vote; five Democrats and five Republicans break on the first bill's.
  const votes: string[] = [];
  for (let i = 0; i < bills.length; i++) {
    const v = await one(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
       values ($1, 'k958-lower', $2, $3, 'Third reading, final passage', 'passage', 'majority_elected', 'roll_call', 'pass', '{"aye": 12, "nay": 12}', true, 'k958-' || $4::int) returning id`,
      [session, bills[i], `2026-03-${String(3 + i).padStart(2, "0")}`, i],
    );
    votes.push(v);
    const breaks = (m: number) => (i === 0 ? m % 12 < 5 : m === 0 && i < 10);
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
       select $1, * from unnest($2::uuid[], $3::text[], $4::text[], $5::text[], $6::text[])`,
      [v, people, NAMES, people.map((_, m) => ((m < 12) !== breaks(m) ? "aye" : "nay")), people.map((_, m) => (m < 12 ? "Democratic" : "Republican")), people.map((_, m) => String(m + 1))],
    );
  }
  // One name on the first bill's vote is linked to no legislator, and it broke with its party too.
  await c.query("insert into core.vote_casts (vote_id, name_raw, position, party_at_vote) values ($1, 'Quill', 'nay', 'Democratic')", [votes[0]]);
  await c.query(
    `insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on, aye, nay, not_voting, broke, computed_at)
     values ($1, $2, $3, 240, '2026-03-14', 180, 50, 10, 21, now())`,
    [me, session, J],
  );
  await c.query(
    `insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id) select $1, $2, v, $3 from unnest($4::uuid[]) v`,
    [me, session, J, votes.slice(0, 10)],
  );
  await c.query(
    `insert into ml.member_newest_breaks (person_id, session_id, voted_on, vote_id, jurisdiction_id)
     select $1, $2, voted_on, id, $3 from core.votes where id = any($4::uuid[])`,
    [me, session, J, votes.slice(2, 10)],
  );
  const pairs: [number, string, number, number][] = [
    [1, "closest", 1, 206], [2, "closest", 2, 201], [3, "closest", 3, 198], [4, "closest", 4, 195], [5, "closest", 5, 190],
    [12, "cross_party", 1, 121], [13, "cross_party", 2, 118], [14, "cross_party", 3, 109], [15, "cross_party", 4, 101], [16, "cross_party", 5, 97],
    [21, "furthest", 1, 31], [22, "furthest", 2, 34], [23, "furthest", 3, 40],
  ];
  for (const [other, kind, rank, same] of pairs) {
    await c.query(
      `insert into ml.member_vote_pairs (person_id, other_id, session_id, chamber_id, jurisdiction_id, same, compared, kind, rank)
       values ($1, $2, $3, 'k958-lower', $4, $5, 212, $6, $7)`,
      [me, people[other], session, J, same, kind, rank],
    );
  }

  // Sponsors, committees, similar bills, and a companion.
  const sponsor = (b: string, p: string, kind: string, ordinal: number) =>
    c.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Sponsor', $3, $4)", [b, p, kind, ordinal]);
  for (let i = 1; i < 9; i++) await sponsor(bills[i]!, me, i % 3 ? "cosponsor" : "primary", 1);
  for (let i = 1; i < 9; i++) await sponsor(bills[i]!, people[1 + (i % 3)]!, "cosponsor", 2);
  for (let i = 0; i < 5; i++) await sponsor(bill, people[6 + i * 2]!, i ? "cosponsor" : "primary", i + 1);
  const committee = await one("insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, 'k958-lower', 'Housing, Human Services and Veterans') returning id", [J]);
  for (let i = 0; i < 11; i++) {
    await c.query("insert into core.committee_members (committee_id, person_id, session_id, role) values ($1, $2, $3, $4)", [committee, people[i * 2], session, i === 0 ? "chair" : i === 1 ? "vice_chair" : "member"]);
  }
  for (let i = 1; i < 7; i++) {
    await c.query(
      `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
       values ($1, $2, true, $3, $4, $5, $6, 'k958')`,
      [bill, bills[i], i, 0.93 - i * 0.06, versions[0], versions[i]],
    );
  }
  await c.query("insert into core.bill_relations (bill_id, related_bill_id, kind, source) values ($1, $2, 'companion', 'source')", [bill, bills[7]]);

  // Laws, lobbying, and sign-ins.
  let statute = "";
  for (let i = 0; i < 4; i++) {
    const cite = `ZK 59.18.${200 + i * 30}`;
    const id = await one(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, sort_key, heading, source_url, official_url)
       values ($1, $2, 'section', $2, $3, 'https://example.gov', 'https://example.gov') returning id`,
      [J, cite, ["Notice to increase rent", "Duties of landlord", "Unlawful detainer defined", "Rental agreements"][i]],
    );
    statute ||= id;
    for (const b of i ? [0] : [0, 1, 2, 3, 4, 5, 6, 8]) {
      const section = await one(
        "insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end) values ($1, $2::int, 'Sec. ' || $2::int, 'Text', 0, 4) returning id", [versions[b], i + 1]);
      await c.query("insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id) values ($1, $2, 'amends', $3, $4, $5)", [J, cite, bills[b], versions[b], section]);
    }
  }
  const orgs: string[] = [];
  for (const name of ORGS) orgs.push(await one("insert into core.orgs (name, normalized_name) values ($1, lower($1)) returning id", [`Cascadia ${name}`]));
  const reports = (n: number, i: number) => JSON.stringify(Array.from({ length: n }, (_, k) => ({ start: `2026-0${9 - (k % 8)}-01`, filer: FIRMS[i % 3], key: `pdc-k958-${i % 3}`, url: `https://example.gov/${i}-${k}` })));
  for (let i = 0; i < orgs.length; i++) {
    for (const b of i ? [0] : [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]) {
      await c.query(
        `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
         values ($1, $2, $3, '2026-01-01', '2026-01-01', '2026-12-31', 1, $4, $5)`,
        [orgs[i], bills[b], WA, 14 - i, reports(3, i)],
      );
    }
  }
  await c.query(
    `insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend, basis, reports, filers, bills, filer_list)
     values ($1, $2, '2026-01-01', '2026-12-31', $3, 182000, 'pdc-l2', 24, 3, 10, $4)`,
    [orgs[0], WA, ORGS[0], JSON.stringify(FIRMS.map((name, i) => ({ key: `pdc-k958-${i}`, name, amount: 90000 - i * 20000 })))],
  );
  const agencyNames = ["Housing and Urban Development, Dept of (HUD)", "Environmental Protection Agency (EPA)", "Treasury, Dept of"];
  await c.query(
    `insert into core.lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period, reports, bill_count, agencies, filings)
     values ($1, $2, $3, '2026-01-01', '2026-01-01', 24, 10, $4, '[]')`,
    [orgs[0], ORGS[0], [WA, US], JSON.stringify(agencyNames.map((name, i) => ({ j: "us", name, reports: 9 - i })))],
  );
  await c.query(
    `insert into core.lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period, last_period, reports, bill_count, bills)
     values ('pdc-k958-0', $1, 'Harbor Strategies', '2026-01-01', '2026-01-01', 30, 8, $2)`,
    [WA, JSON.stringify(bills.slice(0, 8).map((billId, i) => ({ billId, last: "2026-01-01", reports: 9 - i })))],
  );
  await c.query(
    `insert into core.lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end, name, clients, reports, bills, client_list)
     values ('pdc-k958-0', $1, '2026-01-01', '2026-12-31', 'Harbor Strategies', 6, 30, 8, $2)`,
    [WA, JSON.stringify(orgs.slice(0, 6).map((orgId, i) => ({ orgId, name: ORGS[i] })))],
  );
  const hearing = await one(
    `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind, starts_at, status, source_key, content_hash)
     values ($1, $2, 'k958-lower', $3, 'committee', '2026-01-20 13:30-08', 'held', 'k958', '\\x01') returning id`,
    [J, session, committee],
  );
  const item = await one("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing') returning id", [hearing, bill]);
  for (const [i, position] of ([[0, "con"], [1, "pro"], [1, "pro"], [3, "pro"], [4, "con"], [11, "pro"]] as [number, string][]).entries()) {
    await c.query("insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, source_key) values ($1, $2, $3, $4, 'testify', $5)", [item, bill, orgs[position[0]], position[1], `k958-${i}`]);
  }

  // Rules.
  const agency = await one("insert into core.agencies (jurisdiction_id, name, normalized_name) values ($1, 'Commerce, Department of', 'department of commerce k958') returning id", [J]);
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url)
     values ('k958', $1, 'Cascadia Administrative Code', 'CAC', 'wa-wac', 'America/Los_Angeles', 'https://example.gov')`, [J]);
  let section = "";
  for (let i = 0; i < 9; i++) {
    const cite = `CAC 365-200-0${10 + i * 10}`;
    const id = await one(
      `insert into core.rule_nodes (code, cite, level, sort_key, heading, source_url, official_url)
       values ('k958', $1, 'section', $1, $2, 'https://example.gov', 'https://example.gov') returning id`,
      [cite, ["Purpose", "Definitions", "Notice of rent increase", "Relocation assistance", "Records", "Complaints", "Mediation", "Penalties", "Effective dates"][i]],
    );
    section ||= id;
    for (const s of [200, 230]) await c.query("insert into core.rule_statute_refs (code, cite, statute_jurisdiction_id, statute_cite, kind) values ('k958', $1, $2, $3, 'authority')", [cite, J, `ZK 59.18.${s}`]);
  }
  let rulemaking = "";
  for (let r = 0; r < 7; r++) {
    const id = await one(
      `insert into core.rulemakings (jurisdiction_id, key, agency_id, title, stage, stage_on, filing_count) values ($1, $2, $3, $4, 'proposed', '2026-11-04', 1) returning id`,
      [J, `26-14-0${10 + r}`, agency, r ? `Rulemaking on ${TITLES[r]!.replace("Concerning ", "")}` : "Tenant protections: notices of rent increases"]);
    rulemaking ||= id;
    const filing = await one(
      `insert into core.rule_filings (jurisdiction_id, document_number, kind, source_kind, agency_id, rulemaking_id, title, filed_on, published_on, source_url, source_key, content_hash)
       values ($1, $2, 'proposed', 'PROPOSED RULES', $3, $4, 'Tenant protections', '2026-11-04', '2026-11-04', 'https://example.gov', 'wa-wsr:k958-' || $2, '\\x01') returning id`,
      [J, `26-22-0${31 + r}`, agency, id]);
    for (let i = 0; i < (r ? 1 : 9); i++) await c.query("insert into core.rule_filing_sections (filing_id, code, cite, action) values ($1, 'k958', $2, 'amends')", [filing, `CAC 365-200-0${10 + i * 10}`]);
    await c.query(
      `insert into core.rule_filing_statutes (filing_id, jurisdiction_id, cite, kind, statute_node_id)
       select $1, jurisdiction_id, cite, 'authority', id from core.statute_nodes where jurisdiction_id = $2 order by cite limit $3`, [filing, J, r ? 1 : 3]);
    if (!r) await c.query("insert into core.rule_filing_bills (filing_id, bill_id, cited, how) values ($1, $2, 'HB 1200', 'session_law')", [filing, bill]);
  }
  return { person: me, bill, organization: orgs[0]!, lobbyist: "pdc-k958-0", rulemaking, section, agency, statute, committee, silent };
}
