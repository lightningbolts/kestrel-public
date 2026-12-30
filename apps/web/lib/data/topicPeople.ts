// Who is behind a topic's bills (K-1072, decision 0936): the first sponsor's party in each
// legislature, the legislators who sponsor the most, the organizations that lobbied on the most, and
// the testimony on each bill. It matches bills with the same words as the counts above it
// (topicCompare.ts), so the totals agree. Read only, over public data, every value a bound parameter.
import type { ClientBase } from "pg";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { billSearchMatch } from "@/lib/data/topicCompare";
import { nameCase } from "@/lib/nameCase";

export const TOP_PEOPLE = 10;
export const TOP_ORGS = 10;
export const TOP_TESTIMONY = 8;

export type PartyRow = { abbr: string; name: string; dem: number; rep: number; other: number; unknown: number; demLaw: number; repLaw: number; law: number };
export type TopicSponsor = { id: string; name: string; party: string | null; abbr: string; bills: number };
export type TopicOrg = { id: string; name: string; bills: number; places: string[] };
export type TopicTestimony = {
  billId: string; identifier: string; title: string; abbr: string; path: string;
  pro: number; con: number; other: number;
};
export type TopicSponsors = { parties: PartyRow[]; sponsors: TopicSponsor[]; /** When a kept answer was read (K-1093). */ readAt?: string };

/** This transaction's ceiling, and how many pages Postgres may ask for at once. */
const quicken = (client: ClientBase, seconds = 12) =>
  client.query(`set local statement_timeout = '${seconds}s'; set local effective_io_concurrency = 64`);
/**
 * The sponsors of the broadest topic ("health", 45,000 bills) take a little over 12 seconds. Ended
 * there, nothing was kept and every visit tried again; let finish, it is read once and kept for a
 * day (K-1100, decision 0949).
 */
const SPONSOR_SECONDS = 25;
/** The search is the one the counts make, so it has their 18 seconds (topicCompare.ts, K-1101). */
const SEARCH_SECONDS = 18;

/** The matching bills, one entry of each list for each bill. */
export type MatchedBills = { ids: string[]; places: string[]; introduced: (string | null)[]; enacted: boolean[] };

/**
 * The matching bills, with all that the reads below need to know of each. They take them as lists, so
 * Postgres asks for the pages it needs ahead and together (a bitmap scan) instead of waiting for one
 * bill at a time (K-1074), and no part goes back to core.bills for what this read already had in hand
 * (K-1089): on a topic with 11,000 bills that second trip was most of the wait.
 */
export async function matchedIds(client: ClientBase, q: string): Promise<MatchedBills> {
  await quicken(client, SEARCH_SECONDS);
  const { rows } = await client.query<MatchedBills>(
    `select coalesce(array_agg(b.id::text), '{}') as ids,
            coalesce(array_agg(b.jurisdiction_id), '{}') as places,
            coalesce(array_agg(b.introduced_on::text), '{}') as introduced,
            coalesce(array_agg(b.stage = 'enacted'), '{}') as enacted
       from core.bills b
      where b.removed_at is null and ${billSearchMatch(q, "websearch_to_tsquery('english', $1)")}`,
    [q],
  );
  return rows[0]!;
}

/** The first sponsor's party in each legislature, and the legislators who sponsor the most. */
export async function topicSponsors(client: ClientBase, bills: MatchedBills): Promise<TopicSponsors> {
  if (bills.ids.length === 0) return { parties: [], sponsors: [] };
  await quicken(client, SPONSOR_SECONDS);
  const { rows } = await client.query<TopicSponsors>(
    `with matched as materialized (
       select * from unnest($1::uuid[], $2::text[], $3::date[], $4::boolean[]) as b (id, jurisdiction_id, introduced_on, enacted)),
     listed as materialized (
       select sp.bill_id, sp.person_id, sp.ordinal
         from core.bill_sponsors sp
        where sp.bill_id = any($1::uuid[]) and sp.kind = 'primary' and sp.removed_on is null and sp.person_id is not null),
     sponsored as materialized (
       select m.id as bill_id, m.jurisdiction_id, m.introduced_on, l.person_id, l.ordinal
         from matched m join listed l on l.bill_id = m.id),
     -- The first-listed primary sponsor's party in the bill's own legislature when it was introduced;
     -- a role that does not cover that day leaves the party unknown (decision 0710).
     first_party as (
       select distinct on (s.bill_id) s.bill_id, pr.party
         from sponsored s
         join core.person_roles pr on pr.person_id = s.person_id
         join core.chambers ch on ch.id = pr.chamber_id and ch.jurisdiction_id = s.jurisdiction_id
        where pr.start_date <= coalesce(s.introduced_on, current_date)
          and (pr.end_date is null or pr.end_date > coalesce(s.introduced_on, current_date))
        order by s.bill_id, s.ordinal, pr.start_date desc),
     parties as (
       select m.jurisdiction_id,
              count(*) filter (where p.party like 'Democrat%')::int as dem,
              count(*) filter (where p.party like 'Republican%')::int as rep,
              count(*) filter (where p.party not like 'Democrat%' and p.party not like 'Republican%')::int as other,
              count(*) filter (where p.party is null)::int as unknown,
              count(*) filter (where m.enacted and p.party like 'Democrat%')::int as dem_law,
              count(*) filter (where m.enacted and p.party like 'Republican%')::int as rep_law,
              count(*) filter (where m.enacted)::int as law
         from matched m left join first_party p on p.bill_id = m.id
        group by m.jurisdiction_id),
     top_people as (
       select person_id, jurisdiction_id, count(distinct bill_id)::int as bills
         from sponsored group by person_id, jurisdiction_id
        order by bills desc, person_id limit ${TOP_PEOPLE})
     select
       coalesce((select jsonb_agg(jsonb_build_object('abbr', j.abbr, 'name', j.name, 'dem', p.dem, 'rep', p.rep,
                                    'other', p.other, 'unknown', p.unknown,
                                    'demLaw', p.dem_law, 'repLaw', p.rep_law, 'law', p.law)
                                  order by p.dem + p.rep + p.other + p.unknown desc, j.name)
                   from parties p join core.jurisdictions j on j.id = p.jurisdiction_id), '[]') as parties,
       coalesce((select jsonb_agg(jsonb_build_object('id', t.person_id, 'name', pe.full_name, 'party', r.party,
                                    'abbr', j.abbr, 'bills', t.bills) order by t.bills desc, pe.sort_name)
                   from top_people t join core.people pe on pe.id = t.person_id
                   join core.jurisdictions j on j.id = t.jurisdiction_id
                   left join lateral (
                     select pr.party from core.person_roles pr join core.chambers ch on ch.id = pr.chamber_id
                      where pr.person_id = t.person_id and ch.jurisdiction_id = t.jurisdiction_id
                      order by pr.start_date desc limit 1) r on true), '[]') as sponsors`,
    [bills.ids, bills.places, bills.introduced, bills.enacted],
  );
  return rows[0]!;
}

/** The organizations whose lobbying reports name the most of the bills. */
export async function topicOrgs(client: ClientBase, { ids }: MatchedBills): Promise<TopicOrg[]> {
  if (ids.length === 0) return [];
  await quicken(client);
  const { rows } = await client.query<TopicOrg>(
    `with top_orgs as materialized (
       select l.org_id, count(*)::int as bills, array_agg(distinct l.jurisdiction_id) as jurisdictions
         from core.lobby_org_bills l where l.bill_id = any($1::uuid[])
        group by l.org_id order by bills desc, l.org_id limit ${TOP_ORGS})
     select t.org_id as id, o.name, t.bills,
            (select jsonb_agg(j.abbr order by j.name) from core.jurisdictions j where j.id = any(t.jurisdictions)) as places
       from top_orgs t join core.orgs o on o.id = t.org_id
      order by t.bills desc, o.name`,
    [ids],
  );
  return rows.map((r) => ({ ...r, name: nameCase(r.name) }));
}

/** The bills with the most sign-ins. Counts only, for organizations and individuals alike (rule 11). */
export async function topicTestimony(client: ClientBase, { ids }: MatchedBills): Promise<TopicTestimony[]> {
  if (ids.length === 0) return [];
  await quicken(client);
  const { rows } = await client.query<TopicTestimony>(
    `with heard as materialized (
       select hi.id, hi.bill_id from core.hearing_items hi where hi.bill_id = any($1::uuid[])),
     signed as (
       select t.bill_id as id, t.position, t.people_count::int as n
         from core.testimony t where t.bill_id = any($1::uuid[])
       union all
       select h.bill_id, c.position, c.individual_count
         from heard h join core.testimony_counts c on c.hearing_item_id = h.id),
     top_testimony as materialized (
       select id, coalesce(sum(n) filter (where position = 'pro'), 0)::int as pro,
              coalesce(sum(n) filter (where position = 'con'), 0)::int as con,
              coalesce(sum(n) filter (where position = 'other'), 0)::int as other, sum(n) as n
         from signed group by id having sum(n) > 0 order by n desc, id limit ${TOP_TESTIMONY})
     select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr,
            ${BILL_PATH_SQL} as path, t.pro, t.con, t.other
       from top_testimony t join core.bills b on b.id = t.id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      order by t.n desc, b.id`,
    [ids],
  );
  return rows;
}
