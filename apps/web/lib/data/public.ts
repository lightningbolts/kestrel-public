// Reads for the public site (spec section 17). Everything here reads core, ingest, and ml only,
// in a read-only transaction with no user (lib/db asUser(null)), so row-level security hides every
// app row and no workspace data can reach a public page.
import { together } from "@/lib/together";
import { appointmentSql, appointmentWhereSql, billLabelSql } from "@/lib/data/billLabel";
import { chamberShortName } from "@/lib/chambers";
import type { ClientBase } from "pg";
import { asUser } from "@/lib/db";
import { billActions, billDetail, billVoteCounts, chambersFor, stageChanges, type Vote } from "@/lib/data/bills";
import { formatTime } from "@/lib/format";
import { parseIdentifier } from "@/lib/identifiers";
import { partyLetter } from "@/lib/party";
import { parseRawSponsor } from "@/lib/sponsors";
import { topicQuery } from "@/lib/bill-filters";
import { LEGISLATURE_FEEDS } from "@/lib/sources";
import { isFinal } from "@/lib/stages";
import { billAfter, billOrder, type BillOrder } from "@/lib/paging";
import { listedRole, seated, sitting } from "@/lib/data/roles";
import { collides, stemCollisionCondition, topicKey } from "@/lib/data/stemCollision";
import { exactPlaceSql } from "@/lib/data/billPlace";
import { knownNumberType, splitNumberWords } from "@/lib/data/numberWords";

/** Run public reads on one read-only connection. Queries run in turn, never in parallel. */
export function withPublic<T>(fn: (client: ClientBase) => Promise<T>): Promise<T> {
  return asUser(null, (_db, client) => fn(client), { readOnly: true });
}

/** The demo state the home page opens on (spec section 2: Washington is the v1 fast state). */
export const HOME_STATE = "wa";

export type Jurisdiction = {
  id: string;
  abbr: string;
  name: string;
  legislatureName: string;
  timezone: string;
};

export async function jurisdiction(client: ClientBase, abbr: string): Promise<Jurisdiction | null> {
  const { rows } = await client.query<Jurisdiction>(
    `select id, abbr, name, legislature_name as "legislatureName", timezone
       from core.jurisdictions where abbr = $1 and kind in ('state', 'district', 'territory', 'federal')`,
    [abbr],
  );
  return rows[0] ?? null;
}

/**
 * The newest finished read of a legislature by one of its bill feeds: the source line of a panel
 * that found nothing, so it says when Kestrel last looked and where instead of "No source is
 * recorded yet." `before` keeps a stored count from citing a read that finished after it.
 */
export async function latestRead(
  client: ClientBase,
  jurisdictionId: string,
  opts: { before?: Date | null } = {},
): Promise<{ adapter: string; asOf: Date } | null> {
  // One lookup per feed on runs_live_read, then the newest of those (K-833, decision 0754). Ordering
  // every run by finished_at walked all 273,000 runs for a legislature no feed reads (Rhode Island)
  // and passed the 2 s statement timeout under load.
  const { rows } = await client.query<{ adapter: string; asOf: Date }>(
    `select f.adapter, r.finished_at as "asOf"
       from unnest($2::text[]) as f(adapter)
       cross join lateral (
         select finished_at from ingest.runs
          where adapter = f.adapter and jurisdiction_id = $1 and kind = 'live'
            and status in ('succeeded', 'partial') and finished_at is not null
            and ($3::timestamptz is null or finished_at <= $3)
          order by finished_at desc limit 1) r
      order by r.finished_at desc, f.adapter limit 1`,
    [jurisdictionId, LEGISLATURE_FEEDS, opts.before ?? null],
  );
  return rows[0] ?? null;
}

/** A stored count's line: where it was counted, when, and the sources the count job cited. */
export type CountedRead = {
  computedAt: Date | string | null;
  sources: { adapter: string | null; asOf: string | null }[];
};

/**
 * Each stored count's sources, with a legislature feed's time moved to its newest successful live
 * run when that check found nothing new (K-425, decision 0483). The dashboards job dates a source
 * by its newest run when it counts, once an hour, but a feed checked every few minutes that finds
 * no change writes nothing (AGENTS.md rule 4), so the count is still current as of that check.
 * A source moves only while no bill of the legislature has changed since the count
 * (`core.bills.changed_at`): a change the count does not yet include keeps the count's time. Only
 * `LEGISLATURE_FEEDS` move: every write they make moves a bill's `changed_at`. Rosters, roll call
 * feeds, and static sources (the census) keep the time the job stored. A failed run, another
 * legislature's run, and a backfill never date a count. One query for every row given, and none
 * when no row cites a feed.
 */
export async function liveReads<T extends CountedRead>(
  client: ClientBase,
  rows: readonly T[],
  /** The row's legislature: its id, or its abbreviation when the row carries no id (the national row). */
  jurisdictionOf: (row: T) => string,
): Promise<T[]> {
  const asks: { i: number; j: string; a: string; t: string }[] = [];
  const index = new Map<string, number>();
  const keyOf = (r: T, adapter: string) => `${jurisdictionOf(r)}\n${adapter}\n${new Date(r.computedAt!).toISOString()}`;
  for (const r of rows) {
    if (!r.computedAt) continue;
    for (const s of r.sources) {
      if (!s.adapter || !LEGISLATURE_FEEDS.includes(s.adapter)) continue;
      const key = keyOf(r, s.adapter);
      if (index.has(key)) continue;
      index.set(key, asks.length);
      asks.push({ i: asks.length, j: jurisdictionOf(r), a: s.adapter, t: new Date(r.computedAt).toISOString() });
    }
  }
  if (asks.length === 0) return [...rows];
  // K-425: per (legislature, feed, count time), the newest succeeded live run after the count,
  // when no bill of the legislature changed after it. runs_succeeded_jurisdiction serves the run
  // (its key is coalesce(jurisdiction_id, ''), so the lookup is written that way; j.id is never
  // null, so the rows are the same; K-720), bills_jur_changed the change mark.
  const { rows: moved } = await client.query<{ i: number; asOf: Date }>(
    `select x.i, r.finished_at as "asOf"
       from jsonb_to_recordset($1::jsonb) as x(i int, j text, a text, t timestamptz)
       cross join lateral (
         select j.id from core.jurisdictions j where j.id = x.j or j.abbr = x.j
          order by j.id = x.j desc, j.kind = any($2::text[]) desc limit 1) j
       cross join lateral (
         select r.finished_at from ingest.runs r
          where r.adapter = x.a and r.status = 'succeeded' and r.finished_at > x.t
            and coalesce(r.jurisdiction_id, '') = j.id and r.kind = 'live'
          order by r.finished_at desc limit 1) r
      where not exists (select 1 from core.bills b where b.jurisdiction_id = j.id and b.changed_at > x.t)`,
    [JSON.stringify(asks), ["federal", "state", "district", "territory"]],
  );
  const at = new Map(moved.map((m) => [m.i, new Date(m.asOf)]));
  return rows.map((r) => {
    if (!r.computedAt) return r;
    let changed = false;
    const sources = r.sources.map((s) => {
      const i = s.adapter ? index.get(keyOf(r, s.adapter)) : undefined;
      const later = i === undefined ? undefined : at.get(i);
      if (!later || (s.asOf && new Date(s.asOf).getTime() >= later.getTime())) return s;
      changed = true;
      return { ...s, asOf: later.toISOString() };
    });
    return changed ? { ...r, sources } : r;
  });
}

/** Re-read jobs (decision 0400) and the live feed whose source they re-read. */
export const REREAD_FEED: Record<string, string> = { "congress-renormalize": "govinfo-billstatus" };

/**
 * When Kestrel last read a row's source: the newest finished succeeded run of the row's adapter
 * for the row's legislature or for no legislature, as SQL. Each is the first entry of
 * runs_succeeded_jurisdiction, keyed by coalesce(jurisdiction_id, ''), so the "no legislature"
 * read is an equality too (an `is null` read let the planner walk the adapter's runs of every
 * legislature instead); `greatest` skips the one that found none. The one read it replaces,
 * `x.jurisdiction_id = j or x.jurisdiction_id is null`, walked the adapter's runs newest first
 * until one matched, a heap page a run, for every row of a list (K-430, decision 0500). Null when
 * the adapter or both reads are null, as before. No jurisdiction id is ''.
 */
export function runAsOfSql(adapter: string, jurisdiction: string): string {
  // A one-off re-read of stored payloads writes rows under its own adapter name but checks no
  // source; the row's freshness is its feed's, which keeps checking it (K-454, decision 0512).
  const feed = `(case ${adapter} ${Object.entries(REREAD_FEED)
    .map(([reread, live]) => `when '${reread}' then '${live}'`)
    .join(" ")} else ${adapter} end)`;
  const newest = (key: string) =>
    `(select max(x.finished_at) from ingest.runs x where x.status = 'succeeded' and x.adapter = ${feed}` +
    ` and coalesce(x.jurisdiction_id, '') = ${key})`;
  return `greatest(${newest(jurisdiction)}, ${newest("''")})`;
}

/** The newest finished read of any legislature's bill feed: an empty national panel's source line (decision 0153). */
export async function latestReadNational(client: ClientBase): Promise<{ adapter: string; asOf: Date } | null> {
  const { rows } = await client.query<{ adapter: string; asOf: Date }>(
    `select adapter, finished_at as "asOf" from ingest.runs
      where kind = 'live' and status in ('succeeded', 'partial') and adapter = any($1::text[]) and finished_at is not null
      order by finished_at desc limit 1`,
    [LEGISLATURE_FEEDS],
  );
  return rows[0] ?? null;
}

export async function jurisdictionsWithBills(client: ClientBase): Promise<Jurisdiction[]> {
  const { rows } = await client.query<Jurisdiction>(
    `select j.id, j.abbr, j.name, j.legislature_name as "legislatureName", j.timezone
       from core.jurisdictions j
      where j.kind in ('state', 'district', 'territory', 'federal')
        and exists (select 1 from core.bills b where b.jurisdiction_id = j.id)
      order by j.kind = 'federal' desc, j.name`,
  );
  return rows;
}

export type Session = {
  id: string;
  identifier: string;
  name: string;
  startDate: string | null;
};

/**
 * The newest numbering session (biennium or Congress) of a jurisdiction. Some sources load a
 * biennium with no start date, so an undated '2025-2026' counts as starting 1 January 2025.
 */
export async function currentSession(client: ClientBase, jurisdictionId: string): Promise<Session | null> {
  const { rows } = await client.query<Session>(
    `select id, identifier, name, start_date as "startDate" from core.sessions
      where jurisdiction_id = $1 and kind in ('biennium', 'congress', 'regular') and parent_id is null
      order by coalesce(start_date, case when identifier ~ '^[0-9]{4}' then make_date(left(identifier, 4)::int, 1, 1) end)
               desc nulls last, identifier desc
      limit 1`,
    [jurisdictionId],
  );
  return rows[0] ?? null;
}

/**
 * The session a bill's page treats as current (decision 0401): the bill's own session when it is
 * a child (a year) of the current session, such as a Hawaii resolution of 2026 under 2025-2026,
 * otherwise the current session. Null when the legislature has no current session.
 */
export async function currentSessionForBill(
  client: ClientBase,
  jurisdictionId: string,
  billId: string,
): Promise<string | null> {
  const current = await currentSession(client, jurisdictionId);
  if (!current) return null;
  const { rows } = await client.query<{ identifier: string }>(
    `select s.identifier from core.bills b join core.sessions s on s.id = b.session_id
      where b.id = $1 and s.parent_id = $2`,
    [billId, current.id],
  );
  return rows[0]?.identifier ?? current.identifier;
}

/** "/bills/wa/2025-2026/hb-1234": the public address of a bill. */
export function billPath(abbr: string, session: string, billType: string, baseNumber: number): string {
  return `/bills/${abbr}/${session}/${billType.toLowerCase()}-${baseNumber}`;
}

export const BILL_PATH_SQL = `'/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number`;

/** "hb-1234" to the bill type and number. Washington prefixes are not part of the key (rule 6). */
export function parseBillSlug(slug: string): { billType: string; baseNumber: number } | null {
  const m = /^([a-z][a-z0-9]{0,19})-(\d{1,9})$/.exec(slug.toLowerCase());
  if (!m) return null;
  return { billType: m[1]!.toUpperCase(), baseNumber: Number(m[2]) };
}

export async function billIdByKey(
  client: ClientBase,
  abbr: string,
  session: string,
  slug: string,
): Promise<string | null> {
  const key = parseBillSlug(slug);
  if (!key || !/^[a-z]{2}$/.test(abbr)) return null;
  const { rows } = await client.query<{ id: string }>(
    `select b.id from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where j.abbr = $1 and j.kind in ('state', 'district', 'territory', 'federal')
        and s.identifier = $2 and b.bill_type = $3 and b.base_number = $4 and b.removed_at is null`,
    [abbr, session, key.billType, key.baseNumber],
  );
  return rows[0]?.id ?? null;
}

/**
 * The term a carried-over bill moved to (decisions 0389 and 0401): when `session` is a year (a
 * child session) whose parent term holds the bill, the term's identifier, so the year's address
 * redirects to the term's. Null otherwise. Asked only after `billIdByKey` finds nothing.
 */
export async function billTermByKey(
  client: ClientBase,
  abbr: string,
  session: string,
  slug: string,
): Promise<string | null> {
  const key = parseBillSlug(slug);
  if (!key || !/^[a-z]{2}$/.test(abbr)) return null;
  const { rows } = await client.query<{ identifier: string }>(
    `select t.identifier from core.sessions y
       join core.jurisdictions j on j.id = y.jurisdiction_id
       join core.sessions t on t.id = y.parent_id
       join core.bills b on b.session_id = t.id
      where j.abbr = $1 and j.kind in ('state', 'district', 'territory', 'federal')
        and y.identifier = $2 and b.bill_type = $3 and b.base_number = $4 and b.removed_at is null`,
    [abbr, session, key.billType, key.baseNumber],
  );
  return rows[0]?.identifier ?? null;
}

export type BillListRow = {
  id: string;
  identifier: string;
  title: string;
  stage: string;
  introducedOn: string | null;
  lastActionOn: string | null;
  lastAction: string | null;
  abbr: string;
  path: string;
};

/**
 * The bill keys a search could name: Washington's rule (version prefixes dropped) for Washington
 * rows, the plain type and number for every other legislature. A state filter keeps only its own.
 */
export function billNumberKeys(
  q: string,
  abbr: string | null | readonly string[],
): { wa: boolean; billType: string; baseNumber: number }[] {
  // Several legislatures: Washington's form if Washington is among them, the plain form if any
  // other is. None: both.
  const abbrs = abbr === null ? [] : typeof abbr === "string" ? [abbr] : abbr;
  const keys: { wa: boolean; billType: string; baseNumber: number }[] = [];
  const wa = abbrs.length === 0 || abbrs.includes("wa") ? parseIdentifier(q, "wa") : null;
  if (wa) keys.push({ wa: true, billType: wa.billType, baseNumber: wa.baseNumber });
  const others = abbrs.filter((a) => a !== "wa");
  const other = abbrs.length === 0 || others.length ? parseIdentifier(q, others.length === 1 ? others[0]! : "us") : null;
  if (other)
    keys.push({
      wa: false,
      billType: other.billType,
      baseNumber: other.baseNumber,
    });
  return keys;
}

/**
 * The filters a bill list query takes. The page checks each one first (lib/bill-filters.ts). A
 * list filter matches any of its values; an empty list does not filter. Different filters must all
 * match.
 */
export type BillListFilters = {
  /** Legislature codes. */
  abbrs?: readonly string[];
  /** A session identifier of the one legislature in `abbrs`; ignored with none or several. */
  session?: string | null;
  /**
   * The sessions listed with `session` (decision 0401): its parent term, or its child years, that
   * hold bills, from the filter menus. Empty for most sessions, which keeps the one-session plan.
   */
  sessionFamily?: readonly string[];
  q?: string | null;
  chamber?: "lower" | "upper" | null;
  /** Open Civic Data classifications: bills whose classification includes any of them. */
  billTypes?: readonly string[];
  stages?: readonly string[];
  /** Values of BILL_TOPICS (decision 0066): bills whose search text matches any topic's words. */
  topics?: readonly string[];
  /** Bills that carry any of these subjects. */
  subjects?: readonly string[];
  /**
   * Person ids: bills one of them is prime sponsor of, or with `sponsorRole` "any" prime sponsor or
   * cosponsor of, or with "cosponsor" a cosponsor of.
   */
  sponsors?: readonly string[];
  sponsorRole?: "primary" | "any" | "cosponsor";
  /** Bills whose matched sponsors include both a Democrat and a Republican (decision 0407). */
  bipartisan?: boolean;
  /** Last action on or after, and on or before, these days. */
  from?: string | null;
  to?: string | null;
};

export const LEGISLATURE_KINDS = "kind in ('state', 'district', 'territory', 'federal')";

/**
 * One legislature's id from its abbreviation `abbr` (a placeholder or literal). An abbreviation is
 * unique only within a kind (jurisdictions_abbr), so a state and a district may share one; a bare
 * scalar subquery then fails with "more than one row". The aggregate returns exactly one row by
 * design: the state when there is one, else the first other kind by id. It stays a scalar, so
 * Postgres compares `jurisdiction_id` with a constant and the list indexes deliver their order
 * without a sort (migration 0004), which `= any(array(...))` does not.
 */
export function legislatureIdSql(abbr: string): string {
  return `(select substr(min(case when kind = 'state' then '0' else '1' end || id), 2)
             from core.jurisdictions where abbr = ${abbr} and ${LEGISLATURE_KINDS})`;
}

/**
 * The where clause of a bill list, adding its values to `params`. One legislature or several
 * come from an array subquery (`= any(array(...))`), which Postgres reads once before the scan and
 * compares as constants, so the list indexes apply (migration 0004). A scalar subquery would fail
 * when two kinds share an abbreviation. Several values of one filter go in as one array
 * parameter, so the statement's shape depends only on which filters are set.
 */
export function billListWhere(f: BillListFilters, params: unknown[]): string[] {
  const p = (v: unknown) => {
    params.push(v);
    return `$${params.length}`;
  };
  const where: string[] = ["b.removed_at is null"];
  // Appointments are confirmations, not bills, so they stay out of every list that does not ask for
  // them by type or by search (K-596, decision 0624). Choosing Type: Appointment, or searching for
  // one by its number or name, keeps the exclusion off.
  if (!(f.billTypes ?? []).includes("appointment") && !f.q?.trim()) where.push(`not ${appointmentSql("b")}`);
  const abbrs = f.abbrs ?? [];
  if (abbrs.length === 1) {
    const jur = legislatureIdSql(p(abbrs[0]));
    // A session belongs to one legislature, so it replaces the legislature's condition: with both,
    // Postgres multiplies their shares, expects a few rows, and sorts them instead of reading the
    // per-session index in order (migration 0007, decision 0059).
    if (f.session && f.sessionFamily?.length) {
      // A term and its years (decision 0401): a carried-over bill sits in the term and a Hawaii
      // resolution in its year, and a filter on either lists both.
      where.push(
        `b.session_id = any(array(select id from core.sessions where jurisdiction_id = ${jur} and identifier = any(${p([f.session, ...f.sessionFamily])}::text[])))`,
      );
    } else if (f.session) {
      where.push(
        `b.session_id = (select id from core.sessions where jurisdiction_id = ${jur} and identifier = ${p(f.session)})`,
      );
    } else {
      where.push(`b.jurisdiction_id = ${jur}`);
    }
  } else if (abbrs.length > 1) {
    where.push(
      `b.jurisdiction_id = any(array(select id from core.jurisdictions where abbr = any(${p(abbrs)}::text[]) and ${LEGISLATURE_KINDS}))`,
    );
  }
  if (f.chamber) where.push(`b.origin_chamber_id in (select id from core.chambers where kind = ${p(f.chamber)})`);
  // Overlap (&&) on the GIN index: the classification includes any of the types.
  if (f.billTypes?.length) where.push(`b.classification && ${p(f.billTypes)}::text[]`);
  if (f.stages?.length) where.push(`b.stage = any(${p(f.stages)}::text[])`);
  // Each topic's query is a constant from BILL_TOPICS, never the reader's text; several join with
  // "|" into one query, so one GIN lookup finds a match for any of them. When any chosen topic's
  // own query collides (K-1045, decision 0916), keep only bills that also pass the collision rule
  // against the same joined query, so a bill matching another chosen topic stays.
  const topics = (f.topics ?? []).map(topicQuery).filter((t): t is string => t !== null);
  if (topics.length) {
    const query = `to_tsquery('english', ${p(topics.map((t) => `(${t})`).join(" | "))})`;
    const search = `b.search @@ ${query}`;
    const collision = topics.some((t) => collides(t)) ? stemCollisionCondition("b", query) : null;
    where.push(collision ? `(${search} and ${collision})` : search);
  }
  if (f.subjects?.length) where.push(`b.subjects && ${p(f.subjects)}::text[]`);
  if (f.sponsors?.length) {
    const kinds =
      f.sponsorRole === "any" ? "('primary', 'cosponsor')" : f.sponsorRole === "cosponsor" ? "('cosponsor')" : "('primary')";
    where.push(
      `b.id in (select sp.bill_id from core.bill_sponsors sp
                 where sp.person_id = any(${p(f.sponsors)}::uuid[]) and sp.kind in ${kinds} and sp.removed_on is null)`,
    );
  }
  if (f.bipartisan) {
    // The dashboard's bipartisan rule (ml dashboards metrics.bipartisan, decision 0407): among the
    // bill's prime sponsors and cosponsors matched to members, one is a Democrat and one a
    // Republican, each by their role in this legislature on the day the bill was introduced (today
    // when it has no date), else their latest role.
    where.push(
      `(select bool_or(x.party = 'D') and bool_or(x.party = 'R')
          from (select (select case when r.party ilike 'dem%' then 'D' when r.party ilike 'rep%' then 'R' end
                          from core.person_roles r join core.chambers rc on rc.id = r.chamber_id
                         where r.person_id = sp.person_id and rc.jurisdiction_id = b.jurisdiction_id
                         order by (r.start_date <= coalesce(b.introduced_on, current_date)
                                   and (r.end_date is null or r.end_date > coalesce(b.introduced_on, current_date))) desc,
                                  r.start_date desc
                         limit 1) as party
                  from core.bill_sponsors sp
                 where sp.bill_id = b.id and sp.person_id is not null and sp.removed_on is null
                   and sp.kind in ('primary', 'cosponsor')) x)`,
    );
  }
  // Written on the indexed sort key, so a date range bounds the scan in latest-action order.
  // `> '-infinity'` leaves out bills with no action, which no range includes.
  const lastAction = "coalesce(b.last_action_on, '-infinity'::date)";
  if (f.from) where.push(`${lastAction} >= ${p(f.from)}::date`);
  if (f.to) where.push(`${lastAction} <= ${p(f.to)}::date and ${lastAction} > '-infinity'::date`);
  if (f.q && f.q.trim()) {
    const raw = f.q.trim().slice(0, 200);
    const n = p(raw);
    // K-1040: keep the indexed search arm, and when the housing/house stem collision applies
    // (stemCollision.ts, decision 0910) also require that rewriting house, houses and housed
    // leaves a match. A bill-number match below is still a match on its own. The check stays
    // inside a `case` so Postgres does not read every stem match (decision 0910).
    // K-1037 (decision 0907): a bill number with more words, by the rule global search reads
    // (numberWords.ts). The other words match as any search does, and a bill with the number matches
    // when it also holds them, in its search text or its short title (which `bills.search` leaves
    // out). The arms read the key's indexes and bills_search, so the list stays a bitmap of them.
    // Without a number and words, the statement is the one before.
    const split = splitNumberWords(raw);
    const words = split ? p(split.rest) : n;
    const query = `websearch_to_tsquery('english', ${words})`;
    const search = `b.search @@ ${query}`;
    const collision = collides(split ? split.rest : raw) ? stemCollisionCondition("b", query) : null;
    const textMatch = collision ? `(${search} and ${collision})` : search;
    const match = [
      textMatch,
      // Served by bills_identifier_compact (decision 0148), so a word search still reads the
      // search index instead of every bill.
      `upper(replace(b.identifier, ' ', '')) = upper(replace(${n}, ' ', ''))`,
    ];
    // A bill number matches on the key, not the printed identifier (AGENTS.md rule 6). In
    // Washington "ESSB 5001" names the bill stored as SB 5001, so its version prefix comes off.
    for (const key of billNumberKeys(f.q.trim().slice(0, 200), abbrs)) {
      const wa = `b.jurisdiction_id ${key.wa ? "in" : "not in"} (select id from core.jurisdictions where abbr = 'wa')`;
      match.push(`(${wa} and b.bill_type = ${p(key.billType)} and b.base_number = ${p(key.baseNumber)})`);
    }
    if (split) {
      const numbers = billNumberKeys(split.number, abbrs)
        .filter(knownNumberType)
        .map((key) => {
          const wa = `b.jurisdiction_id ${key.wa ? "in" : "not in"} (select id from core.jurisdictions where abbr = 'wa')`;
          return `(${wa} and b.bill_type = ${p(key.billType)} and b.base_number = ${p(key.baseNumber)})`;
        });
      const holds = `(${search} or to_tsvector('english', coalesce(b.short_title, '')) @@ ${query})`;
      if (numbers.length) match.push(`((${numbers.join(" or ")}) and ${holds}${collision ? ` and ${collision}` : ""})`);
    }
    where.push(`(${match.join(" or ")})`);
  }
  return where;
}

/**
 * The condition for bills `b` (in jurisdiction `j`) that match search words or a bill number,
 * appending its values to `params`. A bill number matches on the key, not the printed identifier
 * (AGENTS.md rule 6): in Washington "ESSB 5001" names the bill stored as SB 5001, so its version
 * prefix comes off.
 */
export function billSearchSql(raw: string, abbr: string | null, params: unknown[]): string {
  const q = raw.trim().slice(0, 200);
  // A number copied from a vote row may lead with its type ("Appointment AM 1040505", billLabelSql).
  const number = q.replace(/^(?:appointment|nomination)\s+/i, "");
  params.push(q, number);
  const n = params.length - 1;
  const query = `websearch_to_tsquery('english', $${n})`;
  const search = `b.search @@ ${query}`;
  const match = [
    collides(q) ? `(${search} and ${stemCollisionCondition("b", query)})` : search,
    `upper(replace(b.identifier, ' ', '')) = upper(replace($${n + 1}, ' ', ''))`,
  ];
  for (const key of billNumberKeys(number, abbr)) {
    params.push(key.billType, key.baseNumber);
    match.push(
      `(${key.wa ? "j.abbr = 'wa'" : "j.abbr <> 'wa'"} and b.bill_type = $${params.length - 1} and b.base_number = $${params.length})`,
    );
  }
  return `(${match.join(" or ")})`;
}

/** True when a list is chosen by legislatures, and a session of one, and nothing else. */
function onlyByLegislature(f: BillListFilters): boolean {
  return !(
    (f.q && f.q.trim()) ||
    f.chamber ||
    f.billTypes?.length ||
    f.stages?.length ||
    f.topics?.length ||
    f.subjects?.length ||
    f.sponsors?.length ||
    f.bipartisan ||
    f.from ||
    f.to
  );
}

/**
 * An array of the jurisdictions `g` chosen by `scope` that have no stored count yet (a legislature
 * added since the dashboards job last ran). Their bills are counted live and added to the stored
 * counts of the rest, so they are never left out of a total and the rest are never counted again
 * (decision 0390). A jurisdiction with no bills costs one empty index lookup.
 */
export function uncountedJurisdiction(scope: string): string {
  return `array(select g.id from core.jurisdictions g
                 where ${scope}
                   and not exists (select 1 from ml.bill_counts c where c.jurisdiction_id = g.id))`;
}

/**
 * The total of a list chosen only by legislature or session, from the counts the dashboards job
 * keeps (ml.bill_counts, decision 0148) plus a live count of only the legislatures it has not
 * counted yet (decision 0390). Null for any other list, or for one session with no stored count,
 * so the caller counts the bills.
 */
async function countedBills(client: ClientBase, f: BillListFilters): Promise<number | null> {
  if (!onlyByLegislature(f)) return null;
  const abbrs = f.abbrs ?? [];
  // The stored counts include appointments. A list that leaves them out must take them off its
  // stored total, or its count line disagrees with the rows under it (K-596, decision 0624).
  const excludeAppointments = !(f.billTypes ?? []).includes("appointment");
  if (abbrs.length === 1 && f.session) {
    // The session and its term's relatives that hold bills (decision 0401); counted only when
    // every one of them has a stored count, else the caller counts the bills.
    const family = [f.session, ...(f.sessionFamily ?? [])];
    const { rows } = await client.query<{ n: number; rows: number }>(
      `select coalesce(sum(c.bills), 0)::int as n, count(*)::int as rows
         from ml.bill_counts c
         join core.jurisdictions j on j.id = c.jurisdiction_id
         join core.sessions s on s.id = c.session_id
        where j.abbr = $1 and j.${LEGISLATURE_KINDS} and s.identifier = any($2::text[])`,
      [abbrs[0], family],
    );
    const row = rows[0];
    if (!row || row.rows !== family.length) return null;
    if (!excludeAppointments) return row.n;
    const appointments = await client.query<{ n: number }>(
      `select count(*)::int as n from core.bills b
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where j.abbr = $1 and j.${LEGISLATURE_KINDS} and s.identifier = any($2::text[])
          and b.removed_at is null and ${appointmentWhereSql("b")}`,
      [abbrs[0], family],
    );
    return Math.max(0, row.n - (appointments.rows[0]?.n ?? 0));
  }
  // The same legislatures the live count reads: the named ones, or every jurisdiction.
  const params: unknown[] = [];
  let where = "";
  let scope = "true";
  if (abbrs.length) {
    params.push([...abbrs]);
    where = `where j.abbr = any($1::text[]) and j.${LEGISLATURE_KINDS}`;
    scope = `g.abbr = any($1::text[]) and g.${LEGISLATURE_KINDS}`;
  }
  // The live part reads the uncounted legislatures' own index entries (bills_list_number), never
  // the other legislatures' bills.
  const { rows } = await client.query<{ n: number }>(
    `select (select coalesce(sum(c.bills), 0)
               from ml.bill_counts c join core.jurisdictions j on j.id = c.jurisdiction_id ${where})::int
          + (select count(*) from core.bills b
              where b.jurisdiction_id = any(${uncountedJurisdiction(scope)}) and b.removed_at is null)::int as n`,
    params,
  );
  const n = rows[0]?.n ?? 0;
  if (!excludeAppointments) return n;
  const appointments = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
      where ${abbrs.length ? "j.abbr = any($1::text[]) and " : ""}j.${LEGISLATURE_KINDS}
        and b.removed_at is null and ${appointmentWhereSql("b")}`,
    abbrs.length ? [[...abbrs]] : [],
  );
  return Math.max(0, n - (appointments.rows[0]?.n ?? 0));
}

/**
 * True when a list is chosen only by what ml.bill_facet_counts holds: legislatures, a session of
 * one, origin chamber, bill types, and stages (K-647).
 */
function onlyByFacets(f: BillListFilters): boolean {
  return !(
    (f.q && f.q.trim()) ||
    f.topics?.length ||
    f.subjects?.length ||
    f.sponsors?.length ||
    f.bipartisan ||
    f.from ||
    f.to
  );
}

/**
 * The total of a list chosen only by legislature, session, chamber, bill type, and stage, from the
 * per-facet counts the dashboards job keeps (ml.bill_facet_counts, K-647) plus a live count of
 * only the legislatures it has not counted yet, as countedBills does (decision 0390). Each stored
 * row holds its bills' whole classification, so a type filter (an overlap, as in billListWhere)
 * and the appointment rule (decision 0624) select the same bills the list pages through. Null for
 * any other list, or for a session with no stored rows, so the caller counts the bills.
 */
async function facetCountedBills(client: ClientBase, f: BillListFilters): Promise<number | null> {
  if (!onlyByFacets(f)) return null;
  const abbrs = f.abbrs ?? [];
  const params: unknown[] = [];
  const p = (v: unknown) => {
    params.push(v);
    return `$${params.length}`;
  };
  // The same conditions as billListWhere, on the stored rows `c`.
  const facet: string[] = [];
  if (!(f.billTypes ?? []).includes("appointment")) facet.push(`not ${appointmentSql("c")}`);
  if (f.chamber) facet.push(`c.chamber = ${p(f.chamber)}`);
  if (f.billTypes?.length) facet.push(`c.classification && ${p(f.billTypes)}::text[]`);
  if (f.stages?.length) facet.push(`c.stage = any(${p(f.stages)}::text[])`);
  const matches = facet.length ? facet.join(" and ") : "true";
  if (abbrs.length === 1 && f.session) {
    // Counted only when every session of the family has stored rows (decision 0401); a session
    // with bills always has at least one.
    const family = [f.session, ...(f.sessionFamily ?? [])];
    const { rows } = await client.query<{ n: number; sessions: number }>(
      `select coalesce(sum(c.bills) filter (where ${matches}), 0)::int as n, count(distinct c.session_id)::int as sessions
         from ml.bill_facet_counts c
         join core.jurisdictions j on j.id = c.jurisdiction_id
         join core.sessions s on s.id = c.session_id
        where j.abbr = ${p(abbrs[0])} and j.${LEGISLATURE_KINDS} and s.identifier = any(${p(family)}::text[])`,
      params,
    );
    const row = rows[0];
    return row && row.sessions === family.length ? row.n : null;
  }
  const named = abbrs.length ? p([...abbrs]) : null;
  const { rows } = await client.query<{ n: number; uncounted: string[] }>(
    `select (select coalesce(sum(c.bills), 0) from ml.bill_facet_counts c
              join core.jurisdictions j on j.id = c.jurisdiction_id
             where ${named ? `j.abbr = any(${named}::text[]) and j.${LEGISLATURE_KINDS} and ` : ""}${matches})::int as n,
            array(select g.id from core.jurisdictions g
                   where ${named ? `g.abbr = any(${named}::text[]) and g.${LEGISLATURE_KINDS} and ` : ""}
                         not exists (select 1 from ml.bill_facet_counts c where c.jurisdiction_id = g.id)) as uncounted`,
    params,
  );
  const n = rows[0]?.n ?? 0;
  const uncounted = rows[0]?.uncounted ?? [];
  if (!uncounted.length) return n;
  // The legislatures with no stored rows (no bills, or added since the job last ran), counted live
  // from their own index entries: the fence (offset 0) keeps Postgres from reading the other
  // legislatures' bills through a filter's index.
  const live: unknown[] = [uncounted];
  const where = billListWhere(f, live);
  const counted = await client.query<{ n: number }>(
    `select count(*)::int as n
       from (select * from core.bills where jurisdiction_id = any($1::text[]) and removed_at is null offset 0) b
      where ${where.join(" and ")}`,
    live,
  );
  return n + (counted.rows[0]?.n ?? 0);
}

/**
 * The total of a list chosen only by last-action dates, and by legislatures if any. It names the
 * plain `last_action_on`, so `bills_count_by_date` alone answers it: Postgres reads the bills
 * themselves for a condition on an index's expression, 22,000 pages for one year, which passed the
 * 5 s statement ceiling (K-1011, decision 0888). Null for any other list.
 */
async function dateCountedBills(client: ClientBase, f: BillListFilters): Promise<number | null> {
  if (!(f.from || f.to) || f.session || !onlyByLegislature({ ...f, from: undefined, to: undefined })) return null;
  const params: unknown[] = [];
  const p = (v: unknown) => {
    params.push(v);
    return `$${params.length}`;
  };
  const where = ["b.removed_at is null", `not ${appointmentSql("b")}`, "b.last_action_on > '-infinity'::date"];
  if (f.from) where.push(`b.last_action_on >= ${p(f.from)}::date`);
  if (f.to) where.push(`b.last_action_on <= ${p(f.to)}::date`);
  // The same legislatures as billListWhere: one abbreviation names one legislature.
  if (f.abbrs?.length === 1) where.push(`b.jurisdiction_id = ${legislatureIdSql(p(f.abbrs[0]))}`);
  else if (f.abbrs?.length) {
    where.push(
      `b.jurisdiction_id = any(array(select id from core.jurisdictions where abbr = any(${p([...f.abbrs])}::text[]) and ${LEGISLATURE_KINDS}))`,
    );
  }
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b where ${where.join(" and ")}`,
    params,
  );
  return rows[0]?.n ?? 0;
}

/** The one topic of a list chosen by a topic, and by legislatures if any, and nothing else. */
function onlyTopic(f: BillListFilters): { topic: string; query: string; key: string } | null {
  const query = f.topics?.length === 1 ? topicQuery(f.topics[0]) : null;
  return query && !f.session && onlyByLegislature({ ...f, topics: undefined })
    ? { topic: f.topics![0]!, query, key: topicKey(query) }
    : null;
}

/**
 * The total of a list chosen by one topic, and by legislatures if any, from the counts the
 * dashboards job keeps (ml.bill_topic_counts, K-1033, decision 0904), plus a live count of the
 * legislatures it has not counted. A row counted with other words than the topic has now does not
 * count. Null for any other list, or with nothing stored, so the caller counts the bills.
 */
async function topicCountedBills(client: ClientBase, f: BillListFilters): Promise<number | null> {
  const only = onlyTopic(f);
  if (!only) return null;
  const params: unknown[] = [only.topic, only.key];
  let scope = "";
  // The same legislatures as billListWhere: one abbreviation names one legislature.
  if (f.abbrs?.length === 1) {
    params.push(f.abbrs[0]);
    scope = `g.id = ${legislatureIdSql("$3")} and `;
  } else if (f.abbrs?.length) {
    params.push([...f.abbrs]);
    scope = `g.abbr = any($3::text[]) and g.${LEGISLATURE_KINDS} and `;
  }
  const { rows } = await client.query<{ n: number | null; uncounted: string[] }>(
    `with c as materialized (select jurisdiction_id, bills from ml.bill_topic_counts where topic = $1 and query = $2)
     select (select sum(c.bills)::int from core.jurisdictions g join c on ${scope}c.jurisdiction_id = g.id) as n,
            array(select g.id from core.jurisdictions g
                   where ${scope}not exists (select 1 from c where c.jurisdiction_id = g.id)
                     and exists (select 1 from core.bills b where b.jurisdiction_id = g.id and b.removed_at is null)) as uncounted`,
    params,
  );
  const n = rows[0]?.n ?? null;
  const uncounted = rows[0]?.uncounted ?? [];
  if (n === null || !uncounted.length) return n;
  const live: unknown[] = [uncounted];
  const where = billListWhere({ topics: f.topics }, live);
  const counted = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b where b.jurisdiction_id = any($1::text[]) and ${where.join(" and ")}`,
    live,
  );
  return n + (counted.rows[0]?.n ?? 0);
}

/** Spare rows read past a topic's first page, for bills removed since the topic was counted. */
const TOPIC_SPARE = 10;

/**
 * For a list of one topic in every legislature: whether it has more than SORT_LIMIT bills, and the
 * last-action day by which its newest `limit` bills had all acted when the job last counted
 * (ml.bill_topic_counts). No day while a legislature with bills is still uncounted: the days of the
 * others alone could start years back. Null for any other list, or with nothing stored.
 */
async function storedTopic(
  client: ClientBase,
  f: BillListFilters,
  limit: number,
): Promise<{ common: boolean; since: string | null } | null> {
  const only = f.abbrs?.length ? null : onlyTopic(f);
  if (!only) return null;
  const { rows } = await client.query<{ n: number | null; days: number; since: string | null; partial: boolean }>(
    `with c as materialized (select jurisdiction_id, bills, newest from ml.bill_topic_counts where topic = $1 and query = $2),
          d as (select x.day, row_number() over (order by x.day desc) as k from c cross join lateral unnest(c.newest) as x(day))
     select (select sum(bills)::int from c) as n, count(*)::int as days, min(d.day)::text as since,
            exists (select 1 from core.jurisdictions g
                     where not exists (select 1 from c where c.jurisdiction_id = g.id)
                       and exists (select 1 from core.bills b where b.jurisdiction_id = g.id and b.removed_at is null)) as partial
       from d where d.k <= $3::int`,
    [only.topic, only.key, limit + TOPIC_SPARE],
  );
  const row = rows[0];
  if (!row || row.n === null) return null;
  return { common: row.n > SORT_LIMIT, since: row.days >= limit && !row.partial ? row.since : null };
}

/** How many bills a filtered list holds, for the pager's total and the filter sentence. */
export async function countBills(client: ClientBase, f: BillListFilters = {}): Promise<number> {
  const counted =
    (await countedBills(client, f)) ??
    (await facetCountedBills(client, f)) ??
    (await topicCountedBills(client, f)) ??
    (await dateCountedBills(client, f));
  if (counted !== null) return counted;
  const params: unknown[] = [];
  const where = billListWhere(f, params);
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n from core.bills b where ${where.join(" and ")}`,
    params,
  );
  return rows[0]?.n ?? 0;
}

/**
 * A filtered list with at most this many matches is read from the filters' indexes and sorted; one
 * with more walks the order's index until a page is full (decision 0284).
 */
export const SORT_LIMIT = 2000;

/** The columns of core.bills a bill list row, its order, and its path read. */
const LIST_COLUMNS =
  "b.id, b.identifier, b.short_title, b.title, b.stage, b.introduced_on, b.last_action_on, " +
  "b.jurisdiction_id, b.session_id, b.bill_type, b.base_number";

/** The search words as a query, in Postgres's own words and stems (the same as billListWhere). */
const SEARCH_QUERY = (n: string) => `websearch_to_tsquery('english', ${n})`;

/**
 * Best match (K-967, decision 0866): ranked as topicBills ranks, with a bill-number match first.
 * A bill whose key or identifier matches the search comes first, then a bill whose shown title
 * holds every search word, then the search vector's rank, then the latest action, then the id.
 * A bill-number match has no text rank of its own (K-1040): its `hit` is false and its `rank` is
 * 0. Its `num` is its place by the shared rule (lib/data/billPlace.ts, K-1037, decision 0907),
 * 1 to 6, and 0 for a bill that does not match by number: current sessions first, then sessions
 * not begun, then older ones, Congress first within each; then latest action, then id. `q` names the
 * parameter holding the search words; `number` is the bill-number match for the alias `b` or
 * `cur`. Both aliases use the same expressions, because the keyset cursor compares them.
 */
function bestKeys(b: string, q: string, number: string): { num: string; hit: string; rank: string; last: string } {
  return {
    num: `(case when ${number} then ${exactPlaceSql(b)} else 0 end)`,
    hit: `(case when ${number} then false else to_tsvector('english', coalesce(${b}.short_title, ${b}.title)) @@ ${SEARCH_QUERY(q)} end)`,
    rank: `(case when ${number} then 0::real else ts_rank(${b}.search, ${SEARCH_QUERY(q)}, 1) end)`,
    last: `coalesce(${b}.last_action_on, '-infinity'::date)`,
  };
}

/** Whether bill `b` matches the search words as a bill number, the same way billListWhere does. */
function billNumberMatch(
  b: string,
  q: string,
  keys: readonly { wa: boolean; billType: string; baseNumber: string }[],
): string {
  const match = [`upper(replace(${b}.identifier, ' ', '')) = upper(replace(${q}, ' ', ''))`];
  for (const key of keys) {
    const wa = `${b}.jurisdiction_id ${key.wa ? "in" : "not in"} (select id from core.jurisdictions where abbr = 'wa')`;
    match.push(`(${wa} and ${b}.bill_type = ${key.billType} and ${b}.base_number = ${key.baseNumber})`);
  }
  return `(${match.join(" or ")})`;
}

/** The order a bill list was read in: Best match falls back to latest action past SORT_LIMIT. */
export type ListedOrder = BillOrder | "best";

/**
 * One keyset page of bills, filtered, in the given order, after the bill id `after` if given.
 * Ask for the page size plus one to learn whether another page follows.
 *
 * A list filtered by more than its legislatures and session (a search, a stage, a chamber, ...)
 * first counts its matches, up to SORT_LIMIT + 1, from the filters' indexes. With that many or
 * fewer, the page sorts just those bills. Postgres can't tell how rare a search's words or a
 * filter's bills are, so on its own it walks the order's index and tests every bill: a rare word
 * or a bill number read most of the 1.4 million bills, 30 to 55 seconds in production on
 * 2026-11-28, and Congress's 53 introduced bills took 43 seconds. A common word or filter still
 * walks the index, where the first page is found at once. `plan` forces one way, for tests.
 *
 * One topic in every legislature (K-1033, decision 0904) has its size stored, so a common topic is
 * not counted first. Its first page in latest-action order reads only the topic's bills since the
 * stored day its newest ones start: every newer match is among them, so a full page of them is the
 * page the walk finds. With fewer than a page (bills removed since the count), it walks.
 *
 * Best match (decision 0866) has no index to walk: it ranks only a search with at most SORT_LIMIT
 * matches, counted without the page's cursor so every page agrees, and a broader search reads in
 * latest-action order. `order` says which order the rows came in.
 */
export async function listBillsInOrder(
  client: ClientBase,
  opts: BillListFilters & {
    limit?: number;
    after?: string | null;
    sort?: ListedOrder;
    plan?: "auto" | "sort" | "walk";
  },
): Promise<{ rows: BillListRow[]; order: ListedOrder }> {
  const params: unknown[] = [];
  const where = billListWhere(opts, params);
  const q = opts.q?.trim().slice(0, 200) ?? "";
  let sort: ListedOrder = opts.sort === "best" && !q ? "latest" : (opts.sort ?? "latest");
  // One legislature reads its own index, ordered without the jurisdiction; none or several read
  // the index for every legislature.
  const oneLegislature = opts.abbrs?.length === 1;
  // No order and no join: Postgres reads the filters' indexes, or stops at the cap.
  const fits = async () => {
    const { rows } = await client.query<{ n: number }>(
      `select count(*)::int as n from (select 1 from core.bills b where ${where.join(" and ")}
        limit ${SORT_LIMIT + 1}) x`,
      params,
    );
    return (rows[0]?.n ?? 0) <= SORT_LIMIT;
  };
  let sorted = opts.plan === "sort";
  let counted = false;
  if (sort === "best") {
    // Counted before the cursor joins the conditions, so the first page and every later one make
    // the same choice. A forced plan ranks only when it sorts.
    sorted = opts.plan === "walk" ? false : opts.plan === "sort" ? true : await fits();
    counted = true;
    if (!sorted) sort = "latest";
  }
  let bestQ: string | null = null;
  const numberKeys: { wa: boolean; billType: string; baseNumber: string }[] = [];
  if (sort === "best") {
    // A number with words (decision 0907) ranks its text by the other words, and its number match
    // by the number's keys, as billListWhere reads them.
    const split = splitNumberWords(q);
    params.push(split ? split.rest : q);
    bestQ = `$${params.length}`;
    const keys = split ? billNumberKeys(split.number, opts.abbrs ?? []).filter(knownNumberType) : billNumberKeys(q, opts.abbrs ?? []);
    for (const key of keys) {
      params.push(key.billType);
      const billType = `$${params.length}`;
      params.push(key.baseNumber);
      numberKeys.push({ wa: key.wa, billType, baseNumber: `$${params.length}` });
    }
  }
  const cursorKeys = bestQ ? bestKeys("cur", bestQ, billNumberMatch("cur", bestQ, numberKeys)) : null;
  const best = bestQ && cursorKeys ? bestKeys("b", bestQ, billNumberMatch("b", bestQ, numberKeys)) : null;
  let cursorCte = "";
  let cursorJoin = "";
  if (opts.after) {
    params.push(opts.after);
    const n = params.length;
    if (best && cursorKeys) {
      // The cursor is one materialized row, never a subselect evaluated for every bill.
      cursorCte = `cur as materialized (select ${cursorKeys.num} as num, ${cursorKeys.hit} as hit,
          ${cursorKeys.rank} as rank, ${cursorKeys.last} as last, cur.id
          from core.bills cur where cur.id = $${n}::uuid), `;
      cursorJoin = " cross join cur";
      // Every key but the id runs high to low, so one row comparison covers them; the id breaks
      // ties low to high, as topicBills does.
      where.push(
        `((${best.num}, ${best.hit}, ${best.rank}, ${best.last}) < (cur.num, cur.hit, cur.rank, cur.last)
          or ((${best.num}, ${best.hit}, ${best.rank}, ${best.last}) = (cur.num, cur.hit, cur.rank, cur.last)
              and b.id > cur.id))`,
      );
    } else {
      where.push(billAfter("b", n, sort as BillOrder, oneLegislature));
    }
  }
  const limit = opts.limit ?? 50;
  let since: string | null = null;
  let common = false;
  if (!counted && !onlyByLegislature(opts) && (opts.plan ?? "auto") === "auto") {
    // The stored count covers the whole topic, not what is left after a cursor, so a later page is
    // still counted from its cursor.
    const stored = opts.after ? null : await storedTopic(client, opts, limit);
    common = stored?.common ?? false;
    if (stored && sort === "latest") since = stored.since;
    if (since === null) sorted = common ? false : await fits();
  }
  // The few matches are fetched once (materialized), then joined and sorted. Best match adds its
  // keys there, so they are worked out once per match.
  const keys = best ? `, ${best.num} as best_num, ${best.hit} as best_hit, ${best.rank} as best_rank` : "";
  const order = best
    ? `b.best_num desc, b.best_hit desc, b.best_rank desc, coalesce(b.last_action_on, '-infinity'::date) desc, b.id`
    : billOrder("b", sort as BillOrder, oneLegislature);
  const page = async (few: boolean, conditions: string[], values: unknown[]) => {
    const from = few
      ? `(with ${cursorCte}m as materialized (select ${LIST_COLUMNS}${keys} from core.bills b${cursorJoin} where ${conditions.join(" and ")})
        select * from m) b`
      : "core.bills b";
    const { rows } = await client.query<BillListRow>(
      `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
            b.introduced_on as "introducedOn", b.last_action_on as "lastActionOn",
            (select a.description from core.bill_actions a where a.bill_id = b.id and a.removed_at is null
                and a.acted_on <= b.last_action_on
              order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction",
            j.abbr, ${BILL_PATH_SQL} as path
       from ${from}
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      ${few ? "" : `where ${conditions.join(" and ")}`}
      order by ${order}
      limit $${values.length + 1}`,
      [...values, limit],
    );
    return rows;
  };
  if (since !== null) {
    // The plain column, so bills_count_by_date and bills_search are read together.
    const rows = await page(true, [...where, `b.last_action_on >= $${params.length + 1}::date`], [...params, since]);
    if (rows.length >= limit) return { rows, order: sort };
    sorted = common ? false : await fits();
  }
  const rows = await page(sorted, where, params);
  return { rows, order: sort };
}

/** One keyset page of bills, as listBillsInOrder reads it, without the order it came in. */
export async function listBills(
  client: ClientBase,
  opts: Parameters<typeof listBillsInOrder>[1],
): Promise<BillListRow[]> {
  return (await listBillsInOrder(client, opts)).rows;
}

/** Marks the start and end of a matched word in `SearchMarks` text. Private-use characters, which
 * the source text has stripped first, so they never come from a bill. */
export const MARK_START = "\uE000";
export const MARK_END = "\uE001";

/** Why a bill matched a search (K-967, decision 0866). */
export type SearchMarks = {
  /** The shown title with matched words between MARK_START and MARK_END, or null with none. */
  title: string | null;
  /** The bill number matched the search, so the number itself is marked. */
  number: boolean;
  /** When the shown title has no matched word: where the match is, and that text, marked. */
  snippet: { field: "title" | "description" | "subjects"; text: string } | null;
};

type MarkRow = {
  id: string;
  identifier: string;
  bill_type: string;
  base_number: number;
  abbr: string | null;
  title: string | null;
  field: "title" | "description" | "subjects" | null;
  snippet: string | null;
};

/** A private-use character inserted into house, houses and housed before ts_headline runs for a
 * housing search, so the English stemmer does not choose them for a match; stripped from the
 * result again before display (K-1040, decision 0910). */
export const MARK_GUARD = "\uE002";

/**
 * For each listed bill, the matched words of a search, found by Postgres's own parser and stems
 * (ts_headline), so "prescriptions" marks "Prescription". A word the search leaves out ("-word") is
 * never marked: querytree keeps only the words a match needs. Only the page's bills are read, by id.
 * Only matching subjects are kept. Each text handed to ts_headline is bounded, so a long
 * description or subject list cannot make the read expensive. The text comes back as it is stored;
 * the page escapes it when it shows it. When the housing/house collision rule applies (K-1040),
 * house, houses and housed are split with MARK_GUARD before ts_headline, so they never stem to
 * "housing" and are never bolded or chosen for the match line; the guard is stripped afterwards.
 */
export async function searchMarks(
  client: ClientBase,
  ids: string[],
  q: string,
  /** K-1037: global search's own query (to_tsquery text, words as typed matched as prefixes). */
  opts: { tsquery?: string } = {},
): Promise<Map<string, SearchMarks>> {
  const out = new Map<string, SearchMarks>();
  const words = q.trim().slice(0, 200);
  if (!ids.length || !words) return out;
  const sel = `StartSel="${MARK_START}", StopSel="${MARK_END}"`;
  // Only a bill-number-shaped search needs the bill's legislature to test its key.
  const abbr = billNumberKeys(words, null).length
    ? "(select j.abbr from core.jurisdictions j where j.id = b.jurisdiction_id)"
    : "null::text";
  const active = collides(words);
  // The source text is stripped of the marks first (including MARK_GUARD when used), and when
  // active each house word is split so ts_headline cannot mark it for "housing".
  const strip = MARK_START + MARK_END + (active ? MARK_GUARD : "");
  const src = (text: string) =>
    active
      ? `regexp_replace(translate(${text}, $5, ''), '\\m(h)(ouse[sd]?)\\M', '\\1' || $7 || '\\2', 'gi')`
      : `translate(${text}, $5, '')`;
  const params: unknown[] = [
    ids,
    opts.tsquery ?? words,
    `HighlightAll=true, ${sel}`,
    `MaxFragments=1, MaxWords=8, MinWords=3, FragmentDelimiter=" … ", ${sel}`,
    strip,
    MARK_START,
  ];
  if (active) params.push(MARK_GUARD);
  const { rows } = await client.query<MarkRow>(
    `with q as (select nullif(querytree(${opts.tsquery ? "to_tsquery('english', $2)" : "websearch_to_tsquery('english', $2)"}), 'T')::tsquery as q),
          t as (
            select b.id, b.identifier, b.bill_type, b.base_number, ${abbr} as abbr,
                   ts_headline('english', ${src("left(coalesce(b.short_title, b.title), 1000)")}, q.q, $3) as shown,
                   case when b.short_title is not null and b.short_title <> b.title
                        then ts_headline('english', ${src("left(b.title, 1000)")}, q.q, $4) end as official,
                   case when b.description is not null and b.description <> ''
                        then ts_headline('english', ${src("left(b.description, 4000)")}, q.q, $4) end as description,
                   case when cardinality(b.subjects) > 0 then (
                     select left(string_agg(x.h, '; ' order by x.ord), 600)
                       from (
                         select u.ord,
                                ts_headline('english', ${src("left(u.s, 300)")}, q.q, $4) as h
                           from unnest(b.subjects) with ordinality as u(s, ord)
                          where q.q is not null
                       ) x
                      where strpos(x.h, $6) > 0
                   ) end as subjects
              from core.bills b cross join q
             where b.id = any($1::uuid[]) and q.q is not null)
     select id, identifier, bill_type, base_number, abbr,
            case when strpos(shown, $6) > 0 then shown end as title,
            case when strpos(shown, $6) > 0 then null
                 when strpos(official, $6) > 0 then 'title'
                 when strpos(description, $6) > 0 then 'description'
                 when strpos(subjects, $6) > 0 then 'subjects' end as field,
            case when strpos(shown, $6) > 0 then null
                 when strpos(official, $6) > 0 then official
                 when strpos(description, $6) > 0 then description
                 when strpos(subjects, $6) > 0 then subjects end as snippet
       from t`,
    params,
  );
  const clean = (s: string) => (active ? s.replaceAll(MARK_GUARD, "") : s);
  for (const r of rows) {
    const compact = (s: string) => s.toUpperCase().replace(/ /g, "");
    const number =
      compact(r.identifier) === compact(words) ||
      (r.abbr !== null &&
        billNumberKeys(words, r.abbr).some((k) => k.billType === r.bill_type && k.baseNumber === r.base_number));
    out.set(r.id, {
      title: r.title === null ? null : clean(r.title),
      number,
      snippet: r.field && r.snippet ? { field: r.field, text: clean(r.snippet) } : null,
    });
  }
  return out;
}

export type Sponsor = { personId: string | null; name: string; party: string | null; district: string | null; kind: string };

export async function billSponsors(client: ClientBase, billId: string): Promise<Sponsor[]> {
  const { rows } = await client.query<Sponsor>(
    `select s.person_id as "personId", coalesce(p.full_name, s.name_raw) as name, r.party,
            d.code as district, s.kind
       from core.bill_sponsors s
       left join core.people p on p.id = s.person_id
       -- One role per sponsor (decision 0470).
       left join lateral ${listedRole("s.person_id")} r on true
       left join core.districts d on d.id = r.district_id
      where s.bill_id = $1 and s.removed_on is null and s.kind in ('primary', 'cosponsor', 'floor')
      order by s.kind = 'primary' desc, s.ordinal`,
    [billId],
  );
  return resolveRawSponsors(client, rows);
}

/**
 * A sponsor the ingest has not matched to a person still carries govinfo's raw name. Show it as a
 * name with its party suffix, and link it to the one current member of Congress with that family
 * name in that seat (a House district, or the Senate and the same party). With no such member, or
 * more than one, the name shows without a link rather than with a wrong one.
 */
async function resolveRawSponsors(client: ClientBase, rows: Sponsor[]): Promise<Sponsor[]> {
  const parsed = rows.map((s) => (s.personId ? null : parseRawSponsor(s.name)));
  const families = [...new Set(parsed.flatMap((p) => (p ? [p.familyName.toLowerCase()] : [])))];
  if (families.length === 0) return rows;
  const { rows: people } = await client.query<{ id: string; family: string; party: string; kind: string; code: string | null }>(
    `select p.id, lower(p.family_name) as family, r.party, c.kind, d.code
       from core.people p
       join core.person_roles r on r.person_id = p.id
       join core.chambers c on c.id = r.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id and j.abbr = 'us' and ${sitting("r", "j.timezone")}
       left join core.districts d on d.id = r.district_id
      where lower(p.family_name) = any($1::text[])`,
    [families],
  );
  const seat = (code: string | null) => {
    const m = code ? /^([A-Z]{2})-?0*(\d+|AL)$/i.exec(code) : null;
    return m ? `${m[1]!.toUpperCase()}-${m[2]!.toUpperCase()}` : null;
  };
  return rows.map((s, i) => {
    const raw = parsed[i];
    if (!raw) return s;
    const house = raw.district.includes("-");
    const matches = people.filter(
      (p) =>
        p.family === raw.familyName.toLowerCase() &&
        (house
          ? p.kind === "lower" && seat(p.code) === raw.district
          : p.kind === "upper" && partyLetter(p.party) === partyLetter(raw.party)),
    );
    return {
      ...s,
      personId: matches.length === 1 ? matches[0]!.id : null,
      name: raw.name,
      party: raw.party,
      district: raw.district,
    };
  });
}

export type CivicLink = {
  kind: string;
  urlPattern: string;
  label: string;
  checkedOn: string;
};

/** Resolve the national hearing list's sign-up links in one read. */
export async function hearingSignups(client: ClientBase) {
  const { rows } = await client.query<{ abbr: string; urlPattern: string }>(
    `select j.abbr, l.url_pattern as "urlPattern"
       from core.civic_links l join core.jurisdictions j on j.id = l.jurisdiction_id
      where l.kind = 'testimony_signup' and j.kind not in ('county', 'city')`,
  );
  return rows;
}

export async function civicLinks(client: ClientBase, abbr: string): Promise<CivicLink[]> {
  const { rows } = await client.query<CivicLink>(
    `select l.kind, l.url_pattern as "urlPattern", l.label, l.checked_on as "checkedOn"
       from core.civic_links l join core.jurisdictions j on j.id = l.jurisdiction_id
      where j.abbr = $1 and j.kind <> 'county' and j.kind <> 'city'
      order by l.kind`,
    [abbr],
  );
  return rows;
}

/**
 * Fill a core.civic_links URL pattern: {bill} is the bill number without its type, {session} the
 * session identifier, {hearing} the hearing's source key. A placeholder with no value leaves the
 * pattern unusable, so the caller gets null and shows no link.
 */
/**
 * The official comment form for a bill, or null. The Legislature's form only takes comments on
 * bills of the current session, so a bill from an earlier biennium gets no link.
 */
/**
 * The Legislature's comment form for a bill, or null. Only a bill of the current session has one,
 * and once a bill is final (enacted, vetoed, or dead) or its session has ended there is nothing left
 * to comment on, so the link is hidden (owner decision, docs/decisions/0121-comment-link-once-final.md).
 */
export function commentFormUrl(
  links: CivicLink[],
  key: { session: string; baseNumber: number; sessionEnded?: boolean },
  currentSessionIdentifier: string | null,
  stage: string | null = null,
): string | null {
  if (!currentSessionIdentifier || key.session !== currentSessionIdentifier) return null;
  if (key.sessionEnded || isFinal(stage)) return null;
  const form = links.find((l) => l.kind === "comment_form");
  return form ? fillLink(form.urlPattern, { bill: key.baseNumber, session: key.session }) : null;
}

export function fillLink(pattern: string, values: { bill?: string | number; session?: string; hearing?: string }): string | null {
  let missing = false;
  const url = pattern.replace(/\{(bill|session|hearing)\}/g, (_m, key: "bill" | "session" | "hearing") => {
    const v = values[key];
    if (v === undefined || v === "") {
      missing = true;
      return "";
    }
    return encodeURIComponent(String(v));
  });
  if (missing || !/^https:\/\//.test(url)) return null;
  return url;
}

export type HearingRow = {
  id: string;
  sourceKey: string;
  day: string;
  /** The start time with the legislature's zone, such as "10:00 AM PST", or "Time not posted". */
  time: string;
  startsAt: Date;
  timeZone: string;
  /** "committee", "joint_committee", "work_session", "floor", or "other". */
  kind?: string;
  committeeId: string | null;
  committeeName: string | null;
  chamberName: string | null;
  location: string | null;
  status: string;
  agendaUrl: string | null;
  abbr: string;
  items: {
    billId: string | null;
    identifier: string | null;
    path: string | null;
    title: string | null;
    kind: string;
    description: string | null;
    baseNumber: number | null;
    session: string | null;
  }[];
  adapter: string | null;
  asOf: Date | null;
};

/**
 * Filters every hearing list takes (K-450, decision 0506): the chamber by kind, one committee,
 * stored statuses, only hearings with a bill on the agenda, and search words over the committee
 * name and the agenda's bills (number, title, or the item's own words).
 */
export type HearingListFilters = {
  chamber?: "lower" | "upper" | null;
  committeeId?: string | null;
  statuses?: readonly string[];
  withBill?: boolean;
  /** Only hearings that take testimony: takesTestimony, in SQL, so the list's limit counts them. */
  testimony?: boolean;
  /**
   * Only hearings of any of these committees, or with a bill any of these people sponsors on the
   * agenda (K-919): one query for a reader's own legislators, however many committees they sit on.
   */
  anyOf?: { committeeIds: readonly string[]; sponsorIds: readonly string[] };
  q?: string | null;
};

/** The where-clauses for `f`, each value pushed onto `params`. */
function hearingFilterSql(f: HearingListFilters, params: unknown[], scope: string | null = null, count = false): string[] {
  const where: string[] = [];
  if (f.chamber) {
    params.push(f.chamber);
    // A hearing with no chamber of its own sits in its committee's chamber.
    where.push(`coalesce(ch.kind, (select cc.kind from core.chambers cc where cc.id = cm.chamber_id)) = $${params.length}`);
  }
  if (f.committeeId) {
    params.push(f.committeeId);
    where.push(`h.committee_id = $${params.length}`);
  }
  if (f.statuses && f.statuses.length) {
    params.push([...f.statuses]);
    where.push(`h.status = any($${params.length}::text[])`);
  }
  if (f.withBill) {
    // A list stops at a page, so a scalar subquery keeps this a probe of each listed hearing's items;
    // Postgres may turn an EXISTS into a hash of every agenda item of every hearing (K-450). A count
    // reads every hearing anyway, and that hash is the fast plan for it: 0.15 s against 1.4 s
    // nationally in production (K-625).
    where.push(
      count
        ? "exists (select 1 from core.hearing_items hb where hb.hearing_id = h.id and hb.bill_id is not null)"
        : "coalesce((select true from core.hearing_items hb where hb.hearing_id = h.id and hb.bill_id is not null limit 1), false)",
    );
  }
  if (f.testimony) {
    where.push(
      "h.kind is distinct from 'floor' and h.status not in ('cancelled', 'held')",
      "coalesce((select true from core.hearing_items ht where ht.hearing_id = h.id and ht.item_kind = 'public_hearing' limit 1), false)",
    );
  }
  if (f.anyOf) {
    params.push([...f.anyOf.committeeIds]);
    const committees = `h.committee_id = any($${params.length}::uuid[])`;
    if (f.anyOf.sponsorIds.length === 0) where.push(committees);
    else {
      params.push([...f.anyOf.sponsorIds]);
      where.push(`(${committees}
             or h.id in (select hs.hearing_id from core.bill_sponsors bs join core.hearing_items hs on hs.bill_id = bs.bill_id
                          where bs.person_id = any($${params.length}::uuid[]) and bs.removed_on is null))`);
    }
  }
  const q = f.q?.trim();
  if (q) {
    // The committee's name holds the words, or a bill on the agenda does: its title (read by
    // bills_title_trgm) or its number, typed with or without spaces and dots (bills_identifier_compact),
    // in the legislature `scope` names. The bills found lead to their hearings by hearing_items_bill,
    // so a search reads the few matching bills, never every agenda item of every hearing.
    params.push(`%${q.replace(/[\\%_]/g, "\\$&")}%`);
    const like = `$${params.length}`;
    params.push(q.replace(/[\s.]+/g, "").toUpperCase());
    const num = `$${params.length}`;
    const inScope = scope ? `bq.jurisdiction_id = ${scope} and ` : "";
    where.push(`(cm.name ilike ${like}
             or h.id in (select hq.hearing_id from core.hearing_items hq
                          where hq.bill_id in (select bq.id from core.bills bq
                                                where ${inScope}bq.removed_at is null
                                                  and (bq.title ilike ${like} or upper(replace(bq.identifier, ' ', '')) = ${num}))))`);
  }
  return where;
}

/** One list of hearings with each agenda's bills: `where` and `order` name `h`, `j`, `cm`, and `ch`. */
async function hearingRows(client: ClientBase, where: string[], order: string, limit: number, params: unknown[]): Promise<HearingRow[]> {
  params.push(limit);
  const { rows } = await client.query<HearingRow>(
    `select h.id, h.source_key as "sourceKey",
            to_char(h.starts_at at time zone j.timezone, 'YYYY-MM-DD') as day,
            h.starts_at as "startsAt", j.timezone as "timeZone", h.kind,
            cm.id as "committeeId", cm.name as "committeeName",
            ch.name as "chamberName", h.location, h.status, h.agenda_url as "agendaUrl", j.abbr,
            coalesce((select json_agg(json_build_object(
                        'billId', b.id, 'identifier', b.identifier, 'title', coalesce(b.short_title, b.title),
                        'path', case when b.id is null then null else
                                  '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number end,
                        'kind', hi.item_kind, 'description', hi.description,
                        'baseNumber', b.base_number, 'session', s.identifier) order by hi.ordinal)
                        from core.hearing_items hi
                        left join core.bills b on b.id = hi.bill_id
                        left join core.sessions s on s.id = b.session_id
                       where hi.hearing_id = h.id), '[]') as items,
            r.adapter,
            ${runAsOfSql("r.adapter", "h.jurisdiction_id")} as "asOf"
       from core.hearings h
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees cm on cm.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
       left join ingest.runs r on r.id = h.last_run_id
      where ${where.join(" and ")}
      order by ${order}
      limit $${params.length}`,
    params,
  );
  return rows.map((r) => ({ ...r, time: hearingTime(r.startsAt, r.timeZone) }));
}

/**
 * Whether a hearing has a posted start time. A source with only a date stores it at local
 * midnight, so a local midnight start is the mark of an unposted time (K-596, decision 0624).
 */
export function hearingTimeKnown(startsAt: Date | string, timeZone: string): boolean {
  const at = new Date(startsAt);
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(at);
  const part = (type: string) => parts.find((p) => p.type === type)?.value;
  return !(part("hour") === "00" && part("minute") === "00");
}

/**
 * A hearing's start time as the page writes it, or "Time not posted" when the source gave no time
 * (K-596, decision 0624).
 */
export function hearingTime(startsAt: Date | string, timeZone: string): string {
  const at = new Date(startsAt);
  if (!hearingTimeKnown(at, timeZone)) return "Time not posted";
  return formatTime(at, timeZone);
}


export type HearingTotals = { hearings: number; legislatures: number; since: string | null };

/** Every hearing Kestrel holds, for the line under the Hearings title (K-619). 55 ms in production. */
export async function hearingTotals(client: ClientBase, jurisdictionId: string | null): Promise<HearingTotals> {
  const { rows } = await client.query<HearingTotals>(
    `select count(*)::int as hearings, count(distinct jurisdiction_id)::int as legislatures,
            to_char(min(starts_at), 'YYYY-MM-DD') as since
       from core.hearings where removed_at is null ${jurisdictionId ? "and jurisdiction_id = $1" : ""}`,
    jurisdictionId ? [jurisdictionId] : [],
  );
  return rows[0] ?? { hearings: 0, legislatures: 0, since: null };
}

/**
 * Hearings from now through `days` ahead, with the bills on each agenda. Times in local time.
 * With `fromDay` (YYYY-MM-DD), the window is whole local days instead: `days` days from the
 * start of that day in the jurisdiction's time zone. With `wholeDays`, a window that starts now
 * ends at local midnight `days` days later, so it meets the page that starts there.
 */
export async function upcomingHearings(
  client: ClientBase,
  opts: {
    abbr?: string | null;
    days?: number;
    billId?: string;
    now?: Date;
    fromDay?: string | null;
    wholeDays?: boolean;
    limit?: number;
  } & HearingListFilters = {},
): Promise<HearingRow[]> {
  const params: unknown[] = [opts.days ?? 14, opts.fromDay ?? opts.now ?? new Date()];
  const where = ["h.removed_at is null"];
  if (opts.fromDay) {
    where.push(
      "h.starts_at >= ($2::date)::timestamp at time zone j.timezone",
      "h.starts_at < ($2::date + $1::int)::timestamp at time zone j.timezone",
    );
  } else if (opts.wholeDays) {
    where.push(
      "h.starts_at >= $2::timestamptz - interval '3 hours'",
      "h.starts_at < (($2::timestamptz at time zone j.timezone)::date + $1::int)::timestamp at time zone j.timezone",
    );
  } else {
    where.push("h.starts_at >= $2::timestamptz - interval '3 hours'",
      "h.starts_at < $2::timestamptz + make_interval(days => $1::int)");
  }
  let scope: string | null = null;
  if (opts.abbr) {
    params.push(opts.abbr);
    scope = legislatureIdSql(`$${params.length}`);
    where.push(`h.jurisdiction_id = ${scope}`);
  }
  if (opts.billId) {
    params.push(opts.billId);
    where.push(`exists (select 1 from core.hearing_items hi where hi.hearing_id = h.id and hi.bill_id = $${params.length})`);
  }
  where.push(...hearingFilterSql(opts, params, scope));
  return hearingRows(client, where, "h.starts_at, cm.name", opts.limit ?? 300, params);
}

/**
 * Hearings that already happened, newest first (K-450, decision 0506): every hearing that starts
 * before three hours ago, the moment the upcoming list lets go of it, so no hearing falls between
 * the two. `fromDay` and `toDay` bound the list by whole local days. `after` is the id of the last
 * hearing on the previous page (a keyset on start time and id, as the bill list pages). Read
 * newest first from hearings_upcoming (one legislature), hearings_committee (one committee), or
 * hearing_items_bill (one bill).
 */
export async function pastHearings(client: ClientBase, opts: PastHearingOpts = {}): Promise<HearingRow[]> {
  const params: unknown[] = [];
  const where = pastHearingWhere(opts, params);
  if (opts.after) {
    params.push(opts.after);
    where.push(`(h.starts_at, h.id) < (select a.starts_at, a.id from core.hearings a where a.id = $${params.length})`);
  }
  return hearingRows(client, where, "h.starts_at desc, h.id desc", opts.limit ?? 50, params);
}

/**
 * How many past hearings match, every page together, so the Past list says an exact number and
 * never "50 or more" (owner, 2026-12-07; K-625). The joins are the list's, so every filter reads
 * the same columns.
 */
export async function pastHearingCount(client: ClientBase, opts: Omit<PastHearingOpts, "after" | "limit"> = {}): Promise<number> {
  const params: unknown[] = [];
  const where = pastHearingWhere(opts, params, true);
  const { rows } = await client.query<{ n: string }>(
    `select count(*) as n
       from core.hearings h
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees cm on cm.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
      where ${where.join(" and ")}`,
    params,
  );
  return Number(rows[0]?.n ?? 0);
}

type PastHearingOpts = {
  abbr?: string | null;
  /** The legislature's id, when the caller has it; else `abbr`. */
  jurisdictionId?: string | null;
  billId?: string | null;
  now?: Date;
  fromDay?: string | null;
  toDay?: string | null;
  after?: string | null;
  limit?: number;
} & HearingListFilters;

/** The conditions that pick past hearings, shared by the list and its count (K-625). */
function pastHearingWhere(opts: PastHearingOpts, params: unknown[], count = false): string[] {
  params.push(opts.now ?? new Date());
  const where = ["h.removed_at is null", `h.starts_at < $${params.length}::timestamptz - interval '3 hours'`];
  // The legislature by its id, so the read walks hearings_upcoming backward from now; by the code
  // alone, Postgres walked every legislature's hearings by start time (K-450).
  let scope: string | null = null;
  if (opts.jurisdictionId) {
    params.push(opts.jurisdictionId);
    scope = `$${params.length}`;
  } else if (opts.abbr) {
    params.push(opts.abbr);
    scope = legislatureIdSql(`$${params.length}`);
  }
  if (scope) where.push(`h.jurisdiction_id = ${scope}`);
  if (opts.fromDay) {
    params.push(opts.fromDay);
    where.push(`h.starts_at >= ($${params.length}::date)::timestamp at time zone j.timezone`);
  }
  if (opts.toDay) {
    params.push(opts.toDay);
    where.push(`h.starts_at < ($${params.length}::date + 1)::timestamp at time zone j.timezone`);
  }
  if (opts.billId) {
    params.push(opts.billId);
    where.push(`h.id in (select hi.hearing_id from core.hearing_items hi where hi.bill_id = $${params.length})`);
  }
  where.push(...hearingFilterSql(opts, params, scope, count));
  return where;
}

export type HearingMenus = {
  /** Lower then upper, where the legislature has both. */
  chambers: { kind: "lower" | "upper"; name: string }[];
  /** Committees with at least one stored hearing, by chamber and name. */
  committees: { id: string; name: string; chamberName: string | null }[];
};

/** The hearings page's chamber and committee menus for one legislature (K-450). */
export async function hearingMenus(client: ClientBase, jurisdictionId: string): Promise<HearingMenus> {
  const chambers = await client.query<{ kind: "lower" | "upper"; name: string }>(
    `select kind, name from core.chambers where jurisdiction_id = $1 and kind in ('lower', 'upper') order by kind`,
    [jurisdictionId],
  );
  // One probe of hearings_committee per committee, not a walk of the legislature's hearings.
  const committees = await client.query<HearingMenus["committees"][number]>(
    `select c.id, c.name, ch.name as "chamberName"
       from core.committees c
       left join core.chambers ch on ch.id = c.chamber_id
      where c.jurisdiction_id = $1
        and exists (select 1 from core.hearings h where h.committee_id = c.id and h.removed_at is null)
      order by ch.name nulls last, c.name`,
    [jurisdictionId],
  );
  // The filter names each chamber as the bills filter does: "House", not "House of Representatives".
  const named = chambers.rows.map((c) => ({ kind: c.kind, name: chamberShortName(c.name) }));
  return { chambers: named.length === 2 ? named : [], committees: committees.rows };
}

/** Still ahead: neither cancelled nor already held. Only these can take testimony. */
export function isOpenHearing(h: Pick<HearingRow, "status">): boolean {
  return h.status !== "cancelled" && h.status !== "held";
}

/**
 * An open meeting with at least one public hearing on its agenda ("Hearings you can speak at").
 * A floor session is never one, even when a source lists bills under it (K-596, decision 0624).
 */
export function takesTestimony(h: Pick<HearingRow, "status" | "items"> & { kind?: string }): boolean {
  return h.kind !== "floor" && isOpenHearing(h) && h.items.some((i) => i.kind === "public_hearing");
}

/**
 * The next open meeting where this bill's own agenda item is a public hearing. Executive action
 * and work sessions take no testimony, and a public hearing on another bill in the same meeting
 * does not count. `hearings` is in start order, as upcomingHearings returns it.
 */
export function nextPublicHearing<H extends Pick<HearingRow, "status" | "items">>(hearings: H[], billId: string): H | null {
  return (
    hearings.find((h) => isOpenHearing(h) && h.items.some((i) => i.billId === billId && i.kind === "public_hearing")) ?? null
  );
}

/** The next open meeting with this bill on its agenda, of any kind, and the kind of the bill's item. */
export function nextAgendaItem<H extends Pick<HearingRow, "status" | "items">>(
  hearings: H[],
  billId: string,
): { hearing: H; kind: string } | null {
  for (const h of hearings) {
    if (!isOpenHearing(h)) continue;
    const mine = h.items.filter((i) => i.billId === billId);
    if (mine.length === 0) continue;
    // A meeting can list the bill twice (a hearing, then a vote); the hearing is the one to name.
    const kind = mine.some((i) => i.kind === "public_hearing") ? "public_hearing" : mine[0]!.kind;
    return { hearing: h, kind };
  }
  return null;
}

/** Plain words for an agenda item kind, as in "Next: a public hearing on ...". */
export function agendaKindPhrase(kind: string): string {
  switch (kind) {
    case "public_hearing":
      return "a public hearing";
    case "executive_action":
      return "executive action (a committee vote, with no public testimony)";
    case "work_session":
      return "a work session (no public testimony)";
    default:
      return "a committee meeting";
  }
}

export type ActionRow = {
  billId: string;
  identifier: string;
  title: string;
  path: string;
  actedOn: string;
  description: string;
  adapter: string | null;
  asOf: Date | null;
};

/** Bill actions in the last `days` days in one state, newest first. */
export async function recentActions(client: ClientBase, abbr: string, opts: { days?: number; limit?: number; today?: string } = {}): Promise<ActionRow[]> {
  const { rows } = await client.query<ActionRow>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, ${BILL_PATH_SQL} as path,
            a.acted_on as "actedOn", a.description, r.adapter,
            ${runAsOfSql("r.adapter", "b.jurisdiction_id")} as "asOf"
       from core.bill_actions a
       join core.bills b on b.id = a.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = a.last_run_id
      where j.abbr = $1 and a.removed_at is null
        and a.acted_on > coalesce($4::date, (now() at time zone j.timezone)::date) - $2::int
        and a.acted_on <= coalesce($4::date, (now() at time zone j.timezone)::date)
      order by a.acted_on desc, b.identifier, a.ordinal desc
      limit $3`,
    [abbr, opts.days ?? 7, opts.limit ?? 12, opts.today ?? null],
  );
  return rows;
}

export type FloorVoteRow = Vote & {
  billIdentifier: string | null;
  billPath: string | null;
  /** True for a confirmation of an appointment, which has no passage result of its own. */
  appointment?: boolean;
  aye: number;
  nay: number;
  /** Every cast on file, so a roll call stored with no names can show the chamber's totals. */
  casts: number;
  /** The legislature's code, for a list of every legislature (K-1044). */
  legislature?: string;
  /** The row's place in the floor order as read (K-1044): its day, its UTC time to the microsecond, and its day order. */
  votedOnKey?: string;
  votedAtKey?: string | null;
  daySeq?: number | null;
};

/** The floor roll calls the lists count: not committee votes, not hand-entered records, not removed. */
export const FLOOR_ROLL_CALL_SQL = `v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null`;

/** The newest-first order of a floor vote list, ties broken so a page never repeats a row. */
export const FLOOR_ORDER = `voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc`;

/**
 * The full rows of the floor votes `pageSql` picks, in its order. `pageSql` selects the page's
 * `id, voted_on, voted_at, day_seq` from core.votes alone, so the sort and limit read only the index on
 * core.votes (votes_chamber_roll_calls); the bill, run, and tally reads below run for the page's rows only
 * (K-188). Each tally is one pass over the vote's casts.
 */
export function floorVoteRowsSql(pageSql: string): string {
  return `with page as (${pageSql})
     select v.id, v.chamber_id as "chamberId", ch.name as "chamberName", ch.seats as "chamberSeats",
            null as "committeeName", v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind",
            v.threshold, v.record_kind as "recordKind", v.result, v.reported_counts as "reportedCounts",
            v.counts_match as "countsMatch", r.adapter, j.abbr as "legislature",
            -- The row's place in FLOOR_ORDER as read, to the microsecond, for a keyset cursor (K-1044).
            p.voted_on::text as "votedOnKey", to_char(p.voted_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US') as "votedAtKey",
            p.day_seq as "daySeq",
            ${runAsOfSql("r.adapter", "ch.jurisdiction_id")} as "asOf",
            ${billLabelSql()} as "billIdentifier",
            -- An appointment or a nomination record: either is confirmed, not passed (decision 0768).
            coalesce(b.classification && array['appointment', 'nomination'], false) as "appointment",
            case when b.id is null then null else ${BILL_PATH_SQL} end as "billPath",
            t.aye, t.nay, t.casts
       from page p
       join core.votes v on v.id = p.id
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       left join core.bills b on b.id = v.bill_id
       left join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = v.last_run_id
       cross join lateral (
         select count(*) filter (where c.position = 'aye')::int as aye,
                count(*) filter (where c.position = 'nay')::int as nay,
                count(*)::int as casts
           from core.vote_casts c where c.vote_id = v.id) t
      order by p.voted_on desc, p.voted_at desc nulls last, p.day_seq desc nulls last, p.id desc`;
}

/** Every chamber of the legislature with abbreviation $1. */
const STATE_CHAMBERS = `select ch.id from core.chambers ch join core.jurisdictions j on j.id = ch.jurisdiction_id where j.abbr = $1`;

/** Recent floor roll calls in one state, newest first, with aye and nay counts from the casts. */
export async function recentFloorVotes(client: ClientBase, abbr: string, limit = 8): Promise<FloorVoteRow[]> {
  const { rows } = await client.query<FloorVoteRow>(
    floorVoteRowsSql(
      `select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
        where v.chamber_id in (${STATE_CHAMBERS}) and ${FLOOR_ROLL_CALL_SQL}
        order by ${FLOOR_ORDER} limit $2`,
    ),
    [abbr, limit],
  );
  return rows;
}

/** A row of a list that spans every legislature: which one it belongs to. */
export type NationalRow = { abbr: string };

/**
 * The national home's week of bill actions: each bill's newest action in the last `days` days by
 * its own legislature's date, at most `perLegislature` bills from each legislature so one busy
 * chamber does not fill the list, newest first. It ranks the stored actions by their own date, not
 * by core.bills.last_action_on, which moves only when the daily restage job runs, so a scheduled
 * action counts from the start of its day (decision 0108). The `acted_on` bound a few days wider
 * than any zone's window lets the scan skip older actions; about 1 s on production with a cold
 * cache, behind the shared read (docs/decisions/0153-national-home.md).
 */
export async function recentActionsNational(
  client: ClientBase,
  opts: { days?: number; perLegislature?: number; limit?: number; today?: string } = {},
): Promise<(ActionRow & NationalRow)[]> {
  const { rows } = await client.query<ActionRow & NationalRow & { nth: number; k: number }>(
    `with recent as (
       select a.bill_id, a.acted_on, a.ordinal, a.description, a.last_run_id, j.abbr,
              row_number() over (partition by a.bill_id order by a.acted_on desc, a.ordinal desc) as nth
         from core.bill_actions a
         join core.bills b on b.id = a.bill_id and b.removed_at is null
         join core.jurisdictions j on j.id = b.jurisdiction_id and j.${LEGISLATURE_KINDS}
        where a.removed_at is null
          and a.acted_on > coalesce($4::date, current_date) - ($1::int + 2)
          and a.acted_on > coalesce($4::date, (now() at time zone j.timezone)::date) - $1::int
          and a.acted_on <= coalesce($4::date, (now() at time zone j.timezone)::date)
     ), ranked as (
       select r.*, row_number() over (partition by r.abbr order by r.acted_on desc, r.bill_id) as k
         from recent r where r.nth = 1
     )
     select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, ${BILL_PATH_SQL} as path,
            x.acted_on as "actedOn", x.description, r.adapter, x.abbr,
            ${runAsOfSql("r.adapter", "b.jurisdiction_id")} as "asOf"
       from ranked x
       join core.bills b on b.id = x.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = x.last_run_id
      where x.k <= $2
      order by x.acted_on desc, x.abbr, b.identifier
      limit $3`,
    [opts.days ?? 7, opts.perLegislature ?? 2, opts.limit ?? 12, opts.today ?? null],
  );
  return rows;
}

/**
 * The newest floor roll calls in every legislature, newest first. It takes the newest few of each
 * chamber through votes_chamber_date and merges them, so it never sorts the whole votes table.
 */
export async function recentFloorVotesNational(
  client: ClientBase,
  limit = 8,
): Promise<(FloorVoteRow & NationalRow & { casts: number })[]> {
  const { rows } = await client.query<FloorVoteRow & NationalRow & { casts: number }>(
    `with newest as (
       select v.id
         from core.chambers ch
         join core.jurisdictions j on j.id = ch.jurisdiction_id and j.${LEGISLATURE_KINDS}
         cross join lateral (
           select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
            where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null
            order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
            limit $1) v
        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
        limit $1)
     select v.id, v.chamber_id as "chamberId", ch.name as "chamberName", ch.seats as "chamberSeats",
            null as "committeeName", v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind",
            v.threshold, v.record_kind as "recordKind", v.result, v.reported_counts as "reportedCounts",
            v.counts_match as "countsMatch", r.adapter, j.abbr,
            ${runAsOfSql("r.adapter", "ch.jurisdiction_id")} as "asOf",
            ${billLabelSql()} as "billIdentifier",
            case when b.id is null then null else ${BILL_PATH_SQL} end as "billPath",
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay,
            (select count(*)::int from core.vote_casts c where c.vote_id = v.id) as casts
       from newest n
       join core.votes v on v.id = n.id
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
       left join core.bills b on b.id = v.bill_id
       left join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = v.last_run_id
      order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`,
    [limit],
  );
  return rows;
}

/** Every floor roll call recentFloorVotesNational can list, so the short list says how many it leaves out. */
export async function floorVoteCountNational(client: ClientBase): Promise<number> {
  const { rows } = await client.query<{ n: number }>(
    `select count(*)::int as n
       from core.votes v
       join core.chambers ch on ch.id = v.chamber_id
       join core.jurisdictions j on j.id = ch.jurisdiction_id
      where j.${LEGISLATURE_KINDS} and v.committee_id is null and v.record_kind = 'roll_call' and v.removed_at is null`,
  );
  return rows[0]?.n ?? 0;
}

/** The home page's lists across every legislature: the week's actions, the newest floor votes, and their count. */
export type HomeNational = {
  actions: (ActionRow & NationalRow)[];
  votes: (FloorVoteRow & NationalRow & { casts: number })[];
  voteTotal: number;
};

/** A stored home row older than this is not shown: the hourly job has stopped, so read live. */
const HOME_ROW_MAX_AGE_MS = 6 * 60 * 60 * 1000;

const reviveAsOf = <T extends { asOf: Date | string | null }>(r: T): T => ({
  ...r,
  asOf: r.asOf === null ? null : new Date(r.asOf),
});

/**
 * The home page's national lists from the row kestrel_ml.dashboards writes each hour
 * (ml.dashboard_home, decision 0289): one read instead of a scan of every legislature's actions
 * and votes while a reader waits (AGENTS.md rule 25). Null when the job has not written the row
 * or last wrote it more than 6 hours before `now`; the page then reads the same lists live.
 */
export async function homeNational(client: ClientBase, now: Date = new Date()): Promise<HomeNational | null> {
  const { rows } = await client.query<{ payload: HomeNational; computedAt: Date }>(
    `select payload, computed_at as "computedAt" from ml.dashboard_home where id`,
  );
  const row = rows[0];
  if (!row || now.getTime() - row.computedAt.getTime() > HOME_ROW_MAX_AGE_MS) return null;
  return {
    actions: row.payload.actions.map(reviveAsOf),
    votes: row.payload.votes.map(reviveAsOf),
    voteTotal: row.payload.voteTotal,
  };
}

export type CommitteePage = {
  id: string;
  name: string;
  /** Null for a joint committee. */
  chamberId: string | null;
  chamberName: string | null;
  jurisdictionName: string;
  abbr: string;
  /** The legislature's zone, for the page's times (decision 0114). */
  timeZone: string;
  kind: string;
  classification: string;
  active: boolean;
  parentId: string | null;
  parentName: string | null;
  adapter: string | null;
  asOf: Date | null;
  members: {
    personId: string;
    name: string;
    role: string;
    party: string | null;
    district: string | null;
  }[];
  sessionName: string | null;
};

export async function committeeById(client: ClientBase, committeeId: string): Promise<CommitteePage | null> {
  const { rows } = await client.query<Omit<CommitteePage, "members" | "sessionName">>(
    `select cm.id, cm.name, cm.chamber_id as "chamberId", ch.name as "chamberName", j.name as "jurisdictionName", j.abbr, j.timezone as "timeZone", cm.kind,
            cm.classification, cm.active, cm.parent_id as "parentId", pc.name as "parentName", r.adapter,
            ${runAsOfSql("r.adapter", "cm.jurisdiction_id")} as "asOf"
       from core.committees cm
       join core.jurisdictions j on j.id = cm.jurisdiction_id
       left join core.chambers ch on ch.id = cm.chamber_id
       left join core.committees pc on pc.id = cm.parent_id
       left join ingest.runs r on r.id = cm.last_run_id
      where cm.id = $1`,
    [committeeId],
  );
  const c = rows[0];
  if (!c) return null;
  const members = await client.query<CommitteePage["members"][number] & { sessionName: string }>(
    `select m.person_id as "personId", p.full_name as name, m.role, r.party, d.code as district, s.name as "sessionName"
       from core.committee_members m
       join core.people p on p.id = m.person_id
       join core.sessions s on s.id = m.session_id
       left join lateral ${listedRole("m.person_id")} r on true
       left join core.districts d on d.id = r.district_id
      where m.committee_id = $1 and ${seated("m")}
        -- A seat with an officer title is listed once, under the title.
        and not (m.role = 'member' and exists (select 1 from core.committee_members t
                   where t.committee_id = m.committee_id and t.person_id = m.person_id
                     and t.session_id = m.session_id and ${seated("t")} and t.role <> 'member'))
        and s.id = (select s2.id from core.committee_members m2
                      join core.sessions s2 on s2.id = m2.session_id where m2.committee_id = $1
                     order by s2.start_date desc nulls last, s2.identifier desc limit 1)
      order by case m.role when 'chair' then 1 when 'vice_chair' then 2 when 'ranking' then 3
               when 'assistant_ranking' then 4 else 5 end, p.sort_name`,
    [committeeId],
  );
  return {
    ...c,
    members: members.rows.map((row) => {
      const { sessionName, ...m } = row;
      void sessionName;
      return m;
    }),
    sessionName: members.rows[0]?.sessionName ?? null,
  };
}

export type Cutoff = { kind: string; label: string; cutoffOn: string; chamberName: string | null; exemptNote: string | null; sourceUrl: string };

/** Prefer the newest session with published deadlines, including its child sessions. */
export async function latestCutoffSession(client: ClientBase, jurisdictionId: string) {
  const { rows } = await client.query<{ id: string; name: string }>(
    `select s.id, s.name
       from core.sessions s
       where s.jurisdiction_id = $1 and s.parent_id is null
         and exists (select 1 from core.session_cutoffs c join core.sessions child on child.id = c.session_id
                     where coalesce(child.parent_id, child.id) = s.id)
       order by coalesce(s.start_date, case when s.identifier ~ '^[0-9]{4}' then make_date(left(s.identifier, 4)::int, 1, 1) end)
                desc nulls last, s.identifier desc
       limit 1`,
    [jurisdictionId],
  );
  return rows[0];
}

export async function sessionCutoffs(client: ClientBase, sessionId: string): Promise<Cutoff[]> {
  const { rows } = await client.query<Cutoff>(
    `select c.kind, c.label, c.cutoff_on as "cutoffOn", ch.name as "chamberName",
            c.exempt_note as "exemptNote", c.source_url as "sourceUrl"
       from core.session_cutoffs c left join core.chambers ch on ch.id = c.chamber_id
       join core.sessions s on s.id = c.session_id
      where s.id = $1 or s.parent_id = $1
      order by c.cutoff_on`,
    [sessionId],
  );
  return rows;
}

/** The most past hearings a bill page lists. */
export const BILL_PAST_HEARINGS = 50;

/** Everything the public bill page shows. */
export async function publicBill(client: ClientBase, billId: string) {
  const reader = { client };
  const bill = await billDetail(reader, billId);
  if (!bill) return null;
  // Started together, so a pipelined connection sends them in one round trip (K-935).
  const [actions, stages, chambers, votes, sponsors, hearings, pastHearingList, links, lastRead, { rows }] = await together([
    billActions(reader, billId),
    stageChanges(reader, billId),
    chambersFor(reader, bill.jurisdictionId),
    // Counts only: the bill page links each roll call to its member list (K-411, decision 0469).
    billVoteCounts(reader, billId),
    billSponsors(client, billId),
    upcomingHearings(client, { billId, days: 60 }),
    // The bill's hearings that already happened, newest first (K-450).
    pastHearings(client, { billId, limit: BILL_PAST_HEARINGS }),
    civicLinks(client, bill.abbr),
    // An empty panel (no votes, no hearing set) cites the legislature's newest read (decision 0393).
    latestRead(client, bill.jurisdictionId),
    client.query<{ session: string; baseNumber: number; sessionEnded: boolean }>(
    `select s.identifier as session, b.base_number as "baseNumber",
            coalesce(s.end_date < (now() at time zone j.timezone)::date, false) as "sessionEnded"
       from core.bills b
       join core.sessions s on s.id = b.session_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
      where b.id = $1`,
    [billId],
    ),
  ]);
  return {
    bill,
    actions,
    stages,
    chambers,
    votes,
    sponsors,
    hearings,
    pastHearings: pastHearingList,
    links,
    lastRead,
    key: rows[0]!,
  };
}
