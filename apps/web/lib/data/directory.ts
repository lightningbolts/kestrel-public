// The people directory (`/people`, decisions 0039, 0055, and 0060): sitting or former members,
// filtered by legislature, chamber, party, and committee, searched by name, district, or
// committee, and sorted by name, district, tenure, bills sponsored or cosponsored, or latest
// activity. The activity sorts read ml.member_activity, which kestrel_ml.members precomputes, so
// the page counts nothing on open (AGENTS.md rule 25). The page reads it through sharedRead, so
// every input is parsed here first and the cache key is built from the parsed values alone.
//
// Legislature and committee take several values (`leg=wa,or&committee=<id>,<id>`): values within
// one filter are OR, filters are AND. A single value, as old links have it, still works.
import type { ClientBase } from "pg";
import { sideLabels, type Side } from "@/lib/chambers";
import { many } from "@/lib/filter-values";
import { one } from "@/lib/page";
import { pageNumber } from "@/lib/paging";
import { isLegislature } from "@/lib/params";
import { CHAMBER_KIND_SQL } from "@/lib/data/districts";
import { CONGRESS } from "@/lib/congress";
import { committeesFor, SINCE_SQL, sourcesFor, sponsorsNotLoaded, type Source } from "@/lib/data/people";
import { holdsOn, localToday, seated, sitting } from "@/lib/data/roles";

export const CHAMBERS = ["all", "lower", "upper"] as const;
export const PARTIES = ["all", "dem", "rep", "ind"] as const;
export const STATUSES = ["current", "former", "all"] as const;
export const SORTS = ["name", "district", "tenure", "sponsored", "cosponsored", "activity"] as const;

export type DirectoryQuery = {
  /** Legislatures' abbreviations ("wa", or "us" for Congress), in the address's order; empty for all of them. */
  leg: string[];
  chamber: (typeof CHAMBERS)[number];
  party: (typeof PARTIES)[number];
  /** Sitting members, former ones (by their last seat), or both. */
  status: (typeof STATUSES)[number];
  /**
   * Committee ids, lower case: list the current members of any of them. With exactly one, the
   * makeup chart highlights the same one.
   */
  committee: string[];
  sort: (typeof SORTS)[number];
  /** Search words from searchQuery, or "". */
  q: string;
  page: number;
};

/** Members per page. */
export const DIRECTORY_PAGE = 50;

function pick<T extends string>(list: readonly T[], value: string | undefined): T {
  return (list as readonly string[]).includes(value ?? "") ? (value as T) : list[0]!;
}

/**
 * Search words: letters, digits, spaces, apostrophes, periods, and hyphens, lower case, at most 40
 * characters. Each word must match the member's name, district, or one of their committees.
 */
export function searchQuery(raw: string | undefined): string {
  return (raw ?? "")
    .normalize("NFC")
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{Nd}\s'.-]/gu, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 40)
    .trim();
}

export function parseDirectory(sp: Record<string, string | string[] | undefined>): DirectoryQuery {
  const q = searchQuery(one(sp.q));
  return {
    leg: many(sp.leg, isLegislature),
    chamber: pick(CHAMBERS, one(sp.chamber)),
    party: pick(PARTIES, one(sp.party)),
    status: pick(STATUSES, one(sp.status)),
    committee: many(sp.committee, (s) => UUID.test(s)),
    sort: pick(SORTS, one(sp.sort)),
    // A search with no letters or digits left in it is no search.
    q: SEARCH_WORD.test(q) ? q : "",
    page: pageNumber(sp.page),
  };
}

const UUID = /^[0-9a-f-]{36}$/;
const SEARCH_WORD = /[\p{L}\p{Nd}]/u;

export type MakeupQuery = {
  /** The chamber the "Makeup of the legislature" chart shows: the House unless Senate is picked. */
  side: "lower" | "upper";
  /** The color mode as asked for; the page checks it against the public modes. */
  color: string | undefined;
  /** A committee to highlight, as a lower-case id, or null. */
  committee: string | null;
};

/** The makeup chart's own query string (K-40): `makeup`, `color`, and `committee`. */
export function parseMakeup(sp: Record<string, string | string[] | undefined>): MakeupQuery {
  const committee = one(sp.committee)?.toLowerCase();
  return {
    side: one(sp.makeup) === "upper" ? "upper" : "lower",
    color: one(sp.color),
    committee: committee && UUID.test(committee) ? committee : null,
  };
}

/**
 * The legislature the makeup chart's own picker chose (`chart=ca`, K-198), as a lower-case code, or
 * null. It changes only the chart, so a reader can look at another legislature's makeup without
 * touching the list's Legislature filter.
 */
export function chartLegislature(sp: Record<string, string | string[] | undefined>): string | null {
  const v = one(sp.chart)?.toLowerCase();
  if (!v || !/^[a-z]{2}$/.test(v)) return null;
  // The list's form sends `was`, the Legislature filter it opened with, only with scripts off, so a
  // search sent from that form keeps the chart's pick and a new legislature hands the chart back.
  if (sp.was !== undefined) {
    const code = (s: string) => /^[a-z]{2}$/.test(s);
    if (many(sp.was, code).join(",") !== many(sp.leg, code).join(",")) return null;
  }
  return v;
}

/**
 * The committee the chart highlights by its own menu (`hl`, K-198), used when the chart shows a
 * legislature the list's filter leaves out, so the list's committee filter could not hold it.
 */
export function chartCommittee(sp: Record<string, string | string[] | undefined>): string | null {
  const v = one(sp.hl)?.toLowerCase();
  return v && UUID.test(v) ? v : null;
}

/**
 * The legislature and chamber the makeup chart shows: the chosen legislature (the page passes the
 * first one when several are chosen), or Washington (the v1 state) when none is chosen, and its House unless Senate is picked. A one-house legislature
 * shows its only chamber.
 */
export function makeupTarget(
  all: Legislature[],
  leg: Legislature | null,
  side: MakeupQuery["side"],
  home: string,
): { leg: Legislature; side: MakeupQuery["side"] } | null {
  const target = leg ?? all.find((l) => l.abbr === home) ?? all[0] ?? null;
  if (!target) return null;
  return { leg: target, side: target.chambers.includes(side) ? side : (target.chambers[0] as MakeupQuery["side"]) };
}

/** The shared cache key: the parsed query and nothing else. */
export function directoryKey(f: DirectoryQuery): (string | number)[] {
  return ["legislators", f.leg.join(","), f.chamber, f.party, f.status, f.committee.join(","), f.sort, f.q, f.page];
}

export type Legislature = {
  abbr: string;
  name: string;
  /** The legislature's zone, for its source lines (decision 0114). Always read from the database. */
  timeZone?: string;
  members: number;
  /** "lower" and "upper" (a unicameral chamber counts as upper), in that order. */
  chambers: string[];
  /** The two-chamber names by side, such as { lower: "House of Representatives", upper: "Senate" }. */
  chamberNames?: { lower?: string; upper?: string };
};

/** Congress's name in SQL: "Congress", one name everywhere (decision 0396). A constant, never input. */
const CONGRESS_SQL = `'${CONGRESS.replace(/'/g, "''")}'`;

/**
 * The jurisdictions, each with today's date in its own zone (`today`), as `sitting` works it out.
 * `offset 0` keeps Postgres from merging it into the query around it, so the date is worked out
 * once for each legislature instead of once for each of the 100,000 roles a list tests: the
 * conversion was most of the directory's count (K-440, decision 0498).
 */
const JURISDICTIONS = `(select j.*, ${localToday("j.timezone")} as today from core.jurisdictions j offset 0)`;

/** Role `r` is held today in its legislature `j` (JURISDICTIONS), the rule of `sitting`. */
const HELD = holdsOn("r", "j.today");

const SITTING = `${HELD} and c.kind <> 'joint'
  and j.kind in ('federal', 'state', 'territory', 'district')`;

/** Legislatures with sitting members: Congress first, then the states by name. */
export async function legislatures(client: ClientBase): Promise<Legislature[]> {
  const { rows } = await client.query<Legislature>(
    `select j.abbr, case when j.kind = 'federal' then ${CONGRESS_SQL} else j.name end as name,
            j.timezone as "timeZone", count(*)::int as members,
            array_agg(distinct case when c.kind = 'lower' then 'lower' else 'upper' end
                      order by case when c.kind = 'lower' then 'lower' else 'upper' end) as chambers,
            coalesce(jsonb_object_agg(c.kind, c.name) filter (where c.kind in ('lower', 'upper')), '{}')
              as "chamberNames"
       from core.person_roles r
       join core.chambers c on c.id = r.chamber_id
       join ${JURISDICTIONS} j on j.id = c.jurisdiction_id
      where ${SITTING}
      group by j.abbr, j.kind, j.name, j.timezone
      order by j.kind <> 'federal', 2`,
  );
  return rows;
}

export type DirectoryRow = {
  roleId: string;
  personId: string;
  name: string;
  party: string;
  /** "congress", "us-senate", "upper", or "lower". */
  kind: string;
  chamberName: string;
  abbr: string;
  legislature: string;
  /** The legislature's zone, for the source line under the members shown (decision 0114). */
  timeZone: string;
  district: string | null;
  seatLabel: string | null;
  title: string | null;
  /** The first day of unbroken service in this chamber. */
  since: string;
  /** False for a former member, whose row is their last seat. */
  current: boolean;
  /** The day a former member's last seat ended; null for a sitting member. */
  endDate: string | null;
  /** Bills sponsored and cosponsored in every session (ml.member_activity), and the latest sponsorship or vote; null until counted. */
  sponsored: number | null;
  cosponsored: number | null;
  /**
   * True when the member's legislature has bills whose sponsor records are not linked to members
   * yet, so a 0 above is not a real count (UI test 2026-11-25, F-04; decision 0115).
   */
  sponsorsNotLoaded: boolean;
  lastActiveOn: string | null;
  committees: { committeeId: string; name: string; role: string }[];
};

/** A committee the directory can list the members of, with its legislature's name. */
export type DirectoryCommittee = { id: string; name: string; chamberName: string | null; legislature: string };

/** A committee the list is filtered to, with the makeup chart's side for it (null for a joint committee). */
export type PickedCommittee = DirectoryCommittee & { abbr: string; side: "lower" | "upper" | null };

export type DirectoryPage = {
  legislatures: Legislature[];
  /**
   * The chosen legislatures, in the address's order; empty for all of them. An unknown one is
   * dropped, so only unknown ones count as all.
   */
  legs: Legislature[];
  /**
   * The chamber filter as applied: "all" when no chosen legislature has such a chamber, as when a
   * reader picked House and then Nebraska, so the filter never empties the list unseen.
   */
  chamber: DirectoryQuery["chamber"];
  /**
   * The committee filter as applied, in the address's order: ids that name no committee, or one
   * outside the chosen legislatures, are dropped.
   */
  picked: PickedCommittee[];
  /** The chosen legislatures' committees with current members, for the committee filter. */
  committees: DirectoryCommittee[];
  rows: DirectoryRow[];
  total: number;
  page: number;
  pages: number;
  /** The row number of the first row on this page. */
  first: number;
  sources: Source[];
  /** When kestrel_ml.members last counted the rows shown, or null when it has not. */
  activityAsOf: Date | null;
};

// The same rule as partyKey in lib/party.ts, so the filter and the party suffix agree.
const DEM = `(r.party ~* '^dem' or lower(r.party) = 'd')`;
const REP = `(r.party ~* '^rep' or lower(r.party) = 'r')`;

const ORDERS: Record<DirectoryQuery["sort"], string> = {
  name: `m."sortName", m.name, m."roleId"`,
  // Legislature, House before Senate, then the district's letters ("WA-" for Congress), its
  // number (so 2 comes before 10), the whole code ("1A" after "1"), and the seat.
  district: `m.legislature, m.kind = 'upper' or m.kind = 'us-senate',
             regexp_replace(coalesce(m.district, ''), '[0-9].*$', ''),
             nullif(substring(m.district from '[0-9]+'), '')::int nulls last, m.district nulls last,
             m."seatLabel" nulls first, m."sortName", m."roleId"`,
  tenure: `m.since, m."sortName", m."roleId"`,
  sponsored: `m.sponsored desc nulls last, m."sortName", m."roleId"`,
  cosponsored: `m.cosponsored desc nulls last, m."sortName", m."roleId"`,
  activity: `m."lastActiveOn" desc nulls last, m."sortName", m."roleId"`,
};

// The roles listed: a sitting member's current seat, and a former member's last seat (one that
// ended, held by someone with no current seat, and the newest such seat they held).
const LISTED: Record<DirectoryQuery["status"], string> = {
  current: HELD,
  // kestrel_ml.members picks that seat each hour (ml.member_activity.listed_role_id), so this
  // is a join, not a search of every member's history on open. It is a semi-join on the role id
  // alone: testing a.listed_role_id beside the a.person_id join made the planner expect one row
  // and rescan the chambers per member, 3 s on 24,662 former members (K-611, decision 0637).
  former: `r.end_date is not null and r.id in (select fa.listed_role_id from ml.member_activity fa where not fa.current)`,
  all: "",
};
LISTED.all = `(${LISTED.current} or (${LISTED.former}))`;

const PUBLIC_CHAMBERS = `c.kind <> 'joint' and j.kind in ('federal', 'state', 'territory', 'district')`;

// A current seat on any of the committees, each in the newest session it has members in. The
// member's own seats come from the (person_id, session_id) index, so this reads a handful of rows.
const ON_COMMITTEE = (param: string) => `exists (
  select 1 from core.committee_members cm
   where cm.person_id = r.person_id and cm.committee_id = any(${param}) and ${seated("cm")}
     and cm.session_id = (select s.id from core.committee_members cm2 join core.sessions s on s.id = cm2.session_id
                           where cm2.committee_id = cm.committee_id order by s.start_date desc nulls last, s.identifier desc limit 1))`;

// Each search word must match the member: a number matches a whole district number ("7" is
// WA-07 or 7, not 17); other words match the name, the district's name, or a current committee.
const SEARCH = (param: string) => `not exists (
  select 1 from unnest(${param}::text[]) w(word)
   where not coalesce(case
     when w.word ~ '^[0-9]+[a-z]?$' then
       lower(d.code) = w.word
       or (w.word ~ '^[0-9]+$' and ltrim(substring(d.code from '[0-9]+'), '0') = ltrim(w.word, '0'))
     else
       p.full_name ilike '%' || w.word || '%'
       or d.name ilike '%' || w.word || '%'
       or exists (select 1 from core.committee_members cm join core.committees k on k.id = cm.committee_id
                   where cm.person_id = r.person_id and ${seated("cm")} and k.active
                     and k.name ilike '%' || w.word || '%')
   end, false))`;

/** The start of service of role r: the stored one when r is the member's counted seat. */
const STORED_SINCE = `case when a.listed_role_id = r.id and a.service_since is not null then a.service_since else ${SINCE_SQL} end`;

const LEGISLATURE_NAME = `case when j.kind = 'federal' then ${CONGRESS_SQL} else j.name end`;

/**
 * The columns each sort reads beyond the name and the role, as ORDERS names them: the page is
 * picked from these alone (K-440, decision 0498).
 */
const SORT_KEYS: Record<DirectoryQuery["sort"], string> = {
  name: "",
  district: `, ${LEGISLATURE_NAME} as legislature, ${CHAMBER_KIND_SQL} as kind, d.code as district, r.seat_label as "seatLabel"`,
  tenure: `, ${STORED_SINCE} as since`,
  sponsored: ", a.sponsored",
  cosponsored: ", a.cosponsored",
  activity: ', a.last_active_on as "lastActiveOn"',
};

/**
 * The legislatures' committees with current members: legislature by legislature in the order
 * given, and within each, each chamber's, then joint ones, by name.
 */
async function legislatureCommittees(client: ClientBase, abbrs: string[]): Promise<DirectoryCommittee[]> {
  const { rows } = await client.query<DirectoryCommittee>(
    `select k.id, k.name, ch.name as "chamberName", ${LEGISLATURE_NAME} as legislature
       from core.committees k
       join core.jurisdictions j on j.id = k.jurisdiction_id
       left join core.chambers ch on ch.id = k.chamber_id
      where j.abbr = any($1::text[]) and k.active
        and exists (select 1 from core.committee_members m where m.committee_id = k.id and ${seated("m")})
      order by array_position($1::text[], j.abbr),
               case ch.kind when 'lower' then 1 when 'upper' then 2 when 'unicameral' then 2 else 3 end, k.name, k.id`,
    [abbrs],
  );
  return rows;
}

/** The committees with these ids, in the order given; an id that names none is left out. */
async function committeesById(client: ClientBase, ids: string[]): Promise<PickedCommittee[]> {
  if (ids.length === 0) return [];
  const { rows } = await client.query<PickedCommittee>(
    `select k.id, k.name, ch.name as "chamberName", ${LEGISLATURE_NAME} as legislature, j.abbr,
            case ch.kind when 'lower' then 'lower' when 'upper' then 'upper' when 'unicameral' then 'upper' end as side
       from core.committees k
       join core.jurisdictions j on j.id = k.jurisdiction_id
       left join core.chambers ch on ch.id = k.chamber_id
      where k.id = any($1::uuid[])`,
    [ids],
  );
  return ids.flatMap((id) => rows.filter((r) => r.id === id));
}

/**
 * One page of the directory. `all` is legislatures(), which the page passes from its own shared
 * read (K-188), so a cold directory entry does not count every sitting member again.
 */
export async function directoryPage(
  client: ClientBase,
  f: DirectoryQuery,
  size = DIRECTORY_PAGE,
  all?: Legislature[],
): Promise<DirectoryPage> {
  all ??= await legislatures(client);
  const legs = f.leg.flatMap((abbr) => all.filter((l) => l.abbr === abbr));
  const chamber =
    legs.length > 0 && f.chamber !== "all" && !legs.some((l) => l.chambers.includes(f.chamber)) ? "all" : f.chamber;
  const picked = (await committeesById(client, f.committee)).filter(
    (c) => legs.length === 0 || legs.some((l) => l.abbr === c.abbr),
  );
  const params: unknown[] = [];
  const where = [PUBLIC_CHAMBERS, LISTED[f.status]];
  if (legs.length > 0) {
    params.push(legs.map((l) => l.abbr));
    where.push(`j.abbr = any($${params.length}::text[])`);
  }
  if (chamber === "lower") where.push("c.kind = 'lower'");
  if (chamber === "upper") where.push("c.kind in ('upper', 'unicameral')");
  if (f.party === "dem") where.push(DEM);
  if (f.party === "rep") where.push(REP);
  if (f.party === "ind") where.push(`not ${DEM} and not ${REP}`);
  if (picked.length > 0) {
    params.push(picked.map((c) => c.id));
    where.push(ON_COMMITTEE(`$${params.length}::uuid[]`));
  }
  const words = f.q.split(" ").filter((w) => SEARCH_WORD.test(w));
  if (words.length > 0) {
    // searchQuery leaves no % or _ in a word, so each one is a plain substring match.
    params.push(words);
    where.push(SEARCH(`$${params.length}`));
  }
  // The members listed. A role's person always exists (person_roles.person_id is a not null
  // foreign key), so the count joins core.people only for the search words, and Postgres drops
  // the left joins no condition reads (K-440, decision 0498).
  const from = (people: boolean) => `from core.person_roles r
       ${people ? "join core.people p on p.id = r.person_id" : ""}
       join core.chambers c on c.id = r.chamber_id
       join ${JURISDICTIONS} j on j.id = c.jurisdiction_id
       left join core.districts d on d.id = r.district_id
       left join ml.member_activity a on a.person_id = r.person_id
      where ${where.join(" and ")}`;
  const total =
    (await client.query<{ n: number }>(`select count(*)::int as n ${from(words.length > 0)}`, params)).rows[0]?.n ?? 0;
  // As in slicePage: a page past the end shows the last page.
  const pages = Math.max(1, Math.ceil(total / size));
  const page = Math.min(Math.max(1, f.page), pages);
  const offset = (page - 1) * size;
  params.push(size, offset);
  // The page is picked first from the sort's own keys alone, so the sort keeps only the rows up
  // to the page's end in memory, and every other column is read for the page's rows only.
  // Only the tenure sort needs every row's start of service; the others work it out for the page.
  // kestrel_ml.members stores it for each member's listed seat (ml.member_activity.service_since,
  // K-188), so the sort reads a column; a seat the job has not counted yet works it out here.
  const { rows } = await client.query<
    Omit<DirectoryRow, "committees" | "sponsorsNotLoaded"> & {
      sortName: string;
      adapter: string | null;
      computedAt: Date | null;
      jurisdictionId: string;
    }
  >(
    `with m as materialized (
       select * from (
         select r.id as "roleId", p.full_name as name, p.sort_name as "sortName"${SORT_KEYS[f.sort]}
           ${from(true)}) m
        order by ${ORDERS[f.sort]}
        limit $${params.length - 1} offset $${params.length})
     select r.id as "roleId", p.id as "personId", p.full_name as name, p.sort_name as "sortName", r.party,
            ${CHAMBER_KIND_SQL} as kind, c.name as "chamberName", j.abbr, j.timezone as "timeZone",
            j.id as "jurisdictionId",
            ${LEGISLATURE_NAME} as legislature,
            d.code as district, r.seat_label as "seatLabel", r.title,
            ${sitting("r", "j.timezone")} as current, r.end_date as "endDate",
            a.sponsored, a.cosponsored, a.last_active_on as "lastActiveOn", a.computed_at as "computedAt",
            ${f.sort === "tenure" ? "m.since" : SINCE_SQL} as since,
            (select run.adapter from ingest.runs run where run.id = p.last_run_id) as adapter
       from m
       join core.person_roles r on r.id = m."roleId"
       join core.people p on p.id = r.person_id
       join core.chambers c on c.id = r.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
       left join core.districts d on d.id = r.district_id
       left join ml.member_activity a on a.person_id = r.person_id
      order by ${ORDERS[f.sort]}`,
    params,
  );
  const committees = await committeesFor(client, rows.map((r) => r.personId));
  // Only a member counted with no sponsorship can be showing a 0 that is not real.
  const unloaded = await sponsorsNotLoaded(
    client,
    rows.filter((r) => r.sponsored === 0 && r.cosponsored === 0).map((r) => r.jurisdictionId),
  );
  const sources = await sourcesFor(
    client,
    [...rows.map((r) => r.adapter), ...[...committees.values()].flat().map((c) => c.adapter)],
    rows.map((r) => r.jurisdictionId),
  );
  const counted = rows.map((r) => r.computedAt).filter((d): d is Date => d !== null);
  return {
    legislatures: all,
    legs,
    chamber,
    picked,
    committees: legs.length > 0 ? await legislatureCommittees(client, legs.map((l) => l.abbr)) : [],
    activityAsOf: counted.length ? new Date(Math.max(...counted.map((d) => d.getTime()))) : null,
    rows: rows.map(({ adapter, sortName, computedAt, jurisdictionId, ...r }) => {
      void adapter;
      void sortName;
      void computedAt;
      const seats = committees.get(r.personId) ?? [];
      return {
        ...r,
        sponsorsNotLoaded: r.sponsored === 0 && r.cosponsored === 0 && unloaded.has(jurisdictionId),
        committees: distinctCommittees(seats).map((c) => ({ committeeId: c.committeeId, name: c.name, role: c.role })),
      };
    }),
    total,
    page,
    pages,
    first: total === 0 ? 0 : offset + 1,
    sources: rows.length === 0 ? [] : sources,
  };
}

/** The sort menu's labels, and the words the summary sentence uses for each. */
export const SORT_LABELS: Record<DirectoryQuery["sort"], { label: string; words: string }> = {
  name: { label: "Name", words: "by name" },
  district: { label: "District", words: "by district" },
  tenure: { label: "Longest serving", words: "longest serving first" },
  sponsored: { label: "Most bills sponsored", words: "most bills sponsored first" },
  cosponsored: { label: "Most bills cosponsored", words: "most bills cosponsored first" },
  activity: { label: "Latest activity", words: "latest sponsorship or vote first" },
};

const PARTY_NOUNS: Record<DirectoryQuery["party"], [string, string]> = {
  all: ["member", "members"],
  dem: ["Democrat", "Democrats"],
  rep: ["Republican", "Republicans"],
  ind: ["independent or other member", "independents and other members"],
};

const STATUS_WORDS: Record<DirectoryQuery["status"], string> = {
  current: "sitting",
  former: "former",
  all: "sitting and former",
};

/** True when any filter beyond the legislatures is set; "Clear filters" then shows. */
export function hasDirectoryFilters(f: DirectoryQuery, page: Pick<DirectoryPage, "chamber" | "picked">): boolean {
  return page.chamber !== "all" || f.party !== "all" || f.status !== "current" || page.picked.length > 0 || f.q !== "";
}

/** "A", "A and B", "A, B, and C" (or "or"): a list of up to three names in a sentence. */
export function nameList(names: readonly string[], word: "and" | "or"): string {
  if (names.length <= 2) return names.join(` ${word} `);
  return `${names.slice(0, -1).join(", ")}, ${word} ${names[names.length - 1]}`;
}

/** Where the list is: "in Washington", "in Washington and Oregon", "in 4 legislatures", "in all 52 legislatures". */
export function legislaturesPhrase(legs: readonly { name: string }[], legislatureCount: number): string {
  if (legs.length === 0) return `in ${legislatureCount === 1 ? "1 legislature" : `all ${legislatureCount} legislatures`}`;
  if (legs.length <= 3) return `in ${nameList(legs.map((l) => l.name), "and")}`;
  return `in ${legs.length} legislatures`;
}

/**
 * The list's one-sentence summary: "12 sitting Democrats in Washington and Oregon, House only, on
 * Housing or Transportation, matching "lee", most bills sponsored first." Up to three
 * legislatures or committees are named; more are counted.
 */
export function directorySentence(
  f: DirectoryQuery,
  page: Pick<DirectoryPage, "total" | "legs" | "chamber" | "picked">,
  legislatureCount: number,
  /** The chamber filter's labels, so the sentence names the chamber as the filter does. */
  chamberNames: Record<Side, string> = sideLabels(page.legs),
): string {
  const [one, many] = PARTY_NOUNS[f.party];
  const n = page.total.toLocaleString("en-US");
  let s = `${n} ${STATUS_WORDS[f.status]} ${page.total === 1 ? one : many} ${legislaturesPhrase(page.legs, legislatureCount)}`;
  if (page.chamber !== "all") s += `, ${chamberNames[page.chamber]} only`;
  if (page.picked.length > 3) s += `, on any of ${page.picked.length} committees`;
  else if (page.picked.length > 0) s += `, on ${nameList(page.picked.map((c) => c.name), "or")}`;
  if (f.q) s += `, matching "${f.q}"`;
  return `${s}, ${SORT_LABELS[f.sort].words}.`;
}

export function distinctCommittees<T extends { name: string }>(seats: T[]): T[] {
  const seen = new Set<string>();
  return seats.filter(({ name }) => {
    const key = name.trim().replace(/\s+/g, " ").toLowerCase();
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}
