// The alert bell (technical spec section 10, "Bell icon and the activity feed"; decision 0132):
// one user's in-app deliveries across the workspaces they belong to now. Row-level security
// (deliveries_own, deliveries_mark_read) limits each user to the rows they may read, and the web
// role may change only read_at; each query here also names the user and makes the same check
// through lib/db/deliveries.ts (K-975, decision 0872). The badge count is one query on the
// deliveries_inbox index; the bell reads the list ahead of its first open and keeps it in a
// per-user client cache (lib/inboxCache.ts, decision 0492).
import type { ClientBase } from "pg";
import { asUser, type TxOptions } from "@/lib/db";
import { changeableBy, IN_MINE, myWorkspaces, READABLE } from "@/lib/db/deliveries";
import { eventText, sourceField } from "@/lib/data/activity";
import { BADGE_CAP, INBOX_LIMIT, type InboxItem } from "@/lib/inboxKinds";
import { casedAlert, casedOrgs } from "@/lib/nameCase";

export * from "@/lib/inboxKinds";

// `mine` is the user's live workspaces, read once for the whole query. The user is $1 everywhere.
const WITH = `with ${myWorkspaces("$1")}`;
const FROM = `from app.deliveries d ${IN_MINE}`;
const MINE = `d.user_id = $1 and d.channel = 'in_app' and d.status = 'sent'`;
const BILLS = `${MINE} and ${READABLE}`;

/** The unread count for the user in $1, up to BADGE_CAP; the nav bar's profile read embeds it too. */
// K-944: alerts about followed rules and organizations sit beside the bill alerts; their ids
// in the bell start with "r".
const RULE_FROM = `from app.rule_deliveries d ${IN_MINE}`;

export const UNREAD_COUNT_SQL = `${WITH} select count(*)::int as n from (
       (select 1 ${FROM} where ${BILLS} and d.read_at is null order by d.created_at desc limit ${BADGE_CAP})
       union all
       (select 1 ${RULE_FROM} where ${MINE} and d.read_at is null order by d.created_at desc limit ${BADGE_CAP})
       limit ${BADGE_CAP}) x`;

async function queryUnreadCount(c: { query: <R extends object>(sql: string, params: unknown[]) => Promise<{ rows: R[] }> }, userId: string): Promise<number> {
  const { rows } = await c.query<{ n: number }>(UNREAD_COUNT_SQL, [userId]);
  return rows[0]?.n ?? 0;
}

async function queryInbox(c: { query: <R extends object>(sql: string, params: unknown[]) => Promise<{ rows: R[] }> }, userId: string): Promise<InboxItem[]> {
  const { rows } = await c.query<{
    id: string;
    eventId: string;
    workspace: string;
    slug: string;
    billId: string;
    identifier: string;
    title: string;
    abbr: string;
    timeZone: string;
    type: string;
    dedupeKey: string;
    payload: Record<string, unknown> | null;
    on: string;
    actedOn: string | null;
    seenAt: string;
    at: string;
    read: boolean;
  }>(
    // The page is chosen first; then its events and bills are each read once, by one index scan.
    `${WITH}, page as materialized (
       select d.id, d.event_id, d.created_at, d.read_at, w.name as workspace, w.slug
         ${FROM}
        where ${BILLS}
        order by d.created_at desc, d.id desc
        limit ${INBOX_LIMIT}),
     keys as materialized (
       select k.id, k.bill_id, k.type, k.dedupe_key from core.event_keys k
        where k.id = any (array(select event_id from page))),
     bills as materialized (
       select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, j.timezone
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
        where b.id = any (array(select distinct bill_id from keys)))
     select d.id::text as id, d.event_id::text as "eventId", d.workspace, d.slug, b.id as "billId", b.identifier, b.title, b.abbr,
            b.timezone as "timeZone",
            k.type, k.dedupe_key as "dedupeKey", e.payload,
            coalesce(e.occurred_on::text, to_char(coalesce(e.detected_at, d.created_at), 'YYYY-MM-DD')) as "on",
            e.occurred_on::text as "actedOn",
            coalesce(e.detected_at, d.created_at) as "seenAt",
            d.created_at::text as at,
            d.read_at is not null as read
       from page d
       join keys k on k.id = d.event_id
       join bills b on b.id = k.bill_id
       left join lateral (select x.payload, x.occurred_on, x.detected_at from core.bill_events x
                           where x.event_id = d.event_id order by x.detected_at desc limit 1) e on true
      order by d.created_at desc, d.id desc`,
    [userId],
  );
  const bills: InboxItem[] = rows.map((r) => ({
    id: r.id,
    eventId: r.eventId,
    type: r.type,
    workspace: r.workspace,
    slug: r.slug,
    billId: r.billId,
    identifier: r.identifier,
    title: r.title,
    text: eventText({ type: r.type, dedupeKey: r.dedupeKey, payload: casedOrgs(r.payload ?? {}), abbr: r.abbr, timeZone: r.timeZone }),
    ...sourceField({ type: r.type, payload: r.payload ?? {} }),
    on: r.on,
    actedOn: r.actedOn,
    seenAt: new Date(r.seenAt).toISOString(),
    timeZone: r.timeZone,
    at: r.at,
    read: r.read,
  }));
  const others = await c.query<{
    id: string;
    workspace: string;
    slug: string;
    title: string;
    detail: string;
    path: string;
    on: string;
    seenAt: string;
    at: string;
    read: boolean;
  }>(
    `${WITH}
     select 'r' || d.id as id, w.name as workspace, w.slug, d.title, d.detail, d.path,
            to_char(d.created_at, 'YYYY-MM-DD') as "on", d.created_at as "seenAt", d.created_at::text as at,
            d.read_at is not null as read
       ${RULE_FROM} where ${MINE}
      order by d.created_at desc, d.id desc
      limit ${INBOX_LIMIT}`,
    [userId],
  );
  if (others.rows.length === 0) return bills;
  const rules: InboxItem[] = others.rows.map(casedAlert).map((r) => ({
    id: r.id,
    workspace: r.workspace,
    slug: r.slug,
    billId: "",
    href: r.path,
    identifier: r.title.split(":")[0]!,
    title: r.title,
    text: r.detail,
    on: r.on,
    actedOn: null,
    seenAt: new Date(r.seenAt).toISOString(),
    timeZone: "America/Los_Angeles",
    at: r.at,
    read: r.read,
  }));
  return [...bills, ...rules].sort((a, b) => (b.seenAt ?? "").localeCompare(a.seenAt ?? "")).slice(0, INBOX_LIMIT);
}

/** Unread in-app alerts, counted up to BADGE_CAP. */
export async function unreadCount(userId: string, options: TxOptions = {}): Promise<number> {
  return asUser(userId, (_db, c) => queryUnreadCount(c, userId), { ...options, readOnly: true });
}

/** The newest in-app alerts, for the panel. */
export async function inbox(userId: string, options: TxOptions = {}): Promise<InboxItem[]> {
  return asUser(userId, (_db, c) => queryInbox(c, userId), { ...options, readOnly: true });
}

/** Both the newest in-app alerts and the unread count in one read-only transaction (decision 0772). */
export async function inboxWithUnread(
  userId: string,
  options: TxOptions = {},
): Promise<{ items: InboxItem[]; unread: number }> {
  return asUser(
    userId,
    async (_db, c) => {
      const items = await queryInbox(c, userId);
      const unread = await queryUnreadCount(c, userId);
      return { items, unread };
    },
    { ...options, readOnly: true },
  );
}

/** The two delivery tables, each with the app's own check that the user may still change the row. */
const BILL_ALERTS = { table: "app.deliveries", may: ` and ${changeableBy("$1")}` };
// Row-level security alone holds a rule alert's marks (decision 0845).
const RULE_ALERTS = { table: "app.rule_deliveries", may: "" };
type Alerts = typeof BILL_ALERTS;

const markReadSql = (t: Alerts) => `update ${t.table} set read_at = now()
          where id = $2 and user_id = $1 and channel = 'in_app' and read_at is null${t.may}`;
const markUnreadSql = (t: Alerts) => `update ${t.table} set read_at = null
          where id = $2 and user_id = $1 and channel = 'in_app' and read_at is not null${t.may}`;
const markAllReadSql = (t: Alerts) => `update ${t.table} set read_at = now()
          where user_id = $1 and channel = 'in_app' and status = 'sent' and read_at is null${t.may}`;

const isDeliveryId = (id: string) => /^r?\d+$/.test(id);

/** The statement and id for one mark: a rule alert's id is "r" and its row's id. */
function markOf(sql: (t: Alerts) => string, id: string): [string, string] {
  return id.startsWith("r") ? [sql(RULE_ALERTS), id.slice(1)] : [sql(BILL_ALERTS), id];
}

/** The unread count after a change, and the user's workspaces, whose open tabs should hear of it. */
export type InboxChange = { unread: number; workspaceIds: string[] };

async function queryWorkspaceIds(c: ClientBase, userId: string): Promise<string[]> {
  const { rows } = await c.query<{ id: string }>("select workspace_id as id from app.memberships where user_id = $1", [userId]);
  return rows.map((r) => r.id);
}

/**
 * One mark, the count after it, and the user's workspaces, on one connection (decision 0824). The
 * three are sent together and Postgres runs them in order, so the count sees the mark.
 */
async function markAndCount(sql: (t: Alerts) => string, userId: string, id: string, options: TxOptions): Promise<InboxChange> {
  return asUser(
    userId,
    async (_db, c) => {
      const [, unread, workspaceIds] = await Promise.all([
        isDeliveryId(id) ? c.query(markOf(sql, id)[0], [userId, markOf(sql, id)[1]]) : null,
        queryUnreadCount(c, userId),
        queryWorkspaceIds(c, userId),
      ]);
      return { unread, workspaceIds };
    },
    { ...options, pipeline: true },
  );
}

/** Mark one alert read, with what the bell needs next. */
export async function markReadAndCount(userId: string, id: string, options: TxOptions = {}): Promise<InboxChange> {
  return markAndCount(markReadSql, userId, id, options);
}

/** Mark one alert unread, with what the bell needs next. */
export async function markUnreadAndCount(userId: string, id: string, options: TxOptions = {}): Promise<InboxChange> {
  return markAndCount(markUnreadSql, userId, id, options);
}

/** Mark every alert read, with the user's workspaces. Nothing is left unread, so nothing is counted. */
export async function markAllReadWithWorkspaces(userId: string, options: TxOptions = {}): Promise<InboxChange> {
  return asUser(
    userId,
    async (_db, c) => {
      const [, , workspaceIds] = await Promise.all([
        c.query(markAllReadSql(BILL_ALERTS), [userId]),
        c.query(markAllReadSql(RULE_ALERTS), [userId]),
        queryWorkspaceIds(c, userId),
      ]);
      return { unread: 0, workspaceIds };
    },
    { ...options, pipeline: true },
  );
}

/** Mark one of the user's in-app alerts read. */
export async function markRead(userId: string, id: string, options: TxOptions = {}): Promise<void> {
  if (!isDeliveryId(id)) return;
  const [sql, row] = markOf(markReadSql, id);
  await asUser(userId, (_db, c) => c.query(sql, [userId, row]), options);
}

/** Mark one of the user's in-app alerts unread. */
export async function markUnread(userId: string, id: string, options: TxOptions = {}): Promise<void> {
  if (!isDeliveryId(id)) return;
  const [sql, row] = markOf(markUnreadSql, id);
  await asUser(userId, (_db, c) => c.query(sql, [userId, row]), options);
}

/** Mark every one of the user's in-app alerts read. */
export async function markAllRead(userId: string, options: TxOptions = {}): Promise<void> {
  await asUser(
    userId,
    async (_db, c) => {
      await c.query(markAllReadSql(BILL_ALERTS), [userId]);
      await c.query(markAllReadSql(RULE_ALERTS), [userId]);
    },
    options,
  );
}
