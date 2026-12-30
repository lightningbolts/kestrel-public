// Topic alerts (K-634, decision 0653): one member's own alert on bills about a topic, written as a
// sentence and read by lib/topicAlertKinds.ts. Stored like a bill alert (decision 0128): one
// app.alert_rules row per channel, all with the same scope {"filter": {key, said, q, text?,
// jurisdictions?}}, where `key` groups the rows of one alert. As for bill alerts, a channel taken
// off keeps its row with no event types, an alert turned off pauses its rows, and a removed alert
// keeps its rows paused with no event types, so the bell entries it already made stay (a delete
// would cascade to app.deliveries). Row-level security (rules_own) lets each member read and change
// only their own rules, and each query also names the workspace (AGENTS.md rule 16).
import type { WorkspaceTx } from "@/lib/db";
import { emailAllowed } from "@/lib/data/followAlerts";
import { FOLLOW_CHANNEL_KEYS, type FollowChannel } from "@/lib/followAlertKinds";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { collides, stemCollisionCondition } from "@/lib/data/stemCollision";
import { fill, TOPIC_COPY } from "@/lib/topicAlertCopy";
import {
  draftOfScope,
  isTopicEvent,
  isTopicPlace,
  readTopicSentence,
  TOPIC_ALERT_LIMIT,
  TOPIC_EVENT_KEYS,
  TOPIC_PLACE_KEYS,
  TOPIC_Q_MAX,
  TOPIC_SAID_MAX,
  topicEventAllowed,
  topicScope,
  type TopicDraft,
} from "@/lib/topicAlertKinds";

export * from "@/lib/topicAlertKinds";

export class TopicAlertRefused extends Error {}

export type TopicAlert = TopicDraft & { key: string; on: boolean };

type RuleRow = { id: string; key: string; filter: Record<string, unknown>; channel: string; eventTypes: string[]; paused: boolean };

const KEY = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The user's own topic rule rows in this workspace, oldest alert first; one alert when `key`. */
async function myRows(tx: WorkspaceTx, key?: string): Promise<RuleRow[]> {
  const { rows } = await tx.client.query<RuleRow>(
    `select r.id, r.scope->'filter'->>'key' as key, r.scope->'filter' as filter, r.channel,
            r.event_types as "eventTypes", r.paused_at is not null as paused
       from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2 and r.channel = any($3::text[])
        and jsonb_typeof(r.scope->'filter') = 'object' and r.scope->'filter' ? 'key'
        and ($4::text is null or r.scope->'filter'->>'key' = $4)
      order by r.created_at, r.id`,
    [tx.ws.id, tx.ws.userId, FOLLOW_CHANNEL_KEYS, key ?? null],
  );
  return rows;
}

/** The alert that one key's rule rows describe, or null when it was removed. */
export function alertOf(key: string, rows: RuleRow[]): TopicAlert | null {
  const chosen = rows.filter((r) => r.eventTypes.length > 0);
  if (chosen.length === 0) return null; // removed
  const on = chosen.some((r) => !r.paused);
  const types = [...new Set(chosen.flatMap((r) => r.eventTypes))];
  const channels = FOLLOW_CHANNEL_KEYS.filter((c) => chosen.some((r) => r.channel === c && (!on || !r.paused)));
  return { key, on, ...draftOfScope(chosen[0]!.filter, types, channels) };
}

/** The user's topic alerts in this workspace, oldest first. */
export async function topicAlerts(tx: WorkspaceTx): Promise<TopicAlert[]> {
  const byKey = new Map<string, RuleRow[]>();
  for (const r of await myRows(tx)) byKey.set(r.key, [...(byKey.get(r.key) ?? []), r]);
  return [...byKey].map(([key, rows]) => alertOf(key, rows)).filter((a): a is TopicAlert => a !== null);
}

/**
 * A draft cleaned for this plan: known places and activity only, the after-enactment dates and
 * email on paid plans only (as for bill alerts), lengths capped. Throws TopicAlertRefused with a
 * message for the member when nothing would match.
 */
export function cleanDraft(d: TopicDraft, plan: string): TopicDraft {
  const clean: TopicDraft = {
    said: d.said.replace(/\s+/g, " ").trim().slice(0, TOPIC_SAID_MAX),
    q: d.q.replace(/\s+/g, " ").trim().slice(0, TOPIC_Q_MAX),
    text: d.text === true,
    places: TOPIC_PLACE_KEYS.filter((p) => d.places.includes(p)),
    types: TOPIC_EVENT_KEYS.filter((t) => d.types.includes(t) && topicEventAllowed(t, plan)),
    channels: FOLLOW_CHANNEL_KEYS.filter((c) => d.channels.includes(c) && (c !== "email" || emailAllowed(plan))),
  };
  if (!clean.q && clean.places.length === 0) throw new TopicAlertRefused(TOPIC_COPY.errNoTopic);
  if (clean.types.length === 0) throw new TopicAlertRefused(TOPIC_COPY.errNoActivity);
  if (clean.channels.length === 0) throw new TopicAlertRefused(TOPIC_COPY.errNoChannel);
  return clean;
}

/** A draft from a submitted form (the fields the editor posts). */
export function draftOfForm(form: FormData): TopicDraft {
  const str = (k: string) => {
    const v = form.get(k);
    return typeof v === "string" ? v : "";
  };
  return {
    said: str("said"),
    q: str("q"),
    text: form.get("text") === "on",
    places: form.getAll("place").filter(isTopicPlace),
    types: form.getAll("event").filter(isTopicEvent),
    channels: form.getAll("channel").filter((c): c is FollowChannel => c === "in_app" || c === "email"),
  };
}

/**
 * A draft from the topic page's alert link: `topic` is the interpreted bills query, `said` the
 * reader's sentence, and `places` a comma-separated list. It passes through the same cleanDraft
 * limits and plan checks as a saved alert; nothing is written until the member presses Save.
 */
export function prefillTopicAlertDraft(
  fields: { topic?: string; said?: string; places?: string },
  plan: string,
): TopicDraft | null {
  const rawTopic = (fields.topic ?? "").trim();
  const rawSaid = (fields.said ?? "").trim();
  const rawPlaces = (fields.places ?? "").trim();
  if (!rawTopic && !rawSaid && !rawPlaces) return null;
  const places = rawPlaces
    .split(",")
    .map((p) => p.trim().toLowerCase())
    .filter(isTopicPlace);
  const base = readTopicSentence(rawSaid || rawTopic);
  const candidate: TopicDraft = {
    ...base,
    said: rawSaid || rawTopic,
    q: rawTopic || base.q,
    places: places.length > 0 ? places : base.places,
  };
  try {
    return cleanDraft(candidate, plan);
  } catch {
    return null;
  }
}

/**
 * Save one topic alert: a new one when `key` is null, else the user's alert with that key.
 * Each rule written or changed is audited. Returns the alert as stored.
 */
export async function saveTopicAlert(tx: WorkspaceTx, key: string | null, draft: TopicDraft, on = true): Promise<TopicAlert> {
  const d = cleanDraft(draft, tx.ws.plan);
  // The query must parse to at least one word, or the rule could never match.
  if (d.q) {
    const { rows } = await tx.client.query<{ n: number }>("select numnode(websearch_to_tsquery('english', $1))::int as n", [d.q]);
    if ((rows[0]?.n ?? 0) === 0) throw new TopicAlertRefused(TOPIC_COPY.errCommon);
  }
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3))", ["kestrel.topic-alert:", tx.ws.id, tx.ws.userId]);
  const all = await myRows(tx);
  let id = key;
  if (id === null) {
    const live = new Set(all.filter((r) => r.eventTypes.length > 0).map((r) => r.key));
    if (live.size >= TOPIC_ALERT_LIMIT) throw new TopicAlertRefused(fill(TOPIC_COPY.errLimit, { limit: TOPIC_ALERT_LIMIT }));
    id = crypto.randomUUID();
  } else if (!KEY.test(id) || !all.some((r) => r.key === id)) {
    throw new TopicAlertRefused(TOPIC_COPY.errGone);
  }
  const scope = JSON.stringify(topicScope(id, d));
  const existing = all.filter((r) => r.key === id);
  for (const channel of FOLLOW_CHANNEL_KEYS) {
    const want = d.channels.includes(channel) ? d.types : [];
    const row = existing.find((r) => r.channel === channel);
    const after = { topic: id, said: d.said, q: d.q, text: d.text, places: d.places, channel, eventTypes: want, paused: !on };
    if (!row) {
      if (want.length === 0) continue;
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at)
         values ($1, $2, $3::jsonb, $4, $5, 'instant', case when $6 then null else now() end) returning id`,
        [tx.ws.id, tx.ws.userId, scope, want, channel, on],
      );
      await tx.audit({ action: "alert_rule.create", targetType: "alert_rule", targetId: rows[0]!.id, after });
      continue;
    }
    await tx.client.query(
      `update app.alert_rules set scope = $3::jsonb, event_types = $4, cadence = 'instant',
              paused_at = case when $5 then null else coalesce(paused_at, now()) end
        where workspace_id = $1 and id = $2 and user_id = $6`,
      [tx.ws.id, row.id, scope, want, on, tx.ws.userId],
    );
    await tx.audit({
      action: "alert_rule.update",
      targetType: "alert_rule",
      targetId: row.id,
      before: { topic: id, filter: row.filter, channel, eventTypes: row.eventTypes, paused: row.paused },
      after,
    });
  }
  const saved = alertOf(id, await myRows(tx, id));
  if (!saved) throw new TopicAlertRefused("That alert could not be saved.");
  return saved;
}

/** Turn one of the user's topic alerts on or off, keeping its choices. */
export async function setTopicAlertOn(tx: WorkspaceTx, key: string, on: boolean): Promise<TopicAlert> {
  const current = alertOf(key, KEY.test(key) ? await myRows(tx, key) : []);
  if (!current) throw new TopicAlertRefused(TOPIC_COPY.errGone);
  return saveTopicAlert(tx, key, current, on);
}

/** Remove one of the user's topic alerts. Its rows stay paused with no event types, so the alerts
 * it already sent stay in the bell; it no longer lists or matches. */
export async function removeTopicAlert(tx: WorkspaceTx, key: string): Promise<void> {
  const rows = KEY.test(key) ? await myRows(tx, key) : [];
  if (!rows.some((r) => r.eventTypes.length > 0)) throw new TopicAlertRefused(TOPIC_COPY.errGone);
  for (const row of rows) {
    if (row.eventTypes.length === 0 && row.paused) continue;
    await tx.client.query(
      `update app.alert_rules set event_types = '{}', paused_at = coalesce(paused_at, now())
        where workspace_id = $1 and id = $2 and user_id = $3`,
      [tx.ws.id, row.id, tx.ws.userId],
    );
    await tx.audit({
      action: "alert_rule.delete",
      targetType: "alert_rule",
      targetId: row.id,
      before: { topic: key, filter: row.filter, channel: row.channel, eventTypes: row.eventTypes, paused: row.paused },
    });
  }
}

export const PREVIEW_DAYS = 7;
export const PREVIEW_EXAMPLES = 5;

export type TopicPreview = {
  /** Bills with chosen activity in the last PREVIEW_DAYS days that this alert would have sent. */
  count: number;
  examples: { id: string; identifier: string; title: string; place: string; href: string }[];
};

/**
 * What the alert would have sent in the last week: the bills with chosen activity that match, by
 * the same rule the dispatcher uses (alerts/match.py, topic_hits). It starts from the week's events,
 * a few thousand bills, and tests each by its own row and its newest text, which is fast; starting
 * from every bill the words match reads tens of thousands of rows. A statement timeout bounds a
 * busy week; the caller says so instead of guessing a number.
 */
const previewSqlFor = (match: string): string => `with tq as materialized (select websearch_to_tsquery('english', $1) as q),
  recent as materialized (
    select e.bill_id, max(e.detected_at) as at from core.bill_events e
     where e.detected_at > now() - make_interval(days => $5) and e.type = any($2::text[])
     group by e.bill_id)
select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr as place,
       ${BILL_PATH_SQL} as href, count(*) over ()::int as total
  from recent r
  join core.bills b on b.id = r.bill_id
  join core.jurisdictions j on j.id = b.jurisdiction_id
  join core.sessions s on s.id = b.session_id
  cross join tq
 where (cardinality($3::text[]) = 0 or j.abbr = any($3::text[]))
   -- A client guest's alert matches only bills on their client's list items, as in the dispatcher.
   and ($7::uuid is null or exists (select 1 from app.watchlist_items wi join app.watchlists w on w.id = wi.watchlist_id
                                     where wi.workspace_id = $8 and wi.bill_id = b.id and wi.client_id = $7 and w.archived_at is null))
   and ($1 = '' or ${match}
        or ($4 and exists (select 1 from core.bill_text_search t where t.bill_id = r.bill_id and t.latest and t.doc @@ tq.q)))
 order by r.at desc, b.id
 limit $6`;

export const TOPIC_PREVIEW_SQL = previewSqlFor("b.search @@ tq.q");

/** The preview SQL for a query: unchanged for every query where the housing/house rule does
 * not apply, and with the bill's own row check added when it does (K-1040, decision 0910). */
function previewSql(q: string): string {
  return collides(q) ? previewSqlFor(`(b.search @@ tq.q and ${stemCollisionCondition("b", "tq.q")})`) : TOPIC_PREVIEW_SQL;
}

export class PreviewTimedOut extends Error {}

export async function previewTopicAlert(tx: WorkspaceTx, draft: TopicDraft): Promise<TopicPreview> {
  const d = cleanDraft(draft, tx.ws.plan);
  await tx.client.query("set local statement_timeout = '6s'");
  try {
    const { rows } = await tx.client.query<TopicPreview["examples"][number] & { total: number }>(previewSql(d.q), [
      d.q,
      d.types,
      d.places,
      d.text,
      PREVIEW_DAYS,
      PREVIEW_EXAMPLES,
      tx.ws.role === "guest" ? tx.ws.clientId : null,
      tx.ws.id,
    ]);
    return {
      count: rows[0]?.total ?? 0,
      examples: rows.map((r) => ({ id: r.id, identifier: r.identifier, title: r.title, place: r.place, href: r.href })),
    };
  } catch (error) {
    if ((error as { code?: string }).code === "57014") throw new PreviewTimedOut();
    throw error;
  }
}
