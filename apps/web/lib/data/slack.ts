// Slack channels for alerts (spec section 8; K-16, docs/decisions/0021). Incoming webhooks only:
// an owner or admin pastes the webhook URL Slack gives for one channel. The URL is a secret, so it
// is stored encrypted (pgcrypto, with SLACK_WEBHOOK_KEY from the secret store) and never shown
// again. The web app never posts to Slack; the dispatcher on the worker server does.
//
// Row-level security (slack_manage) lets only owners and admins see or change connections, and
// rules_own lets each member manage only their own rules. The functions here filter by workspace
// as well (AGENTS.md rules 15 and 16).
import type { WorkspaceTx } from "@/lib/db";
import { BILL_EVENT_TYPES } from "@/lib/billAlertKinds";

export class SlackError extends Error {}

const UUID = /^[0-9a-f-]{36}$/i;

/** Event types a Slack rule can carry: the same as a bill or list alert (lib/billAlertKinds.ts). */
export const SLACK_EVENT_TYPES = BILL_EVENT_TYPES;

/** The same check as the dispatcher's (notify/slack.py is_webhook_url). */
export function isWebhookUrl(raw: string): boolean {
  let u: URL;
  try {
    u = new URL(raw);
  } catch {
    return false;
  }
  return (
    u.protocol === "https:" &&
    u.hostname === "hooks.slack.com" &&
    u.port === "" &&
    u.pathname.startsWith("/services/") &&
    !u.username &&
    !u.password
  );
}

function key(): string {
  const k = process.env.SLACK_WEBHOOK_KEY;
  if (!k) throw new SlackError("Slack is not set up on this server yet.");
  return k;
}

function requireManage(tx: WorkspaceTx): void {
  if (!tx.ws.canManage) throw new SlackError("Only owners and admins can manage Slack channels.");
  if (tx.ws.plan !== "team" && tx.ws.plan !== "firm") {
    throw new SlackError("Slack alerts are part of the Team and Firm plans.");
  }
}

export type SlackConnection = {
  id: string;
  channelName: string;
  addedByName: string | null;
  createdAt: Date;
  disabledAt: Date | null;
  ruleCount: number;
};

export async function slackConnections(tx: WorkspaceTx): Promise<SlackConnection[]> {
  if (!tx.ws.canManage) return [];
  const { rows } = await tx.client.query<SlackConnection>(
    `select s.id, s.channel_name as "channelName", u.name as "addedByName", s.created_at as "createdAt",
            s.disabled_at as "disabledAt",
            (select count(*)::int from app.alert_rules r where r.slack_connection_id = s.id and r.workspace_id = $1
               and r.paused_at is null) as "ruleCount"
       from app.slack_connections s left join app.users u on u.id = s.added_by
      where s.workspace_id = $1 order by s.disabled_at nulls first, s.channel_name`,
    [tx.ws.id],
  );
  return rows;
}

export async function connectSlack(tx: WorkspaceTx, channel: string, url: string): Promise<string> {
  requireManage(tx);
  const name = channel.trim().replace(/^#/, "").slice(0, 80);
  if (!name) throw new SlackError("Enter the channel name, as it appears in Slack.");
  if (!isWebhookUrl(url.trim())) {
    throw new SlackError("Paste the incoming webhook URL from Slack. It starts with https://hooks.slack.com/services/.");
  }
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.slack_connections (workspace_id, channel_name, webhook_url_encrypted, added_by)
     values ($1, $2, pgp_sym_encrypt($3, $4), $5) returning id`,
    [tx.ws.id, name, url.trim(), key(), tx.ws.userId],
  );
  const id = rows[0]!.id;
  await tx.audit({ action: "slack.connect", targetType: "slack_connection", targetId: id, after: { channel: name } });
  return id;
}

export async function disableSlack(tx: WorkspaceTx, connectionId: string): Promise<void> {
  if (!tx.ws.canManage) throw new SlackError("Only owners and admins can manage Slack channels.");
  if (!UUID.test(connectionId)) throw new SlackError("That channel is gone.");
  const res = await tx.client.query(
    "update app.slack_connections set disabled_at = now() where workspace_id = $1 and id = $2 and disabled_at is null",
    [tx.ws.id, connectionId],
  );
  if (res.rowCount === 0) throw new SlackError("That channel is gone or already turned off.");
  await tx.audit({ action: "slack.disable", targetType: "slack_connection", targetId: connectionId });
}

export type SlackRuleInput = {
  connectionId: string;
  watchlists: string[];
  clientId: string;
  eventTypes: string[];
};

/**
 * A rule that posts to one channel. It belongs to the admin who made it (rules_own); Slack rules
 * send at once (the instant cadence), one post per channel and bill.
 */
export async function createSlackRule(tx: WorkspaceTx, input: SlackRuleInput): Promise<string> {
  requireManage(tx);
  if (!UUID.test(input.connectionId)) throw new SlackError("Pick a channel.");
  const conn = await tx.client.query(
    "select 1 from app.slack_connections where workspace_id = $1 and id = $2 and disabled_at is null",
    [tx.ws.id, input.connectionId],
  );
  if (conn.rowCount === 0) throw new SlackError("Pick a channel that is turned on.");
  const types = input.eventTypes.filter((t) => SLACK_EVENT_TYPES.some((e) => e.value === t));
  if (types.length === 0) throw new SlackError("Pick at least one kind of change.");
  const lists = input.watchlists.filter((id) => UUID.test(id));
  let scope: Record<string, unknown>;
  if (lists.length > 0) {
    const l = await tx.client.query("select 1 from app.watchlists where workspace_id = $1 and id = any($2)", [
      tx.ws.id,
      lists,
    ]);
    if (l.rowCount !== lists.length) throw new SlackError("Pick lists from this workspace.");
    scope = { watchlists: lists };
  } else if (input.clientId) {
    if (!UUID.test(input.clientId)) throw new SlackError("Pick a client from the list.");
    const c = await tx.client.query("select 1 from app.clients where workspace_id = $1 and id = $2", [
      tx.ws.id,
      input.clientId,
    ]);
    if (c.rowCount === 0) throw new SlackError("Pick a client from the list.");
    scope = { client: [input.clientId] };
  } else {
    const all = await tx.client.query<{ id: string }>(
      "select id from app.watchlists where workspace_id = $1 and archived_at is null",
      [tx.ws.id],
    );
    if (all.rows.length === 0) throw new SlackError("Make a list of bills first.");
    scope = { watchlists: all.rows.map((r) => r.id) };
  }
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, slack_connection_id, cadence)
     values ($1, $2, $3, $4, 'slack', $5, 'instant') returning id`,
    [tx.ws.id, tx.ws.userId, JSON.stringify(scope), types, input.connectionId],
  );
  const id = rows[0]!.id;
  await tx.audit({ action: "alert_rule.create", targetType: "alert_rule", targetId: id, after: { channel: "slack", scope } });
  return id;
}
