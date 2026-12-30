// Workspace bill rows: the tracked-bills table, a list's table and board, and the bill page.
// Every query that reads app runs inside inWorkspace (lib/db), so row-level security applies, and
// each one also names the workspace in its WHERE clause (AGENTS.md rule 16). The readers typed
// `Reader` touch only core and ingest, and the public bill page also calls them (lib/data/public.ts).
import type { WorkspaceTx } from "@/lib/db";
import { DEFAULT_GRADE, isConditional, type Grade } from "@kestrel/schema/positions";
import { POSITION_GRADE, POSITION_JOIN, REVIEW_DUE, same, view, type PositionFields } from "@/lib/data/positions";
import { auditMany, type AuditEntry } from "@/lib/data/auditBatch";
import { checkBillLimit, LimitReached } from "@/lib/data/limits";
import { listById, PositionsChangedError, removeItems, workspaceHolder } from "@/lib/data/lists";
import type { PositionFilter } from "@/lib/folderView";
import type { Stage } from "@/lib/stages";
import { listedRole } from "@/lib/data/roles";
import { PIP_STAGES } from "@/lib/stages";
import { TABLE_PAGE_SIZE } from "@/lib/paging";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { type ReportedPosition, namesBillsSql } from "@/lib/data/lobbyingLabels";

/** Readers of core alone need only a connection; the public site passes a public transaction. */
export type Reader = Pick<WorkspaceTx, "client">;

export type BillRow = {
  itemId: string;
  watchlistId: string;
  billId: string;
  identifier: string;
  title: string;
  jurisdictionId: string;
  abbr: string;
  /** The origin chamber's kind (lower, upper, unicameral) and name, for the folder's chamber menu. */
  chamberKind: string | null;
  chamberName: string | null;
  /** The bill's legislature's zone, for the list's source line (decision 0114). */
  timeZone: string;
  stage: Stage;
  lastLive: Stage | null;
  lastActionOn: string | null;
  lastAction: string | null;
  sponsor: string | null;
  /** The prime sponsor's person, for the link to the profile; null for a name with no person (K-337). */
  sponsorId?: string | null;
  sponsorParty: string | null;
  sponsorDistrict: string | null;
  /** The grade the item holds for its client (K-88); monitor when none is set. */
  position: Grade;
  /** True when a newer version was adopted since the position was set (decision 0141). */
  reviewDue: boolean;
  /** The holder's client, the position's version, and the newest live version, for its review link. */
  clientId?: string | null;
  positionVersionId?: string | null;
  newestVersionId?: string | null;
  /**
   * When that position was last set (set_at as text), or null when none is: the inline menu sends
   * it back so a change another member saved since, to any field, refuses the menu's (K-912).
   */
  positionSetAt: string | null;
  /**
   * The positions removing this item would delete (K-912, decision 0813): the bill's positions in
   * the workspace when this is its last item, otherwise 0. The no-script Remove shows and sends it.
   */
  removalPositions: number;
  priority: number;
  clientName: string | null;
  /** The item's owner (app.watchlist_items.assignee_id, K-916), or null when nobody owns it. */
  assigneeId?: string | null;
  assigneeName: string | null;
  addedAt: Date;
};

const ROW_SELECT = `
  select wi.id as "itemId", wi.watchlist_id as "watchlistId", b.id as "billId", b.identifier,
         coalesce(b.short_title, b.title) as title, b.jurisdiction_id as "jurisdictionId",
         j.abbr as abbr,
         ch.kind as "chamberKind",
         ch.name as "chamberName",
         j.timezone as "timeZone", b.stage,
         case when b.stage = 'dead' then
           (select split_part(k.dedupe_key, '>', 1) from core.event_keys k
             where k.bill_id = b.id and k.type = 'stage.changed' and k.dedupe_key like '%>dead'
             order by k.id desc limit 1)
         end as "lastLive",
         b.last_action_on as "lastActionOn", la.description as "lastAction",
         sp.name as sponsor, sp.person_id as "sponsorId", sp.party as "sponsorParty", sp.district as "sponsorDistrict",
         ${POSITION_GRADE} as position, ${REVIEW_DUE} as "reviewDue", pos.set_at::text as "positionSetAt",
         wi.client_id as "clientId", pos.bill_version_id as "positionVersionId",
         (select v.id from core.bill_versions v
           where v.bill_id = b.id and v.removed_at is null
           order by v.ordinal desc, v.id desc limit 1) as "newestVersionId",
         case when exists (select 1 from app.watchlist_items o
                            where o.workspace_id = wi.workspace_id and o.bill_id = wi.bill_id and o.id <> wi.id) then 0
              else (select count(*)::int from app.positions rp
                     where rp.workspace_id = wi.workspace_id and rp.bill_id = wi.bill_id) end as "removalPositions",
         wi.priority,
         c.name as "clientName", wi.assignee_id as "assigneeId", u.name as "assigneeName", wi.added_at as "addedAt"
    from ${OPEN_ITEMS}
    join core.bills b on b.id = wi.bill_id
    join core.jurisdictions j on j.id = b.jurisdiction_id
    left join core.chambers ch on ch.id = b.origin_chamber_id
    ${POSITION_JOIN}
    left join app.clients c on c.id = wi.client_id
    left join app.users u on u.id = wi.assignee_id
    left join lateral (
      select coalesce(p.full_name, s.name_raw) as name, p.id as person_id, r.party, d.code as district
        from core.bill_sponsors s
        left join core.people p on p.id = s.person_id
        left join lateral ${listedRole("s.person_id")} r on true
        left join core.districts d on d.id = r.district_id
       where s.bill_id = b.id and s.kind = 'primary' and s.removed_on is null
       order by s.ordinal limit 1) sp on true
    left join lateral (
      select a.description from core.bill_actions a
       where a.bill_id = b.id and a.removed_at is null and a.acted_on <= b.last_action_on
       order by a.acted_on desc, a.ordinal desc limit 1) la on true`;

/**
 * The folder filters (K-916, decision 0817), evaluated in SQL before any paging so a page, a
 * count, and an export all see the same rows. Every value has been checked by folderQuery
 * (lib/folderView.ts); the SQL takes each one as a parameter, never as text.
 */

export type BillFilter = {
  /** The origin chamber's kind (lower, upper, unicameral). */
  chamber?: string | null;
  /** Words in the title, or a bill number with or without its spaces and periods. */
  q?: string;
  pos?: PositionFilter;
  /** "me", "unassigned", or a member's user id. */
  assignee?: string;
  review?: "due";
  /** A client's id: only the items on that client's lists. */
  client?: string;
};

/** The groups of the Position filter. "Unset" is an item whose holder has no position row. */
const POSITION_SQL: Record<PositionFilter, string> = {
  support: "pos.grade in ('strong_support', 'support')",
  oppose: "pos.grade in ('oppose', 'strong_oppose')",
  conditional: "pos.grade in ('support_if_amended', 'oppose_unless_amended')",
  neutral: "pos.grade in ('neutral', 'concerns', 'monitor')",
  unset: "pos.id is null",
};

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A LIKE pattern that matches `text` anywhere, with its own %, _, and backslash taken literally. */
function contains(text: string): string {
  return `%${text.replace(/[\\%_]/g, (c) => `\\${c}`)}%`;
}

/** True when any filter beyond the chamber is set. */
export function hasBillFilter(f: BillFilter | undefined): boolean {
  return Boolean(f && (f.q || f.pos || f.assignee || f.review || f.client));
}

/**
 * The WHERE clauses for a folder's scope and filters, over an item `wi`, its bill `b`, its origin
 * chamber `ch`, and its holder's position `pos` (POSITION_JOIN). Pushes each value onto `params`.
 */
export function scopeWhere(
  tx: WorkspaceTx,
  params: unknown[],
  scope: FolderScope,
  filter: BillFilter = {},
): string {
  params.push(tx.ws.id);
  let where = `where wi.workspace_id = $${params.length} and b.removed_at is null`;
  const add = (value: unknown, clause: (n: string) => string) => {
    params.push(value);
    where += ` and ${clause(`$${params.length}`)}`;
  };
  if (scope.watchlistId) add(scope.watchlistId, (n) => `wi.watchlist_id = ${n}`);
  if (scope.clientId) add(scope.clientId, (n) => `wi.client_id = ${n}`);
  if (filter.chamber) add(filter.chamber, (n) => `ch.kind = ${n}`);
  if (filter.client && UUID_RE.test(filter.client)) add(filter.client, (n) => `wi.client_id = ${n}::uuid`);
  if (filter.pos && Object.hasOwn(POSITION_SQL, filter.pos)) where += ` and ${POSITION_SQL[filter.pos]}`;
  if (filter.review === "due") where += ` and ${REVIEW_DUE}`;
  if (filter.assignee === "unassigned") where += " and wi.assignee_id is null";
  else if (filter.assignee === "me") add(tx.ws.userId, (n) => `wi.assignee_id = ${n}::uuid`);
  else if (filter.assignee && UUID_RE.test(filter.assignee)) add(filter.assignee, (n) => `wi.assignee_id = ${n}::uuid`);
  const q = filter.q?.trim();
  if (q) {
    params.push(contains(q));
    const words = `$${params.length}`;
    const compact = q.toUpperCase().replace(/[\s.]/g, "");
    params.push(compact ? contains(compact) : null);
    const number = `$${params.length}`;
    where += ` and (coalesce(b.short_title, b.title) ilike ${words} or b.identifier ilike ${words}
                    or (${number}::text is not null
                        and upper(regexp_replace(b.identifier, '[[:space:].]', '', 'g')) like ${number}))`;
  }
  return where;
}

/** Which items a folder holds: one list's, one client's, or (neither) the whole workspace's. */
export type FolderScope = { watchlistId?: string; clientId?: string };

/** The joins scopeWhere's clauses read: the bill, its legislature and chamber, the position. */
export const FILTER_FROM = `from ${OPEN_ITEMS}
    join core.bills b on b.id = wi.bill_id
    join core.jurisdictions j on j.id = b.jurisdiction_id
    left join core.chambers ch on ch.id = b.origin_chamber_id
    ${POSITION_JOIN}`;

/** Items in one list, or (with no list) one row per tracked bill in the workspace. */
export async function billRows(
  tx: WorkspaceTx,
  filter: FolderScope & { where?: BillFilter } = {},
): Promise<BillRow[]> {
  const params: unknown[] = [];
  const where = scopeWhere(tx, params, filter, filter.where);
  const text = filter.watchlistId
    ? `${ROW_SELECT} ${where} order by b.last_action_on desc nulls last, b.identifier`
    : `select * from (${ROW_SELECT.replace("select wi.id", "select distinct on (b.id) wi.id")}
         ${where} order by b.id, wi.added_at) t order by "lastActionOn" desc nulls last, identifier`;
  return (await tx.client.query<BillRow>(text, params)).rows;
}

/** The folder orders (lib/folderView.ts SORTS) in SQL, over the keys a page query selects. */
export type BillSort = "latest" | "number" | "stage";

/**
 * How far a bill got, as the stage bar fills it (pipsFilled in lib/stages.ts): a vetoed bill at
 * the executive, and a dead one at the last stage it reached alive.
 */
function stageRankSql(stage: string, lastLive: string): string {
  const rank = (s: string) => `case ${s} ${PIP_STAGES.map((p, i) => `when '${p}' then ${i + 1}`).join(" ")} else 0 end`;
  return `case ${stage} when 'vetoed' then ${PIP_STAGES.indexOf("to_executive") + 1}
            when 'dead' then ${rank(lastLive)} else ${rank(stage)} end`;
}

const ORDER_SQL: Record<BillSort, string> = {
  latest: "k.last_action_on desc nulls last, k.identifier, k.item_id",
  number: "k.abbr, k.bill_type, k.base_number, k.identifier, k.item_id",
  stage: `${stageRankSql("k.stage", "k.last_live")} desc, k.abbr, k.bill_type, k.base_number, k.identifier, k.item_id`,
};

export type BillPage = {
  rows: BillRow[];
  /** The rows the filters keep, across every page. */
  total: number;
  page: number;
  pages: number;
  /** The 1-based numbers of the first and last rows shown, 0 and 0 for none. */
  first: number;
  last: number;
};

/**
 * One page of a folder's table (K-916, plan T11): the filters, the order, and the page are all
 * applied in SQL, so the table reads at most `size` full rows (with their sponsor and last action)
 * however many bills the workspace tracks, and one count. A page past the end shows the last page,
 * as slicePage does. Two statements in turn on the one transaction: never Promise.all on it.
 */
export async function billPage(
  tx: WorkspaceTx,
  scope: FolderScope,
  filter: BillFilter,
  sort: BillSort,
  page: number,
  size = TABLE_PAGE_SIZE,
): Promise<BillPage> {
  const params: unknown[] = [];
  const where = scopeWhere(tx, params, scope, filter);
  const distinct = scope.watchlistId ? "" : "distinct on (b.id)";
  const pick = scope.watchlistId ? "" : "order by b.id, wi.added_at";
  params.push(size);
  const sizeP = `$${params.length}`;
  params.push(Math.max(1, Math.floor(page)));
  const pageP = `$${params.length}`;
  const { rows: keys } = await tx.client.query<{ itemId: string | null; total: number; page: number }>(
    `with k as (
       select ${distinct} wi.id as item_id, b.last_action_on, b.identifier, j.abbr, b.bill_type, b.base_number, b.stage,
              case when b.stage = 'dead' then
                (select split_part(x.dedupe_key, '>', 1) from core.event_keys x
                  where x.bill_id = b.id and x.type = 'stage.changed' and x.dedupe_key like '%>dead'
                  order by x.id desc limit 1)
              end as last_live
         ${FILTER_FROM}
         ${where}
         ${pick}),
     n as (select count(*)::int as total from k),
     p as (select least(${pageP}::int, greatest(1, ceil(n.total::numeric / ${sizeP})::int)) as page from n)
     select pg.item_id as "itemId", n.total, p.page
       from n cross join p
       left join lateral (
         select k.item_id from k order by ${ORDER_SQL[sort]}
          limit ${sizeP} offset (p.page - 1) * ${sizeP}) pg on true`,
    params,
  );
  const total = keys[0]?.total ?? 0;
  const shown = keys[0]?.page ?? 1;
  const ids = keys.map((k) => k.itemId).filter((id): id is string => id !== null);
  let rows: BillRow[] = [];
  if (ids.length > 0) {
    const read = await tx.client.query<BillRow>(
      `${ROW_SELECT} where wi.workspace_id = $1 and wi.id = any($2::uuid[])`,
      [tx.ws.id, ids],
    );
    const at = new Map(ids.map((id, i) => [id, i]));
    rows = read.rows.sort((a, b) => at.get(a.itemId)! - at.get(b.itemId)!);
  }
  const start = (shown - 1) * size;
  return {
    rows,
    total,
    page: shown,
    pages: Math.max(1, Math.ceil(total / size)),
    first: rows.length ? start + 1 : 0,
    last: start + rows.length,
  };
}

/**
 * What a folder's head and menus need without its rows (K-916, plan T11): how many bills it holds,
 * which bills those are (ids only, for the new-since-last-look count), and the chambers among
 * them for the chamber menu. One statement, with no sponsor or action lookups.
 */
export type FolderFacets = {
  total: number;
  billIds: string[];
  /** Each bill's legislature, once per bill: the add-bills menu starts on the most common. */
  jurisdictionIds: string[];
  chambers: { chamberKind: string | null; chamberName: string | null }[];
};

export async function folderFacets(tx: WorkspaceTx, scope: FolderScope): Promise<FolderFacets> {
  const params: unknown[] = [];
  const where = scopeWhere(tx, params, scope);
  const { rows } = await tx.client.query<{
    total: number;
    billIds: string[] | null;
    jurisdictionIds: string[] | null;
    chambers: FolderFacets["chambers"] | null;
  }>(
    `with i as (
       select distinct b.id as bill_id, b.jurisdiction_id, ch.kind, ch.name
         from ${OPEN_ITEMS}
         join core.bills b on b.id = wi.bill_id
         left join core.chambers ch on ch.id = b.origin_chamber_id
         ${where})
     select (select count(distinct bill_id)::int from i) as total,
            (select array_agg(distinct bill_id) from i) as "billIds",
            (select array_agg(jurisdiction_id) from (select distinct bill_id, jurisdiction_id from i) x) as "jurisdictionIds",
            (select json_agg(c) from (select distinct kind as "chamberKind", name as "chamberName" from i
                                       where kind is not null) c) as chambers`,
    params,
  );
  const r = rows[0];
  return {
    total: r?.total ?? 0,
    billIds: r?.billIds ?? [],
    jurisdictionIds: r?.jurisdictionIds ?? [],
    chambers: r?.chambers ?? [],
  };
}

/**
 * The workspace's members for the Share circles and the Owner menus (K-916, plan T11): one light
 * read, at most `limit` rows, in the order the Share dialog lists them. A client guest is never
 * an owner, and the page does not read this for a guest.
 */
export type Teammate = { userId: string; name: string | null; email: string; avatarUrl: string | null; role: string };

export async function teammates(tx: WorkspaceTx, limit = 200): Promise<Teammate[]> {
  return (
    await tx.client.query<Teammate>(
      `select m.user_id as "userId", u.name, u.email, u.avatar_url as "avatarUrl", m.role
         from app.memberships m join app.users u on u.id = m.user_id
        where m.workspace_id = $1
        order by array_position(array['owner','admin','editor','viewer','guest'], m.role), u.name
        limit $2`,
      [tx.ws.id, limit],
    )
  ).rows;
}

/** The roles that may own a bill: the ones that can change it (decision 0817). */
export const OWNER_ROLES = ["owner", "admin", "editor"] as const;

export type BillDetail = {
  id: string;
  identifier: string;
  title: string;
  shortTitle: string | null;
  description: string | null;
  jurisdictionId: string;
  jurisdictionName: string;
  abbr: string;
  /** The legislature's zone, such as "America/Los_Angeles", for times on the page. */
  timeZone: string;
  sessionName: string;
  /** The session, type, and number the bill's public address is built from (billPath, K-344). */
  sessionIdentifier: string;
  billType: string;
  baseNumber: number;
  stage: Stage;
  lastLive: Stage | null;
  originChamberId: string | null;
  introducedOn: string | null;
  lastActionOn: string | null;
  adapter: string | null;
  asOf: Date | null;
  /** The legislature has a lobbying source whose reports name bills, so the page has a Lobbying section (K-978). */
  lobbyNamed?: boolean;
  /**
   * Enough of how many organizations lobbied on the bill, signed in on it, and rulemakings follow
   * from it for the connections panel to hold the five rows it will draw while it loads (K-1029).
   * Lobbying is the stored count; the others read at most 25 index entries each and stop at 7 (enough
   * to know whether the panel's "5 of 6" or only its link shows), so a busy bill costs no more
   * than a quiet one. The panel's own read is still made after the page loads. Absent in a
   * detail cached before. `positions` are those of the stored top five organizations, in order, so
   * the skeleton's rows wrap them as the panel will (K-1098).
   */
  lobbyRulesCounts?: { lobbied: number; signed: number; rules: number; positions?: ReportedPosition[][] | null };
};

export async function billDetail(tx: Reader, billId: string): Promise<BillDetail | null> {
  const { rows } = await tx.client.query<BillDetail>(
    `select b.id, b.identifier, b.title, b.short_title as "shortTitle", b.description,
            b.jurisdiction_id as "jurisdictionId", j.name as "jurisdictionName", j.abbr,
            j.timezone as "timeZone", s.name as "sessionName", s.identifier as "sessionIdentifier",
            b.bill_type as "billType", b.base_number as "baseNumber", b.stage,
            (select split_part(k.dedupe_key, '>', 1) from core.event_keys k
              where k.bill_id = b.id and k.type = 'stage.changed' and k.dedupe_key like '%>dead'
              order by k.id desc limit 1) as "lastLive",
            b.origin_chamber_id as "originChamberId", b.introduced_on as "introducedOn",
            b.last_action_on as "lastActionOn", r.adapter,
            (select max(x.finished_at) from ingest.runs x
              where x.adapter = r.adapter and x.status = 'succeeded'
                and (x.jurisdiction_id = b.jurisdiction_id or x.jurisdiction_id is null)) as "asOf",
            coalesce(${namesBillsSql("b.jurisdiction_id")}, false) as "lobbyNamed",
            json_strip_nulls(json_build_object(
              'lobbied', coalesce((select ls.orgs from core.lobby_bill_summaries ls where ls.bill_id = b.id),
                                  (select count(*) from (select 1 from core.lobby_org_bills lb where lb.bill_id = b.id limit 5) x)),
              'positions', (select jsonb_agg(coalesce(t.o->'positions', '[]') order by t.n)
                              from core.lobby_bill_summaries ls, jsonb_array_elements(ls.top_orgs) with ordinality t(o, n)
                             where ls.bill_id = b.id and t.n <= 5
                            having bool_or(jsonb_array_length(coalesce(t.o->'positions', '[]')) > 0)),
              'signed', (select least(7, count(distinct x.org_id)) from (select t.org_id from core.testimony t
                           where t.bill_id = b.id limit 25) x),
              'rules', (select least(7, count(distinct x.rulemaking_id)) from (select f.rulemaking_id from core.rule_filing_bills fb
                          join core.rule_filings f on f.id = fb.filing_id and f.rulemaking_id is not null
                         where fb.bill_id = b.id limit 25) x)
            )) as "lobbyRulesCounts"
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
       left join ingest.runs r on r.id = b.last_run_id
      where b.id = $1 and b.removed_at is null`,
    [billId],
  );
  return rows[0] ?? null;
}

/** The workspace's items for this bill (a guest sees only their client's). */
export async function billItems(tx: WorkspaceTx, billId: string) {
  const { rows } = await tx.client.query<{
    itemId: string;
    watchlistId: string;
    listName: string;
    position: Grade;
    reviewDue: boolean;
    clientName: string | null;
  }>(
    `select wi.id as "itemId", wi.watchlist_id as "watchlistId", l.name as "listName",
            ${POSITION_GRADE} as position, ${REVIEW_DUE} as "reviewDue", c.name as "clientName"
       from ${OPEN_ITEMS}
       join app.watchlists l on l.id = wi.watchlist_id
       ${POSITION_JOIN}
       left join app.clients c on c.id = wi.client_id
      where wi.workspace_id = $1 and wi.bill_id = $2
      order by l.name`,
    [tx.ws.id, billId],
  );
  return rows;
}

export type Chamber = { id: string; kind: string; name: string; seats: number | null };

export async function chambersFor(tx: Reader, jurisdictionId: string): Promise<Chamber[]> {
  return (
    await tx.client.query<Chamber>(
      "select id, kind, name, seats from core.chambers where jurisdiction_id = $1",
      [jurisdictionId],
    )
  ).rows;
}

export type Action = {
  id: string;
  actedOn: string;
  chamberId: string | null;
  actor: string;
  description: string;
};

export async function billActions(tx: Reader, billId: string): Promise<Action[]> {
  return (
    await tx.client.query<Action>(
      `select id, acted_on as "actedOn", chamber_id as "chamberId", actor, description
         from core.bill_actions where bill_id = $1 and removed_at is null
        order by acted_on, ordinal`,
      [billId],
    )
  ).rows;
}

export type StageChange = { from: string; to: string; occurredOn: string | null };

/** Stage changes from the event log, oldest first (dedupe key "from>to"). */
export async function stageChanges(tx: Reader, billId: string): Promise<StageChange[]> {
  return (
    await tx.client.query<StageChange>(
      `select split_part(k.dedupe_key, '>', 1) as "from", split_part(k.dedupe_key, '>', 2) as "to",
              (select e.occurred_on from core.bill_events e where e.event_id = k.id limit 1)
                as "occurredOn"
         from core.event_keys k
        where k.bill_id = $1 and k.type = 'stage.changed'
        order by k.id`,
      [billId],
    )
  ).rows;
}

export type Vote = {
  id: string;
  chamberId: string;
  chamberName: string;
  chamberSeats: number | null;
  committeeName: string | null;
  votedOn: string;
  motion: string;
  motionKind: string;
  threshold: string;
  recordKind: string;
  result: "pass" | "fail" | null;
  reportedCounts: Record<string, number>;
  countsMatch: boolean | null;
  adapter: string | null;
  asOf: Date | null;
};

export type Cast = {
  voteId: string;
  personId: string | null;
  name: string;
  position: string;
  party: string | null;
  district: string | null;
};

/**
 * The casts behind a bill's roll calls as counts, one row per vote, position, and party (K-411,
 * decision 0469). The bill page shows each roll call's tally and party split, never its member
 * list, which the vote page draws, so no member name leaves the database here. The
 * vote_casts_party index (vote_id, party_at_vote, position) answers it without the cast rows.
 */
export type CastCount = { voteId: string; position: string; party: string | null; n: number };

async function votesOf(tx: Reader, billId: string): Promise<Vote[]> {
  return (
    await tx.client.query<Vote>(
      `select v.id, v.chamber_id as "chamberId", ch.name as "chamberName",
              ch.seats as "chamberSeats", cm.name as "committeeName", v.voted_on as "votedOn",
              v.motion, v.motion_kind as "motionKind", v.threshold, v.record_kind as "recordKind",
              v.result, v.reported_counts as "reportedCounts", v.counts_match as "countsMatch",
              r.adapter,
              (select max(x.finished_at) from ingest.runs x
                where x.adapter = r.adapter and x.status = 'succeeded'
                  and (x.jurisdiction_id = ch.jurisdiction_id or x.jurisdiction_id is null)) as "asOf"
         from core.votes v
         join core.chambers ch on ch.id = v.chamber_id
         left join core.committees cm on cm.id = v.committee_id
         left join ingest.runs r on r.id = v.last_run_id
        where v.bill_id = $1 and v.removed_at is null
        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc`,
      [billId],
    )
  ).rows;
}

export const CAST_COUNTS_SQL = `select c.vote_id as "voteId", c.position, c.party_at_vote as party, count(*)::int as n
         from core.vote_casts c
        where c.vote_id = any($1::uuid[])
        group by c.vote_id, c.party_at_vote, c.position
        order by c.vote_id, c.party_at_vote nulls last, c.position`;

/** A bill's votes with their casts counted by position and party: what the bill page shows. */
export async function billVoteCounts(
  tx: Reader,
  billId: string,
): Promise<{ votes: Vote[]; counts: CastCount[] }> {
  const votes = await votesOf(tx, billId);
  if (votes.length === 0) return { votes, counts: [] };
  const counts = (await tx.client.query<CastCount>(CAST_COUNTS_SQL, [votes.map((v) => v.id)])).rows;
  return { votes, counts: counts.map((c) => ({ ...c, n: Number(c.n) })) };
}

/**
 * The casts of a few named members on a bill's roll calls, for "How your legislators voted"
 * (K-411): the reader's own legislators, never the whole chamber.
 */
export async function memberCasts(tx: Reader, billId: string, personIds: string[]): Promise<Cast[]> {
  if (personIds.length === 0) return [];
  return (
    await tx.client.query<Cast>(
      `select c.vote_id as "voteId", c.person_id as "personId",
              coalesce(p.full_name, c.name_raw) as name, c.position,
              c.party_at_vote as party, c.district_at_vote as district
         from core.votes v
         join core.vote_casts c on c.vote_id = v.id
         left join core.people p on p.id = c.person_id
        where v.bill_id = $1 and v.removed_at is null and c.person_id = any($2::uuid[])
        order by coalesce(p.sort_name, c.name_raw)`,
      [billId, personIds],
    )
  ).rows;
}

export async function billVotes(
  tx: Reader,
  billId: string,
): Promise<{ votes: Vote[]; casts: Cast[] }> {
  const votes = await votesOf(tx, billId);
  if (votes.length === 0) return { votes, casts: [] };
  const casts = (
    await tx.client.query<Cast>(
      `select c.vote_id as "voteId", c.person_id as "personId",
              coalesce(p.full_name, c.name_raw) as name, c.position,
              c.party_at_vote as party, c.district_at_vote as district
         from core.vote_casts c left join core.people p on p.id = c.person_id
        where c.vote_id = any($1::uuid[])
        order by coalesce(p.sort_name, c.name_raw)`,
      [votes.map((v) => v.id)],
    )
  ).rows;
  return { votes, casts };
}

/**
 * The source of each adapter behind these bills, with its latest successful run in those bills'
 * own legislatures (decision 0393).
 */
export async function sourcesFor(
  tx: Reader,
  billIds: string[],
): Promise<{ adapter: string | null; asOf: Date | null }[]> {
  if (billIds.length === 0) return [];
  return (
    await tx.client.query<{ adapter: string | null; asOf: Date | null }>(
      `select r.adapter,
              (select max(x.finished_at) from ingest.runs x
                where x.adapter = r.adapter and x.status = 'succeeded'
                  and (x.jurisdiction_id = any(r.jurisdictions) or x.jurisdiction_id is null)) as "asOf"
         from (select r.adapter, array_agg(distinct b.jurisdiction_id) as jurisdictions from core.bills b
                 left join ingest.runs r on r.id = b.last_run_id
                where b.id = any($1::uuid[])
                group by r.adapter) r
        order by r.adapter`,
      [billIds],
    )
  ).rows;
}

// ---- Bulk triage on a list's items (K-916, plan T4, decision 0817) ----
//
// The table's checkboxes name list items (app.watchlist_items ids), never deduplicated bill rows,
// so each action knows exactly which list, bill, and list client it touches. A position names its
// holder (the workspace or one client) explicitly. Every check runs in the caller's one
// inWorkspace transaction, and any refusal throws BulkRefused so the transaction writes nothing.

/** The most items one bulk action takes: one table page. */
export const BULK_LIMIT = TABLE_PAGE_SIZE;

export class BulkRefused extends Error {
  constructor(message: string) {
    super(message);
    this.name = "BulkRefused";
  }
}

export type BulkItem = { itemId: string; billId: string; clientId: string | null; identifier: string };

/** The ids a form sent, each a well-formed uuid, each once; null when any is not. */
export function selectedIds(values: readonly unknown[]): string[] | null {
  const out = new Set<string>();
  for (const v of values) {
    if (typeof v !== "string" || !UUID_RE.test(v)) return null;
    out.add(v.toLowerCase());
  }
  return [...out];
}

/**
 * The selected items, each one on this open list in this workspace. Refuses the whole selection
 * when any id is malformed, another workspace's, another list's, or gone: nothing is applied to
 * part of a forged or stale selection.
 *
 * With `lock`, one statement first locks every item on the selected bills, on any of the
 * workspace's lists, in id order, and only then is the selection read. That is the one lock order
 * for bulk actions, and the order setPosition and removalImpact use for a single bill, so two
 * editors acting on the same bill from different lists wait in turn and never deadlock, and
 * whatever is read afterwards is what the editor before them committed.
 */
export async function listItemsFor(
  tx: WorkspaceTx,
  listId: string,
  itemIds: readonly unknown[],
  lock = true,
): Promise<BulkItem[]> {
  const ids = selectedIds(itemIds);
  if (!ids || !UUID_RE.test(listId)) throw new BulkRefused("Reload the page and select the bills again.");
  if (ids.length === 0) throw new BulkRefused("Select at least one bill.");
  if (ids.length > BULK_LIMIT) throw new BulkRefused(`Select up to ${BULK_LIMIT} bills at a time.`);
  const list = await tx.client.query(
    "select 1 from app.watchlists where workspace_id = $1 and id = $2 and archived_at is null",
    [tx.ws.id, listId],
  );
  if (!list.rows.length) throw new BulkRefused("That list is gone or you do not have access.");
  if (lock) {
    await tx.client.query(
      `select id from app.watchlist_items
        where workspace_id = $1
          and bill_id in (select s.bill_id from app.watchlist_items s
                           where s.workspace_id = $1 and s.watchlist_id = $2 and s.id = any($3::uuid[]))
        order by id for update`,
      [tx.ws.id, listId, ids],
    );
  }
  const { rows } = await tx.client.query<BulkItem>(
    `select wi.id as "itemId", wi.bill_id as "billId", wi.client_id as "clientId", b.identifier
       from ${OPEN_ITEMS} join core.bills b on b.id = wi.bill_id
      where wi.workspace_id = $1 and wi.watchlist_id = $2 and wi.id = any($3::uuid[])
      order by wi.id`,
    [tx.ws.id, listId, ids],
  );
  if (rows.length !== ids.length) {
    throw new BulkRefused("Some selected bills are no longer on this list. Reload the page and select again.");
  }
  return rows;
}

/** Items grouped by their list client, so each live notice goes to the people who can read it. */
export function byClient<T extends { clientId: string | null }>(items: readonly T[]): Map<string | null, T[]> {
  const out = new Map<string | null, T[]>();
  for (const i of items) out.set(i.clientId, [...(out.get(i.clientId) ?? []), i]);
  return out;
}

/** `ids` in runs of at most `size`, in order. */
export function chunks<T>(ids: readonly T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < ids.length; i += size) out.push(ids.slice(i, i + size));
  return out;
}

/**
 * Sets (or with null clears) the owner of each item. The owner must be a current member who can
 * edit (decision 0817): a viewer, a client guest, or someone from another workspace is refused.
 * Returns how many items changed; each change writes an audit row.
 */
export async function assignItems(
  tx: WorkspaceTx,
  items: readonly BulkItem[],
  assigneeId: string | null,
  /** The change's undo token (K-940): written on each audit row, so Undo can find the change. */
  undo?: string,
): Promise<number> {
  if (assigneeId !== null) {
    if (!UUID_RE.test(assigneeId)) throw new BulkRefused("Choose a member of this workspace.");
    const ok = await tx.client.query(
      "select 1 from app.memberships where workspace_id = $1 and user_id = $2 and role = any($3::text[])",
      [tx.ws.id, assigneeId, OWNER_ROLES],
    );
    if (!ok.rows.length) throw new BulkRefused("Choose a member of this workspace who can edit bills.");
  }
  const { rows } = await tx.client.query<{ id: string; before: string | null }>(
    `with old as (
       select id, assignee_id from app.watchlist_items
        where workspace_id = $1 and id = any($2::uuid[]) and assignee_id is distinct from $3::uuid)
     update app.watchlist_items wi set assignee_id = $3::uuid
       from old where wi.id = old.id and wi.workspace_id = $1
     returning wi.id, old.assignee_id as before`,
    [tx.ws.id, items.map((i) => i.itemId), assigneeId],
  );
  await auditMany(
    tx,
    rows.map((r) => ({
      action: "item.assigned",
      targetType: "watchlist_item",
      targetId: r.id,
      before: { assigneeId: r.before },
      after: undo ? { assigneeId, undo } : { assigneeId },
    })),
  );
  return rows.length;
}

/**
 * Sets one grade for one holder on each selected item's bill (decision 0817): the workspace itself
 * (null) or one of its current clients, chosen by the editor. Each position keeps its reason,
 * tags, and notes, and keeps its condition and draft link while the grade stays conditional, as
 * the table's inline menu does (setGrade). Returns how many positions changed.
 *
 * `items` come locked from listItemsFor, which holds every item on these bills, so an edit from
 * any list has either committed before the read below or waits for this transaction. The read
 * locks the position rows too, so the fields kept are always the newest saved ones.
 */
export async function setBulkPosition(
  tx: WorkspaceTx,
  items: readonly BulkItem[],
  holder: string | null,
  grade: Grade,
  /** The change's undo token (K-940): the audit rows then also hold what Undo needs to put each position back exactly. */
  undo?: string,
): Promise<{ saved: number; unchanged: number }> {
  if (holder !== null) {
    const ok = UUID_RE.test(holder)
      ? await tx.client.query("select 1 from app.clients where workspace_id = $1 and id = $2 and archived_at is null", [
          tx.ws.id,
          holder,
        ])
      : { rows: [] };
    if (!ok.rows.length) throw new BulkRefused("Choose the workspace or one of its current clients.");
  }
  const billIds = [...new Set(items.map((i) => i.billId))];
  const { rows: old } = await tx.client.query<PositionFields & { billId: string; setBy: string | null; setAt: string; billVersionId: string | null }>(
    `select bill_id as "billId", grade, reason, condition, draft_id as "draftId", tags, notes,
            set_by as "setBy", set_at::text as "setAt", bill_version_id as "billVersionId" from app.positions
      where workspace_id = $1 and bill_id = any($2::uuid[]) and client_id is not distinct from $3::uuid
      order by bill_id for update`,
    [tx.ws.id, billIds, holder],
  );
  const kept = new Map(old.map((p) => [p.billId, p]));
  const out = { saved: 0, unchanged: 0 };
  const changes: { billId: string; fields: PositionFields; before: unknown }[] = [];
  for (const billId of billIds) {
    const p = kept.get(billId);
    const fields: PositionFields = {
      grade,
      reason: p?.reason ?? null,
      condition: isConditional(grade) ? (p?.condition ?? null) : null,
      draftId: isConditional(grade) ? (p?.draftId ?? null) : null,
      tags: p?.tags ?? [],
      notes: p?.notes ?? null,
    };
    if (p && same(p, fields)) out.unchanged += 1;
    else {
      const was = p ? view(p) : { grade: DEFAULT_GRADE };
      changes.push({
        billId,
        fields,
        before: undo ? { ...was, existed: Boolean(p), setBy: p?.setBy ?? null, setAt: p?.setAt ?? null, billVersionId: p?.billVersionId ?? null } : was,
      });
    }
  }
  if (changes.length === 0) return out;
  // One statement writes every changed position, as setPosition does for one: the bill must
  // still be tracked and a kept draft link must still belong to the bill, or the whole selection
  // is refused and the transaction rolls back. Bills go in id order, the order of the lock above.
  const { rows: saved } = await tx.client.query<{ id: string; billId: string; billVersionId: string | null; setAt: string }>(
    `with input as (
       select x.bill_id, x.grade, x.reason, x.condition, x.draft_id, x.notes,
              coalesce(array(select jsonb_array_elements_text(x.tags)), '{}') as tags
         from jsonb_to_recordset($4::jsonb)
              as x(bill_id uuid, grade text, reason text, condition text, draft_id uuid, tags jsonb, notes text))
     insert into app.positions (workspace_id, bill_id, client_id, grade, reason, condition, draft_id,
                                tags, notes, bill_version_id, set_by, set_at)
     select $1, i.bill_id, $3, i.grade, i.reason, i.condition, i.draft_id, i.tags, i.notes,
            (select v.id from core.bill_versions v
              where v.bill_id = i.bill_id and v.removed_at is null order by v.ordinal desc limit 1),
            $2, now()
       from input i
      where exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = i.bill_id)
        and (i.draft_id is null or exists (
               select 1 from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
                where d.workspace_id = $1 and d.id = i.draft_id and v.bill_id = i.bill_id))
      order by i.bill_id
     on conflict (workspace_id, bill_id, client_id) do update
        set grade = excluded.grade, reason = excluded.reason, condition = excluded.condition,
            draft_id = excluded.draft_id, tags = excluded.tags, notes = excluded.notes,
            bill_version_id = excluded.bill_version_id, set_by = excluded.set_by, set_at = now()
     returning id, bill_id as "billId", bill_version_id as "billVersionId", set_at::text as "setAt"`,
    [
      tx.ws.id,
      tx.ws.userId,
      holder,
      JSON.stringify(changes.map((c) => ({ bill_id: c.billId, ...snakeFields(c.fields) }))),
    ],
  );
  if (saved.length !== changes.length) throw new BulkRefused("Reload the page and select the bills again.");
  const by = new Map(saved.map((s) => [s.billId, s]));
  await auditMany(
    tx,
    changes.map((c): AuditEntry => {
      const s = by.get(c.billId)!;
      return {
        action: "position.changed",
        targetType: "position",
        targetId: s.id,
        before: c.before,
        after: { ...view(c.fields), billId: c.billId, clientId: holder, billVersionId: s.billVersionId, ...(undo ? { setAt: s.setAt, undo } : {}) },
      };
    }),
  );
  out.saved = changes.length;
  return out;
}

function snakeFields(f: PositionFields) {
  return { grade: f.grade, reason: f.reason, condition: f.condition, draft_id: f.draftId, tags: f.tags, notes: f.notes };
}

/**
 * What removing the selected items deletes (K-912's rule, decision 0813, for a selection): the
 * bills whose last list this is, and the positions those bills hold in the workspace. For a removal
 * the items come locked from listItemsFor, so a removal elsewhere waits and counts again.
 */
export async function bulkRemovalImpact(
  tx: WorkspaceTx,
  items: readonly BulkItem[],
): Promise<{ lastList: number; positions: number }> {
  const billIds = [...new Set(items.map((i) => i.billId))];
  if (billIds.length === 0) return { lastList: 0, positions: 0 };
  const { rows } = await tx.client.query<{ lastList: number; positions: number }>(
    `with last as (
       select b.id from unnest($2::uuid[]) as b(id)
        where not exists (select 1 from app.watchlist_items o
                           where o.workspace_id = $1 and o.bill_id = b.id and o.id <> all($3::uuid[])))
     select (select count(*)::int from last) as "lastList",
            (select count(*)::int from app.positions p where p.workspace_id = $1 and p.bill_id in (select id from last)) as positions`,
    [tx.ws.id, billIds, items.map((i) => i.itemId)],
  );
  return rows[0] ?? { lastList: 0, positions: 0 };
}

/** The confirm's words for a selection whose removal deletes positions; null when it deletes none. */
export function bulkRemovalLine(impact: { lastList: number; positions: number }): string | null {
  if (impact.positions <= 0) return null;
  const positions = impact.positions === 1 ? "1 position" : `${impact.positions.toLocaleString("en-US")} positions`;
  return impact.lastList === 1
    ? `1 selected bill is on its last list, so removing it deletes ${positions}.`
    : `${impact.lastList.toLocaleString("en-US")} selected bills are on their last list, so removing them deletes ${positions}.`;
}

/**
 * Removes the selected items. `dropPositions` is the count the reader was told (K-912): when the
 * removal would delete positions and the count differs, or none was given, nothing is removed and
 * the refusal names the count.
 */
export async function removeBulk(
  tx: WorkspaceTx,
  items: readonly BulkItem[],
  dropPositions: string,
  undo?: string,
): Promise<number> {
  const impact = await bulkRemovalImpact(tx, items);
  if (impact.positions > 0 && dropPositions !== String(impact.positions)) {
    throw new BulkRefused(
      `Nothing was removed. ${bulkRemovalLine(impact)} Remove them again and confirm ${impact.positions.toLocaleString("en-US")} to delete them.`,
    );
  }
  try {
    return await removeItems(
      tx,
      items.map((i) => i.itemId),
      undo,
      impact.positions,
    );
  } catch (error) {
    if (error instanceof PositionsChangedError) throw new BulkRefused(error.message);
    throw error;
  }
}

/**
 * Adds the selected items' bills to another open list in this workspace, for that list's client.
 * The Free plan's bill limit applies under its lock (checkBillLimit), so a copy cannot pass it.
 */
export async function copyItems(
  tx: WorkspaceTx,
  items: readonly BulkItem[],
  destListId: string,
  /** The change's undo token (K-940), written on each audit row. */
  undo?: string,
): Promise<{ added: string[]; already: number; clientId: string | null }> {
  const dest = UUID_RE.test(destListId) ? await listById(tx, destListId) : null;
  if (!dest) throw new BulkRefused("Choose one of this workspace's lists.");
  // In bill order, so two copies into one list insert in the same order and never deadlock.
  const billIds = [...new Set(items.map((i) => i.billId))].sort();
  try {
    await checkBillLimit(tx, billIds);
  } catch (error) {
    if (error instanceof LimitReached) throw new BulkRefused(error.message);
    throw error;
  }
  const { rows } = await tx.client.query<{ id: string; billId: string }>(
    `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by)
     select $1, $2, b.id, $4, $5 from unnest($3::uuid[]) as b(id) order by b.id
     on conflict (watchlist_id, bill_id) do nothing returning id, bill_id as "billId"`,
    [tx.ws.id, dest.id, billIds, dest.clientId, tx.ws.userId],
  );
  const inserted = [...rows].sort((a, b) => (a.billId < b.billId ? -1 : a.billId > b.billId ? 1 : 0));
  await auditMany(
    tx,
    inserted.map((r) => ({
      action: "item.added",
      targetType: "watchlist_item",
      targetId: r.id,
      after: undo ? { billId: r.billId, watchlistId: dest.id, undo } : { billId: r.billId, watchlistId: dest.id },
    })),
  );
  const added = inserted.map((r) => r.id);
  return { added, already: billIds.length - added.length, clientId: dest.clientId };
}

/** Marks each selected item's bill as seen by this user (their own marks; decision 0040). */
export async function markItemsSeen(tx: WorkspaceTx, items: readonly BulkItem[]): Promise<string[]> {
  const billIds = [...new Set(items.map((i) => i.billId))];
  if (billIds.length === 0) return billIds;
  await tx.client.query(
    `insert into app.seen_marks (user_id, workspace_id, kind, target_id, seen_at)
     select $1, $2, 'bill', b.id, now() from unnest($3::uuid[]) as b(id) order by b.id
     on conflict (user_id, workspace_id, kind, target_id)
     do update set seen_at = greatest(app.seen_marks.seen_at, excluded.seen_at)`,
    [tx.ws.userId, tx.ws.id, billIds],
  );
  return billIds;
}

export type OtherList = { id: string; name: string; clientName: string | null };

/** The workspace's other open lists, each with the client it is for, for Add to list (K-916). */
export async function otherLists(tx: WorkspaceTx, exceptId: string): Promise<OtherList[]> {
  return (
    await tx.client.query<OtherList>(
      `select l.id, l.name, c.name as "clientName"
         from app.watchlists l left join app.clients c on c.workspace_id = l.workspace_id and c.id = l.client_id
        where l.workspace_id = $1 and l.archived_at is null and l.id <> $2
        order by l.name, c.name nulls first, l.id`,
      [tx.ws.id, exceptId],
    )
  ).rows;
}

/**
 * The Add to list menu. Two clients may each have a "Priority bills", and a client's guests read
 * its lists, so once any list is a client's every entry names who it is for.
 */
export function listOptions(lists: readonly OtherList[], workspaceName: string): { value: string; label: string }[] {
  const held = lists.some((l) => l.clientName !== null);
  return lists.map((l) => ({
    value: l.id,
    label: held ? `${l.name}, for ${l.clientName ?? workspaceHolder(workspaceName)}` : l.name,
  }));
}

/**
 * The confirm step of a no-script bulk removal (K-916): the ticked items the address names, read
 * without locks, and what removing them deletes. Null when any id is not one of this list's.
 */
export async function removalStep(
  tx: WorkspaceTx,
  listId: string,
  ids: string[],
): Promise<{ items: BulkItem[]; impact: { lastList: number; positions: number } } | null> {
  try {
    const items = await listItemsFor(tx, listId, ids, false);
    return { items, impact: await bulkRemovalImpact(tx, items) };
  } catch (error) {
    if (error instanceof BulkRefused) return null;
    throw error;
  }
}
