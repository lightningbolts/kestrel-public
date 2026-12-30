// Followed rules, agencies, organizations, and lobbyists, rulemakings on lists, and their alerts
// (K-944, decision 0845). app.rule_follows belongs to the workspace, like a followed legislator;
// an alert is one member's own app.alert_rules rows with the scope
// {"rule_kind": ..., "rule_target": ...}, one per channel, which the dispatcher
// (alerts/rule_match.py) matches while the workspace follows or lists the target. Every query
// here names the workspace (AGENTS.md rule 16) beside row-level security.
import type { ClientBase } from "pg";
import type { WorkspaceTx } from "@/lib/db";
import { checkBillLimit, LimitReached, PUBLIC_BILL_LIMIT } from "@/lib/data/limits";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { statutePath } from "@/lib/data/statutes";
import { placeLabel } from "@/lib/congress";
import { ruleAgencyPath, ruleFilingPath, rulePath } from "@/lib/data/rulesKinds";
import { GRADES, type Grade } from "@kestrel/schema/positions";
import {
  alertChoices,
  lobbyistPlace,
  RULE_CHANNEL_KEYS,
  type RuleAlertSetting,
  type RuleCadence,
  type RuleChannel,
  type TargetRef,
} from "@/lib/follow/kinds";
import { nameCase } from "@/lib/nameCase";

export type Target = TargetRef & { label: string; path: string };

function split(target: string): [string, string] {
  const at = target.indexOf("|");
  return [target.slice(0, at), target.slice(at + 1)];
}

const register = (abbr: string) => (abbr === "wa" ? "WSR" : "FR");

const targetKey = (ref: TargetRef) => `${ref.kind}:${ref.target}`;

// One query whatever the number and kinds of targets; a kind with none reads nothing.
const DESCRIBE = `
  select 'rulemaking' as kind, t.target, f.id, f.title, f.abbr
    from unnest($1::text[]) t(target)
    cross join lateral (
      select g.id, coalesce(rm.title, g.title) as title, j.abbr
        from core.rule_filings f
        join core.jurisdictions j on j.id = f.jurisdiction_id
        left join core.rulemakings rm on rm.id = f.rulemaking_id
        join core.rule_filings g on g.id = f.id or g.rulemaking_id = f.rulemaking_id
       where f.jurisdiction_id = split_part(t.target, '|', 1) and f.document_number = split_part(t.target, '|', 2)
       order by coalesce(g.filed_on, g.published_on) desc nulls last, g.document_number desc limit 1) f
  union all
  select 'chapter', n.code || '|' || n.cite, null, n.heading, j.abbr
    from unnest($2::text[]) t(target)
    join core.rule_nodes n on n.code = split_part(t.target, '|', 1) and n.cite = split_part(t.target, '|', 2) and n.level = 'chapter'
    join core.rule_codes c on c.code = n.code join core.jurisdictions j on j.id = c.jurisdiction_id
  union all
  select 'agency', id::text, null, name, null from core.agencies where id = any($3::uuid[])
  union all
  select 'org', id::text, null, name, null from core.orgs where id = any($4::uuid[])
  union all
  select 'lobbyist', filer_key, null, name, null from core.lobby_filer_summaries where filer_key = any($5::text[])
  union all
  select 'orders', j.abbr, null, j.name, j.abbr from core.jurisdictions j
   where j.abbr = any($6::text[]) and exists (select 1 from core.executive_orders o where o.jurisdiction_id = j.id)
  union all
  select 'law', n.jurisdiction_id || '|' || n.cite, null, n.heading, c.abbr
    from unnest($7::text[]) t(target)
    join core.statute_nodes n on n.jurisdiction_id = split_part(t.target, '|', 1) and n.cite = split_part(t.target, '|', 2)
    join core.statute_codes c on c.jurisdiction_id = n.jurisdiction_id`;

/** The public records some targets name, by `kind:target`; one Kestrel does not hold is left out. */
export async function describeTargets(client: ClientBase, refs: TargetRef[]): Promise<Map<string, Target>> {
  const out = new Map<string, Target>();
  if (refs.length === 0) return out;
  const of = (kind: string) => refs.filter((r) => r.kind === kind).map((r) => r.target);
  const { rows } = await client.query<TargetRef & { id: string | null; title: string | null; abbr: string | null }>(
    DESCRIBE,
    ["rulemaking", "chapter", "agency", "org", "lobbyist", "orders", "law"].map(of),
  );
  for (const r of rows) {
    const [, second] = split(r.target);
    const [label, path] = {
      rulemaking: () => [`${register(r.abbr!)} ${second}: ${r.title ?? "Rulemaking"}`, ruleFilingPath(r.id!)],
      chapter: () => [r.title ? `${second}, ${r.title}` : second, rulePath(r.abbr!, second)],
      agency: () => [r.title!, ruleAgencyPath(r.target)],
      org: () => [nameCase(r.title!), `/lobbying/orgs/${r.target}`],
      lobbyist: () => [nameCase(r.title!), `/lobbying/lobbyists/${r.target}`],
      orders: () => [`Executive orders, ${placeLabel({ abbr: r.abbr, name: r.title })}`, `/executive-orders?j=${r.abbr}`],
      law: () => [r.title ? `${second}, ${r.title}` : second, statutePath(r.abbr!, second)],
    }[r.kind]() as [string, string];
    out.set(targetKey(r), { kind: r.kind, target: r.target, label, path });
  }
  return out;
}

export async function describeTarget(client: ClientBase, ref: TargetRef): Promise<Target | null> {
  return (await describeTargets(client, [ref])).get(targetKey(ref)) ?? null;
}

async function described(tx: WorkspaceTx, ref: TargetRef): Promise<Target> {
  const target = await describeTarget(tx.client, ref);
  if (!target) throw new Error("That record is not in Kestrel.");
  return target;
}

/**
 * The places whose lobbying filings a followed organization or lobbyist is in, as `wa` or `us`. An
 * organization's come from its precomputed periods (rule 25).
 */
export async function lobbyingPlaces(client: ClientBase, ref: TargetRef): Promise<string[]> {
  if (ref.kind === "lobbyist") return [lobbyistPlace(ref.target)];
  if (ref.kind !== "org") return [];
  const { rows } = await client.query<{ abbr: string }>(
    `select j.abbr from core.jurisdictions j
      where j.id in (select p.jurisdiction_id from core.lobby_org_periods p where p.org_id = $1)
      order by j.name`,
    [ref.target],
  );
  return rows.map((r) => r.abbr);
}

/** Whether the workspace follows the target, and whether the reader can see it on an open list. */
export async function holding(tx: WorkspaceTx, ref: TargetRef): Promise<{ followed: boolean; listed: boolean }> {
  const { rows } = await tx.client.query<{ followed: boolean; listed: boolean }>(
    `select exists (select 1 from app.rule_follows where workspace_id = $1 and kind = $2 and target = $3) as followed,
            $2 = 'rulemaking' and exists (select 1 from app.watchlist_rules i
                join app.watchlists w on w.id = i.watchlist_id
               where i.workspace_id = $1 and i.target = $3 and w.archived_at is null) as listed`,
    [tx.ws.id, ref.kind, ref.target],
  );
  return rows[0]!;
}

/**
 * Followed and listed rules and organizations count toward the same Free-plan allowance as tracked
 * bills. checkBillLimit takes the workspace's lock and answers the room left.
 */
async function checkAllowance(tx: WorkspaceTx, ref: TargetRef): Promise<void> {
  if (tx.ws.plan !== "public") return;
  const room = await checkBillLimit(tx, []);
  const already = await holding(tx, ref);
  if (!already.followed && !already.listed && room <= 0) {
    throw new LimitReached(
      `The Free plan tracks up to ${PUBLIC_BILL_LIMIT} bills, rules, and organizations, and ${tx.ws.name} is at the limit. ` +
        "Stop following something or upgrade the workspace to add more.",
    );
  }
}

/** Follow a target and start the follower's alert: in Kestrel, as it happens, every choice on. */
export async function followTarget(tx: WorkspaceTx, ref: TargetRef): Promise<Target> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow following.");
  const target = await described(tx, ref);
  await checkAllowance(tx, ref);
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.rule_follows (workspace_id, kind, target, added_by) values ($1, $2, $3, $4)
     on conflict (workspace_id, kind, target) do nothing returning id`,
    [tx.ws.id, ref.kind, ref.target, tx.ws.userId],
  );
  if (rows[0]) {
    await tx.audit({ action: "follow.added", targetType: "rule_follow", targetId: rows[0].id, after: { ...ref } });
  }
  await startRuleAlert(tx, ref);
  return target;
}

export async function unfollowTarget(tx: WorkspaceTx, ref: TargetRef): Promise<void> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow unfollowing.");
  const { rows } = await tx.client.query<{ id: string }>(
    "delete from app.rule_follows where workspace_id = $1 and kind = $2 and target = $3 returning id",
    [tx.ws.id, ref.kind, ref.target],
  );
  if (!rows[0]) return;
  await tx.audit({ action: "follow.removed", targetType: "rule_follow", targetId: rows[0].id, before: { ...ref } });
  if (!(await holding(tx, ref)).listed) {
    await tx.client.query(
      `update app.alert_rules set paused_at = coalesce(paused_at, now())
        where workspace_id = $1 and user_id = $2 and scope->>'rule_kind' = $3 and scope->>'rule_target' = $4`,
      [tx.ws.id, tx.ws.userId, ref.kind, ref.target],
    );
  }
}

type RuleRow = {
  id: string;
  channel: RuleChannel;
  eventTypes: string[];
  paused: boolean;
  cadence: RuleCadence;
  slack: string | null;
};

async function myRules(tx: WorkspaceTx, ref: TargetRef): Promise<RuleRow[]> {
  const { rows } = await tx.client.query<RuleRow>(
    `select id, channel, event_types as "eventTypes", paused_at is not null as paused, cadence,
            slack_connection_id as slack
       from app.alert_rules
      where workspace_id = $1 and user_id = $2 and scope->>'rule_kind' = $3 and scope->>'rule_target' = $4
      order by created_at, id`,
    [tx.ws.id, tx.ws.userId, ref.kind, ref.target],
  );
  return rows;
}

function settingOf(rows: RuleRow[]): RuleAlertSetting {
  const chosen = rows.filter((r) => r.eventTypes.length > 0);
  const on = chosen.some((r) => !r.paused);
  return {
    on,
    events: [...new Set(chosen.flatMap((r) => r.eventTypes))],
    channels: RULE_CHANNEL_KEYS.filter((c) => chosen.some((r) => r.channel === c && (!on || !r.paused))),
    cadence: chosen[0]?.cadence === "daily" ? "daily" : "instant",
  };
}

export async function ruleAlert(tx: WorkspaceTx, ref: TargetRef): Promise<RuleAlertSetting & { saved: boolean }> {
  return alertFrom(ref, await myRules(tx, ref));
}

function alertFrom(ref: TargetRef, rows: RuleRow[]): RuleAlertSetting & { saved: boolean } {
  if (rows.length > 0) return { saved: true, ...settingOf(rows) };
  const events = alertChoices(ref.kind).map(([type]) => type);
  return { saved: false, on: false, events, channels: ["in_app"], cadence: "instant" };
}

/** The workspace's Slack channel, for a paid workspace's admins (slack_manage lets no one else read it). */
export async function slackChannel(tx: WorkspaceTx): Promise<{ id: string; name: string } | null> {
  if (tx.ws.plan === "public" || !tx.ws.canManage) return null;
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    `select id, channel_name as name from app.slack_connections
      where workspace_id = $1 and disabled_at is null order by id limit 1`,
    [tx.ws.id],
  );
  return rows[0] ?? null;
}

/** Held until the transaction ends; taking it twice in one is fine. */
async function lockRuleAlert(tx: WorkspaceTx, ref: TargetRef): Promise<void> {
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3 || $4))", [
    "kestrel.rule-alert:",
    tx.ws.id,
    tx.ws.userId,
    ref.target,
  ]);
}

/** Save the member's own alert. Email and Slack are paid, so a Free workspace keeps In Kestrel. */
export async function saveRuleAlert(tx: WorkspaceTx, ref: TargetRef, setting: RuleAlertSetting): Promise<RuleAlertSetting> {
  const held = await holding(tx, ref);
  if (tx.ws.role === "guest" ? !held.listed : !held.followed && !held.listed) {
    throw new Error("Follow this first, or add it to a list.");
  }
  const events = alertChoices(ref.kind)
    .map(([type]) => type)
    .filter((type) => setting.events.includes(type));
  const slack = await slackChannel(tx);
  // Before reading the rules, so two first saves cannot both insert one.
  await lockRuleAlert(tx, ref);
  const existing = await myRules(tx, ref);
  const channels = setting.channels.filter(
    (c) => c === "in_app" || (tx.ws.plan !== "public" && (c === "email" || slack !== null)),
  );
  if (setting.on && (events.length === 0 || channels.length === 0)) {
    throw new Error("Pick at least one kind of event and one way to be told, or turn the alert off.");
  }
  const cadence: RuleCadence = setting.cadence === "daily" ? "daily" : "instant";
  for (const channel of RULE_CHANNEL_KEYS) {
    const want = channels.includes(channel) ? events : [];
    const row = existing.find((r) => r.channel === channel);
    if (!row && want.length === 0) continue;
    let id = row?.id;
    if (row) {
      await tx.client.query(
        `update app.alert_rules set event_types = $3, cadence = $4,
                paused_at = case when $5 and cardinality($3::text[]) > 0 then null else coalesce(paused_at, now()) end
          where workspace_id = $1 and id = $2`,
        [tx.ws.id, row.id, want, cadence, setting.on],
      );
    } else {
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence,
                slack_connection_id, paused_at)
         values ($1, $2, $3::jsonb, $4, $5, $6, $7, case when $8 then null else now() end) returning id`,
        [
          tx.ws.id,
          tx.ws.userId,
          JSON.stringify({ rule_kind: ref.kind, rule_target: ref.target }),
          want,
          channel,
          cadence,
          channel === "slack" ? slack!.id : null,
          setting.on,
        ],
      );
      id = rows[0]!.id;
    }
    await tx.audit({
      action: row ? "alert_rule.update" : "alert_rule.create",
      targetType: "alert_rule",
      targetId: id!,
      after: { ...ref, channel, eventTypes: want, cadence, paused: !setting.on },
    });
  }
  return settingOf(await myRules(tx, ref));
}

/** Turn the member's alert on as they follow or list something; earlier choices are kept. */
async function startRuleAlert(tx: WorkspaceTx, ref: TargetRef): Promise<void> {
  await lockRuleAlert(tx, ref);
  const before = await ruleAlert(tx, ref);
  if (before.saved && before.events.length > 0 && before.channels.length > 0) {
    await saveRuleAlert(tx, ref, { ...before, on: true });
    return;
  }
  await saveRuleAlert(tx, ref, {
    on: true,
    events: alertChoices(ref.kind).map(([type]) => type),
    channels: ["in_app"],
    cadence: "instant",
  });
}

/** How many follows or listed rulemakings one page shows. */
export const RULE_PAGE_SIZE = 200;

/** Everything the workspace follows, by name, for Your alerts. A guest follows nothing. */
export async function followedTargets(tx: WorkspaceTx): Promise<(Target & { alert: RuleAlertSetting })[]> {
  const { rows } = await tx.client.query<TargetRef>(
    "select kind, target from app.rule_follows where workspace_id = $1 order by kind, added_at, id limit $2",
    [tx.ws.id, RULE_PAGE_SIZE],
  );
  if (rows.length === 0) return [];
  const targets = await describeTargets(tx.client, rows);
  const mine = await tx.client.query<RuleRow & TargetRef>(
    `select scope->>'rule_kind' as kind, scope->>'rule_target' as target, id, channel, event_types as "eventTypes",
            paused_at is not null as paused, cadence, slack_connection_id as slack
       from app.alert_rules
      where workspace_id = $1 and user_id = $2 and scope->>'rule_target' = any($3::text[])
      order by created_at, id`,
    [tx.ws.id, tx.ws.userId, rows.map((r) => r.target)],
  );
  const rules = Map.groupBy(mine.rows, targetKey);
  return rows.flatMap((ref) => {
    const target = targets.get(targetKey(ref));
    return target ? [{ ...target, alert: alertFrom(ref, rules.get(targetKey(ref)) ?? []) }] : [];
  });
}

// Rulemakings on a list --------------------------------------------------------------------------

export type ListRule = Target & {
  id: string;
  assigneeId: string | null;
  position: Grade;
  note: string | null;
  stage: string | null;
  nextOn: string | null;
};

export async function listRules(tx: WorkspaceTx, listId: string): Promise<ListRule[]> {
  const { rows } = await tx.client.query<Omit<ListRule, "kind" | "label" | "path">>(
    `select i.id, i.target, i.assignee_id as "assigneeId", i.position, i.note,
            rm.stage, rm.next_on::text as "nextOn"
       from app.watchlist_rules i
       left join core.rule_filings f on f.jurisdiction_id = split_part(i.target, '|', 1)
         and f.document_number = split_part(i.target, '|', 2)
       left join core.rulemakings rm on rm.id = f.rulemaking_id
      where i.workspace_id = $1 and i.watchlist_id = $2
      order by rm.next_on nulls last, i.added_at, i.id
      limit $3`,
    [tx.ws.id, listId, RULE_PAGE_SIZE],
  );
  const targets = await describeTargets(
    tx.client,
    rows.map((r) => ({ kind: "rulemaking", target: r.target })),
  );
  return rows.map((row) => ({
    ...row,
    ...(targets.get(`rulemaking:${row.target}`) ?? { kind: "rulemaking" as const, label: split(row.target)[1], path: "/rules" }),
  }));
}

/** Rulemakings whose filings name a bill on the list, and are not on it yet. */
export async function rulesFromListBills(tx: WorkspaceTx, listId: string): Promise<{ target: string; label: string; bills: string }[]> {
  const { rows } = await tx.client.query<{ target: string; label: string; bills: string }>(
    `select rm.jurisdiction_id || '|' || rm.key as target,
            case when j.abbr = 'wa' then 'WSR ' else 'FR ' end || rm.key || ': ' || coalesce(rm.title, 'Rulemaking') as label,
            string_agg(distinct b.identifier, ', ') as bills
       from ${OPEN_ITEMS}
       join core.rule_filing_bills fb on fb.bill_id = wi.bill_id
       join core.rule_filings f on f.id = fb.filing_id
       join core.rulemakings rm on rm.id = f.rulemaking_id
       join core.jurisdictions j on j.id = rm.jurisdiction_id
       join core.bills b on b.id = wi.bill_id
      where wi.workspace_id = $1 and wi.watchlist_id = $2
        and not exists (select 1 from app.watchlist_rules i
             join core.rule_filings g on g.jurisdiction_id = split_part(i.target, '|', 1)
              and g.document_number = split_part(i.target, '|', 2)
            where i.watchlist_id = $2 and g.rulemaking_id = rm.id)
      group by rm.id, j.abbr
      order by max(rm.stage_on) desc nulls last, rm.id limit 20`,
    [tx.ws.id, listId],
  );
  return rows;
}

export async function addListRule(tx: WorkspaceTx, listId: string, target: string): Promise<Target> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow adding to a list.");
  const ref: TargetRef = { kind: "rulemaking", target };
  const found = await described(tx, ref);
  const list = await tx.client.query<{ clientId: string | null }>(
    `select client_id as "clientId" from app.watchlists where workspace_id = $1 and id = $2 and archived_at is null`,
    [tx.ws.id, listId],
  );
  if (!list.rows[0]) throw new Error("That list is gone.");
  await checkAllowance(tx, ref);
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.watchlist_rules (workspace_id, watchlist_id, target, client_id, added_by)
     values ($1, $2, $3, $4, $5) on conflict (watchlist_id, target) do nothing returning id`,
    [tx.ws.id, listId, target, list.rows[0].clientId, tx.ws.userId],
  );
  if (rows[0]) {
    await tx.audit({ action: "item.added", targetType: "watchlist_rule", targetId: rows[0].id, after: { target, watchlistId: listId } });
  }
  await startRuleAlert(tx, ref);
  return found;
}

export async function updateListRule(
  tx: WorkspaceTx,
  id: string,
  change: { assigneeId: string | null; position: string; note: string },
): Promise<void> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow changing a list.");
  if (!(GRADES as readonly string[]).includes(change.position)) throw new Error("Choose a position.");
  const note = change.note.trim().slice(0, 2000) || null;
  if (change.assigneeId) {
    const member = await tx.client.query(
      "select 1 from app.memberships where workspace_id = $1 and user_id = $2 and role <> 'guest'",
      [tx.ws.id, change.assigneeId],
    );
    if (member.rowCount === 0) throw new Error("Choose a member of this workspace as owner.");
  }
  const { rows } = await tx.client.query<{ id: string }>(
    `update app.watchlist_rules set assignee_id = $3, position = $4, note = $5
      where workspace_id = $1 and id = $2 returning id`,
    [tx.ws.id, id, change.assigneeId, change.position, note],
  );
  if (!rows[0]) throw new Error("That rulemaking is no longer on the list.");
  await tx.audit({ action: "item.assigned", targetType: "watchlist_rule", targetId: id, after: { ...change, note } });
}

export async function removeListRule(tx: WorkspaceTx, id: string): Promise<void> {
  if (!tx.ws.canEdit) throw new Error("Your role does not allow removing from a list.");
  const { rows } = await tx.client.query<{ target: string }>(
    "delete from app.watchlist_rules where workspace_id = $1 and id = $2 returning target",
    [tx.ws.id, id],
  );
  if (rows[0]) {
    await tx.audit({ action: "item.removed", targetType: "watchlist_rule", targetId: id, before: { target: rows[0].target } });
  }
}
