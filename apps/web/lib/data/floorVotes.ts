// Every floor roll call in one legislature, newest first, a page at a time (UI test 2026-11-25,
// N-10; decision 0131). The home page's "Recent floor votes" shows the newest few; this is the
// whole list it links to.
import type { ClientBase } from "pg";
import { billSearchSql, FLOOR_ORDER, FLOOR_ROLL_CALL_SQL, floorVoteRowsSql, type FloorVoteRow } from "@/lib/data/public";
import type { FloorVoteKind, FloorVoteResult } from "@/lib/vote-filters";

export type { FloorVoteKind } from "@/lib/vote-filters";

export const FLOOR_VOTES_PAGE = 50;

/** Search words as an ILIKE pattern's literal text: `%`, `_`, and `\` match only themselves. */
const likeEscape = (s: string) => s.replace(/[\\%_]/g, (c) => `\\${c}`);

export type FloorChamber = { id: string; kind: string; name: string };

/** The legislature's voting chambers, the lower (or only) one first. */
export async function floorChambers(client: ClientBase, jurisdictionId: string): Promise<FloorChamber[]> {
  const { rows } = await client.query<FloorChamber>(
    `select id, kind, name from core.chambers
      where jurisdiction_id = $1 and kind <> 'joint'
      order by case kind when 'upper' then 1 else 0 end, name`,
    [jurisdictionId],
  );
  return rows;
}

/** A 1-based page number from the address: a whole number from 1 to 10,000, else 1. */
export function parsePage(raw: string | undefined): number {
  if (!raw || !/^\d{1,5}$/.test(raw)) return 1;
  const n = Number(raw);
  return n >= 1 && n <= 10_000 ? n : 1;
}

// The page's chambers: one, or every chamber of the legislature, as a list of ids. With the ids as
// a constant, the planner reads each chamber's own share of roll calls and counts and pages them
// from votes_floor_roll_calls, which holds only floor roll calls (K-326, decision 0399); a
// subquery left the chamber unknown at plan time, so it read every roll call of the chamber,
// committee votes included, and dropped the committee ones. One chamber is an equality, so its
// page reads the index in order and stops at the page's last row.
const floorRollCalls = (chambers: string[]) =>
  `${chambers.length === 1 ? "v.chamber_id = $1::text" : "v.chamber_id = any($1::text[])"} and ${FLOOR_ROLL_CALL_SQL}`;

/**
 * A nomination roll call with no record behind it: Congress stores the Senate's "On the
 * Nomination" votes, and the cloture and motion-to-proceed votes on a nomination (PN1078), with no
 * bill (decision 0768). A vote on a bill never matches, whatever its motion says.
 */
export const NOMINATION_MOTION_SQL = `(v.bill_id is null and v.motion ~* '^on the nomination|\\mPN ?[0-9]')`;

/** The same test in the page, for a row's label and result words. */
export const NOMINATION_MOTION = /^on the nomination|\bPN ?\d/i;

// Appointment and nomination records are read once as a small list, so the roll call's own read
// still walks votes_floor_roll_calls instead of probing a record for every row (K-326, K-596).
// Mississippi files its nominations under their own classification (decision 0768).
async function appointmentRecordIds(client: ClientBase, jurisdictionId: string): Promise<string[]> {
  const { rows } = await client.query<{ id: string }>(
    `select id from core.bills where jurisdiction_id = $1 and classification && array['appointment', 'nomination']`,
    [jurisdictionId],
  );
  return rows.map((r) => r.id).filter(Boolean);
}

// The chambers' nomination votes with no record, read as a small list through votes_bill's null
// entries: 475 Senate roll calls in Congress on 2026-12-14, none in any state.
async function nominationVoteIds(client: ClientBase, chambers: string[]): Promise<string[]> {
  const { rows } = await client.query<{ id: string }>(
    `select v.id from core.votes v
      where v.chamber_id = any($1::text[]) and ${FLOOR_ROLL_CALL_SQL} and ${NOMINATION_MOTION_SQL}`,
    [chambers],
  );
  return rows.map((r) => r.id).filter(Boolean);
}

/**
 * Whether the legislature has any appointment or nomination floor roll call, so the filter offers
 * the Appointments list only where it can show one (decision 0768). Both probes read an index: the
 * records' votes through votes_bill, and the votes with no bill through its null entries.
 */
export async function hasAppointmentVotes(client: ClientBase, jurisdictionId: string): Promise<boolean> {
  const ids = await appointmentRecordIds(client, jurisdictionId);
  const { rows } = await client.query<{ any: boolean }>(
    `select exists (select 1 from core.votes v where v.bill_id = any($2::uuid[]) and ${FLOOR_ROLL_CALL_SQL})
         or exists (select 1 from core.votes v join core.chambers ch on ch.id = v.chamber_id
                     where ch.jurisdiction_id = $1 and ${FLOOR_ROLL_CALL_SQL} and ${NOMINATION_MOTION_SQL}) as any`,
    [jurisdictionId, ids],
  );
  return rows[0]?.any ?? false;
}

/**
 * One page of floor roll calls, with aye and nay counts from the casts. A page past the last one
 * shows the last page, so an old link never lands on an empty list. Appointments stay out of the
 * default list and show only under `kind: "appointments"`.
 */
export async function floorVotePage(
  client: ClientBase,
  jurisdictionId: string,
  opts: {
    chamberId?: string | null;
    page?: number;
    limit?: number;
    /** Every roll call, or only appointments (K-596, decision 0624). */
    kind?: FloorVoteKind;
    /** Only roll calls with this stored result (K-858). */
    result?: FloorVoteResult | null;
    /** The first and last day voted, YYYY-MM-DD, both included (K-858). */
    from?: string | null;
    to?: string | null;
    /** Words in the motion, or a bill number or words that find the bill voted on (K-858). */
    q?: string | null;
    /** The legislature's code, so a Washington bill number matches on its key (AGENTS.md rule 6). */
    abbr?: string | null;
  } = {},
): Promise<{ rows: FloorVoteRow[]; total: number; page: number; limit: number }> {
  const limit = opts.limit ?? FLOOR_VOTES_PAGE;
  const chamberId = opts.chamberId ?? null;
  const chambers = (
    await client.query<{ id: string }>(
      `select id from core.chambers where jurisdiction_id = $1 and ($2::text is null or id = $2) order by id`,
      [jurisdictionId, chamberId],
    )
  ).rows.map((r) => r.id);
  if (chambers.length === 0) return { rows: [], total: 0, page: 1, limit };
  const appointmentIds = await appointmentRecordIds(client, jurisdictionId);
  const nominationIds = await nominationVoteIds(client, chambers);
  const appointments = opts.kind === "appointments";
  const ids = chambers.length === 1 ? chambers[0] : chambers;
  const params: unknown[] = [ids];
  // An appointment roll call is a vote on an appointment or nomination record, or a nomination vote
  // with no record, as Congress stores the Senate's (decision 0768). The second is matched by its
  // own id, which votes_floor_roll_calls holds, so the plain list still counts from the index alone.
  const records = appointmentIds.length ? `$${params.push(appointmentIds)}::uuid[]` : null;
  const nominations = nominationIds.length ? `$${params.push(nominationIds)}::uuid[]` : null;
  const appointmentFilter = appointments
    ? records && nominations
      ? `(v.bill_id = any(${records}) or v.id = any(${nominations}))`
      : records
        ? `v.bill_id = any(${records})`
        : nominations
          ? `v.id = any(${nominations})`
          : "false"
    : [records && `(v.bill_id is null or not (v.bill_id = any(${records})))`, nominations && `not (v.id = any(${nominations}))`]
        .filter(Boolean)
        .join(" and ") || "true";
  // The reader's filters (K-858). The dates and the result ride the floor roll call index, which
  // is ordered by day. The search matches words in the motion, or the roll call's bill as the bill
  // list's search would find it: a bill number on its key, or words in the bill.
  const filters: string[] = [];
  if (opts.result) {
    params.push(opts.result);
    filters.push(`v.result = $${params.length}`);
  }
  if (opts.from) {
    params.push(opts.from);
    filters.push(`v.voted_on >= $${params.length}::date`);
  }
  if (opts.to) {
    params.push(opts.to);
    filters.push(`v.voted_on <= $${params.length}::date`);
  }
  const q = opts.q?.trim();
  if (q) {
    params.push(`%${likeEscape(q)}%`);
    const words = `v.motion ilike $${params.length}`;
    // Each roll call's own bill, probed by its key: the bill list's match on that one row.
    const bill = billSearchSql(q, opts.abbr ?? null, params);
    filters.push(
      `(${words} or exists (select 1 from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
                            where b.id = v.bill_id and ${bill}))`,
    );
  }
  const narrowed = [appointmentFilter, ...filters].join(" and ");
  const where = `${floorRollCalls(chambers)} and ${narrowed}`;
  const counted = await client.query<{ n: number }>(`select count(*)::int as n from core.votes v where ${where}`, params);
  const total = counted.rows[0]?.n ?? 0;
  const last = Math.max(1, Math.ceil(total / limit));
  const page = Math.min(Math.max(1, opts.page ?? 1), last);
  if (total === 0) return { rows: [], total, page, limit };
  const limitParam = params.length + 1;
  const pageParams = [...params, limit, (page - 1) * limit];
  // A row past the page end in its own chamber cannot make the global page.
  const selection = chambers.length === 1
    ? `select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v where ${where}`
    : `select x.id, x.voted_on, x.voted_at, x.day_seq
         from unnest($1::text[]) ch(chamber_id)
         cross join lateral (
           select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
            where v.chamber_id = ch.chamber_id and ${FLOOR_ROLL_CALL_SQL} and ${narrowed}
            order by ${FLOOR_ORDER} limit ($${limitParam}::bigint + $${limitParam + 1}::bigint)
         ) x`;
  const { rows } = await client.query<FloorVoteRow>(
    floorVoteRowsSql(`${selection} order by ${FLOOR_ORDER} limit $${limitParam} offset $${limitParam + 1}`),
    pageParams,
  );
  return { rows, total, page, limit };
}

/** The address's value for the list of every legislature's floor roll calls (K-1044). */
export const ALL_FLOOR_VOTES = "all";

/** A search matching at most this many motions and this many bills reads only their roll calls. */
const SEARCH_FEW = 2000;
/** A row's place in FLOOR_ORDER for the next page's address: day, UTC time to the microsecond, day order, id. */
export function floorCursor(r: FloorVoteRow): string | null {
  if (!r.votedOnKey) return null;
  return `${r.votedOnKey}_${r.votedAtKey ?? ""}_${r.daySeq ?? ""}_${r.id}`;
}

type FloorCursor = { on: string; at: string | null; seq: number; id: string };

/**
 * The cursor `floorCursor` writes, checked part by part: a real day, a real time, a day order that
 * fits an integer, and a UUID. Anything else is null, which the list answers with an empty page.
 */
export function parseFloorCursor(raw: string): FloorCursor | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})_(?:(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{6}))?_(\d{1,9})?_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.exec(raw);
  if (!m) return null;
  const n = m.slice(1).map((x) => (x === undefined ? NaN : Number(x)));
  const real = (y: number, mo: number, d: number, h = 0, mi = 0, sec = 0) => {
    const t = new Date(Date.UTC(y, mo - 1, d, h, mi, sec));
    return y >= 1000 && t.getUTCFullYear() === y && t.getUTCMonth() === mo - 1 && t.getUTCDate() === d && t.getUTCHours() === h && t.getUTCMinutes() === mi && t.getUTCSeconds() === sec;
  };
  if (!real(n[0]!, n[1]!, n[2]!)) return null;
  const timed = m[4] !== undefined;
  if (timed && !real(n[3]!, n[4]!, n[5]!, n[6]!, n[7]!, n[8]!)) return null;
  return {
    on: `${m[1]}-${m[2]}-${m[3]}`,
    at: timed ? `${m[4]}-${m[5]}-${m[6]}T${m[7]}:${m[8]}:${m[9]}.${m[10]}` : null,
    seq: m[11] === undefined ? -1 : Number(m[11]),
    id: m[12]!.toLowerCase(),
  };
}

/** Postgres stopped the statement at the site's time limit, not for another cancel (both are SQLSTATE 57014). */
export function outOfTime(error: unknown): boolean {
  const e = error as { code?: unknown; message?: unknown } | null;
  return e?.code === "57014" && /statement timeout/i.test(String(e.message));
}

type FloorPage = { rows: FloorVoteRow[]; more: boolean; next: string | null; missing: boolean; limit: number };

function pageOf(rows: FloorVoteRow[], limit: number): FloorPage {
  const shown = rows.slice(0, limit);
  const more = rows.length > limit;
  return { rows: shown, more, next: more && shown.length ? floorCursor(shown.at(-1)!) : null, missing: false, limit };
}

/**
 * The page of a search that matched few roll calls: the matched motions' roll calls and the matched
 * bills' floor roll calls (votes_bill), under the page's other filters, in FLOOR_ORDER.
 */
async function readFew(
  client: ClientBase,
  motions: string[],
  bills: string[],
  filters: string[],
  params: unknown[],
  limit: number,
): Promise<FloorPage> {
  if (motions.length === 0 && bills.length === 0) return { rows: [], more: false, next: null, missing: false, limit };
  const m = params.push(motions);
  const b = params.push(bills);
  const { rows } = await client.query<FloorVoteRow>(
    floorVoteRowsSql(
      `select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
        where (v.id = any($${m}::uuid[]) or v.bill_id = any($${b}::uuid[])) and ${FLOOR_ROLL_CALL_SQL} and ${filters.join(" and ")}
        order by ${FLOOR_ORDER} limit $1`,
    ),
    params,
  );
  return pageOf(rows, limit);
}

/** A roll call's place in FLOOR_ORDER as one comparable row: a missing time or day order sorts last. */
const FLOOR_KEY = `(v.voted_on, coalesce(v.voted_at, '-infinity'::timestamptz), coalesce(v.day_seq, -1), v.id)`;

/** A live bill that matches the search, as the bill list's search would find it. */
const LIVE_BILL = (match: string) =>
  `select b.id from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id where b.removed_at is null and ${match}`;

/**
 * Whether roll call `v` is on a live bill that matches: one probe of the bill by its key. A scalar
 * subquery, so Postgres never builds the set of every matching bill for a page that stops early.
 */
const ON_LIVE_BILL = (match: string) =>
  `coalesce((select ${match} from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
              where b.id = v.bill_id and b.removed_at is null), false)`;

/**
 * One page of every legislature's floor roll calls, newest first (K-1044, decision 0912; K-1047,
 * decision 0914). It pages by keyset, never by offset or count: `after` is the last row's place in
 * the order as it was shown (`floorCursor`), so a row whose time or day order the normalizer fills in
 * later neither repeats nor skips rows. One index holds every chamber's floor roll calls in this
 * order (votes_floor_newest), so a page is read from that place until it is full; a deep page costs
 * what the first does. Appointment and nomination votes stay out, as in each legislature's default
 * list.
 *
 * A search first asks the trigram index on floor motions and the bill indexes which roll calls match.
 * Few matches (SEARCH_FEW of each) are read directly. More fill a page soon, so they are found by
 * walking the list's own index: a known few motions or bills by id, else the words of each roll call
 * in turn. A removed bill never matches, on either path.
 */
export async function allFloorVotePage(
  client: ClientBase,
  opts: {
    after?: string | null;
    limit?: number;
    result?: FloorVoteResult | null;
    from?: string | null;
    to?: string | null;
    q?: string | null;
    /** The few-match path's limit; tests lower it to read the broad path. */
    searchFew?: number;
  } = {},
): Promise<FloorPage> {
  const limit = opts.limit ?? FLOOR_VOTES_PAGE;
  const few = opts.searchFew ?? SEARCH_FEW;
  const params: unknown[] = [limit + 1];
  // Where the index is read from and to.
  const range: string[] = [];
  const filters: string[] = [
    // Not a vote on an appointment or nomination record, nor a nomination vote with no record.
    `not exists (select 1 from core.bills ab where ab.id = v.bill_id and ab.classification && array['appointment', 'nomination'])`,
    `not ${NOMINATION_MOTION_SQL}`,
  ];
  if (opts.after) {
    const c = parseFloorCursor(opts.after);
    if (!c) return { rows: [], more: false, next: null, missing: true, limit };
    const at = params.push(c.on, c.at, c.seq, c.id) - 3;
    // The day bound lets the index start at the cursor's day; the row test settles ties.
    range.push(
      `v.voted_on <= $${at}::date`,
      `${FLOOR_KEY} < ($${at}::date, coalesce(($${at + 1}::timestamp at time zone 'UTC'), '-infinity'::timestamptz), $${at + 2}::int, $${at + 3}::uuid)`,
    );
  }
  if (opts.from) range.push(`v.voted_on >= $${params.push(opts.from)}::date`);
  if (opts.to) range.push(`v.voted_on <= $${params.push(opts.to)}::date`);
  if (opts.result) filters.push(`v.result = $${params.push(opts.result)}`);

  /** The first page's rows that pass every filter, from the page's place in the index on. */
  const read = async (tests: string[]): Promise<FloorPage> => {
    const { rows } = await client.query<FloorVoteRow>(
      floorVoteRowsSql(
        `select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
          where ${[FLOOR_ROLL_CALL_SQL, ...range, ...tests].join(" and ")}
          order by ${FLOOR_ORDER} limit $1`,
      ),
      params,
    );
    return pageOf(rows, limit);
  };

  const q = opts.q?.trim();
  if (!q) return read(filters);

  const like = `%${likeEscape(q)}%`;
  const bp: unknown[] = [];
  const billMatch = billSearchSql(q, null, bp);
  const found = await client.query<{ motions: string[] | null; bills: string[] | null }>(
    `select array(select v.id from core.votes v where ${FLOOR_ROLL_CALL_SQL} and v.motion ilike $${bp.length + 1} limit ${few + 1}) as motions,
            array(${LIVE_BILL(billMatch)} limit ${few + 1}) as bills`,
    [...bp, like],
  );
  const motions = found.rows[0]?.motions ?? [];
  const bills = found.rows[0]?.bills ?? [];
  if (motions.length <= few && bills.length <= few) return readFew(client, motions, bills, [...range, ...filters], params, limit);
  const words = motions.length <= few ? `v.id = any($${params.push(motions)}::uuid[])` : `v.motion ilike $${params.push(like)}`;
  const bill = bills.length <= few ? `v.bill_id = any($${params.push(bills)}::uuid[])` : ON_LIVE_BILL(billSearchSql(q, null, params));
  return read([...filters, `(${words} or ${bill})`]);
}
