// National overview stats across the kinds of law (Bills, Floor votes, Executive Orders, Hearings,
// Statutes, Rules, Lobbying) for the /law hub page and public/workspace dashboard summaries (K-585).
import type { ClientBase } from "pg";
import { countBills, FLOOR_ORDER, FLOOR_ROLL_CALL_SQL } from "@/lib/data/public";

export type LawHubData = {
  bills: {
    total: number;
    enacted: number;
    jurisdictions: number;
  };
  /** Floor roll calls (K-858): the legislatures that have any, and the newest day voted. */
  votes: {
    legislatures: number;
    latestVotedOn: string | null;
  };
  orders: {
    total: number;
    jurisdictions: number;
    latestSignedOn: string | null;
  };
  hearings: {
    upcoming: number;
    past: number;
    jurisdictions: number;
  };
  /** Agency rules (K-956): the codes loaded and the section counts their loads stored. */
  rules: { codes: number; sections: number };
  /**
   * Lobbying disclosures (K-956): only how many jurisdictions are loaded. Reports are never added
   * across jurisdictions, because each one's reports measure different things (decision 0840).
   */
  lobbying: { jurisdictions: number };
  codes: {
    abbr: string;
    name: string;
    sections: number;
    timeZone: string;
    read: { adapter: string | null; asOf: Date | string | null };
  }[];
  asOf: string;
};

export async function loadLawHub(client: ClientBase): Promise<LawHubData> {
  const [billStats, billTotal, voteStats, orderStats, hearingStats, codeRows, ruleStats, lobbyStats] = await Promise.all([
    // Counted ahead of time by the dashboards job (ml.bill_counts, decisions 0148 and 0616):
    // counting core.bills here took 14 s on production, past the read ceiling (rule 25).
    client.query<{ total: number; enacted: number; jurisdictions: number }>(
      `select coalesce(sum(bills), 0)::int as total,
              coalesce(sum(enacted), 0)::int as enacted,
              (count(distinct jurisdiction_id) filter (where bills > 0))::int as jurisdictions
         from ml.bill_counts`,
    ),
    // The total is the Bills page's own count, which leaves out governor's appointments filed as
    // bills, so the Law hub and /bills print one number (K-615, audit finding #3).
    countBills(client, {}),
    // One probe of the floor roll call index per chamber for its newest roll call (K-858), never a
    // count over core.votes (rule 25).
    client.query<{ legislatures: number; latest: string | null }>(
      `select count(distinct ch.jurisdiction_id)::int as legislatures, to_char(max(x.voted_on), 'YYYY-MM-DD') as latest
         from core.chambers ch
         cross join lateral (
           select v.voted_on from core.votes v
            where v.chamber_id = ch.id and ${FLOOR_ROLL_CALL_SQL}
            order by ${FLOOR_ORDER} limit 1
         ) x`,
    ),
    client.query<{ total: number; jurisdictions: number; latest: string | null }>(
      `select count(*)::int as total,
              count(distinct jurisdiction_id)::int as jurisdictions,
              to_char(max(signed_on), 'YYYY-MM-DD') as latest
         from core.executive_orders`,
    ),
    client.query<{ upcoming: number; past: number; jurisdictions: number }>(
      `select count(*) filter (where starts_at >= now() - interval '3 hours')::int as upcoming,
              count(*) filter (where starts_at < now() - interval '3 hours')::int as past,
              count(distinct jurisdiction_id)::int as jurisdictions
         from core.hearings
        where removed_at is null`,
    ),
    // Every code the loader has written, with the section count it stored at the end of its last
    // load (K-652). One read of a tiny table: no counting on page open (rule 25). A code with no
    // sections has nothing to show yet, so it is not listed.
    client.query<{
      abbr: string;
      name: string;
      sections: number;
      source: string;
      timeZone: string;
      loadedAt: Date | null;
    }>(
      `select abbr, name, section_count::int as sections, source,
              time_zone as "timeZone", loaded_at as "loadedAt"
         from core.statute_codes
        where section_count > 0
        order by name`,
    ),
    // Both read a small summary table the loaders fill, never the filings themselves (rule 25).
    client.query<{ codes: number; sections: number }>(
      `select count(*)::int as codes, coalesce(sum(section_count), 0)::int as sections
         from core.rule_codes where section_count > 0`,
    ),
    client.query<{ jurisdictions: number }>(
      `select count(distinct jurisdiction_id)::int as jurisdictions from core.lobby_jurisdiction_periods`,
    ),
  ]);

  const b = billStats.rows[0] ?? { total: 0, enacted: 0, jurisdictions: 0 };
  const v = voteStats.rows[0] ?? { legislatures: 0, latest: null };
  const o = orderStats.rows[0] ?? { total: 0, jurisdictions: 0, latest: null };
  const h = hearingStats.rows[0] ?? { upcoming: 0, past: 0, jurisdictions: 0 };

  return {
    bills: { ...b, total: billTotal },
    votes: { legislatures: v.legislatures, latestVotedOn: v.latest },
    orders: { total: o.total, jurisdictions: o.jurisdictions, latestSignedOn: o.latest },
    hearings: h,
    rules: ruleStats.rows[0] ?? { codes: 0, sections: 0 },
    lobbying: lobbyStats.rows[0] ?? { jurisdictions: 0 },
    codes: codeRows.rows.map((row) => ({
      abbr: row.abbr,
      name: row.name,
      sections: row.sections,
      timeZone: row.timeZone,
      read: { adapter: row.source, asOf: row.loadedAt },
    })),
    asOf: new Date().toISOString(),
  };
}

/** A code whose load is stopped partway: listed as incomplete, with the official copy to read instead. */
export type IncompleteCode = { abbr: string; name: string; official: string };
export const INCOMPLETE_CODES: readonly IncompleteCode[] = [
  // Paused 2026-12-23 at 6,691 of 25,158 sections (K-1024).
  { abbr: "az", name: "Arizona Revised Statutes", official: "https://www.azleg.gov/arstitle/" },
];

/** The loaded codes and the incomplete ones, by name. A code leaves the incomplete list once it is loaded. */
export function listedCodes<T extends { abbr: string; name: string }>(loaded: readonly T[]): (T | IncompleteCode)[] {
  const have = new Set(loaded.map((c) => c.abbr));
  return [...loaded, ...INCOMPLETE_CODES.filter((c) => !have.has(c.abbr))].sort((a, b) => a.name.localeCompare(b.name));
}
