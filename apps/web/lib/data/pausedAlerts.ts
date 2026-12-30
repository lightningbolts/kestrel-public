// The user's paused alerts, counted and paged in SQL (K-932), so the coverage page reads no more
// rows however many alerts there are. "Paused" is what isPaused (lib/data/triage.ts) says of the
// settings the full reads build: no chosen rule row is on, and at least one kind of activity the
// screen offers is still chosen. The order is that of pausedRows: topics oldest first, lists by
// name, bills by number, followed legislators by name.
import type { WorkspaceTx } from "@/lib/db";
import { BILL_EVENT_KEYS, billSettingOf, type BillAlertRow, type ListAlertRow } from "@/lib/data/billAlerts";
import { FOLLOW_CHANNEL_KEYS, FOLLOW_EVENTS, settingOf, type FollowAlertRow } from "@/lib/data/followAlerts";
import { personLabels } from "@/lib/data/follows";
import { alertOf, TOPIC_EVENT_KEYS, type TopicAlert } from "@/lib/data/topicAlerts";
import { TRIAGE_ROWS } from "@/lib/data/triage";
import { OPEN_ITEMS } from "@/lib/data/openItems";

type Rule = { id: string; key: string; filter: Record<string, unknown>; channel: string; eventTypes: string[]; paused: boolean };

type Target = { kind: number; id: string; name: string | null; party: string | null; rules: Rule[] };

const UUID = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$";

const RULES = "array_agg(r.id)";

/** The settings of the targets on the page, read only after the page is cut (K-932). */
const SETTINGS = `(select json_agg(json_build_object('id', r.id, 'filter', r.scope->'filter', 'channel', r.channel,
                 'eventTypes', r.event_types, 'paused', r.paused_at is not null) order by r.created_at, r.id)
            from app.alert_rules r where r.workspace_id = $1 and r.user_id = $2 and r.id = any(s.rules))`;

/** One branch per kind of alert; a group is one target, and `having` keeps the paused ones. */
const PAUSED = `with mine as (
    select r.id, r.scope, r.channel, r.event_types, r.created_at, r.paused_at from app.alert_rules r
     where r.workspace_id = $1 and r.user_id = $2 and r.channel = any($3::text[]) and cardinality(r.event_types) > 0),
  paused as (
    select 0 as kind, min(r.created_at) as at, null::text as name, (array_agg(r.id order by r.created_at, r.id))[1]::text as tie,
           r.scope->'filter'->>'key' as id, null::text as party, ${RULES} as rules
      from mine r
     where jsonb_typeof(r.scope->'filter') = 'object' and r.scope->'filter' ? 'key'
     group by r.scope->'filter'->>'key'
    having bool_and(r.paused_at is not null) and bool_or(r.event_types && $5::text[])
    union all
    select 1, null, l.name, l.id::text, l.id::text, null, ${RULES}
      from app.watchlists l
      join mine r on r.scope = jsonb_build_object('watchlists', jsonb_build_array(l.id))
     where l.workspace_id = $1 and l.archived_at is null
     group by l.id, l.name
    having bool_and(r.paused_at is not null) and bool_or(r.event_types && $4::text[])
    union all
    select 2, null, b.identifier, b.id::text, b.id::text, null, ${RULES}
      from mine r
      join core.bills b on b.id = case when r.scope->'bills'->>0 ~* '${UUID}' then (r.scope->'bills'->>0)::uuid end
     where r.scope = jsonb_build_object('bills', jsonb_build_array(b.id))
       and exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = b.id)
     group by b.id, b.identifier
    having bool_and(r.paused_at is not null) and bool_or(r.event_types && $4::text[])
    union all
    select 3, null, p.sort_name, p.id::text, p.id::text,
           (select pr.party from core.person_roles pr where pr.person_id = p.id
             order by pr.end_date is null desc, pr.start_date desc limit 1), ${RULES}
      from app.follows f
      join core.people p on p.id = f.person_id
      join mine r on r.scope->>'follow' = 'true' and r.scope->'people'->>0 = p.id::text and r.scope->'people'->1 is null
     where f.workspace_id = $1 and not $7::boolean
     group by p.id, p.sort_name
    having bool_and(r.paused_at is not null) and bool_or(r.event_types && $6::text[]))`;

export type PausedAlerts = {
  /** Every paused alert, whichever page is read. */
  count: number;
  /** The page read, the last when asked past the end. */
  page: number;
  topics: TopicAlert[];
  lists: Pick<ListAlertRow, "listId" | "name" | "saved" | "on" | "types" | "channels">[];
  bills: Pick<BillAlertRow, "billId" | "identifier" | "on" | "types" | "channels">[];
  people: Pick<FollowAlertRow, "personId" | "label" | "party" | "saved" | "on" | "events" | "channels">[];
};

/** The count of paused alerts and, when `page` is given, the settings of that page only. */
export async function pausedAlerts(tx: WorkspaceTx, page: number | null): Promise<PausedAlerts> {
  const params = [
    tx.ws.id,
    tx.ws.userId,
    FOLLOW_CHANNEL_KEYS,
    BILL_EVENT_KEYS,
    TOPIC_EVENT_KEYS,
    Object.values(FOLLOW_EVENTS).flatMap((e) => [...e.types]),
    tx.ws.role === "guest",
  ];
  const total = await tx.client.query<{ n: number }>(`${PAUSED} select count(*)::int as n from paused`, params);
  const count = total.rows[0]?.n ?? 0;
  const shown = Math.min(Math.max(1, page ?? 1), Math.max(1, Math.ceil(count / TRIAGE_ROWS)));
  const out: PausedAlerts = { count, page: shown, topics: [], lists: [], bills: [], people: [] };
  if (page === null || count === 0) return out;
  const { rows } = await tx.client.query<Target>(
    `${PAUSED}, shown as (select * from paused order by kind, at, name, tie limit $8 offset $9)
     select s.kind, s.id, s.name, s.party, ${SETTINGS} as rules from shown s order by s.kind, s.at, s.name, s.tie`,
    [...params, TRIAGE_ROWS, (shown - 1) * TRIAGE_ROWS],
  );
  const personIds = rows.filter((r) => r.kind === 3).map((r) => r.id);
  const labels = personIds.length ? await personLabels(tx.client, personIds) : new Map<string, string>();
  for (const r of rows) {
    if (r.kind === 0) {
      const topic = alertOf(r.id, r.rules);
      if (topic) out.topics.push(topic);
    } else if (r.kind === 1) {
      out.lists.push({ listId: r.id, name: r.name!, saved: true, ...billSettingOf(r.rules) });
    } else if (r.kind === 2) {
      out.bills.push({ billId: r.id, identifier: r.name!, ...billSettingOf(r.rules) });
    } else {
      out.people.push({ personId: r.id, label: labels.get(r.id)!, party: r.party, saved: true, ...settingOf(r.rules) });
    }
  }
  return out;
}
