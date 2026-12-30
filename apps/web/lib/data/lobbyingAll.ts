// /lobbying with "All legislatures" chosen (K-1049, decision 0918): every place that has lobbying totals,
// each with its own period, figures and read time, and the newest reports of each; or, with a name typed,
// the organizations that name fits in any place. Nothing is added up across places: each reports
// different things for different periods (decisions 0861, 0862, 0887 and 0889). Two statements: the stored
// totals (core.lobby_jurisdiction_periods), then a few reports or names through an index (rule 25).
import type { ClientBase } from "pg";
import { localDay } from "@/lib/data/rulesKinds";
import {
  LOBBY_PLACES,
  US_ID,
  WA_ID,
  amountKind,
  filingCalendar,
  listedByFilers,
  type AmountKind,
  type NamedPlace,
  type PlaceInfo,
} from "@/lib/data/lobbyingLabels";
import { choosePeriod, likePattern, mergePlaces, periodCols, type PeriodTotals } from "@/lib/data/lobbyingPublic";

/** One place with totals: the period its own page opens on, as it stands there. */
export type AllPlace = PlaceInfo & {
  readAt: Date | null;
  amounts: AmountKind;
  /** The place's own list has no amounts, so its organizations go by how many lobbyists they have. */
  byFilers: boolean;
  period: PeriodTotals;
};
/** One filed report. `orgId` is the organization it is for. */
export type NewReport = {
  place: string;
  orgId: string;
  org: string;
  filer: string;
  start: string;
  end: string;
  amount: number | null;
  low: number | null;
  high: number | null;
  url: string | null;
};
export type NameMatch = { orgId: string; name: string; places: NamedPlace[] };
export type AllLobbying = {
  /** Every place the menu offers. */
  menu: PlaceInfo[];
  places: AllPlace[];
  newest: NewReport[];
  /** Null when no name was typed. */
  matches: NameMatch[] | null;
  more: boolean;
};

/** Reports shown from each place, and names shown for a search. */
export const NEWEST_PER_PLACE = 2;
export const ALL_MATCHES = 50;
/**
 * Whether the name index, a trigram index, has something to look up: pg_trgm reads runs of letters and
 * digits, and one of three always gives it a whole trigram. "---" or "a b" would read every name.
 */
export const canSearchAll = (q: string): boolean => /[\p{L}\p{Nd}]{3}/u.test(q);

type PlaceRow = Omit<PeriodTotals, "complete" | "started" | "start"> & { start: string | null; id: string; abbr: string; name: string; adapter: string | null; readAt: Date | null };

const PLACES_SQL = `select j.id, j.abbr, j.name, s.adapter, s.read_at as "readAt", ${periodCols("p.bills")}
    from (select jurisdiction_id from core.lobby_sources
          union select jurisdiction_id from core.lobby_jurisdiction_periods) x
    join core.jurisdictions j on j.id = x.jurisdiction_id
    left join core.lobby_sources s on s.jurisdiction_id = j.id
    left join core.lobby_jurisdiction_periods p on p.jurisdiction_id = j.id
   order by j.name, j.id, p.period_start desc`;

/** What makes a stored report one to list: still on file, for a named organization, not a lobbyist's own funds. */
const LISTED = "r.removed_at is null and r.org_id is not null and not r.own_funds";
const COLS = "r.id, r.jurisdiction_id, r.org_id, r.lobbyist_name, r.period_start, r.period_end, r.compensation, r.expenses, r.compensation_low, r.compensation_high, r.source_url";

/**
 * A few reports of each place's newest period. A state's come off the end of lobby_reports_state_period.
 * Washington and Congress are not in that index, so theirs are found by the exact days a report of
 * theirs covers ($3 to $6: Congress's quarter, and Washington's months, newest first), which is where
 * lobby_reports_period_id starts. Never a range of days: that would pass every other place's reports.
 */
const NEWEST_SQL = `with pick as (
     (select r.* from unnest($1::text[]) with ordinality s(id, n)
       cross join lateral (
         select ${COLS} from core.lobby_reports r
          where r.jurisdiction_id = s.id and r.filer_key is not null and r.period_start <= $2::date and ${LISTED}
          order by r.period_start desc limit ${NEWEST_PER_PLACE}) r)
     union all
     (select ${COLS.replaceAll("r.", "k.")} from (
        select r.*, row_number() over (partition by r.jurisdiction_id order by d.n, r.id) as nth
          from unnest($3::text[], $4::date[], $5::date[], $6::int[]) d(id, first, last, n)
         cross join lateral (
           select ${COLS} from core.lobby_reports r
            where r.period_start = d.first and r.period_end = d.last and r.jurisdiction_id = d.id and ${LISTED}
            order by r.id limit ${NEWEST_PER_PLACE}) r) k
       where k.nth <= ${NEWEST_PER_PLACE})
   )
   select r.jurisdiction_id as jid, r.org_id as "orgId", o.name as org, r.lobbyist_name as filer,
          r.period_start::text as start, r.period_end::text as "end",
          case when r.compensation is null and r.expenses is null then null
               when r.compensation_low is not null then null
               else coalesce(r.compensation, 0) + coalesce(r.expenses, 0) end::float8 as amount,
          (r.compensation_low + coalesce(r.expenses, 0))::float8 as low,
          (r.compensation_high + coalesce(r.expenses, 0))::float8 as high,
          coalesce(f.document_url, r.source_url) as url
     from pick r
     join core.orgs o on o.id = r.org_id
     left join lateral (
       select document_url from core.lda_filings
        where r.jurisdiction_id = '${US_ID}' and report_id = r.id and kind <> 'registration'
        order by posted_at desc, filing_uuid desc limit 1) f on true
    order by r.period_start desc, r.period_end desc, r.jurisdiction_id, r.id`;

const monthEnd = (year: number, month: number): string => new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);

/** The days a Washington report of the year `start` covers: each month begun by `today`, newest first. */
function monthsOf(start: string, today: string): { first: string; last: string }[] {
  const year = Number(start.slice(0, 4));
  return Array.from({ length: 12 }, (_, i) => 12 - i)
    .map((m) => ({ first: `${year}-${String(m).padStart(2, "0")}-01`, last: monthEnd(year, m) }))
    .filter((m) => m.first <= today);
}

export async function readAllLobbying(client: ClientBase, q: string | null, now: Date = new Date()): Promise<AllLobbying> {
  const { rows } = await client.query<PlaceRow>(PLACES_SQL);
  const menu = mergePlaces([...new Map(rows.map((r) => [r.id, { id: r.id, abbr: r.abbr, name: r.name, adapter: r.adapter }])).values()]);
  const places: AllPlace[] = [];
  const newestStart = new Map<string, PeriodTotals>();
  for (const info of menu) {
    const own = rows.filter((r) => r.id === info.id && r.start !== null) as (PlaceRow & { start: string })[];
    const { periods, chosen } = choosePeriod(info.abbr, own, null, localDay(filingCalendar(info.abbr).zone, now));
    if (!chosen) continue;
    const amounts = amountKind(own) ?? "exact";
    newestStart.set(info.id, periods[0]!);
    places.push({ ...info, readAt: chosen.readAt, amounts, byFilers: amounts === "none" || listedByFilers(info.abbr, amounts, chosen.spend), period: chosen });
  }
  if (q !== null) {
    if (!canSearchAll(q)) return { menu, places, newest: [], matches: [], more: false };
    const { rows: found } = await client.query<NameMatch>(
      `select s.org_id as "orgId", s.name,
              (select coalesce(jsonb_agg(jsonb_build_object('abbr', j.abbr, 'name', j.name)), '[]'::jsonb)
                 from core.jurisdictions j where j.id = any(s.jurisdictions)) as places
         from (select org_id, name, jurisdictions from core.lobby_org_summaries
                where name ilike $1 escape '\\' order by name, org_id limit ${ALL_MATCHES + 1}) s
        order by s.name, s.org_id`,
      [likePattern(q)],
    );
    return { menu, places, newest: [], matches: found.slice(0, ALL_MATCHES), more: found.length > ALL_MATCHES };
  }
  const today = localDay("America/New_York", now);
  const days: { id: string; first: string; last: string; n: number }[] = [];
  const us = newestStart.get(US_ID);
  if (us) days.push({ id: US_ID, first: us.start, last: us.end, n: 1 });
  const wa = newestStart.get(WA_ID);
  if (wa) monthsOf(wa.start, today).forEach((m, i) => days.push({ id: WA_ID, ...m, n: i + 1 }));
  const abbr = new Map(menu.map((p) => [p.id, p.abbr]));
  const { rows: newest } = await client.query<Omit<NewReport, "place"> & { jid: string }>(NEWEST_SQL, [
    places.map((p) => p.id).filter((id) => id !== US_ID && id !== WA_ID),
    today,
    days.map((d) => d.id),
    days.map((d) => d.first),
    days.map((d) => d.last),
    days.map((d) => d.n),
  ]);
  return { menu, places, newest: newest.map(({ jid, ...r }) => ({ ...r, place: abbr.get(jid)! })), matches: null, more: false };
}

/** A place's name as the site writes it: "Congress", not "United States". */
export const siteName = (p: NamedPlace): string => LOBBY_PLACES[p.abbr]?.name ?? p.name;
