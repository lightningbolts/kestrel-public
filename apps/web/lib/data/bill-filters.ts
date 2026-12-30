// What the public bill list's filter menus offer for one legislature (K-31, K-49). The page reads this
// through sharedRead keyed by a checked abbreviation, and only values found here may enter the
// list's cache key (lib/bill-filters.ts).
import { legislatureName } from "@/lib/congress";
import type { ClientBase } from "pg";
import { chamberShortName } from "@/lib/chambers";
import { partySuffix } from "@/lib/party";
import { soleChamber } from "@/lib/stages";
import { currentSession, uncountedJurisdiction, type Jurisdiction } from "@/lib/data/public";
import { sitting } from "@/lib/data/roles";

/** How many subjects the subject menu offers: the most used in the current session. */
export const SUBJECT_MENU_SIZE = 60;

export type FilterMenus = {
  /** The legislature's lower and upper chambers, by kind. Empty for a one-chamber legislature. */
  chambers: { kind: "lower" | "upper"; name: string }[];
  /** The name of a one-chamber legislature's chamber ("Legislature", "Council"), else null (K-344). */
  sole?: string | null;
  sessionName: string | null;
  /** The legislature's sessions that have bills, newest first. */
  sessions: { identifier: string; name: string; bills: number }[];
  /**
   * For a term and its years (decision 0401): each session's parent or children that have bills,
   * listed with it by the session filter. A year whose bills all moved to its term is a key here,
   * so its filter still lists them. Most legislatures have none.
   */
  sessionFamilies: Record<string, string[]>;
  /** The bill types (classifications) its bills carry. */
  billTypes: string[];
  subjects: { name: string; bills: number }[];
  /** Current members who sponsor at least one bill here: prime sponsor of `bills`, cosponsor of `cosponsored`. */
  sponsors: {
    id: string;
    name: string;
    suffix: string;
    bills: number;
    cosponsored: number;
  }[];
};

/** The bill types that bills carry anywhere, for the type menu with no legislature chosen. */
export async function billTypesWithBills(client: ClientBase): Promise<string[]> {
  // Kept ahead of time by the dashboards job (decision 0148). A legislature with no stored count
  // yet adds its own bills' types, read live, so they still show (decision 0390).
  const { rows } = await client.query<{ t: string }>(
    `select t from ml.bill_counts c cross join lateral unnest(c.bill_types) t
     union
     select t from core.bills b cross join lateral unnest(b.classification) t
      where b.jurisdiction_id = any(${uncountedJurisdiction("true")}) and b.removed_at is null
     order by 1`,
  );
  return rows.map((r) => r.t);
}

/** "Washington", or "Congress" for the federal legislature. */
export function legislatureLabel(j: Pick<Jurisdiction, "abbr" | "name">): string {
  return legislatureName(j, j.name);
}

/** A chamber's short name for a filter: "House" for "House of Representatives" (lib/chambers.ts). */
export function chamberLabel(name: string): string {
  return chamberShortName(name);
}

export async function filterMenus(client: ClientBase, j: Jurisdiction): Promise<FilterMenus> {
  const legislative = (
    await client.query<{ kind: "lower" | "upper" | "unicameral"; name: string }>(
      `select kind, name from core.chambers where jurisdiction_id = $1 and kind <> 'joint'
        order by kind = 'upper'`,
      [j.id],
    )
  ).rows;
  const chambers = legislative
    .filter((c): c is { kind: "lower" | "upper"; name: string } => c.kind === "lower" || c.kind === "upper")
    .map((c) => ({ kind: c.kind, name: chamberLabel(c.name) }));
  const session = await currentSession(client, j.id);
  // The subject and sponsor counts are kept ahead of time by the dashboards job (decision 0275),
  // because counting them live reads every bill of the legislature (seconds for a large one).
  // They are read live only before its first count, or while its count is of an older session.
  const stored = (
    await client.query<{ sessionId: string | null; subjects: { name: string; bills: number }[] }>(
      `select session_id as "sessionId", subjects from ml.bill_menus where jurisdiction_id = $1`,
      [j.id],
    )
  ).rows[0];
  const counted = stored !== undefined && stored.sessionId === (session?.id ?? null);
  const subjects = (
    counted
      ? stored.subjects
      : session
        ? (
            await client.query<{ name: string; bills: number }>(
              `select s as name, count(*)::int as bills
                 from core.bills b cross join lateral unnest(b.subjects) s
                where b.session_id in (select id from core.sessions where id = $1 or parent_id = $1)
                  and b.removed_at is null
                group by s order by count(*) desc, s limit $2`,
              [session.id, SUBJECT_MENU_SIZE],
            )
          ).rows
        : []
  ).sort((a, b) => a.name.localeCompare(b.name));
  // Each session's bill count and bill types are kept ahead of time by the dashboards job
  // (decision 0148); they are read live only before its first count of this legislature.
  const sessionOrder = `order by coalesce(s.start_date, case when s.identifier ~ '^[0-9]{4}' then make_date(left(s.identifier, 4)::int, 1, 1) end)
                 desc nulls last, s.identifier desc`;
  const sessionCounts = await client.query<{ identifier: string; name: string; bills: number; types: string[] }>(
    `select s.identifier, s.name, c.bills, c.bill_types as types
       from ml.bill_counts c join core.sessions s on s.id = c.session_id
      where c.jurisdiction_id = $1 and c.bills > 0
      ${sessionOrder}`,
    [j.id],
  );
  const sessions = sessionCounts.rowCount
    ? sessionCounts.rows.map(({ identifier, name, bills }) => ({ identifier, name, bills }))
    : (
        await client.query<{ identifier: string; name: string; bills: number }>(
          `select s.identifier, s.name, count(*)::int as bills
             from core.sessions s join core.bills b on b.session_id = s.id and b.removed_at is null
            where s.jurisdiction_id = $1
            group by s.id
            ${sessionOrder}`,
          [j.id],
        )
      ).rows;
  // A term and its years (decision 0401). Only relatives with bills count, so a biennium whose
  // child sessions hold none (Washington's) keeps the one-session list query.
  const withBills = new Set(sessions.map((s) => s.identifier));
  const sessionFamilies: Record<string, string[]> = {};
  for (const r of (
    await client.query<{ identifier: string; relative: string }>(
      `select s.identifier, r.identifier as relative from core.sessions s
         join core.sessions r on r.jurisdiction_id = s.jurisdiction_id and (r.parent_id = s.id or r.id = s.parent_id)
        where s.jurisdiction_id = $1
        order by s.identifier, r.identifier`,
      [j.id],
    )
  ).rows) {
    if (withBills.has(r.relative)) (sessionFamilies[r.identifier] ??= []).push(r.relative);
  }
  const billTypes = sessionCounts.rowCount
    ? [...new Set(sessionCounts.rows.flatMap((r) => r.types))].sort()
    : (
        await client.query<{ t: string }>(
          `select distinct t from core.bills b cross join lateral unnest(b.classification) t
            where b.jurisdiction_id = $1 and b.removed_at is null`,
          [j.id],
        )
      ).rows.map((r) => r.t);
  // Current members who sponsor at least one bill here, by family name. Their counts come from
  // the stored menus when the legislature has them (any session: sponsorships span every one).
  // A stored count joins once on the person; the live count reads each member's sponsorships.
  const counts = stored
    ? `left join (select x.id, x.bills, x.cosponsored from ml.bill_menus m
                   cross join jsonb_to_recordset(m.sponsors) x(id uuid, bills int, cosponsored int)
                  where m.jurisdiction_id = $1) n on n.id = p.id`
    : `cross join lateral (
          select count(*) filter (where sp.kind = 'primary')::int as bills,
                 count(*) filter (where sp.kind = 'cosponsor')::int as cosponsored
            from core.bill_sponsors sp join core.bills b on b.id = sp.bill_id
           where sp.person_id = p.id and sp.kind in ('primary', 'cosponsor') and sp.removed_on is null
             and b.removed_at is null and b.jurisdiction_id = $1) n`;
  const sponsors = (
    await client.query<{
      id: string;
      name: string;
      party: string;
      district: string | null;
      bills: number;
      cosponsored: number;
    }>(
      `select p.id, p.full_name as name, r.party, d.code as district,
              coalesce(n.bills, 0) as bills, coalesce(n.cosponsored, 0) as cosponsored
         from core.person_roles r
         join core.chambers c on c.id = r.chamber_id and c.jurisdiction_id = $1
         join core.people p on p.id = r.person_id
         left join core.districts d on d.id = r.district_id
        ${counts}
        where ${sitting("r", "$2")}
        order by p.sort_name, p.id`,
      [j.id, j.timezone],
    )
  ).rows;
  const seen = new Set<string>();
  return {
    chambers: chambers.length === 2 ? chambers : [],
    sole: soleChamber(legislative),
    sessionName: session?.name ?? null,
    sessions,
    sessionFamilies,
    billTypes,
    subjects,
    sponsors: sponsors
      .filter((s) => s.bills + s.cosponsored > 0 && !seen.has(s.id) && seen.add(s.id))
      .map((s) => ({
        id: s.id,
        name: s.name,
        suffix: partySuffix(s.party, s.district),
        bills: s.bills,
        cosponsored: s.cosponsored,
      })),
  };
}

/** The name and party suffix of a sponsor named in the address, or null when no person has the id. */
export async function sponsorName(client: ClientBase, personId: string): Promise<string | null> {
  const { rows } = await client.query<{
    name: string;
    party: string | null;
    district: string | null;
  }>(
    `select p.full_name as name, r.party, d.code as district
       from core.people p
       left join lateral (select party, district_id from core.person_roles
                           where person_id = p.id order by end_date is null desc, start_date desc limit 1) r on true
       left join core.districts d on d.id = r.district_id
      where p.id = $1`,
    [personId],
  );
  const r = rows[0];
  if (!r) return null;
  const suffix = partySuffix(r.party, r.district);
  return suffix ? `${r.name} (${suffix})` : r.name;
}

/** The names of sponsors named in the address, in the order of `personIds`; null for an unknown id. */
export async function sponsorNames(client: ClientBase, personIds: readonly string[]): Promise<(string | null)[]> {
  const out: (string | null)[] = [];
  // At most MAX_FILTER_VALUES ids, each one indexed lookup.
  for (const id of personIds) out.push(await sponsorName(client, id));
  return out;
}

/** The subjects of several legislatures' menus as one menu: each subject once, its bills summed, A to Z. */
export function mergeSubjects(menus: readonly Pick<FilterMenus, "subjects">[]): { name: string; bills: number }[] {
  const bills = new Map<string, number>();
  for (const m of menus) for (const s of m.subjects) bills.set(s.name, (bills.get(s.name) ?? 0) + s.bills);
  return [...bills].map(([name, n]) => ({ name, bills: n })).sort((a, b) => a.name.localeCompare(b.name));
}
