// K-1098: one small legislature for the path box: a bill, a floor roll call, and three legislators:
// one stored with a seat and its party, one known only from their casts, and one with no party on
// record anywhere.
import type { Client } from "pg";

export type PathSeed = { jurisdiction: string; bill: string; stored: string; castOnly: string; noParty: string };

export async function seedPath(c: Client, t: string): Promise<PathSeed> {
  const one = async (sql: string, params: unknown[]) => (await c.query<{ id: string }>(sql, params)).rows[0]!.id;
  const jurisdiction = `ocd-jurisdiction/test:k1098-${t}/government`;
  const chamber = `k1098-${t}-lower`;
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', $2, $3, 'America/Los_Angeles', 'Testland Legislature')`,
    [jurisdiction, `Pathland ${t}`, `q${t.slice(-5)}`],
  );
  await c.query("insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values ($1, $2, 'lower', 'House', 'Representative')", [chamber, jurisdiction]);
  const session = await one(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13') returning id`,
    [jurisdiction],
  );
  const bill = await one(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, 'HF', 1031, 'IA HF 1031', 'Concerning a test of the path box', 'passed_origin', '2026-01-12', '2026-03-03', '\\x00', now()) returning id`,
    [jurisdiction, session, chamber],
  );
  const person = (name: string) => one("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`${name} ${t}`]);
  const [stored, castOnly, noParty] = [await person("Stored Member"), await person("Cast Member"), await person("Unrecorded Member")];
  await c.query("insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-13')", [stored, chamber]);
  const vote = await one(
    `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
     values ($1, $2, $3, '2026-03-03', 'Third reading, final passage', 'passage', 'majority_elected', 'roll_call', 'pass', '{"aye": 3, "nay": 0}', true, $4) returning id`,
    [session, chamber, bill, `k1098-${t}`],
  );
  await c.query(
    `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
     values ($1, $2, 'Stored', 'aye', 'Democratic'), ($1, $3, 'Cast', 'aye', 'Republican'), ($1, $4, 'Unrecorded', 'aye', null)`,
    [vote, stored, castOnly, noParty],
  );
  // A sponsorship beside the vote: two links, so two record lines under one stop.
  await c.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Stored', 'primary', 1)", [bill, stored]);
  return { jurisdiction, bill, stored, castOnly, noParty };
}

export const CAPITAL_ORGS = ["APPLE INC.", "THE COLORADO ASSOCIATION OF HEALTH UNDERWRITERS AND HOSPITALS, INC."];
export const MIXED_ORG = "McKinsey & Company eHealth";
export const CAPITAL_FIRM = "SUMMIT HEALTH PARTNERS, INC.";

/** Lobbying on the seeded bill, named as a source prints it: the stored row the panel and map read. */
export async function seedNames(c: Client, seed: PathSeed, t: string): Promise<string[]> {
  const orgs: { orgId: string; name: string }[] = [];
  for (const [i, name] of [...CAPITAL_ORGS, MIXED_ORG].entries()) {
    const { rows } = await c.query<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [name, `k1098 names ${t} ${i}`]);
    orgs.push({ orgId: rows[0]!.id, name });
  }
  const top = orgs.map((o, i) => ({ ...o, filings: 9 - i, last: "2026-01-01", start: "2026-01-01", filer: CAPITAL_FIRM, url: "https://example.org/report", positions: [] }));
  const firms = [{ key: `co-${t.replace(/\D/g, "").slice(-6) || "1"}`, name: CAPITAL_FIRM, reports: 4, start: "2026-01-01", url: "https://example.org/report" }];
  await c.query(
    `insert into core.lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists, top_orgs, top_firms)
     values ($1, $2, $3, 1, 0, $4, $5)`,
    [seed.bill, seed.jurisdiction, orgs.length, JSON.stringify(top), JSON.stringify(firms)],
  );
  for (const o of top) {
    await c.query(
      `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
       values ($1, $2, $3, '2026-01-01', '2026-01-01', '2026-12-31', 1, $4, $5)`,
      [o.orgId, seed.bill, seed.jurisdiction, o.filings, JSON.stringify([{ start: "2026-01-01", end: "2026-12-31", filer: CAPITAL_FIRM, key: firms[0]!.key, url: o.url }])],
    );
  }
  return orgs.map((o) => o.orgId);
}
