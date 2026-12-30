// Alert history (K-716, decision 0696): every alert one user received in this workspace, newest
// first, with the event, when it went out, the channels, and every alert setting (rule) that
// matched it. One row per event: the dispatcher writes a user's deliveries for one event on all
// channels in one statement, so they share created_at, and the page groups by (created_at,
// event_id) and pages by keyset on that pair. The deliveries_history index serves the range, so a
// page reads only its own rows (rule 25). Row-level security (deliveries_own, delivery_rules_own,
// rules_own) limits the user to their own rows, and every query here also names the workspace
// and the user (rule 16).
//
// Alerts about followed rules and organizations (K-944, decision 0845) are in app.rule_deliveries
// and sit in the same list: each table gives its own newest page, and the two are merged by
// (created_at, stream, event_id), where a bill alert's stream is "". A client guest sees only
// those about a rulemaking or a bill on their own client's open lists (K-975, decision 0872).
import type { WorkspaceTx } from "@/lib/db";
import { onClientList } from "@/lib/db/deliveries";
import { eventText, sourceField } from "@/lib/data/activity";
import { describeTargets } from "@/lib/data/ruleFollows";
import { parseTarget } from "@/lib/follow/kinds";
import {
  ALERT_HISTORY_PAGE_SIZE,
  ruleOf,
  type AlertHistoryCursor,
  type AlertHistoryRow,
  type AlertRuleLabel,
  type RuleScopeRow,
} from "@/lib/alertHistoryKinds";
import { casedAlert, casedOrgs } from "@/lib/nameCase";

export * from "@/lib/alertHistoryKinds";

export type AlertHistoryQuery = {
  before: AlertHistoryCursor | null;
  ruleId: string | null;
  billId: string | null;
  /** Only alerts unread in the bell (K-1068). */
  unread?: boolean;
  limit?: number;
};

type GroupRow = {
  eventId: string;
  at: string;
  us: string;
  ids: string[];
  channels: string[];
  statuses: string[];
  ruleIds: string[];
};

/** The rule and organization alerts of one page, read from the rule_deliveries_history index. */
async function ruleHistory(tx: WorkspaceTx, q: AlertHistoryQuery, limit: number): Promise<AlertHistoryRow[]> {
  const args: unknown[] = [tx.ws.userId, tx.ws.id];
  const conds: string[] = ["d.user_id = $1", "d.workspace_id = $2"];
  if (tx.ws.role === "guest") {
    args.push(tx.ws.clientId);
    conds.push(`exists (select 1 from app.alert_rules g
        join app.watchlist_rules i on i.workspace_id = g.workspace_id and i.target = g.scope->>'rule_target'
       where g.id = d.rule_id and g.workspace_id = $2 and g.scope->>'rule_kind' = 'rulemaking'
         and i.client_id = $${args.length})`);
  }
  if (q.before) {
    args.push(q.before.us);
    const at = CURSOR_TIME(args.length);
    if (q.before.stream) {
      args.push(q.before.stream, q.before.eventId);
      conds.push(`(d.created_at, d.source, d.event_id) < (${at}, $${args.length - 1}::text, $${args.length}::bigint)`);
    } else {
      // Every rule alert of the cursor's instant came before it.
      conds.push(`d.created_at < ${at}`);
    }
  }
  if (q.ruleId) {
    // One setting is a rule per channel; choosing any of them shows the followed thing's alerts.
    args.push(q.ruleId);
    conds.push(`d.rule_id in (select o.id from app.alert_rules o
        join app.alert_rules x on x.id = $${args.length} and x.scope = o.scope
       where o.workspace_id = $2 and o.user_id = $1)`);
  }
  if (q.unread) {
    conds.push(`exists (select 1 from app.rule_deliveries u where u.user_id = d.user_id and u.workspace_id = d.workspace_id
        and u.source = d.source and u.event_id = d.event_id and u.channel = 'in_app' and u.status = 'sent' and u.read_at is null)`);
  }
  args.push(limit);
  const { rows } = await tx.client.query<{
    stream: "follow" | "rule";
    eventId: string;
    at: string;
    us: string;
    channels: string[];
    statuses: string[];
    ruleIds: string[];
    title: string;
    detail: string;
    path: string;
  }>(
    `select d.source as stream, d.event_id::text as "eventId", min(d.created_at)::text as at,
            (extract(epoch from d.created_at) * 1000000)::bigint::text as us,
            array_agg(d.channel order by d.channel) as channels,
            array_agg(d.status order by d.channel) as statuses,
            array_agg(d.rule_id::text order by d.channel) as "ruleIds",
            (array_agg(d.title order by d.channel))[1] as title,
            (array_agg(d.detail order by d.channel))[1] as detail,
            (array_agg(d.path order by d.channel))[1] as path
       from app.rule_deliveries d
      where ${conds.join(" and ")}
      group by d.created_at, d.source, d.event_id
      order by d.created_at desc, d.source desc, d.event_id desc
      limit $${args.length}`,
    args,
  );
  if (rows.length === 0) return [];
  const labels = await ruleLabels(tx, [...new Set(rows.flatMap((r) => r.ruleIds))]);
  return rows.map(casedAlert).map((r) => {
    const rules = new Map<string, AlertRuleLabel>();
    for (const id of r.ruleIds) {
      const label = labels.get(id);
      if (label && !rules.has(label.target ?? label.id)) rules.set(label.target ?? label.id, label);
    }
    // "WSR 26-01-001: Title" names the filing, then what it is about.
    const colon = r.title.indexOf(": ");
    return {
      eventId: r.eventId,
      stream: r.stream,
      us: r.us,
      at: new Date(r.at).toISOString(),
      href: r.path,
      billId: "",
      identifier: colon < 0 ? r.title : r.title.slice(0, colon),
      title: colon < 0 ? "" : r.title.slice(colon + 2),
      timeZone: "America/Los_Angeles",
      text: r.detail,
      actedOn: null,
      seenAt: null,
      channels: r.channels.map((channel, i) => ({ channel, status: r.statuses[i]! })),
      rules: [...rules.values()],
    };
  });
}

/** One page of the user's alerts in this workspace, plus one more row when another page follows. */
export async function alertHistory(tx: WorkspaceTx, q: AlertHistoryQuery): Promise<AlertHistoryRow[]> {
  const limit = q.limit ?? ALERT_HISTORY_PAGE_SIZE + 1;
  const bills = await billHistory(tx, q, limit);
  // A bill filter leaves no room for rules or organizations.
  const others = q.billId ? [] : await ruleHistory(tx, q, limit);
  return [...bills, ...others].sort(newestFirst).slice(0, limit);
}

/** Newest first; at one instant, rules before bills, then the higher event id. */
function newestFirst(a: AlertHistoryRow, b: AlertHistoryRow): number {
  const [x, y] = [BigInt(a.us), BigInt(b.us)];
  if (x !== y) return x < y ? 1 : -1;
  if (a.stream !== b.stream) return a.stream < b.stream ? 1 : -1;
  return BigInt(a.eventId) < BigInt(b.eventId) ? 1 : -1;
}

const CURSOR_TIME = (n: number) => `(timestamptz 'epoch' + $${n}::bigint * interval '1 microsecond')`;

async function billHistory(tx: WorkspaceTx, q: AlertHistoryQuery, limit: number): Promise<AlertHistoryRow[]> {
  const args: unknown[] = [tx.ws.userId, tx.ws.id];
  const conds: string[] = ["d.user_id = $1", "d.workspace_id = $2"];
  if (tx.ws.role === "guest") {
    args.push(tx.ws.clientId);
    conds.push(onClientList("d", "$2", `$${args.length}`));
  }
  if (q.before?.stream) {
    // The cursor is a rule row, which comes before every bill alert of the same instant.
    args.push(q.before.us);
    conds.push(`d.created_at <= ${CURSOR_TIME(args.length)}`);
  } else if (q.before) {
    args.push(q.before.us, q.before.eventId);
    conds.push(`(d.created_at, d.event_id) < (${CURSOR_TIME(args.length - 1)}, $${args.length}::bigint)`);
  }
  if (q.ruleId) {
    args.push(q.ruleId);
    conds.push(
      `(d.rule_id = $${args.length} or exists (select 1 from app.delivery_rules dr
         where dr.delivery_id = d.id and dr.rule_id = $${args.length}))`,
    );
  }
  if (q.billId) {
    args.push(q.billId);
    conds.push(`exists (select 1 from core.event_keys k where k.id = d.event_id and k.bill_id = $${args.length})`);
  }
  if (q.unread) {
    conds.push(`exists (select 1 from app.deliveries u where u.user_id = d.user_id and u.workspace_id = d.workspace_id
        and u.event_id = d.event_id and u.channel = 'in_app' and u.status = 'sent' and u.read_at is null)`);
  }
  args.push(limit);
  const { rows: groups } = await tx.client.query<GroupRow>(
    `select d.event_id::text as "eventId", min(d.created_at)::text as at,
            (extract(epoch from d.created_at) * 1000000)::bigint::text as us,
            array_agg(d.id::text order by d.channel) as ids,
            array_agg(d.channel order by d.channel) as channels,
            array_agg(d.status order by d.channel) as statuses,
            array_agg(d.rule_id::text order by d.channel) as "ruleIds"
       from app.deliveries d
      where ${conds.join(" and ")}
      group by d.created_at, d.event_id
      order by d.created_at desc, d.event_id desc
      limit $${args.length}`,
    args,
  );
  if (groups.length === 0) return [];

  const eventIds = groups.map((g) => g.eventId);
  const deliveryIds = groups.flatMap((g) => g.ids);
  const { rows: events } = await tx.client.query<{
    eventId: string;
    billId: string;
    identifier: string;
    title: string;
    abbr: string;
    timeZone: string;
    type: string;
    dedupeKey: string;
    payload: Record<string, unknown> | null;
    actedOn: string | null;
    seenAt: string | null;
  }>(
    `select k.id::text as "eventId", b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
            j.abbr, j.timezone as "timeZone", k.type, k.dedupe_key as "dedupeKey", e.payload,
            e.occurred_on::text as "actedOn", e.detected_at as "seenAt"
       from core.event_keys k
       join core.bills b on b.id = k.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       left join lateral (select x.payload, x.occurred_on, x.detected_at from core.bill_events x
                           where x.event_id = k.id order by x.detected_at desc limit 1) e on true
      where k.id = any($1::bigint[])`,
    [eventIds],
  );
  // The rules each delivery recorded, and the one it names itself (a delivery made before the
  // dispatcher wrote app.delivery_rules has only that one).
  const { rows: links } = await tx.client.query<{ deliveryId: string; ruleId: string }>(
    `select dr.delivery_id::text as "deliveryId", dr.rule_id::text as "ruleId"
       from app.delivery_rules dr
      where dr.delivery_id = any($1::bigint[]) and dr.workspace_id = $2 and dr.user_id = $3`,
    [deliveryIds, tx.ws.id, tx.ws.userId],
  );
  const ruleIds = [...new Set([...links.map((l) => l.ruleId), ...groups.flatMap((g) => g.ruleIds)])];
  const labels = await ruleLabels(tx, ruleIds);

  const byEvent = new Map(events.map((e) => [e.eventId, e]));
  const linksBy = new Map<string, string[]>();
  for (const l of links) linksBy.set(l.deliveryId, [...(linksBy.get(l.deliveryId) ?? []), l.ruleId]);

  const out: AlertHistoryRow[] = [];
  for (const g of groups) {
    const e = byEvent.get(g.eventId);
    if (!e) continue;
    const seen = new Set<string>();
    const rules: AlertRuleLabel[] = [];
    g.ids.forEach((id, i) => {
      for (const rid of [g.ruleIds[i]!, ...(linksBy.get(id) ?? [])]) {
        if (seen.has(rid)) continue;
        seen.add(rid);
        const label = labels.get(rid);
        if (label) rules.push(label);
      }
    });
    out.push({
      eventId: g.eventId,
      type: e.type,
      stream: "",
      us: g.us,
      at: new Date(g.at).toISOString(),
      billId: e.billId,
      identifier: e.identifier,
      title: e.title,
      timeZone: e.timeZone,
      text: eventText({ type: e.type, dedupeKey: e.dedupeKey, payload: casedOrgs(e.payload ?? {}), abbr: e.abbr, timeZone: e.timeZone }),
      ...sourceField({ type: e.type, payload: e.payload ?? {} }),
      actedOn: e.actedOn,
      seenAt: e.seenAt ? new Date(e.seenAt).toISOString() : null,
      channels: g.channels.map((channel, i) => ({ channel, status: g.statuses[i]! })),
      rules,
    });
  }
  return out;
}

/** Labels for the user's own rules, with the names their scopes point to. */
async function ruleLabels(tx: WorkspaceTx, ids: string[]): Promise<Map<string, AlertRuleLabel>> {
  if (ids.length === 0) return new Map();
  const { rows } = await tx.client.query<RuleScopeRow>(
    `select r.id, r.scope, r.channel, r.paused_at is not null as paused,
            cardinality(r.event_types) = 0 as removed, s.channel_name as "slackChannel"
       from app.alert_rules r
       left join app.slack_connections s on s.id = r.slack_connection_id and s.workspace_id = r.workspace_id
      where r.id = any($1::uuid[]) and r.workspace_id = $2 and r.user_id = $3`,
    [ids, tx.ws.id, tx.ws.userId],
  );
  const want = (key: string) =>
    [...new Set(rows.flatMap((r) => (Array.isArray(r.scope?.[key]) ? (r.scope[key] as unknown[]) : []).map(String)))].filter(
      (v) => /^[0-9a-f-]{36}$/i.test(v),
    );
  const names = new Map<string, string>();
  const lists = want("watchlists");
  if (lists.length) {
    const { rows: r } = await tx.client.query<{ id: string; name: string }>(
      "select id::text, name from app.watchlists where workspace_id = $1 and id = any($2::uuid[])",
      [tx.ws.id, lists],
    );
    for (const x of r) names.set(x.id, x.name);
  }
  const bills = want("bills");
  if (bills.length) {
    const { rows: r } = await tx.client.query<{ id: string; name: string }>(
      "select id::text, identifier as name from core.bills where id = any($1::uuid[])",
      [bills],
    );
    for (const x of r) names.set(x.id, x.name);
  }
  const people = want("people");
  if (people.length) {
    const { rows: r } = await tx.client.query<{ id: string; name: string }>(
      "select id::text, full_name as name from core.people where id = any($1::uuid[])",
      [people],
    );
    for (const x of r) names.set(x.id, x.name);
  }
  const clients = want("client");
  if (clients.length) {
    const { rows: r } = await tx.client.query<{ id: string; name: string }>(
      "select id::text, name from app.clients where workspace_id = $1 and id = any($2::uuid[])",
      [tx.ws.id, clients],
    );
    for (const x of r) names.set(x.id, x.name);
  }
  // Followed rules and organizations are named as their pages name them (K-944); one rule per
  // channel shares a target, which is read once.
  const refs = rows.flatMap((r) => parseTarget(r.scope?.rule_kind, r.scope?.rule_target) ?? []);
  for (const [key, found] of await describeTargets(tx.client, refs)) names.set(key, found.label);
  return new Map(rows.map((r) => [r.id, ruleOf(r, names, tx.ws.slug)]));
}

/** The user's own rules in this workspace that produced at least one alert, for the filter menu:
 * the 200 oldest, and every rule in `shown` (on the page or filtered by), however new. */
export async function alertHistoryRules(tx: WorkspaceTx, shown: string[] = []): Promise<AlertRuleLabel[]> {
  // app.delivery_rules holds every delivery's rules (the migration filled it for earlier ones),
  // read through its rule index.
  const { rows } = await tx.client.query<{ id: string }>(
    `select r.id::text as id from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2
        and (r.id = any($3::uuid[]) or r.id in (
          select o.id from app.alert_rules o
           where o.workspace_id = $1 and o.user_id = $2
             and (exists (select 1 from app.delivery_rules dr where dr.rule_id = o.id and dr.user_id = $2)
               or exists (select 1 from app.rule_deliveries rd where rd.rule_id = o.id and rd.user_id = $2))
           order by o.created_at, o.id
           limit 200))
      order by r.created_at, r.id`,
    [tx.ws.id, tx.ws.userId, shown],
  );
  const labels = await ruleLabels(
    tx,
    rows.map((r) => r.id),
  );
  return rows.map((r) => labels.get(r.id)).filter((l): l is AlertRuleLabel => !!l);
}

/** The bill a filter names, when the user may read it here. */
export async function alertHistoryBill(tx: WorkspaceTx, billId: string): Promise<{ id: string; identifier: string } | null> {
  const { rows } = await tx.client.query<{ id: string; identifier: string }>(
    "select id::text, identifier from core.bills where id = $1",
    [billId],
  );
  return rows[0] ?? null;
}

/** How many of the reader's alerts in this workspace are unread in the bell, counted to `cap`. */
export async function unreadAlerts(tx: WorkspaceTx, cap = 1000): Promise<number> {
  const args: unknown[] = [tx.ws.userId, tx.ws.id, cap];
  const guest = tx.ws.role === "guest";
  if (guest) args.push(tx.ws.clientId);
  const { rows } = await tx.client.query<{ n: number }>(
    `select (select count(*)::int from (select 1 from app.deliveries d
               where d.user_id = $1 and d.workspace_id = $2 and d.channel = 'in_app' and d.status = 'sent' and d.read_at is null
                 ${guest ? `and ${onClientList("d", "$2", "$4")}` : ""} limit $3) x)
          + ${guest ? "0" : `(select count(*)::int from (select 1 from app.rule_deliveries d
               where d.user_id = $1 and d.workspace_id = $2 and d.channel = 'in_app' and d.status = 'sent' and d.read_at is null limit $3) y)`} as n`,
    args,
  );
  return Math.min(rows[0]?.n ?? 0, cap);
}
