// Alerts on followed legislators (K-38, decision 0046). A follow alert is one user's own setting,
// stored as ordinary app.alert_rules rows: one row per user, workspace, person, and channel, with
// the scope {"people": [<person id>], "follow": true}. The dispatcher (alerts/match.py) matches a
// `follow` rule only while the workspace follows the person, and only for events detected after
// the follow began, so an unfollow by any member stops every member's alert at once.
//
// In those rows:
// - a channel is chosen when its row has event types. A channel taken off keeps its row with no
//   event types, so it matches nothing and its earlier deliveries stay (a delete would cascade).
// - the alert is on when a chosen row is not paused. Turning it off pauses every row and keeps
//   the choices for when it is turned back on.
// Row-level security (rules_own) lets each member read and change only their own rules, and each
// query here also names the workspace (AGENTS.md rule 16).
//
// Email follow alerts are instant and paid plans only. The Free plan's daily digest is not sent
// yet (decision 0018), so the Free plan offers follow alerts in Kestrel only, and the dispatcher
// and sender skip an email follow rule in a Free workspace, as after a downgrade.
import type { ClientBase } from "pg";
import { type WorkspaceTx } from "@/lib/db";
import { personLabel, personLabels } from "@/lib/data/follows";
import {
  FOLLOW_CHANNEL_KEYS,
  FOLLOW_EVENT_KEYS,
  settingOf,
  typesFor,
  type FollowAlertSetting,
} from "@/lib/followAlertKinds";

export * from "@/lib/followAlertKinds";

export type FollowAlert = FollowAlertSetting & {
  personId: string;
  /** False when the user has never set an alert for this person; the setting shown is the default. */
  saved: boolean;
};

type RuleRow = {
  id: string;
  personId: string;
  channel: string;
  eventTypes: string[];
  paused: boolean;
  cadence: string;
};

function scopeFor(personId: string): string {
  return JSON.stringify({ people: [personId], follow: true });
}

const RULE_COLUMNS = `r.id, r.scope->'people'->>0 as "personId", r.channel, r.event_types as "eventTypes",
                      r.paused_at is not null as paused, r.cadence`;
const FOLLOW_RULE = `r.scope->>'follow' = 'true' and jsonb_array_length(r.scope->'people') = 1`;

async function myRules(client: ClientBase, workspaceId: string, userId: string, personIds: string[]): Promise<RuleRow[]> {
  const { rows } = await client.query<RuleRow>(
    `select ${RULE_COLUMNS} from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2 and ${FOLLOW_RULE}
        and r.scope->'people'->>0 = any($3::text[])
      order by r.created_at, r.id`,
    [workspaceId, userId, personIds],
  );
  return rows;
}

/** The Free plan has no email follow alerts (see the header). */
export function emailAllowed(plan: string): boolean {
  return plan !== "public";
}

/**
 * The default for a new follow alert (decision 0046): on, for votes and sponsorships, in Kestrel,
 * and by email too on a paid plan when the user already gets email alerts in this workspace.
 */
export async function defaultSetting(
  client: ClientBase,
  ws: { id: string; plan: string },
  userId: string,
): Promise<FollowAlertSetting> {
  let email = false;
  if (emailAllowed(ws.plan)) {
    const { rows } = await client.query<{ email: boolean }>(
      `select exists (select 1 from app.alert_rules
                       where workspace_id = $1 and user_id = $2 and channel = 'email' and paused_at is null
                         and cardinality(event_types) > 0) as email`,
      [ws.id, userId],
    );
    email = rows[0]?.email ?? false;
  }
  return { on: true, events: [...FOLLOW_EVENT_KEYS], channels: email ? ["in_app", "email"] : ["in_app"] };
}

/** The user's alert for one followed person in this workspace, or the default when none is saved. */
export async function followAlert(tx: WorkspaceTx, personId: string): Promise<FollowAlert> {
  const rows = await myRules(tx.client, tx.ws.id, tx.ws.userId, [personId]);
  if (rows.length > 0) return { personId, saved: true, ...settingOf(rows) };
  return { personId, saved: false, ...(await defaultSetting(tx.client, tx.ws, tx.ws.userId)), on: false };
}

async function lockAlert(tx: WorkspaceTx, personId: string): Promise<void> {
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3 || $4))", [
    "kestrel.follow-alert:",
    tx.ws.id,
    tx.ws.userId,
    personId,
  ]);
}

/**
 * Save one user's alert for a person the workspace follows. Any member but a client guest may set
 * their own (rules_own); a guest cannot read the workspace's follows. Each rule written or
 * changed is audited. Returns the setting as stored.
 */
export async function saveFollowAlert(
  tx: WorkspaceTx,
  personId: string,
  setting: FollowAlertSetting,
): Promise<FollowAlertSetting> {
  if (tx.ws.role === "guest") throw new Error("Client guests cannot set alerts on legislators.");
  const followed = await tx.client.query("select 1 from app.follows where workspace_id = $1 and person_id = $2", [
    tx.ws.id,
    personId,
  ]);
  if (followed.rowCount === 0) {
    throw new Error(`${await personLabel(tx.client, personId)} is not followed in ${tx.ws.name}. Follow them first.`);
  }
  const events = FOLLOW_EVENT_KEYS.filter((e) => setting.events.includes(e));
  // On the Free plan email is not offered, and a choice saved before a downgrade is dropped.
  const channels = FOLLOW_CHANNEL_KEYS.filter(
    (c) => setting.channels.includes(c) && (c !== "email" || emailAllowed(tx.ws.plan)),
  );
  if (setting.on && (events.length === 0 || channels.length === 0)) {
    throw new Error("Pick at least one kind of activity and one way to be told, or turn the alert off.");
  }
  await lockAlert(tx, personId);
  const existing = await myRules(tx.client, tx.ws.id, tx.ws.userId, [personId]);
  const types = typesFor(events);
  for (const channel of FOLLOW_CHANNEL_KEYS) {
    const want = channels.includes(channel) ? types : [];
    const row = existing.find((r) => r.channel === channel);
    if (!row) {
      if (want.length === 0) continue;
      // Follow alerts are instant; the sender treats every follow rule so, whatever the row says.
      const cadence = "instant";
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at)
         values ($1, $2, $3::jsonb, $4, $5, $6, case when $7 then null else now() end) returning id`,
        [tx.ws.id, tx.ws.userId, scopeFor(personId), want, channel, cadence, setting.on],
      );
      await tx.audit({
        action: "alert_rule.create",
        targetType: "alert_rule",
        targetId: rows[0]!.id,
        after: { follow: personId, channel, eventTypes: want, cadence, paused: !setting.on },
      });
      continue;
    }
    const same =
      row.paused === !setting.on && row.eventTypes.join() === want.join() && row.cadence === "instant";
    if (same) continue;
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
      before: { follow: personId, channel, eventTypes: row.eventTypes, paused: row.paused },
      after: { follow: personId, channel, eventTypes: want, paused: !setting.on },
    });
  }
  return settingOf(await myRules(tx.client, tx.ws.id, tx.ws.userId, [personId]));
}

/**
 * Turn on the follower's alert as the follow is made: the default for a first follow, or the
 * user's earlier choices when they follow the person again.
 */
export async function startFollowAlert(tx: WorkspaceTx, personId: string): Promise<FollowAlertSetting> {
  const rows = await myRules(tx.client, tx.ws.id, tx.ws.userId, [personId]);
  const before = rows.length > 0 ? settingOf(rows) : null;
  const choice =
    before && before.events.length > 0 && before.channels.length > 0
      ? { ...before, on: true }
      : await defaultSetting(tx.client, tx.ws, tx.ws.userId);
  return saveFollowAlert(tx, personId, choice);
}

/** On unfollow, pause the unfollowing user's own alert. Other members' alerts stop in the dispatcher. */
export async function pauseFollowAlert(tx: WorkspaceTx, personId: string): Promise<void> {
  const { rows } = await tx.client.query<{ id: string; channel: string }>(
    `update app.alert_rules r set paused_at = now()
      where r.workspace_id = $1 and r.user_id = $2 and ${FOLLOW_RULE} and r.scope->'people'->>0 = $3
        and r.paused_at is null
      returning r.id, r.channel`,
    [tx.ws.id, tx.ws.userId, personId],
  );
  for (const r of rows) {
    await tx.audit({
      action: "alert_rule.update",
      targetType: "alert_rule",
      targetId: r.id,
      after: { follow: personId, channel: r.channel, paused: true, via: "unfollow" },
    });
  }
}

export type FollowAlertRow = FollowAlert & { name: string; label: string; party: string | null };

/** Every person this workspace follows, with the user's alert for each, for the settings screen. */
export async function followAlerts(tx: WorkspaceTx): Promise<FollowAlertRow[]> {
  if (tx.ws.role === "guest") return [];
  const people = await tx.client.query<{ personId: string; name: string; party: string | null }>(
    `select p.id as "personId", p.full_name as name,
            (select r.party from core.person_roles r where r.person_id = p.id
              order by r.end_date is null desc, r.start_date desc limit 1) as party
       from app.follows f join core.people p on p.id = f.person_id
      where f.workspace_id = $1
      order by p.sort_name`,
    [tx.ws.id],
  );
  if (people.rows.length === 0) return [];
  const rules = await myRules(
    tx.client,
    tx.ws.id,
    tx.ws.userId,
    people.rows.map((p) => p.personId),
  );
  const fallback = { ...(await defaultSetting(tx.client, tx.ws, tx.ws.userId)), on: false };
  const labels = await personLabels(tx.client, people.rows.map((p) => p.personId));
  const out: FollowAlertRow[] = [];
  for (const p of people.rows) {
    const mine = rules.filter((r) => r.personId === p.personId);
    out.push({
      personId: p.personId,
      name: p.name,
      party: p.party,
      label: labels.get(p.personId)!,
      saved: mine.length > 0,
      ...(mine.length > 0 ? settingOf(mine) : fallback),
    });
  }
  return out;
}
