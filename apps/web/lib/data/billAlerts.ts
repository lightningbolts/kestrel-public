// Alerts on a list or one bill (spec section 10, "Rule scope"; K-87, decision 0128). Like a follow
// alert (decision 0046), each is one user's own setting, stored as ordinary app.alert_rules rows:
// one row per user, workspace, target, and channel, with the scope {"watchlists": [<list id>]} or
// {"bills": [<bill id>]}. The dispatcher (alerts/match.py) already matches both scopes, and an
// archived list matches nothing.
//
// In those rows, as for follow alerts:
// - a channel is chosen when its row has event types. A channel taken off keeps its row with no
//   event types, so it matches nothing and its earlier deliveries stay (a delete would cascade).
// - the alert is on when a chosen row is not paused. Turning it off pauses every row and keeps
//   the choices for when it is turned back on.
// Email is instant and on paid plans only: the Free plan's daily digest is not sent yet (decision
// 0018), so the Free plan offers these alerts In Kestrel only, read from the alert bell (decision
// 0132). Row-level security (rules_own) lets
// each member read and change only their own rules, and each query here also names the workspace
// (AGENTS.md rule 16).
import type { WorkspaceTx } from "@/lib/db";
import { emailAllowed } from "@/lib/data/followAlerts";
import { FOLLOW_CHANNEL_KEYS } from "@/lib/followAlertKinds";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import {
  BILL_ALERT_CHANNELS,
  BILL_EVENT_KEYS,
  billEventAllowed,
  billSettingOf,
  DEFAULT_BILL_EVENTS,
  type AlertTargetKind,
  type BillAlertSetting,
} from "@/lib/billAlertKinds";

export * from "@/lib/billAlertKinds";

export type AlertTarget = { kind: AlertTargetKind; id: string };

type RuleRow = { id: string; channel: string; eventTypes: string[]; paused: boolean };

export class AlertTargetMissing extends Error {}

function scopeFor(t: AlertTarget): string {
  return JSON.stringify(t.kind === "list" ? { watchlists: [t.id] } : { bills: [t.id] });
}

/** The user's own in-app and email rules whose scope is exactly this list or bill. */
async function myRules(tx: WorkspaceTx, t: AlertTarget): Promise<RuleRow[]> {
  const { rows } = await tx.client.query<RuleRow>(
    `select r.id, r.channel, r.event_types as "eventTypes", r.paused_at is not null as paused
       from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2 and r.scope = $3::jsonb
        and r.channel = any($4::text[])
      order by r.created_at, r.id`,
    [tx.ws.id, tx.ws.userId, scopeFor(t), FOLLOW_CHANNEL_KEYS],
  );
  return rows;
}

/** A new alert's default: the busy event types, In Kestrel. */
export function defaultBillSetting(): BillAlertSetting {
  return { on: false, types: [...DEFAULT_BILL_EVENTS], channels: ["in_app"] };
}

/** The label of a list or bill this user can read in the workspace, or null. */
async function targetLabel(tx: WorkspaceTx, t: AlertTarget): Promise<string | null> {
  if (t.kind === "list") {
    const { rows } = await tx.client.query<{ name: string }>(
      "select name from app.watchlists where workspace_id = $1 and id = $2 and archived_at is null",
      [tx.ws.id, t.id],
    );
    return rows[0]?.name ?? null;
  }
  const { rows } = await tx.client.query<{ identifier: string }>(
    `select b.identifier from core.bills b
      where b.id = $2 and exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id)`,
    [tx.ws.id, t.id],
  );
  return rows[0]?.identifier ?? null;
}

/** myRules for many lists or bills in one read, keyed by target id (K-932). */
async function myRulesFor(tx: WorkspaceTx, kind: AlertTargetKind, ids: string[]): Promise<Map<string, RuleRow[]>> {
  const out = new Map<string, RuleRow[]>();
  if (ids.length === 0) return out;
  const key = kind === "list" ? "watchlists" : "bills";
  const { rows } = await tx.client.query<RuleRow & { target: string }>(
    `select r.scope->'${key}'->>0 as target, r.id, r.channel, r.event_types as "eventTypes",
            r.paused_at is not null as paused
       from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2 and r.scope = any($3::jsonb[])
        and r.channel = any($4::text[])
      order by r.created_at, r.id`,
    [tx.ws.id, tx.ws.userId, ids.map((id) => scopeFor({ kind, id })), FOLLOW_CHANNEL_KEYS],
  );
  for (const r of rows) out.set(r.target, [...(out.get(r.target) ?? []), r]);
  return out;
}

/** The user's alert on one list or bill, or the default (off) when none is saved. */
export async function billAlert(tx: WorkspaceTx, t: AlertTarget): Promise<BillAlertSetting> {
  const rows = await myRules(tx, t);
  return rows.length > 0 ? billSettingOf(rows) : defaultBillSetting();
}

/**
 * Save one user's alert on a list or a tracked bill. Any member may set their own (rules_own); a
 * client guest sees only their client's lists and bills, so cannot name another. Each rule written
 * or changed is audited. Returns the setting as stored.
 */
export async function saveBillAlert(
  tx: WorkspaceTx,
  t: AlertTarget,
  setting: BillAlertSetting,
): Promise<BillAlertSetting> {
  // A rule on a bill the workspace no longer tracks can still be turned off, so it never keeps
  // sending with no control to stop it; only turning one on needs the bill tracked.
  const label = await targetLabel(tx, t);
  const ownBill = !label && !setting.on && t.kind === "bill" && (await myRules(tx, t)).length > 0;
  if (!label && !ownBill) throw new AlertTargetMissing(t.kind === "list" ? "That list is archived or you cannot see it." : "This workspace does not track that bill.");
  // The after-enactment dates start on the Advocate plan (B7), like email below.
  const types = BILL_EVENT_KEYS.filter((e) => setting.types.includes(e) && billEventAllowed(e, tx.ws.plan));
  // On the Free plan email is not offered, and a choice saved before a downgrade is dropped.
  const channels = BILL_ALERT_CHANNELS.filter(
    (c) => setting.channels.includes(c) && (c !== "email" || emailAllowed(tx.ws.plan)),
  );
  if (setting.on && (types.length === 0 || channels.length === 0)) {
    throw new Error("Pick at least one kind of activity and one way to be told, or turn the alert off.");
  }
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3 || $4))", [
    "kestrel.bill-alert:",
    tx.ws.id,
    tx.ws.userId,
    scopeFor(t),
  ]);
  const existing = await myRules(tx, t);
  const what = t.kind === "list" ? { list: t.id } : { bill: t.id };
  for (const channel of FOLLOW_CHANNEL_KEYS) {
    const want = channels.includes(channel) ? types : [];
    const row = existing.find((r) => r.channel === channel);
    if (!row) {
      if (want.length === 0) continue;
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at)
         values ($1, $2, $3::jsonb, $4, $5, 'instant', case when $6 then null else now() end) returning id`,
        [tx.ws.id, tx.ws.userId, scopeFor(t), want, channel, setting.on],
      );
      await tx.audit({
        action: "alert_rule.create",
        targetType: "alert_rule",
        targetId: rows[0]!.id,
        after: { ...what, channel, eventTypes: want, cadence: "instant", paused: !setting.on },
      });
      continue;
    }
    if (row.paused === !setting.on && row.eventTypes.join() === want.join()) continue;
    await tx.client.query(
      `update app.alert_rules set event_types = $3, cadence = 'instant',
              paused_at = case when $4 then null else coalesce(paused_at, now()) end
        where workspace_id = $1 and id = $2`,
      [tx.ws.id, row.id, want, setting.on],
    );
    await tx.audit({
      action: "alert_rule.update",
      targetType: "alert_rule",
      targetId: row.id,
      before: { ...what, channel, eventTypes: row.eventTypes, paused: row.paused },
      after: { ...what, channel, eventTypes: want, paused: !setting.on },
    });
  }
  return billSettingOf(await myRules(tx, t));
}

export type ListAlertRow = BillAlertSetting & { listId: string; name: string; billCount: number; saved: boolean };
export type BillAlertRow = BillAlertSetting & { billId: string; identifier: string; title: string; tracked: boolean };

/** Every open list the user can read, with the user's alert on each, for the settings screen. */
export async function listAlerts(tx: WorkspaceTx): Promise<ListAlertRow[]> {
  const lists = await tx.client.query<{ listId: string; name: string; billCount: number }>(
    `select l.id as "listId", l.name,
            (select count(*)::int from app.watchlist_items wi where wi.workspace_id = $1 and wi.watchlist_id = l.id)
              as "billCount"
       from app.watchlists l
      where l.workspace_id = $1 and l.archived_at is null
      order by l.name, l.id`,
    [tx.ws.id],
  );
  const rules = await myRulesFor(tx, "list", lists.rows.map((l) => l.listId));
  return lists.rows.map((l) => {
    const rows = rules.get(l.listId);
    return { ...l, saved: rows !== undefined, ...(rows ? billSettingOf(rows) : defaultBillSetting()) };
  });
}

/**
 * The bills of the user's own one-bill rules. The rule's bill id is cast to uuid, so the join reads
 * core.bills by its primary key; comparing `b.id::text` read the whole table on every open of the
 * alert settings (K-303). An id that is not a uuid matches no bill instead of failing the page.
 */
export const BILL_ALERTS_SQL = `select distinct b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
            exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id) as tracked
       from app.alert_rules r
       join core.bills b on b.id = case when r.scope->'bills'->>0 ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                                        then (r.scope->'bills'->>0)::uuid end
      where r.workspace_id = $1 and r.user_id = $2 and r.channel = any($3::text[])
        and jsonb_array_length(r.scope->'bills') = 1 and (select count(*) from jsonb_object_keys(r.scope)) = 1
        and (exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id)
             or (r.paused_at is null and cardinality(r.event_types) > 0))
      order by b.identifier`;

/**
 * The bills the user has an alert of their own on, by bill number. A bill the workspace stopped
 * tracking stays listed (tracked: false) while its rule is on, so the user can still turn it off.
 */
export async function billAlerts(tx: WorkspaceTx): Promise<BillAlertRow[]> {
  const { rows } = await tx.client.query<{ billId: string; identifier: string; title: string; tracked: boolean }>(
    BILL_ALERTS_SQL,
    [tx.ws.id, tx.ws.userId, FOLLOW_CHANNEL_KEYS],
  );
  const rules = await myRulesFor(tx, "bill", rows.map((b) => b.billId));
  return rows.map((b) => {
    const mine = rules.get(b.billId);
    return { ...b, ...(mine ? billSettingOf(mine) : defaultBillSetting()) };
  });
}
