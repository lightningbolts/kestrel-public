// Bill view history (K-159, decision 0155). app.bill_views holds one row per visit by one user to
// one bill in one workspace. Every read and write here runs inside inWorkspace, so row-level
// security applies (bill_views_read and the write policies), and every query also names the
// workspace (AGENTS.md rule 16).
//
// - A visit: opening a bill page, in the workspace or on the public site. A reload or another
//   open within VISIT_MINUTES of the last one moves that visit forward instead of adding a row.
// - Yours: one row per bill you opened, newest first, with how many visits, when you first and
//   last opened it, and the events detected since your last visit.
// - Team (owners, admins, and editors): the same per bill across members other than client
//   guests, with who opened it.
import { asUser, inWorkspace, NotFound, type WorkspaceTx } from "@/lib/db";
import type { ViewSurface } from "@kestrel/schema/app";
import type { Stage } from "@/lib/stages";
import { OPEN_ITEMS } from "@/lib/data/openItems";

/** Opens of one bill closer together than this are one visit. */
export const VISIT_MINUTES = 30;
/** Bills per page of the history. */
export const HISTORY_PAGE_SIZE = 50;
/** Bills on the home strip and in the search dialog. */
export const RECENT_COUNT = 6;

export const HISTORY_FILTERS = ["all", "changed", "tracked", "untracked"] as const;
export type HistoryFilter = (typeof HISTORY_FILTERS)[number];

export type Viewer = { userId: string; name: string | null; email: string; avatarUrl?: string | null; lastViewedAt: Date; visits: number };

export type ViewedBill = {
  billId: string;
  identifier: string;
  title: string;
  jurisdictionId: string;
  abbr: string;
  timeZone: string;
  stage: Stage;
  lastActionOn: string | null;
  lastAction: string | null;
  lastViewedAt: Date;
  firstViewedAt: Date;
  visits: number;
  /** Events detected after the last visit (the reader's own, or anyone's in the Team view). */
  newSince: number;
  /** True when a list in this workspace tracks the bill. */
  tracked: boolean;
  /** The Team view: who opened it, most recent first. Empty in Yours. */
  viewers: Viewer[];
};

export type HistoryQuery = {
  scope: "mine" | "team";
  filter: HistoryFilter;
  /** Words or a bill number, matched against the number and the title. */
  q: string;
  /** Team only: one member's views. */
  member: string | null;
  /** The keyset cursor: the last row shown. */
  before: { at: string; billId: string } | null;
  limit: number;
};

export type HistoryStats = { bills: number; visits: number; thisWeek: number; changed: number };

/**
 * Record a visit to this bill by the signed-in user. Within VISIT_MINUTES of their last visit to
 * it, the visit moves forward; otherwise a new one starts. Returns nothing: a failed record must
 * never fail the page, so callers catch.
 */
export async function recordView(tx: WorkspaceTx, billId: string, surface: ViewSurface): Promise<void> {
  await tx.client.query(
    `with last as (
       select id from app.bill_views
        where workspace_id = $1 and user_id = $2 and bill_id = $3
          and viewed_at > now() - make_interval(mins => $5)
        order by viewed_at desc limit 1
        for update),
     moved as (
       update app.bill_views v set viewed_at = now() from last where v.id = last.id returning v.id)
     insert into app.bill_views (user_id, workspace_id, bill_id, surface)
     select $2, $1, $3, $4 where not exists (select 1 from moved)`,
    [tx.ws.id, tx.ws.userId, billId, surface, VISIT_MINUTES],
  );
}

/** The visits this page covers: the reader's own, all members', or one member's. */
function scopeFilter(tx: WorkspaceTx, query: Pick<HistoryQuery, "scope" | "member">, params: unknown[]): string {
  if (query.scope === "mine") {
    params.push(tx.ws.userId);
    return `and v.user_id = $${params.length}`;
  }
  if (query.member) {
    params.push(query.member);
    return `and v.user_id = $${params.length}`;
  }
  return "";
}

/** Bill numbers match without spaces or case ("hb1427" finds HB 1427); words match the title. */
function searchFilter(q: string, params: unknown[]): string {
  const text = q.trim();
  if (!text) return "";
  params.push(`%${text.replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
  const like = `$${params.length}`;
  params.push(`%${text.replace(/\s+/g, "").replace(/[\\%_]/g, (c) => `\\${c}`)}%`);
  const compact = `$${params.length}`;
  return `and (replace(b.identifier, ' ', '') ilike ${compact} or coalesce(b.short_title, b.title) ilike ${like})`;
}

/** The history, one row per bill, newest last visit first, keyset-paged. */
export async function viewHistory(tx: WorkspaceTx, query: HistoryQuery): Promise<ViewedBill[]> {
  const params: unknown[] = [tx.ws.id];
  const scope = scopeFilter(tx, query, params);
  const search = searchFilter(query.q, params);
  const having: string[] = [];
  if (query.filter === "changed") having.push(`"newSince" > 0`);
  if (query.filter === "tracked") having.push("tracked");
  if (query.filter === "untracked") having.push("not tracked");
  if (query.before) {
    params.push(query.before.at, query.before.billId);
    having.push(`("lastViewedAt", "billId") < ($${params.length - 1}::timestamptz, $${params.length}::uuid)`);
  }
  params.push(tx.ws.userId);
  const seenUser = `$${params.length}`;
  params.push(query.limit);
  const limit = `$${params.length}`;
  const { rows } = await tx.client.query<Omit<ViewedBill, "viewers">>(
    `with visits as (
       select v.bill_id, max(v.viewed_at) as last_at, min(v.viewed_at) as first_at, count(*)::int as visits
         from app.bill_views v
         join core.bills b on b.id = v.bill_id and b.removed_at is null
        where v.workspace_id = $1 ${scope} ${search}
        group by v.bill_id),
     shaped as (
       select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
              b.jurisdiction_id as "jurisdictionId", j.abbr, j.timezone as "timeZone", b.stage,
              b.last_action_on as "lastActionOn",
              (select a.description from core.bill_actions a
                where a.bill_id = b.id and a.removed_at is null and a.acted_on <= b.last_action_on
                order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction",
              date_trunc('milliseconds', x.last_at) as "lastViewedAt", x.first_at as "firstViewedAt", x.visits,
              (select count(*)::int from core.bill_events e
                where e.bill_id = b.id and e.detected_at > greatest(
                  x.last_at,
                  coalesce((select max(s.seen_at) from app.seen_marks s
                    where s.workspace_id = $1 and s.user_id = ${seenUser}
                      and ((s.kind = 'bill' and s.target_id = b.id)
                        or (s.kind = 'workspace' and s.target_id = $1)
                        or (s.kind = 'list' and exists (
                             select 1 from ${OPEN_ITEMS}
                              where wi.workspace_id = $1 and wi.bill_id = b.id and wi.watchlist_id = s.target_id))
                        or (s.kind = 'client' and exists (
                             select 1 from ${OPEN_ITEMS}
                              where wi.workspace_id = $1 and wi.bill_id = b.id and wi.client_id = s.target_id)))),
                    '-infinity'::timestamptz))) as "newSince",
              exists (select 1 from app.watchlist_items i
                        join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
                       where i.workspace_id = $1 and i.bill_id = b.id) as tracked
         from visits x
         join core.bills b on b.id = x.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id)
     select * from shaped
      ${having.length ? `where ${having.join(" and ")}` : ""}
      order by "lastViewedAt" desc, "billId" desc
      limit ${limit}`,
    params,
  );
  const viewers = query.scope === "team" ? await viewersFor(tx, rows.map((r) => r.billId), query.member) : new Map();
  return rows.map((r) => ({ ...r, viewers: viewers.get(r.billId) ?? [] }));
}

/** Who opened each bill, most recent first: members other than client guests (row-level security). */
async function viewersFor(tx: WorkspaceTx, billIds: string[], member: string | null): Promise<Map<string, Viewer[]>> {
  if (billIds.length === 0) return new Map();
  const { rows } = await tx.client.query<Viewer & { billId: string }>(
    `select v.bill_id as "billId", v.user_id as "userId", nullif(u.name, '') as name, u.email::text as email,
            u.avatar_url as "avatarUrl", max(v.viewed_at) as "lastViewedAt", count(*)::int as visits
       from app.bill_views v
       join app.users u on u.id = v.user_id
      where v.workspace_id = $1 and v.bill_id = any($2::uuid[]) and ($3::uuid is null or v.user_id = $3)
      group by v.bill_id, v.user_id, u.name, u.email, u.avatar_url
      order by max(v.viewed_at) desc`,
    [tx.ws.id, billIds, member],
  );
  const out = new Map<string, Viewer[]>();
  for (const r of rows) {
    const { billId, ...viewer } = r;
    out.set(billId, [...(out.get(billId) ?? []), viewer]);
  }
  return out;
}

/** The figures over the toolbar: bills, visits, bills opened in the last 7 days, and bills with news. */
export async function historyStats(tx: WorkspaceTx, query: Pick<HistoryQuery, "scope" | "member">): Promise<HistoryStats> {
  const params: unknown[] = [tx.ws.id];
  const scope = scopeFilter(tx, query, params);
  params.push(tx.ws.userId);
  const seenUser = `$${params.length}`;
  const { rows } = await tx.client.query<HistoryStats>(
    `with visits as (
       select v.bill_id, max(v.viewed_at) as last_at, count(*)::int as visits
         from app.bill_views v
         join core.bills b on b.id = v.bill_id and b.removed_at is null
        where v.workspace_id = $1 ${scope}
        group by v.bill_id)
     select count(*)::int as bills, coalesce(sum(visits), 0)::int as visits,
            (count(*) filter (where last_at > now() - interval '7 days'))::int as "thisWeek",
            (count(*) filter (where exists (
               select 1 from core.bill_events e
                where e.bill_id = visits.bill_id and e.detected_at > greatest(
                  visits.last_at,
                  coalesce((select max(s.seen_at) from app.seen_marks s
                    where s.workspace_id = $1 and s.user_id = ${seenUser}
                      and ((s.kind = 'bill' and s.target_id = visits.bill_id)
                        or (s.kind = 'workspace' and s.target_id = $1)
                        or (s.kind = 'list' and exists (
                             select 1 from ${OPEN_ITEMS}
                              where wi.workspace_id = $1 and wi.bill_id = visits.bill_id and wi.watchlist_id = s.target_id))
                        or (s.kind = 'client' and exists (
                             select 1 from ${OPEN_ITEMS}
                              where wi.workspace_id = $1 and wi.bill_id = visits.bill_id and wi.client_id = s.target_id)))),
                    '-infinity'::timestamptz)))))::int as changed
       from visits`,
    params,
  );
  return rows[0] ?? { bills: 0, visits: 0, thisWeek: 0, changed: 0 };
}

/** How many bills the reader has opened in this workspace, for the folder tree. */
export async function viewedCount(tx: WorkspaceTx): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    `select count(distinct v.bill_id)::int as n from app.bill_views v
       join core.bills b on b.id = v.bill_id and b.removed_at is null
      where v.workspace_id = $1 and v.user_id = $2`,
    [tx.ws.id, tx.ws.userId],
  );
  return rows[0]?.n ?? 0;
}

/** The reader's most recent bills, for the home strip and the search dialog. */
export async function recentBills(tx: WorkspaceTx, limit = RECENT_COUNT): Promise<ViewedBill[]> {
  return viewHistory(tx, { scope: "mine", filter: "all", q: "", member: null, before: null, limit });
}

/** The members whose views the Team view can show: everyone but client guests. */
export async function teamMembers(tx: WorkspaceTx): Promise<{ userId: string; name: string }[]> {
  const { rows } = await tx.client.query<{ userId: string; name: string }>(
    `select m.user_id as "userId", coalesce(nullif(u.name, ''), u.email::text, 'A member') as name
       from app.memberships m join app.users u on u.id = m.user_id
      where m.workspace_id = $1 and m.role <> 'guest'
      order by lower(coalesce(nullif(u.name, ''), u.email::text))`,
    [tx.ws.id],
  );
  return rows;
}

/** Remove one bill from the reader's history, or (with no bill) all of it. Returns the visits removed. */
export async function clearViews(tx: WorkspaceTx, billId: string | null): Promise<number> {
  const { rowCount } = await tx.client.query(
    `delete from app.bill_views
      where workspace_id = $1 and user_id = $2 and ($3::uuid is null or bill_id = $3)`,
    [tx.ws.id, tx.ws.userId, billId],
  );
  return rowCount ?? 0;
}

/** The keyset cursor for the row after this one: "<iso time>_<bill id>". */
export function historyCursor(row: Pick<ViewedBill, "lastViewedAt" | "billId">): string {
  return `${new Date(row.lastViewedAt).toISOString()}_${row.billId}`;
}

const CURSOR = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)_([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

export function parseHistoryCursor(value: string | string[] | undefined): HistoryQuery["before"] {
  const v = Array.isArray(value) ? value[0] : value;
  const m = v ? CURSOR.exec(v) : null;
  return m ? { at: m[1]!, billId: m[2]!.toLowerCase() } : null;
}

export { CURRENT_WORKSPACE_COOKIE, workspaceSlugOf } from "./viewCookie";

/**
 * Record a public bill page visit in the reader's current workspace: the one named by the cookie
 * when they still belong to it, else the one they last recorded a visit in, else the first they
 * joined. A reader in no workspace records nothing. Never throws: a failed record must not fail
 * a public page.
 */
export async function recordPublicView(userId: string, billId: string, cookieSlug: string | null): Promise<void> {
  try {
    const record = (slug: string) => inWorkspace(userId, slug, (tx) => recordView(tx, billId, "public"));
    if (cookieSlug) {
      try {
        return await record(cookieSlug);
      } catch (error) {
        if (!(error instanceof NotFound)) throw error;
      }
    }
    const slug = await asUser(userId, async (_db, client) => {
      const { rows } = await client.query<{ slug: string }>(
        `select w.slug from app.memberships m
           join app.workspaces w on w.id = m.workspace_id and w.deleted_at is null
          where m.user_id = $1
          order by (select max(v.viewed_at) from app.bill_views v
                     where v.workspace_id = m.workspace_id and v.user_id = $1) desc nulls last,
                   m.joined_at
          limit 1`,
        [userId],
      );
      return rows[0]?.slug ?? null;
    }, { readOnly: true });
    if (slug) await record(slug);
  } catch (error) {
    console.error("public bill view not recorded", error);
  }
}
