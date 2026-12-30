// Search reads for the global search (K-34, decision 0041). Public data only: callers pass a
// connection from withPublic, so row-level security hides every app row. Bill numbers match the
// bill key exactly and come first (AGENTS.md rule 6); bill words use the `search` tsvector;
// names use pg_trgm. Each group holds a few rows, and every query is bounded by an index.
import { STATE_NAMES } from "@/lib/fips";
import { statuteItems } from "./statuteSearch";
import { agencyItems, ruleSearch } from "./rulesSearch";
import { filerHref, orgHref, searchLobbying } from "@/lib/data/lobbyingPublic";
import type { ClientBase } from "pg";
import { BILL_PATH_SQL, searchMarks } from "@/lib/data/public";
import { exactPlace, exactPlaceSql } from "@/lib/data/billPlace";
import { splitNumberWords } from "@/lib/data/numberWords";
import { FIELD_LABELS, markedRuns } from "@/components/SearchMatch";
import { districtInLine } from "@/lib/chambers";
import { formatDate, formatCount, formatTime } from "@/lib/format";
import { hearingHref, isPastHearing, statusNote } from "@/lib/hearing-filters";
import { partyKey, partySuffix } from "@/lib/party";
import { stageLabel, type Stage } from "@/lib/stages";
import { sitting, upcoming } from "@/lib/data/roles";
import { orderMatch, orderPath, statusLabel } from "@/lib/data/orders";
import {
  GROUP_LABELS,
  MIN_QUERY,
  billKeys,
  likePattern,
  pageItems,
  prefixTsQuery,
  type SearchGroup,
  type SearchItem,
  type SearchKind,
} from "@/lib/search";

const LIMITS: Record<SearchKind, number> = { bills: 6, votes: 4, legislators: 5, committees: 4, hearings: 4, orders: 4, statutes: 6, rules: 6, agencies: 4, dashboards: 5, lobbying: 5, pages: 3, workspace: 0, chats: 0 };

type BillRow = {
  id: string;
  identifier: string;
  title: string;
  stage: Stage;
  lastActionOn: string | null;
  abbr: string;
  stateName: string;
  session: string;
  sessionName: string | null;
  sessionStart: string | null;
  path: string;
  exact: boolean;
  /** EXACT_PLACE of an exact match (lib/data/public), read with the row. */
  place?: number;
  /** For a number typed with words: the bill also holds the words. */
  words?: boolean;
};

const BILL_SELECT = `
  select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
         b.last_action_on::text as "lastActionOn", j.abbr, j.name as "stateName",
         s.identifier as session, s.name as "sessionName", s.start_date::text as "sessionStart",
         ${BILL_PATH_SQL} as path`;

/**
 * Exact bill-number matches, ordered as a reader expects (finding F20, K-1037): their own state
 * first, then the place EXACT_PLACE gives (Congress and each legislature's current session, then
 * sessions not begun, then older sessions), then the newest action. Best match in the bill list
 * reads the same rule (bestKeys). A row read without its place takes it from the rows' sessions.
 */
export function orderExactBills<
  T extends { abbr: string; sessionStart: string | null; lastActionOn: string | null; identifier: string; place?: number; words?: boolean },
>(rows: readonly T[], home?: string | null): T[] {
  const today = new Date().toISOString().slice(0, 10);
  const newest = new Map<string, string>();
  for (const r of rows) {
    const had = newest.get(r.abbr);
    if (r.sessionStart && r.sessionStart <= today && (!had || r.sessionStart > had)) newest.set(r.abbr, r.sessionStart);
  }
  const place = (r: T) => r.place ?? exactPlace(r, newest.get(r.abbr), today);
  return [...rows].sort((a, b) => {
    const aw = a.words ? 1 : 0;
    const bw = b.words ? 1 : 0;
    if (aw !== bw) return bw - aw;
    const ah = a.abbr === home ? 0 : 1;
    const bh = b.abbr === home ? 0 : 1;
    if (ah !== bh) return ah - bh;
    const ap = place(a);
    const bp = place(b);
    if (ap !== bp) return bp - ap;
    const at = a.lastActionOn ? Date.parse(a.lastActionOn) : 0;
    const bt = b.lastActionOn ? Date.parse(b.lastActionOn) : 0;
    if (at !== bt) return bt - at;
    return a.identifier.localeCompare(b.identifier);
  });
}

/**
 * A word that ends in "ing" must appear as written ("housing" must not find "house", finding F20).
 * English stemming turns both into "hous"; an ILIKE condition on the word keeps them apart.
 */
export function unstemmedWords(q: string): string[] {
  return [...new Set(
    q
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter((w) => w.length >= 5 && w.endsWith("ing")),
  )];
}

/**
 * Bill `b` holds `n` (an ILIKE pattern) as written: in its title, short title, description or
 * subjects. The short title is not in `bills.search`, but a reader sees it and the exact title probe
 * finds bills by it (K-1037 review).
 */
function writtenSql(b: string, n: string): string {
  return `(${b}.title ilike ${n} or coalesce(${b}.short_title, '') ilike ${n} or coalesce(${b}.description, '') ilike ${n} or core.subjects_text(${b}.subjects) ilike ${n})`;
}

/**
 * A bill number at the start or the end of a query with more words ("hr 1 one big beautiful",
 * K-1037): the number's keys and the other words. Only a typed number ("HR 1", "H.R.1"), never a
 * bare one, and never when the whole query is a number. Null otherwise.
 */
export function splitBillNumber(q: string): { keys: ReturnType<typeof billKeys>; rest: string } | null {
  const split = splitNumberWords(q);
  return split ? { keys: split.keys, rest: split.rest } : null;
}

const BILL_FROM = `
    from core.bills b
    join core.jurisdictions j on j.id = b.jurisdiction_id
    join core.sessions s on s.id = b.session_id`;

/**
 * Bills whose key the query names: Washington keys only on Washington rows, others elsewhere. It
 * reads a few more rows than it shows, in the order orderExactBills gives, so the reader's state
 * and the current session can rank a row the plain order would have cut off (finding F20). With
 * `words` (a number typed with words, K-1037) only a bill that also holds the words is kept: by stem
 * in its search text or short title, and as written for a word that stems into another.
 */
async function billsByNumber(
  client: ClientBase,
  keys: ReturnType<typeof billKeys>,
  home?: string | null,
  words?: string | null,
): Promise<BillRow[]> {
  if (!keys.length) return [];
  const params: unknown[] = [];
  const match = keys.map((k) => {
    params.push(k.baseNumber);
    const n = `b.base_number = $${params.length}`;
    if (k.billType === null) return `(${n})`;
    params.push(k.billType);
    return `(${n} and b.bill_type = $${params.length} and ${k.wa ? "j.abbr = 'wa'" : "j.abbr <> 'wa'"})`;
  });
  const abbr = keys[0]?.abbr;
  const jurisdiction = abbr ? `and j.abbr = $${params.push(abbr)}` : "";
  const homeParam = params.push(home ?? null);
  const tsq = words ? prefixTsQuery(words) : null;
  // The words match by stem in the search text or the short title, and a word that stems into
  // another ("housing", "house") must also be there as written (K-1037 review).
  const written = words ? unstemmedWords(words).map((w) => writtenSql("b", `$${params.push(likePattern(w))}`)) : [];
  const hit = tsq
    ? `((b.search @@ to_tsquery('english', $${params.push(tsq)}) or to_tsvector('english', coalesce(b.short_title, '')) @@ to_tsquery('english', $${params.length}))${written.map((w) => ` and ${w}`).join("")})`
    : "false";
  params.push(LIMITS.bills * 10);
  const { rows } = await client.query<BillRow>(
    `select * from (${BILL_SELECT}, true as exact, ${exactPlaceSql("b")} as place, ${hit} as words ${BILL_FROM}
      where b.removed_at is null and (${match.join(" or ")}) ${jurisdiction}) b
      order by b.words desc, (b.abbr = $${homeParam}) desc, b.place desc, b."lastActionOn" desc nulls last, b.identifier
      limit $${params.length}`,
    params,
  );
  // With words, only a bill that also holds them is a number match, as in the bill list
  // (billListWhere), so "See all bill results" lists the same bill.
  const ordered = orderExactBills(rows, home);
  return (tsq ? ordered.filter((r) => r.words) : ordered).slice(0, LIMITS.bills);
}

/** Word candidates: all of a rare word's matches, or this many of a common word's newest. */
const WORD_CANDIDATES = 400;
/** How far down the newest bills a common word's candidates are looked for. */
const WORD_WALK = 2000;
/** When that window holds too few: this many of the word's matches, of which the newest count. */
const WORD_WIDE = 5000;

/**
 * Bills whose number, title, or description starts with each word of the query.
 *
 * The candidates are bounded before ts_rank and the joins so a broad prefix ("hi", "housing") never
 * sorts tens of thousands of rows past statement_timeout (audit finding 32). K-1037: they are no
 * longer any 400 matches the search index happens to give. The index's first 401 tell a rare word
 * (400 or fewer: every match is a candidate) from a common one, whose candidates are its newest
 * 400 matches among the newest WORD_WALK bills, read in bills_list_latest's order. When that window
 * holds fewer than a group's rows (a word between rare and common, or one of older years), the
 * newest 400 of its first WORD_WIDE matches in the search index are the candidates: every match of a
 * word with up to WORD_WIDE of them. A word as written (unstemmedWords) is tested inside each of
 * these bounded stages, so stem-mates never fill a stage; when a word as written is still short of a
 * group, titles holding it are read through bills_title_trgm. A bill whose shown title is the query,
 * read through bills_list_title, is always a candidate and ranks first.
 */
async function billsByWords(
  client: ClientBase,
  q: string,
  skip: string[],
  limit: number,
  home?: string | null,
): Promise<BillRow[]> {
  const tsq = prefixTsQuery(q);
  if (!tsq || limit <= 0) return [];
  // A word that would stem into another ("housing" into "house") must also appear as written
  // (finding F20). K-1037 review: the test runs inside each bounded stage below, so a stage full of
  // stem-mates ("house") makes room for the next instead of leaving nothing after the ranking.
  const raw = unstemmedWords(q);
  const phrase = q.trim();
  const sentence = phrase.charAt(0).toUpperCase() + phrase.slice(1).toLowerCase();
  const titled = phrase.toLowerCase().replace(/(^|\s)(\p{L})/gu, (_, sp: string, ch: string) => sp + ch.toUpperCase());
  const titles = [...new Set([phrase, phrase.toLowerCase(), phrase.toUpperCase(), sentence, titled])].map((x) => x.slice(0, 200));
  const params: unknown[] = [tsq, skip, limit, likePattern(q), home ?? null, titles];
  const patterns = raw.map((w) => `$${params.push(likePattern(w))}`);
  const written = (b: string) => patterns.map((n) => ` and ${writtenSql(b, n)}`).join("");
  // The text columns the test reads, for the stages that read rows in their own order.
  const textColumns = patterns.length ? ", b.title, b.short_title, b.description, b.subjects" : "";
  // With a word as written, a last stage reads titles holding it through bills_title_trgm.
  const titledStage = patterns.length
    ? `,
     titled as materialized (
       select b.id from core.bills b
        where b.removed_at is null
          and (select yes from common)
          and (select count(*) from newest) + (select count(*) from wide) < $3
          and b.title ilike ${patterns[0]}
          and b.search @@ to_tsquery('english', $1)${written("b")}
          and not (b.id = any($2::uuid[]))
        limit ${WORD_CANDIDATES}
     )`
    : "";
  const { rows } = await client.query<BillRow>(
    `with probe as materialized (
       select b.id from core.bills b
        where b.removed_at is null
          and b.search @@ to_tsquery('english', $1)
          and not (b.id = any($2::uuid[]))
        limit ${WORD_CANDIDATES + 1}
     ),
     common as materialized (select count(*) > ${WORD_CANDIDATES} as yes from probe),
     rare as (${
       patterns.length
         ? `
       select b.id from probe p join core.bills b on b.id = p.id
        where not (select yes from common)${written("b")}`
         : `
       select id from probe where not (select yes from common)`
     }
     ),
     newest as materialized (
       select w.id from (
         select b.id, b.search${textColumns} from core.bills b
          where b.removed_at is null and (select yes from common)
          order by coalesce(b.last_action_on, '-infinity'::date) desc, b.identifier, b.id
          limit ${WORD_WALK}
       ) w
        where w.search @@ to_tsquery('english', $1) and not (w.id = any($2::uuid[]))${written("w")}
        limit ${WORD_CANDIDATES}
     ),
     wide as materialized (
       select x.id from (
         select b.id, b.identifier, b.last_action_on${textColumns} from core.bills b
          where b.removed_at is null
            and (select yes from common) and (select count(*) from newest) < $3
            and b.search @@ to_tsquery('english', $1)
            and not (b.id = any($2::uuid[]))
          limit ${WORD_WIDE}
       ) x
        where true${written("x")}
        order by coalesce(x.last_action_on, '-infinity'::date) desc, x.identifier, x.id
        limit ${WORD_CANDIDATES}
     )${titledStage},
     exact as (
       select b.id from core.bills b
        where b.removed_at is null and left(coalesce(b.short_title, b.title), 200) = any($6::text[])
          and not (b.id = any($2::uuid[]))
        limit 10
     ),
     ids as (
       select id from rare
       union select id from newest
       union select id from wide${titledStage ? "\n       union select id from titled" : ""}
       union select id from exact
     )
     select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
            b.last_action_on::text as "lastActionOn", j.abbr, j.name as "stateName",
            s.identifier as session, s.name as "sessionName", s.start_date::text as "sessionStart",
            ${BILL_PATH_SQL} as path, false as exact
       from ids
       join core.bills b on b.id = ids.id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where true${written("b")}
      order by (lower(coalesce(b.short_title, b.title)) = lower(($6::text[])[1])) desc,
               (coalesce(b.short_title, b.title) ilike $4) desc,
               case when $5::text is not null and j.abbr = $5 then 0 else 1 end,
               b.last_action_on desc nulls last,
               ts_rank(b.search, to_tsquery('english', $1)) desc, b.identifier
      limit $3`,
    params,
  );
  return rows;
}

/**
 * Where a bill matched when its shown title holds none of the words (K-1037): the field's label
 * and a short marked excerpt, split into runs the dialog can show without the marks' characters.
 */
export type BillMatch = { label: string; runs: { text: string; hit: boolean }[] };

/** A bill result, with where it matched when its title does not show it. */
export type BillSearchItem = SearchItem & { match?: BillMatch };

function billItem(r: BillRow, match?: BillMatch): BillSearchItem {
  // The session's display name, never its slug ("2025-2026", not "57th-2nd-regular", finding F20).
  const parts = [r.stateName, r.sessionName ?? r.session, stageLabel(r.stage, r.abbr)];
  if (r.lastActionOn) parts.push(`last action ${formatDate(r.lastActionOn)}`);
  return {
    kind: "bills",
    id: r.id,
    href: r.path,
    number: r.identifier,
    title: r.title,
    context: parts.join(", "),
    exact: r.exact,
    ...(match ? { match } : {}),
  };
}

/**
 * For word matches whose shown title holds none of the words: where they matched (searchMarks with
 * the dialog's own prefix query), one read of at most LIMITS.bills bills by id.
 */
async function billMatches(client: ClientBase, rows: BillRow[], q: string): Promise<Map<string, BillMatch>> {
  const out = new Map<string, BillMatch>();
  const tsq = prefixTsQuery(q);
  const ids = rows.filter((r) => !r.exact).map((r) => r.id);
  if (!tsq || !ids.length) return out;
  const marks = await searchMarks(client, ids, q, { tsquery: tsq });
  for (const [id, m] of marks) {
    if (!m.title && m.snippet) out.set(id, { label: FIELD_LABELS[m.snippet.field], runs: markedRuns(m.snippet.text) });
  }
  return out;
}

type VoteRow = {
  id: string;
  motion: string;
  votedOn: string;
  result: "pass" | "fail" | null;
  recordKind: string;
  chamberName: string;
  committeeName: string | null;
  stateName: string;
  identifier: string | null;
  aye: number;
  nay: number;
};

/** Roll calls on the bills found, newest first. */
async function votesOnBills(client: ClientBase, billIds: string[]): Promise<VoteRow[]> {
  if (!billIds.length) return [];
  const { rows } = await client.query<VoteRow>(
    `select v.id, v.motion, v.voted_on::text as "votedOn", v.result, v.record_kind as "recordKind",
            ch.name as "chamberName", cm.name as "committeeName", j.name as "stateName", b.identifier,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay
       from core.votes v
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       left join core.committees cm on cm.id = v.committee_id
       left join core.bills b on b.id = v.bill_id
      where v.bill_id = any($1::uuid[]) and v.removed_at is null
      order by array_position($1::uuid[], v.bill_id), v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
      limit $2`,
    [billIds, LIMITS.votes],
  );
  return rows;
}

function voteItem(r: VoteRow): SearchItem {
  // The legislature comes first: a vote result with no state named says nothing (finding F20).
  const parts = [r.stateName, r.committeeName ?? r.chamberName, formatDate(r.votedOn)];
  // A committee report holds signatures, not ayes and nays (AGENTS.md rule 9).
  if (r.recordKind === "committee_report") parts.push("committee report");
  else {
    if (r.result) parts.push(r.result === "pass" ? "Passed" : "Failed");
    if (r.recordKind === "roll_call" && r.aye + r.nay > 0) parts.push(`${formatCount(r.aye)} Aye, ${formatCount(r.nay)} Nay`);
  }
  return { kind: "votes", id: r.id, href: `/votes/${r.id}`, number: r.identifier, title: r.motion, context: parts.join(", ") };
}

type PersonRow = {
  id: string;
  name: string;
  party: string | null;
  district: string | null;
  /** "congress" for a U.S. House seat, whose code is "WA-7"; the chamber kind otherwise. */
  kind: string | null;
  memberTitle: string | null;
  stateName: string | null;
  current: boolean | null;
};

/** Legislators by name: any part of the name (pg_trgm serves ILIKE), or a close spelling. */
async function people(client: ClientBase, q: string): Promise<PersonRow[]> {
  // pg_trgm needs 3+ chars to use the index; for 2-char queries stick to ILIKE and cap candidates.
  const cond = q.length >= 3 ? "p.full_name ilike $2 or $1 <% p.full_name" : "p.full_name ilike $2";
  const { rows } = await client.query<PersonRow>(
    `with matched as (
       select p.id, p.full_name, p.sort_name
         from core.people p
        where ${cond}
        order by p.full_name ilike $2 desc, word_similarity($1, p.full_name) desc, p.sort_name
        limit 40
     )
     select p.id, p.full_name as name, r.party, r.district, r.kind, r.member_title as "memberTitle",
            r.state_name as "stateName", r.current
       from matched p
       left join lateral (
         select pr.party, d.code as district, case when ch.id = 'us-lower' then 'congress' else ch.kind end as kind, ch.member_title, j.name as state_name, ${sitting("pr", "j.timezone")} as current
           from core.person_roles pr
           join core.chambers ch on ch.id = pr.chamber_id
           join core.jurisdictions j on j.id = ch.jurisdiction_id
           left join core.districts d on d.id = pr.district_id
          where pr.person_id = p.id
          order by ${sitting("pr", "j.timezone")} desc, ${upcoming("pr", "j.timezone")} desc, pr.start_date desc
          limit 1) r on true
      order by p.full_name ilike $2 desc, word_similarity($1, p.full_name) desc, r.current desc nulls last, p.sort_name
      limit $3`,
    [q, likePattern(q), LIMITS.legislators],
  );
  return rows;
}

function personItem(r: PersonRow): SearchItem {
  const role = r.memberTitle ? (r.current ? r.memberTitle : `Former ${r.memberTitle.toLowerCase()}`) : null;
  const parts = [role, r.district ? districtInLine(r.kind, r.district) : null, r.stateName].filter(Boolean) as string[];
  return {
    kind: "legislators",
    id: r.id,
    href: `/people/${r.id}`,
    title: r.name,
    suffix: partySuffix(r.party, r.district) || undefined,
    party: r.party ? partyKey(r.party) : undefined,
    context: parts.join(", ") || "No seat on record",
    // Only a sitting or coming member can be followed, as on their page.
    ...(r.current ? { follow: { kind: "person" as const, target: r.id } } : {}),
  };
}

type CommitteeRow = { id: string; name: string; chamberName: string | null; stateName: string; active: boolean };

async function committees(client: ClientBase, q: string): Promise<CommitteeRow[]> {
  const cond = q.length >= 3 ? "c.name ilike $2 or $1 <% c.name" : "c.name ilike $2";
  const { rows } = await client.query<CommitteeRow>(
    `select c.id, c.name, ch.name as "chamberName", j.name as "stateName", c.active
       from core.committees c
       join core.jurisdictions j on j.id = c.jurisdiction_id
       left join core.chambers ch on ch.id = c.chamber_id
      where ${cond}
      order by c.name ilike $2 desc, c.active desc, word_similarity($1, c.name) desc, c.name
      limit $3`,
    [q, likePattern(q), LIMITS.committees],
  );
  return rows;
}

function committeeItem(r: CommitteeRow): SearchItem {
  const parts = [r.chamberName ?? "Joint committee", r.stateName];
  if (!r.active) parts.push("no longer meets");
  return { kind: "committees", id: r.id, href: `/committees/${r.id}`, title: r.name, context: parts.join(", ") };
}

type HearingSearchRow = {
  id: string;
  startsAt: Date;
  day: string;
  timeZone: string;
  abbr: string;
  stateName: string;
  committeeId: string | null;
  committeeName: string | null;
  chamberName: string | null;
  status: string;
  identifier: string | null;
};

/**
 * Hearings of the bills found and of the committees found (K-450, decision 0506): the next ones
 * first, soonest first, then the ones already held, newest first. Each side is an index probe
 * (hearing_items_bill, hearings_committee), so the search answers as fast as before.
 */
async function hearingsFor(client: ClientBase, billIds: string[], committeeIds: string[]): Promise<HearingSearchRow[]> {
  if (!billIds.length && !committeeIds.length) return [];
  const { rows } = await client.query<HearingSearchRow>(
    // Each committee's next few and latest few hearings, read from hearings_committee in start
    // order, and every hearing of the bills found (hearing_items_bill); then the few to show.
    `with picked as (
       select x.id from unnest($2::uuid[]) c(id)
        cross join lateral (select hc.id from core.hearings hc
                             where hc.committee_id = c.id and hc.removed_at is null
                               and hc.starts_at >= now() - interval '3 hours'
                             order by hc.starts_at limit $3) x
       union
       select x.id from unnest($2::uuid[]) c(id)
        cross join lateral (select hc.id from core.hearings hc
                             where hc.committee_id = c.id and hc.removed_at is null
                               and hc.starts_at < now() - interval '3 hours'
                             order by hc.starts_at desc limit $3) x
       union
       select hi.hearing_id from core.hearing_items hi where hi.bill_id = any($1::uuid[]))
     select h.id, h.starts_at as "startsAt", to_char(h.starts_at at time zone j.timezone, 'YYYY-MM-DD') as day,
            j.timezone as "timeZone", j.abbr, j.name as "stateName", cm.id as "committeeId", cm.name as "committeeName",
            ch.name as "chamberName", h.status,
            (select b.identifier from core.hearing_items hi join core.bills b on b.id = hi.bill_id
              where hi.hearing_id = h.id and hi.bill_id = any($1::uuid[])
              order by array_position($1::uuid[], hi.bill_id), hi.ordinal limit 1) as identifier
       from core.hearings h
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees cm on cm.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
      where h.removed_at is null
        and h.id in (select id from picked)
      order by h.starts_at < now() - interval '3 hours',
               case when h.starts_at >= now() - interval '3 hours' then h.starts_at end,
               h.starts_at desc
      limit $3`,
    [billIds, committeeIds, LIMITS.hearings],
  );
  return rows;
}

function hearingItem(r: HearingSearchRow): SearchItem {
  const past = isPastHearing(r.startsAt);
  const parts = [r.stateName, `${formatDate(r.day)} at ${formatTime(r.startsAt, r.timeZone)}`];
  const status = statusNote(r.status);
  if (status) parts.push(status);
  return {
    kind: "hearings",
    id: r.id,
    href: hearingHref(r, past),
    number: r.identifier,
    title: r.committeeName ? (r.chamberName ? `${r.committeeName} (${r.chamberName})` : r.committeeName) : "Floor session",
    context: parts.join(", "),
  };
}

type OrderSearchRow = { abbr: string; kind: string; stateName: string; number: string; title: string; signedOn: string; status: string };

/**
 * Executive orders by number ("14439", "EO 26-07") or by words in the title, newest first (decision
 * 0598). The table holds a few thousand rows, so the scan is cheap; the statement timeout above bounds it.
 */
async function orders(client: ClientBase, q: string): Promise<OrderSearchRow[]> {
  const m = orderMatch(q, 1);
  const { rows } = await client.query<OrderSearchRow>(
    `select j.abbr, j.kind, j.name as "stateName", o.number, o.title, to_char(o.signed_on, 'YYYY-MM-DD') as "signedOn", o.status
       from core.executive_orders o join core.jurisdictions j on j.id = o.jurisdiction_id
      where j.kind in ('federal', 'state', 'district', 'territory') and ${m.sql}
      order by o.signed_on desc, o.number desc
      limit $${m.params.length + 1}`,
    [...m.params, LIMITS.orders],
  );
  return rows;
}

function orderItem(r: OrderSearchRow): SearchItem {
  const who = r.kind === "federal" ? "The President" : r.stateName;
  return {
    kind: "orders",
    id: `${r.abbr}-${r.number}`,
    href: orderPath(r.abbr, r.number),
    number: r.number,
    title: r.title,
    context: [who, `signed ${formatDate(r.signedOn)}`, statusLabel(r.status)].join(", "),
  };
}

/**
 * Runs each optional group in its own savepoint on the one connection, one group at a time (K-1026,
 * decision 0897). The savepoint goes out with the group's first query only, and the previous group's
 * release rides in the same statement ("release savepoint a; savepoint b"), so a group costs one
 * trip more than its own queries, and a group that sends nothing costs nothing. A failed group rolls
 * back to its savepoint, loses only its own rows, and logs its name (never the query's text). Outside
 * a transaction block (direct test callers) the savepoint fails once and the groups run without one.
 */
export function groupRunner(client: ClientBase) {
  let open: string | null = null;
  let saving = true;
  return async function optionalGroup<T>(name: string, run: (c: ClientBase) => Promise<T[]>): Promise<T[]> {
    let started = false;
    const begin = async () => {
      started = true;
      if (!saving) return;
      try {
        await client.query(open ? `release savepoint ${open}; savepoint ${name}` : `savepoint ${name}`);
        open = name;
      } catch (err) {
        if (open) throw err;
        saving = false;
      }
    };
    const scoped = {
      query: async (...args: unknown[]) => {
        if (!started) await begin();
        return (client.query as (...a: unknown[]) => unknown)(...args);
      },
    } as unknown as ClientBase;
    try {
      return await run(scoped);
    } catch (err) {
      console.error(`search: the ${name} group failed${(err as { code?: string }).code ? ` (${(err as { code?: string }).code})` : ""}`);
      if (started && saving && open === name) await client.query(`rollback to savepoint ${name}`).catch(() => undefined);
      return [];
    }
  };
}

/**
 * Every group for one normalized query (lib/search normalizeQuery), in the dialog's order. Groups
 * with no rows are left out. PACs are not searched: no source fills core.pacs yet and there is no
 * PAC page to open (decision 0041).
 */
export async function searchAll(
  client: ClientBase,
  q: string,
  opts: {
    /** The reader's state from the district cookie: its bills rank first (finding F20). */
    home?: string | null;
  } = {},
): Promise<SearchGroup[]> {
  if (q.length < MIN_QUERY) return [];
  // A slow plan must not hold a Worker or a pooled connection. Local to this read's transaction.
  await client.query("set local statement_timeout = '3s'");
  // A bill number with more words (K-1037): that bill first, then the other words' matches.
  const split = billKeys(q).length ? null : splitBillNumber(q);
  const keys = split?.keys ?? billKeys(q);
  const wordsQ = split?.rest ?? q;
  const exact = await billsByNumber(client, keys, opts.home, split?.rest);
  const optionalGroup = groupRunner(client);
  if (keys[0]?.abbr && exact.length) {
    return [{ kind: "bills", label: GROUP_LABELS.bills, items: exact.map((r) => billItem(r)) }];
  }
  const words = await optionalGroup("search_bills", (client) =>
    billsByWords(client, wordsQ, exact.map((b) => b.id), LIMITS.bills - exact.length, opts.home),
  );
  const bills = [...exact, ...words];
  const matched = await optionalGroup("search_marks", async (client) => [...(await billMatches(client, words, wordsQ))]);
  const matches = new Map(matched);
  // Votes follow the bills a number named; for words, the bills that matched them.
  const votes = await optionalGroup("search_votes", (client) =>
    votesOnBills(client, (exact.length ? exact : bills).map((b) => b.id)),
  );
  // A bill number is not a name: skip the name lookups for one.
  const named = exact.length && keys.length ? [] : await optionalGroup("search_people", (client) => people(client, q));
  const comms = exact.length && keys.length ? [] : await optionalGroup("search_comms", (client) => committees(client, q));
  // Hearings follow the same bills as the votes, and the committees found (K-450).
  const hearings = await optionalGroup("search_hearings", (client) =>
    hearingsFor(
      client,
      (exact.length ? exact : bills).map((b) => b.id),
      comms.map((c) => c.id),
    ),
  );
  // A bill number names no order; a bare number ("14439") or words may.
  const ords = exact.length && keys.some((k) => k.billType !== null)
    ? []
    : await optionalGroup("search_orders", (client) => orders(client, q));
  const key = q.toLowerCase();
  const dashboards = Object.entries({ ...STATE_NAMES, us: "Congress" })
    .filter(([abbr, name]) => abbr === key || name.toLowerCase().includes(key))
    .sort(([a], [b]) => Number(b === key) - Number(a === key))
    .slice(0, LIMITS.dashboards)
    .map(([id, title]): SearchItem => ({ kind: "dashboards", id, title, href: `/dashboards/${id}`, context: "Dashboard" }));
  const statutes = await optionalGroup("search_statutes", (client) => statuteItems(client, q, undefined, LIMITS.statutes));
  let rulesMore: string | null = null;
  const rules = await optionalGroup("search_rules", async (client) => {
    const found = await ruleSearch(client, q, LIMITS.rules);
    rulesMore = found.more;
    return found.items;
  });
  const agencies = await optionalGroup("search_agencies", (client) => agencyItems(client, q, LIMITS.agencies));
  // Organizations and lobbyists with lobbying reports (K-939): names, so not for a bill number.
  const lobbying = exact.length && keys.length ? [] : await optionalGroup("search_lobbying", (client) => searchLobbying(client, q, LIMITS.lobbying));
  const pages = pageItems(q, LIMITS.pages);
  // The lobbying list can show an issue or an organization's name again; a lobbyist alone it cannot.
  const lobbyMore = lobbying.find((r) => r.listHref)?.listHref;
  const lobbyGroup: SearchGroup = {
    kind: "lobbying",
    label: GROUP_LABELS.lobbying,
    ...(lobbyMore ? { more: lobbyMore } : {}),
    items: lobbying.map((r): SearchItem => ({
      kind: "lobbying",
      id: r.id,
      href: r.href ?? (r.kind === "org" ? orgHref(r.id) : filerHref(r.id)),
      title: r.name,
      context: r.context,
      ...(r.kind === "issue" ? {} : { follow: { kind: r.kind === "org" ? ("org" as const) : ("lobbyist" as const), target: r.id } }),
    })),
  };
  // K-1026 (decision 0897): an organization whose name starts with the text puts Lobbying straight
  // after Bills; Pages come next, or first when the text is exactly a page's name.
  const orgFirst = lobbying.some((r) => r.kind === "org" && r.name.toLowerCase().startsWith(key));
  const pageGroup: SearchGroup = { kind: "pages", label: GROUP_LABELS.pages, items: pages.items };
  const groups: SearchGroup[] = [
    ...(pages.exact ? [pageGroup] : []),
    { kind: "bills", label: GROUP_LABELS.bills, items: bills.map((r) => billItem(r, matches.get(r.id))) },
    ...(orgFirst ? [lobbyGroup] : []),
    ...(pages.exact ? [] : [pageGroup]),
    { kind: "statutes", label: GROUP_LABELS.statutes, items: statutes },
    { kind: "rules", label: GROUP_LABELS.rules, items: rules, ...(rulesMore ? { more: rulesMore } : {}) },
    { kind: "agencies", label: GROUP_LABELS.agencies, items: agencies },
    { kind: "dashboards", label: GROUP_LABELS.dashboards, items: dashboards },
    { kind: "votes", label: GROUP_LABELS.votes, items: votes.map(voteItem) },
    { kind: "legislators", label: GROUP_LABELS.legislators, items: named.map(personItem) },
    { kind: "committees", label: GROUP_LABELS.committees, items: comms.map(committeeItem) },
    { kind: "hearings", label: GROUP_LABELS.hearings, items: hearings.map(hearingItem) },
    { kind: "orders", label: GROUP_LABELS.orders, items: ords.map(orderItem) },
    ...(orgFirst ? [] : [lobbyGroup]),
  ];
  return groups.filter((g) => g.items.length > 0);
}
