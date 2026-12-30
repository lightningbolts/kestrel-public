// The bot's executor (K-78, decision 0090; docs/decisions/0252-bot-tables-and-command-parser.md).
// K-79 (email), K-80 (alert replies), and K-82 (Slack) hand it one inbound message after their own
// signature checks; it answers with the reply text, which they send through their own channel.
//
// 1. The sender is matched through app.bot_senders() to a verified identity of a current member.
//    An unknown sender gets UNKNOWN_SENDER and nothing is written. A sender in several workspaces
//    who names none gets the list of workspaces, and nothing is written.
// 2. Everything else runs in one transaction as the matched member, through the shared
//    lib/db helper, so row-level security applies (rules 15 and 16). The first write is the
//    app.bot_messages row, keyed by the external message id: a replayed webhook finds the row and
//    stops, so the same message never runs twice.
// 3. The regex parser reads the command. Only when it cannot, and a model is configured, the
//    language model reads it, under the sender's daily limit (rule 18). Past the limit, or with
//    no model, the reply is COULD_NOT_READ, never a guess.
// 4. Each bill is resolved under rule 6. A bill that fits several stored bills gets a reply that
//    lists them, status `ambiguous`, and no write.
// 5. The intent runs inside a savepoint, so a failure records status `failed` with nothing else
//    written. A role that cannot write gets status `unauthorized`.
// Replies state only facts from the database; a missing fact reads "Not available" (rule 10).
import type { ClientBase } from "pg";
import { gradeLabel, isConditional, type PositionCommand } from "@kestrel/schema/positions";
import type { BotChannel, BotParser, BotStatus, Plan } from "@kestrel/schema/app";
import { asUser, bindWorkspace, type WorkspaceTx } from "@/lib/db";
import { billAlert, saveBillAlert, AlertTargetMissing, BILL_EVENT_TYPES } from "@/lib/data/billAlerts";
import { emailAllowed } from "@/lib/data/followAlerts";
import { billDetail, billVotes } from "@/lib/data/bills";
import { ChooseFirst, trackOnOnlyList } from "@/lib/data/personal";
import { setPosition, type PositionFields } from "@/lib/data/positions";
import { createReport, queueRun, ReportError } from "@/lib/data/reports";
import { LimitReached } from "@/lib/data/limits";
import { formatDate } from "@/lib/format";
import { siteUrl } from "@/lib/site";
import { sourcePhrase } from "@/lib/sources";
import { stageLabel } from "@/lib/stages";
import { intentFromModel, parseRegex, type BillMention, type Intent, type ParseModel } from "@/lib/bot/command-parser";
import { choiceCommand, choiceLine, resolveMention, type BillChoice } from "@/lib/bot/resolve";

/** Model reads one member may cause in any 24 hours, across workspaces (rule 18). */
export const BOT_MODEL_DAILY_LIMIT = 20;

export const UNKNOWN_SENDER =
  "Kestrel does not recognize this sender, so it did nothing. Commands work only from an address or Slack account linked to your Kestrel account.";
export const COULD_NOT_READ =
  "Kestrel could not read this command. Try one of: track HB 1000, brief HB 1000, note HB 1000: <text>, alert HB 1000 hearings, votes HB 1000, report.";
export const NOT_ON_PLAN = "The Kestrel bot is not part of this workspace's plan.";

export type Inbound = {
  channel: BotChannel;
  /** The sender's email address, or "<Slack team id>:<Slack user id>". */
  sender: string;
  /** The email's Message-ID or the Slack event_id: the same id twice runs once. */
  messageId: string;
  text: string;
  /** The workspace slug or name the sender chose, for a sender in several workspaces. */
  workspace?: string | null;
};

export type Outcome = BotStatus | "unknown_sender" | "choose_workspace" | "replay";

export type BotReply = {
  outcome: Outcome;
  /** The reply to send, or null for a replay (the first run already answered). */
  text: string | null;
  intent?: Intent | null;
};

export type BotOptions = {
  /** The model fallback; null or missing reads with the regular expressions only. */
  model?: ParseModel | null;
  modelDailyLimit?: number;
  /** Run on this connection (tests share one to prove pooled row-level security). */
  client?: ClientBase;
};

type Sender = { identityId: string; userId: string; workspaceId: string; slug: string; name: string; plan: Plan; role: string };

/**
 * Which plans get the bot. Decision 0090, question 3, is open; until the owner answers, email
 * matches instant email alerts (every paid plan) and Slack matches Slack alerts (Team and Firm).
 */
export function botAllowed(plan: Plan, channel: BotChannel): boolean {
  return channel === "email" ? plan !== "public" : plan === "team" || plan === "firm";
}

export async function sendersFor(channel: BotChannel, sender: string, client?: ClientBase): Promise<Sender[]> {
  return asUser(
    null,
    async (_db, c) =>
      (
        await c.query<Sender>(
          `select identity_id as "identityId", user_id as "userId", workspace_id as "workspaceId",
                  slug, name, plan, role
             from app.bot_senders($1, $2)`,
          [channel, sender.trim()],
        )
      ).rows,
    { client, readOnly: true },
  );
}

function pickWorkspace(senders: Sender[], wanted: string | null | undefined): Sender | null {
  if (wanted) {
    const w = wanted.trim().toLowerCase();
    return senders.find((s) => s.slug.toLowerCase() === w || s.name.toLowerCase() === w) ?? null;
  }
  return senders.length === 1 ? senders[0]! : null;
}

/** Run one inbound message. See the header for the steps. */
export async function handleMessage(msg: Inbound, options: BotOptions = {}): Promise<BotReply> {
  const senders = await sendersFor(msg.channel, msg.sender, options.client);
  if (senders.length === 0) return { outcome: "unknown_sender", text: UNKNOWN_SENDER };
  const sender = pickWorkspace(senders, msg.workspace);
  if (!sender) {
    const names = senders.map((s) => `- ${s.name}`).join("\n");
    return {
      outcome: "choose_workspace",
      text: `This address is linked to several Kestrel workspaces. Send the command again and name one of them:\n${names}`,
    };
  }
  return asUser(
    sender.userId,
    async (db, client) => {
      const tx = await bindWorkspace(db, client, sender.userId, sender.slug);
      return runAsMember(tx, sender, msg, options);
    },
    { client: options.client },
  );
}

async function runAsMember(tx: WorkspaceTx, sender: Sender, msg: Inbound, options: BotOptions): Promise<BotReply> {
  const claim = await tx.client.query<{ id: string }>(
    `insert into app.bot_messages (workspace_id, user_id, identity_id, channel, external_message_id, raw_input, parser, status)
     values ($1, $2, $3, $4, $5, $6, 'none', 'failed')
     on conflict (channel, external_message_id) do nothing returning id`,
    [tx.ws.id, tx.ws.userId, sender.identityId, msg.channel, msg.messageId, msg.text.slice(0, 20_000)],
  );
  const rowId = claim.rows[0]?.id;
  if (!rowId) return { outcome: "replay", text: null };

  const finish = async (status: BotStatus, parser: BotParser, intent: Intent | null, text: string, error: string | null = null) => {
    await tx.client.query(
      "update app.bot_messages set status = $3, parser = $4, intent = $5, error = $6 where workspace_id = $1 and id = $2",
      [tx.ws.id, rowId, status, parser, intent ? JSON.stringify(intent) : null, error],
    );
    return { outcome: status, text, intent } satisfies BotReply;
  };

  if (!botAllowed(tx.ws.plan, msg.channel)) return finish("unauthorized", "none", null, NOT_ON_PLAN);

  let parser: BotParser = "regex";
  let intent = parseRegex(msg.text);
  if (!intent) {
    parser = "none";
    if (options.model && (await underModelLimit(tx, options.modelDailyLimit ?? BOT_MODEL_DAILY_LIMIT))) {
      parser = "model";
      try {
        intent = intentFromModel(await options.model.read(msg.text));
      } catch {
        intent = null;
      }
    }
  }
  if (!intent) return finish("failed", parser, null, COULD_NOT_READ, "unreadable");

  await tx.client.query("savepoint bot_intent");
  try {
    const result = await execute(tx, intent);
    if (result.status !== "success") await tx.client.query("rollback to savepoint bot_intent");
    return finish(result.status, parser, intent, result.text, result.status === "success" ? null : result.error ?? null);
  } catch (error) {
    await tx.client.query("rollback to savepoint bot_intent");
    const denied = (error as { code?: string }).code === "42501";
    return finish(
      denied ? "unauthorized" : "failed",
      parser,
      intent,
      denied ? "Your role in this workspace does not allow this." : "Kestrel could not do this. Nothing was changed.",
      error instanceof Error ? error.message.slice(0, 500) : String(error),
    );
  }
}

/**
 * True when the member may cause one more model read, counted from their own bot_messages rows
 * under a per-member lock, so two messages cannot both slip under the limit. The claimed row is
 * marked `model` by the caller's update, so a failed read still counts.
 */
async function underModelLimit(tx: WorkspaceTx, limit: number): Promise<boolean> {
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2))", ["kestrel.bot-model:", tx.ws.userId]);
  const { rows } = await tx.client.query<{ n: number }>(
    `select count(*)::int as n from app.bot_messages
      where user_id = $1 and parser = 'model' and received_at > now() - interval '24 hours'`,
    [tx.ws.userId],
  );
  return (rows[0]?.n ?? 0) < limit;
}

// --- Intents --------------------------------------------------------------------------------

type Result = { status: BotStatus; text: string; error?: string };

const ok = (text: string): Result => ({ status: "success", text });
const fail = (text: string, error = "refused"): Result => ({ status: "failed", text, error });
const unauthorized = (text: string): Result => ({ status: "unauthorized", text, error: "role" });

function billUrl(tx: WorkspaceTx, billId: string): string {
  return `${siteUrl()}/w/${tx.ws.slug}/bills/${billId}`;
}

/** Every mention resolved, or the reply that asks the sender to choose or to fix a number. */
async function resolveAll(tx: WorkspaceTx, mentions: BillMention[]): Promise<BillChoice[] | Result> {
  const bills: BillChoice[] = [];
  const asks: string[] = [];
  const missing: string[] = [];
  for (const m of mentions) {
    const r = await resolveMention(tx, m);
    if (r.kind === "one") {
      if (!bills.some((b) => b.id === r.bill.id)) bills.push(r.bill);
    } else if (r.kind === "choose") {
      asks.push(
        `${m.identifier} could be any of these. Send the command again with one of them, such as "${choiceCommand(r.choices[0]!)}":\n` +
          r.choices.map((c) => `- ${choiceLine(c)}`).join("\n"),
      );
    } else {
      missing.push(m.identifier);
    }
  }
  if (asks.length > 0) return { status: "ambiguous", text: asks.join("\n\n"), error: "ambiguous bill" };
  if (missing.length > 0) {
    return fail(`Kestrel has no bill ${missing.join(", ")}${mentions[0]?.state ? "" : " in any legislature it tracks"}. Check the number, and name the state.`, "no such bill");
  }
  return bills;
}

async function execute(tx: WorkspaceTx, intent: Intent): Promise<Result> {
  if (intent.kind === "report") return report(tx);
  if (intent.bills.length === 0) return fail("Name the bill, for example: note HB 1000: <text>.", "no bill");
  const resolved = await resolveAll(tx, intent.bills);
  if (!Array.isArray(resolved)) return resolved;
  switch (intent.kind) {
    case "track":
      return track(tx, resolved);
    case "brief":
      return brief(tx, resolved);
    case "note":
      return note(tx, resolved, intent.body, intent.position);
    case "alert":
      return alert(tx, resolved, intent.events);
    case "votes":
      return votes(tx, resolved);
  }
}

async function track(tx: WorkspaceTx, bills: BillChoice[]): Promise<Result> {
  if (!tx.ws.canEdit) return unauthorized("Your role in this workspace does not allow adding bills.");
  const lines: string[] = [];
  for (const b of bills) {
    try {
      if (b.tracked) {
        lines.push(`${b.identifier} (${b.jurisdictionName}) is already on your list. ${billUrl(tx, b.id)}`);
        continue;
      }
      await trackOnOnlyList(tx, b.id);
      lines.push(`Added ${b.identifier} (${b.jurisdictionName}, ${b.sessionName}): ${b.title}. ${billUrl(tx, b.id)}`);
    } catch (error) {
      if (error instanceof ChooseFirst) {
        return { status: "ambiguous", text: `This workspace has several lists. Add ${b.identifier} to one in Kestrel: ${billUrl(tx, b.id)}`, error: "several lists" };
      }
      if (error instanceof LimitReached) return fail(error.message, "limit");
      throw error;
    }
  }
  return ok(lines.join("\n"));
}

async function brief(tx: WorkspaceTx, bills: BillChoice[]): Promise<Result> {
  const parts: string[] = [];
  for (const b of bills) {
    const d = await billDetail(tx, b.id);
    if (!d) return fail(`${b.identifier} is no longer in Kestrel.`, "gone");
    const { rows: acts } = await tx.client.query<{ actedOn: string; description: string }>(
      `select acted_on as "actedOn", description from core.bill_actions
        where bill_id = $1 and removed_at is null order by acted_on desc, ordinal desc limit 1`,
      [b.id],
    );
    const positions = await positionLines(tx, b.id);
    const last = acts[0] ? `${formatDate(acts[0].actedOn)}: ${acts[0].description}` : "Not available";
    parts.push(
      [
        `${d.identifier}: ${d.shortTitle ?? d.title}`,
        `${d.jurisdictionName}, ${d.sessionName}. Stage: ${stageLabel(d.stage, d.abbr)}.`,
        `Last action: ${last}`,
        `Team position: ${positions ?? "Not set"}`,
        sourcePhrase(d.adapter, d.asOf, d.timeZone),
        `View in Kestrel: ${billUrl(tx, b.id)}`,
      ].join("\n"),
    );
  }
  return ok(parts.join("\n\n"));
}

/** "Support; Acme Health: Oppose", the positions this member may read, or null for none. */
async function positionLines(tx: WorkspaceTx, billId: string): Promise<string | null> {
  const { rows } = await tx.client.query<{ grade: string; client: string | null }>(
    `select p.grade, c.name as client from app.positions p left join app.clients c on c.id = p.client_id
      where p.workspace_id = $1 and p.bill_id = $2 order by c.name nulls first`,
    [tx.ws.id, billId],
  );
  if (rows.length === 0) return null;
  return rows.map((r) => (r.client ? `${r.client}: ${gradeLabel(r.grade)}` : gradeLabel(r.grade))).join("; ");
}

async function note(tx: WorkspaceTx, bills: BillChoice[], body: string | null, position: PositionCommand | null): Promise<Result> {
  if (!tx.ws.canEdit) return unauthorized("Your role in this workspace does not allow notes or positions.");
  let clientId: string | null = null;
  if (position?.client) {
    const { rows } = await tx.client.query<{ id: string }>(
      "select id from app.clients where workspace_id = $1 and lower(name) = lower($2) and archived_at is null",
      [tx.ws.id, position.client],
    );
    if (!rows[0]) return fail(`This workspace has no client named ${position.client}.`, "no client");
    clientId = rows[0].id;
  }
  const lines: string[] = [];
  for (const b of bills) {
    if (position) {
      const fields = await positionFields(tx, b.id, clientId, position);
      const result = await setPosition(tx, b.id, clientId, fields);
      if (result === "missing") return fail(`${b.identifier} is not on any of your lists. Track it first: track ${b.identifier}.`, "untracked");
      if (result !== "saved" && result !== "unchanged") return fail("Kestrel could not set that position.", result);
      lines.push(`${b.identifier}: position set to ${gradeLabel(position.grade).toLowerCase()}${position.client ? ` for ${position.client}` : ""}.`);
    }
    if (body) {
      const { rows } = await tx.client.query<{ id: string }>(
        `insert into app.notes (workspace_id, bill_id, client_id, author_id, body) values ($1, $2, $3, $4, $5) returning id`,
        [tx.ws.id, b.id, clientId, tx.ws.userId, body],
      );
      await tx.audit({ action: "note.added", targetType: "note", targetId: rows[0]!.id, after: { billId: b.id, via: "bot" } });
      lines.push(`${b.identifier}: note saved.`);
    }
    lines.push(`View in Kestrel: ${billUrl(tx, b.id)}`);
  }
  return ok(lines.join("\n"));
}

/** A new grade keeps the stored tags and notes; a reason replaces the old one only when given. */
async function positionFields(tx: WorkspaceTx, billId: string, clientId: string | null, cmd: PositionCommand): Promise<PositionFields> {
  const { rows } = await tx.client.query<{ reason: string | null; condition: string | null; draftId: string | null; tags: string[]; notes: string | null }>(
    `select reason, condition, draft_id as "draftId", tags, notes from app.positions
      where workspace_id = $1 and bill_id = $2 and client_id is not distinct from $3`,
    [tx.ws.id, billId, clientId],
  );
  const old = rows[0];
  return {
    grade: cmd.grade,
    reason: cmd.reason?.slice(0, 280) ?? old?.reason ?? null,
    condition: isConditional(cmd.grade) ? (old?.condition ?? null) : null,
    draftId: isConditional(cmd.grade) ? (old?.draftId ?? null) : null,
    tags: old?.tags ?? [],
    notes: old?.notes ?? null,
  };
}

async function alert(tx: WorkspaceTx, bills: BillChoice[], events: string[]): Promise<Result> {
  const labels = BILL_EVENT_TYPES.filter((e) => events.includes(e.value)).map((e) => e.label.toLowerCase());
  const lines: string[] = [];
  for (const b of bills) {
    const target = { kind: "bill" as const, id: b.id };
    const old = await billAlert(tx, target);
    const types = [...new Set([...(old.on ? old.types : []), ...events])];
    const channels = [...new Set([...(old.on ? old.channels : []), "in_app" as const, ...(emailAllowed(tx.ws.plan) ? (["email"] as const) : [])])];
    try {
      const saved = await saveBillAlert(tx, target, { on: true, types, channels });
      const where = saved.channels.map((c) => (c === "email" ? "by email" : "in Kestrel")).join(" and ");
      lines.push(`${b.identifier}: alert on for ${labels.join(", ")}, ${where}. ${billUrl(tx, b.id)}`);
    } catch (error) {
      if (error instanceof AlertTargetMissing) {
        return fail(`${b.identifier} is not on any of your lists. Track it first: track ${b.identifier}.`, "untracked");
      }
      throw error;
    }
  }
  return ok(lines.join("\n"));
}

/** The latest roll calls with recorded Aye and Nay counts (rule 9), newest first. */
async function votes(tx: WorkspaceTx, bills: BillChoice[]): Promise<Result> {
  const parts: string[] = [];
  for (const b of bills) {
    const { votes: all, casts } = await billVotes(tx, b.id);
    const rollCalls = all.filter((v) => v.recordKind === "roll_call").slice(0, 5);
    if (rollCalls.length === 0) {
      parts.push(`${b.identifier} (${b.jurisdictionName}): no roll call votes on record. ${billUrl(tx, b.id)}`);
      continue;
    }
    const lines = rollCalls.map((v) => {
      const mine = casts.filter((c) => c.voteId === v.id);
      const aye = mine.filter((c) => c.position === "aye").length;
      const nay = mine.filter((c) => c.position === "nay").length;
      const result = v.result === "pass" ? "Passed" : v.result === "fail" ? "Failed" : "Result not available";
      const where = v.committeeName ?? v.chamberName;
      return `- ${formatDate(v.votedOn)}, ${where}, ${v.motion}: ${result}, ${aye} Aye, ${nay} Nay. ${siteUrl()}/w/${tx.ws.slug}/votes/${v.id}`;
    });
    const asOf = rollCalls[0]!;
    parts.push([`${b.identifier} (${b.jurisdictionName}) roll calls:`, ...lines, sourcePhrase(asOf.adapter, asOf.asOf)].join("\n"));
  }
  return ok(parts.join("\n\n"));
}

export const BOT_REPORT_NAME = "Past 7 days (from the bot)";

/** The K-16 weekly activity report of the workspace's tracked bills, queued for the worker. */
async function report(tx: WorkspaceTx): Promise<Result> {
  if (!tx.ws.canEdit) return unauthorized("Your role in this workspace does not allow reports.");
  try {
    const { rows } = await tx.client.query<{ id: string }>(
      `select id from app.reports where workspace_id = $1 and created_by = $2 and kind = 'weekly_activity'
          and name = $3 and client_id is null order by created_at limit 1`,
      [tx.ws.id, tx.ws.userId, BOT_REPORT_NAME],
    );
    const reportId =
      rows[0]?.id ??
      (await createReport(tx, {
        name: BOT_REPORT_NAME,
        kind: "weekly_activity",
        format: "pdf",
        schedule: "",
        clientId: "",
        shared: false,
        watchlists: [],
        positions: [],
      }));
    await queueRun(tx, reportId);
  } catch (error) {
    if (error instanceof ReportError) return fail(error.message, "report");
    throw error;
  }
  return ok(`Your report of the past 7 days is being made. It will be on the Reports page in a few minutes: ${siteUrl()}/w/${tx.ws.slug}/reports`);
}
