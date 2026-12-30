// The assistant's proposal tools (K-739, plan 3.3). A proposal writes nothing: it checks the
// arguments the model sent, then returns an action card for the reader to confirm. The browser
// calls the same server action the matching button calls, with the reader's own session, so the
// action keeps its plan and role checks, row-level security, audit row and rate limit.
//
// The tool list offers these only to a paid account that is not a client guest (decision 0718,
// section 5); on device only an explicit list add may request a card (K-837). MCP has none.
import { asUser, bindWorkspace, NotFound, type TxOptions, type WorkspaceTx } from "@/lib/db";
import { planError, WORKSPACE_PLANS, isPaid, type Tier } from "@/lib/mcp/tiers";
import { BILL_ALERT_CHANNELS, BILL_EVENT_KEYS, DEFAULT_BILL_EVENTS, billEventAllowed } from "@/lib/billAlertKinds";
import { clientById, listById } from "@/lib/data/lists";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import { emailAllowed } from "@/lib/data/followAlerts";
import { canDraft, draftableVersions } from "@/lib/data/drafts";
import { FORMATS, REPORT_KINDS, validSchedule } from "@/lib/data/reports";
import { fill } from "@/lib/assistant/client/copy";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";
import { GRADES, gradePhrase, isGrade } from "@kestrel/schema/positions";
import { parseFields, type PositionFields } from "@/lib/data/positions";
import type { ToolDef as ProviderToolDef } from "@/lib/ai/providers/tools";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** The most bills one card may carry; the same order of magnitude as a list page. */
export const MAX_PROPOSAL_BILLS = 50;

export type ProposalKind = "add_to_list" | "position" | "alert" | "note" | "draft" | "report";

export type ProposalItem = {
  kind: ProposalKind;
  label: string;
  /** Exactly what the matching server action needs, validated here when the card is built. */
  args: Record<string, unknown>;
};

export type ProposalWorkspace = { id: string; name: string };

export type Proposal = {
  id: string;
  workspace: ProposalWorkspace;
  items: ProposalItem[];
};

export type ProposalBuild =
  | { ok: true; id: string; workspace: ProposalWorkspace; items: ProposalItem[]; summary: string }
  | { ok: false; message: string };

export type ProposalDeps = {
  userId: string;
  tier: Tier;
  origin: string;
  guest?: boolean;
  tx?: TxOptions;
};

/** The proposal tools are for an Advocate, Team or Firm account that is not a client guest. */
export function proposalsAllowed(tier: Tier, guest = false): boolean {
  return isPaid(tier) && !guest;
}

/**
 * Draft and report proposals are for the Team and Firm plans only. An Advocate keeps K-739's four
 * tools and never sees these two (K-740, plan 3.3).
 */
export function draftReportAllowed(tier: Tier, guest = false): boolean {
  return (tier === "team" || tier === "firm") && !guest;
}

export const PROPOSAL_TOOL_NAMES = [
  "propose_add_to_list",
  "propose_position",
  "propose_alert",
  "propose_note",
] as const;

export const DRAFT_REPORT_TOOL_NAMES = ["propose_draft", "propose_report"] as const;

export type ProposalToolName = (typeof PROPOSAL_TOOL_NAMES)[number];
export type DraftReportToolName = (typeof DRAFT_REPORT_TOOL_NAMES)[number];

export function isDraftReportTool(name: string): name is DraftReportToolName {
  return (DRAFT_REPORT_TOOL_NAMES as readonly string[]).includes(name);
}

export function isProposalTool(name: string): name is ProposalToolName | DraftReportToolName {
  return (PROPOSAL_TOOL_NAMES as readonly string[]).includes(name) || isDraftReportTool(name);
}

// COPY: Neon
export const PROPOSAL_TOOLS: readonly ProviderToolDef[] = [
  {
    name: "propose_add_to_list",
    description:
      "Show the reader a card that adds bills to one of their lists. This writes nothing: the reader checks the items and clicks Confirm. " +
      "Use a workspace name and a list_id from list_workspaces or get_list, and bill_id values from a tool result. " +
      "One call may name several bills, and every bill becomes one checked row on the same card.",
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        list_id: { type: "string", description: "A list_id from list_workspaces or get_list." },
        bill_ids: {
          type: "array",
          items: { type: "string" },
          minItems: 1,
          maxItems: MAX_PROPOSAL_BILLS,
          description: "The bills to add, by bill_id from a tool result.",
        },
      },
      required: ["workspace", "list_id", "bill_ids"],
      additionalProperties: false,
    },
  },
  {
    name: "propose_position",
    description:
      "Show the reader a card that sets a graded position on a bill the workspace tracks. This writes nothing until the reader confirms. " +
      `Use a grade from ${GRADES.join(", ")}. A client_id is optional, from get_list or the workspace's clients; without it the position is the workspace's own.`,
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        bill_id: { type: "string", description: "A bill_id the workspace tracks." },
        grade: { type: "string", enum: [...GRADES], description: "The graded position." },
        client_id: { type: "string", description: "A client id from the workspace; omit for the workspace's own position." },
        reason: { type: "string", description: "Why, up to 280 characters. Optional." },
        condition: { type: "string", description: "The change that would settle a conditional grade, up to 2,000 characters. Optional." },
        draft_id: { type: "string", description: "A draft on this bill to link, for a conditional grade. Optional." },
        tags: { type: "string", description: "Comma-separated tags. Optional." },
        notes: { type: "string", description: "Internal notes, up to 2,000 characters. Optional." },
      },
      required: ["workspace", "bill_id", "grade"],
      additionalProperties: false,
    },
  },
  {
    name: "propose_alert",
    description:
      "Show the reader a card that turns on the reader's own alert on a list or a tracked bill. This writes nothing until the reader confirms. " +
      "Event types come from the workspace's alert choices; with none named, the busy ones are used. Channels are in_app and email, and email needs a paid plan.",
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        kind: { type: "string", enum: ["list", "bill"], description: "What the alert watches." },
        id: { type: "string", description: "A list_id, or a bill_id the workspace tracks." },
        events: {
          type: "array",
          items: { type: "string", enum: [...BILL_EVENT_KEYS] },
          description: "The kinds of activity to be told about. Optional; the busy ones are used when omitted.",
        },
        channels: {
          type: "array",
          items: { type: "string", enum: [...BILL_ALERT_CHANNELS] },
          description: "How to be told. Optional; in Kestrel is used when omitted.",
        },
      },
      required: ["workspace", "kind", "id"],
      additionalProperties: false,
    },
  },
  {
    name: "propose_note",
    description:
      "Show the reader a card that adds a note to one place in a bill's text. This writes nothing until the reader confirms. " +
      "Use a version_id from get_bill or get_bill_text, and either a page and line, or quote the words the note is about. " +
      "A note is internal to the workspace and never appears on a public page.",
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        bill_id: { type: "string", description: "The bill whose text the note is on." },
        version_id: { type: "string", description: "A version_id from get_bill or get_bill_text. Optional; the newest is used." },
        body: { type: "string", minLength: 1, maxLength: 2000, description: "The note, up to 2,000 characters." },
        page: { type: "integer", minimum: 1, description: "The printed page number. Optional when quote is given." },
        line: { type: "integer", minimum: 1, description: "The printed line number. Optional when quote is given." },
        quote: { type: "string", description: "The words the note is about. Optional when page and line are given." },
      },
      required: ["workspace", "bill_id", "body"],
      additionalProperties: false,
    },
  },
];

// COPY: Neon
/** K-740's two tools: start an amendment draft, or create and queue a report. */
export const DRAFT_REPORT_TOOLS: readonly ProviderToolDef[] = [
  {
    name: "propose_draft",
    description:
      "Show the reader a card that starts an amendment draft on a bill. This writes nothing until the reader confirms; Confirm starts the draft exactly as the bill page's own New draft form does and opens it. " +
      "Name the bill and a title. A version_id is optional; the newest printed version is used. A client_id is optional. The draft starts from the bill's printed text, so there is no starting text.",
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        bill_id: { type: "string", description: "The bill to draft an amendment to." },
        title: { type: "string", minLength: 1, maxLength: 200, description: "The draft's title, up to 200 characters." },
        version_id: { type: "string", description: "A version_id from get_bill or get_bill_text. Optional; the newest printed version is used." },
        client_id: { type: "string", description: "A client id from the workspace. Optional." },
      },
      required: ["workspace", "bill_id", "title"],
      additionalProperties: false,
    },
  },
  {
    name: "propose_report",
    description:
      "Show the reader a card that saves and queues a workspace report. This writes nothing until the reader confirms; Confirm calls the Reports page's own create and run actions, so the report is made by the worker server and appears on the Reports page. " +
      `Templates are ${REPORT_KINDS.join(", ")}; formats are ${FORMATS.join(", ")}. Lists and positions are optional; none means every tracked bill and all positions.`,
    inputSchema: {
      type: "object",
      properties: {
        workspace: { type: "string", description: "A workspace name from list_workspaces, its web address." },
        name: { type: "string", minLength: 1, maxLength: 200, description: "The report's name, up to 200 characters." },
        kind: { type: "string", enum: [...REPORT_KINDS], description: "The template. Optional; bill_status is used when omitted." },
        format: { type: "string", enum: [...FORMATS], description: "PDF, Word, or CSV. Optional; PDF is used when omitted." },
        schedule: { type: "string", description: "A five-field cron for a recurring report, or leave it empty for on demand." },
        client_id: { type: "string", description: "A client id from the workspace. Optional." },
        shared: { type: "boolean", description: "Share the report with that client's guests. Optional; only with a client." },
        watchlists: {
          type: "array",
          items: { type: "string" },
          description: "List ids to cover. Optional; none means every tracked bill.",
        },
        positions: {
          type: "array",
          items: { type: "string", enum: [...GRADES] },
          description: "Positions to include. Optional; none means all.",
        },
      },
      required: ["workspace", "name"],
      additionalProperties: false,
    },
  },
];

class ProposalError extends Error {}

function textArg(args: Record<string, unknown>, name: string, required = true): string | null {
  const value = args[name];
  if (value === undefined || value === null) {
    if (required) throw new ProposalError(`${name} is required.`);
    return null;
  }
  if (typeof value !== "string" || !value.trim()) {
    if (required) throw new ProposalError(`${name} must be a non-empty string.`);
    return null;
  }
  return value.trim();
}

function uuidArg(args: Record<string, unknown>, name: string, required = true): string | null {
  const value = textArg(args, name, required);
  if (value === null) return null;
  if (!UUID.test(value)) throw new ProposalError(`${name} must be a bill, list, client, or version id.`);
  return value.toLowerCase();
}

function stringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return [...new Set(value.filter((item): item is string => typeof item === "string" && item.trim() !== "").map((s) => s.trim()))];
}

type Bill = { id: string; identifier: string; title: string };

async function readBills(tx: WorkspaceTx, ids: string[]): Promise<Bill[]> {
  if (ids.length === 0) throw new ProposalError("Name at least one bill.");
  if (ids.length > MAX_PROPOSAL_BILLS) throw new ProposalError(`One card can carry up to ${MAX_PROPOSAL_BILLS} bills.`);
  const { rows } = await tx.client.query<Bill>(
    `select id, identifier, coalesce(short_title, title) as title
       from core.bills
      where id = any($1::uuid[]) and removed_at is null`,
    [ids],
  );
  const byId = new Map(rows.map((row) => [row.id, row]));
  const missing = ids.filter((id) => !byId.has(id));
  if (missing.length) {
    throw new ProposalError(
      missing.length === 1 ? "That bill is not in Kestrel." : `${missing.length} of those bills are not in Kestrel.`,
    );
  }
  // Keep the order the model named, so the card's checklist reads in the reader's order.
  return ids.map((id) => byId.get(id)!);
}

async function readBill(tx: WorkspaceTx, id: string): Promise<Bill> {
  const rows = await readBills(tx, [id]);
  return rows[0]!;
}

/** A bill is visible to the reader to change when the workspace tracks it. */
async function tracked(tx: WorkspaceTx, billId: string): Promise<boolean> {
  const { rows } = await tx.client.query(
    `select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = $2 limit 1`,
    [tx.ws.id, billId],
  );
  return rows.length > 0;
}

async function requireList(tx: WorkspaceTx, id: string): Promise<{ id: string; name: string }> {
  const list = await listById(tx, id);
  if (!list) throw new ProposalError("That list is gone, or it is not in this workspace.");
  return { id: list.id, name: list.name };
}

async function requireClient(tx: WorkspaceTx, id: string): Promise<{ id: string; name: string }> {
  const client = await clientById(tx, id);
  if (!client) throw new ProposalError("That client is gone, or it is not in this workspace.");
  return client;
}

async function requireBillVersion(tx: WorkspaceTx, billId: string, versionId: string | null): Promise<string> {
  const { rows } = await tx.client.query<{ id: string }>(
    versionId
      ? `select id from core.bill_versions where id = $2 and bill_id = $1 and removed_at is null`
      : `select id from core.bill_versions where bill_id = $1 and removed_at is null order by ordinal desc limit 1`,
    versionId ? [billId, versionId] : [billId],
  );
  const id = rows[0]?.id;
  if (!id) throw new ProposalError(versionId ? "That version is not on this bill." : "No text is stored for that bill yet.");
  return id;
}

function workspaceOf(tx: WorkspaceTx): ProposalWorkspace {
  return { id: tx.ws.id, name: tx.ws.name };
}

async function inProposalWorkspace<T>(deps: ProposalDeps, args: Record<string, unknown>, fn: (tx: WorkspaceTx) => Promise<T>): Promise<T> {
  const slug = textArg(args, "workspace", true)!;
  try {
    return await asUser(
      deps.userId,
      async (db, client) => {
        const tx = await bindWorkspace(db, client, deps.userId, slug);
        if (tx.ws.role === "guest") throw new ProposalError("Client guests cannot act in a workspace through an assistant.");
        if (!WORKSPACE_PLANS.includes(tx.ws.plan)) throw new ProposalError(planError("workspace", deps.tier, deps.origin));
        return fn(tx);
      },
      { ...deps.tx, readOnly: true },
    );
  } catch (error) {
    if (error instanceof NotFound) throw new ProposalError("You are not a member of a workspace with that name. list_workspaces names yours.");
    throw error;
  }
}

function needEdit(tx: WorkspaceTx): void {
  if (!tx.ws.canEdit) throw new ProposalError("Your role does not allow this change.");
}

function summary(kind: ProposalKind, count: number, what: string): string {
  if (kind === "add_to_list") {
    return count === 1
      ? fill(PROPOSAL_COPY.summary_add_one, { list: what })
      : fill(PROPOSAL_COPY.summary_add_many, { count, list: what });
  }
  if (kind === "position") return fill(PROPOSAL_COPY.summary_position, { bill: what });
  if (kind === "alert") return fill(PROPOSAL_COPY.summary_alert, { what });
  if (kind === "draft") return fill(PROPOSAL_COPY.summary_draft, { bill: what });
  if (kind === "report") return fill(PROPOSAL_COPY.summary_report, { report: what });
  return fill(PROPOSAL_COPY.summary_note, { bill: what });
}

async function buildAddToList(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    needEdit(tx);
    const list = await requireList(tx, uuidArg(args, "list_id")!);
    const ids = stringList(args.bill_ids).map((id) => id.toLowerCase());
    if (ids.some((id) => !UUID.test(id))) throw new ProposalError("bill_ids must be bill_id values from a tool result.");
    const unique = [...new Set(ids)];
    const bills = await readBills(tx, unique);
    const back = `/w/${tx.ws.slug}/lists/${list.id}`;
    const items: ProposalItem[] = bills.map((bill) => ({
      kind: "add_to_list",
      label: fill(PROPOSAL_COPY.add_label, { bill: bill.identifier, list: list.name }),
      args: { slug: tx.ws.slug, listId: list.id, billId: bill.id, back },
    }));
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items,
      summary: summary("add_to_list", items.length, list.name),
    };
  });
}

async function buildPosition(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    needEdit(tx);
    const billId = uuidArg(args, "bill_id")!;
    const bill = await readBill(tx, billId);
    if (!(await tracked(tx, billId))) throw new ProposalError("That bill is not on any list in this workspace, so it has no position to set.");
    const gradeArg = textArg(args, "grade", true)!;
    if (!isGrade(gradeArg)) throw new ProposalError(`grade must be one of ${GRADES.join(", ")}.`);
    const parsed = parseFields({
      grade: gradeArg,
      reason: args.reason,
      condition: args.condition,
      draftId: args.draft_id,
      tags: args.tags,
      notes: args.notes,
    });
    if ("error" in parsed) throw new ProposalError(parsed.error.message);
    const fields: PositionFields = parsed.fields;
    const clientId = uuidArg(args, "client_id", false);
    if (clientId) await requireClient(tx, clientId);
    if (fields.draftId) {
      const { rows } = await tx.client.query(
        `select 1 from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
          where d.workspace_id = $1 and d.id = $2 and v.bill_id = $3`,
        [tx.ws.id, fields.draftId, billId],
      );
      if (!rows.length) throw new ProposalError("That draft is not on this bill.");
    }
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items: [
        {
          kind: "position",
          label: fill(PROPOSAL_COPY.position_label, { bill: bill.identifier, grade: gradePhrase(fields.grade) }),
          args: { slug: tx.ws.slug, billId, clientId, fields },
        },
      ],
      summary: summary("position", 1, bill.identifier),
    };
  });
}

async function buildAlert(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    const kind = textArg(args, "kind", true)!;
    if (kind !== "list" && kind !== "bill") throw new ProposalError("kind must be list or bill.");
    const id = uuidArg(args, "id")!;
    let label: string;
    if (kind === "list") {
      label = (await requireList(tx, id)).name;
    } else {
      const bill = await readBill(tx, id);
      if (!(await tracked(tx, id))) throw new ProposalError("This workspace does not track that bill.");
      label = bill.identifier;
    }
    const askedTypes = stringList(args.events);
    const types = (askedTypes.length ? askedTypes : DEFAULT_BILL_EVENTS).filter(
      (type) => (BILL_EVENT_KEYS as string[]).includes(type) && billEventAllowed(type, tx.ws.plan),
    );
    if (types.length === 0) throw new ProposalError(`events must name at least one kind of activity this workspace's plan allows.`);
    const askedChannels = stringList(args.channels);
    const channels = (askedChannels.length ? askedChannels : ["in_app"]).filter(
      (channel) => (BILL_ALERT_CHANNELS as string[]).includes(channel) && (channel !== "email" || emailAllowed(tx.ws.plan)),
    );
    if (channels.length === 0) throw new ProposalError("channels must name In Kestrel, or email on a paid plan.");
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items: [
        {
          kind: "alert",
          label: fill(PROPOSAL_COPY.alert_label, { what: label }),
          args: { slug: tx.ws.slug, kind, id, form: { on: true, event: types, channel: channels } },
        },
      ],
      summary: summary("alert", 1, label),
    };
  });
}

async function buildNote(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    needEdit(tx);
    const billId = uuidArg(args, "bill_id")!;
    const bill = await readBill(tx, billId);
    const body = textArg(args, "body", true)!;
    if (body.length > 2000) throw new ProposalError("A note can be up to 2,000 characters. Shorten it.");
    const versionId = await requireBillVersion(tx, billId, uuidArg(args, "version_id", false));
    const page = typeof args.page === "number" ? args.page : null;
    const line = typeof args.line === "number" ? args.line : null;
    const quote = textArg(args, "quote", false);
    const hasPlace = page !== null && line !== null && Number.isInteger(page) && Number.isInteger(line) && page > 0 && line > 0;
    if (!hasPlace && !quote) throw new ProposalError("Choose a page and line, or quote the words the note is about.");
    if (hasPlace && (page >= 32768 || line >= 32768)) throw new ProposalError("The page and line must be under 32,768.");
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items: [
        {
          kind: "note",
          label: fill(PROPOSAL_COPY.note_label, { bill: bill.identifier }),
          args: { slug: tx.ws.slug, billId, versionId, body, page, line, quote },
        },
      ],
      summary: summary("note", 1, bill.identifier),
    };
  });
}

/** A draft needs the same rule as the bill page's New draft form: an editor on the Firm plan. */
function needDrafting(tx: WorkspaceTx): void {
  if (!tx.ws.canEdit) throw new ProposalError("Your role does not allow this change.");
  if (!canDraft(tx.ws)) throw new ProposalError("Amendment drafting is part of the Firm plan.");
}

/** A report needs the same rule as the Reports page's Save report form: an editor on Team or Firm. */
function needReports(tx: WorkspaceTx): void {
  if (!tx.ws.canEdit) throw new ProposalError("Your role does not allow this change.");
  if (tx.ws.plan !== "team" && tx.ws.plan !== "firm") {
    throw new ProposalError("Reports come with the Team and Firm plans.");
  }
}

async function requireOpenClient(tx: WorkspaceTx, id: string): Promise<{ id: string; name: string }> {
  const { rows } = await tx.client.query<{ id: string; name: string }>(
    "select id, name from app.clients where workspace_id = $1 and id = $2 and archived_at is null",
    [tx.ws.id, id],
  );
  if (!rows[0]) throw new ProposalError("That client is gone, or it is not in this workspace.");
  return rows[0];
}

async function requireLists(tx: WorkspaceTx, ids: string[]): Promise<string[]> {
  if (ids.length === 0) return [];
  const { rows } = await tx.client.query<{ id: string }>(
    "select id from app.watchlists where workspace_id = $1 and id = any($2::uuid[]) and archived_at is null",
    [tx.ws.id, ids],
  );
  if (rows.length !== ids.length) throw new ProposalError("Pick lists from this workspace.");
  return ids;
}

async function buildDraft(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    needDrafting(tx);
    const billId = uuidArg(args, "bill_id")!;
    const bill = await readBill(tx, billId);
    const title = textArg(args, "title", true)!;
    if (title.length > 200) throw new ProposalError("A draft title can be up to 200 characters. Shorten it.");
    const askedVersion = uuidArg(args, "version_id", false);
    const versions = await draftableVersions(tx, billId);
    if (versions.length === 0) {
      throw new ProposalError("That bill has no printed version to draft an amendment against yet.");
    }
    const version = askedVersion ? versions.find((v) => v.id === askedVersion) : versions[versions.length - 1];
    if (!version) throw new ProposalError("That version is not on this bill, or it has no printed line numbers.");
    const clientId = uuidArg(args, "client_id", false);
    if (clientId) await requireOpenClient(tx, clientId);
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items: [
        {
          kind: "draft",
          label: fill(PROPOSAL_COPY.draft_label, { bill: bill.identifier, title }),
          // Exactly the New draft form's fields. The form has no starting-text field, so this
          // proposal has none either.
          args: { slug: tx.ws.slug, billId, versionId: version.id, title, clientId },
        },
      ],
      summary: summary("draft", 1, bill.identifier),
    };
  });
}

async function buildReport(deps: ProposalDeps, args: Record<string, unknown>): Promise<ProposalBuild> {
  return inProposalWorkspace(deps, args, async (tx) => {
    needReports(tx);
    const name = textArg(args, "name", true)!;
    if (name.length > 200) throw new ProposalError("A report name can be up to 200 characters. Shorten it.");
    const kind = textArg(args, "kind", false) ?? "bill_status";
    if (!(REPORT_KINDS as readonly string[]).includes(kind)) throw new ProposalError(`kind must be one of ${REPORT_KINDS.join(", ")}.`);
    const format = textArg(args, "format", false) ?? "pdf";
    if (!(FORMATS as readonly string[]).includes(format)) throw new ProposalError(`format must be one of ${FORMATS.join(", ")}.`);
    const schedule = textArg(args, "schedule", false) ?? "";
    if (schedule && !validSchedule(schedule)) throw new ProposalError("That schedule is not one Kestrel can run.");
    const clientId = uuidArg(args, "client_id", false);
    if (clientId) await requireOpenClient(tx, clientId);
    const shared = args.shared === true && clientId !== null;
    const watchlists = [...new Set(stringList(args.watchlists).map((id) => id.toLowerCase()))];
    if (watchlists.some((id) => !UUID.test(id))) throw new ProposalError("watchlists must be list ids from this workspace.");
    await requireLists(tx, watchlists);
    const positions = stringList(args.positions);
    if (positions.some((grade) => !isGrade(grade))) throw new ProposalError(`positions must name ${GRADES.join(", ")}.`);
    return {
      ok: true as const,
      id: crypto.randomUUID(),
      workspace: workspaceOf(tx),
      items: [
        {
          kind: "report",
          label: fill(PROPOSAL_COPY.report_label, { report: name }),
          // Exactly the Save report form's fields. Confirm calls createReportAction then
          // runReportAction, so the render job stays on the worker server (rule 24).
          args: {
            slug: tx.ws.slug,
            form: {
              name,
              kind,
              format,
              schedule,
              clientId: clientId ?? "",
              shared: shared ? "on" : "",
              watchlist: watchlists,
              position: positions,
            },
          },
        },
      ],
      summary: summary("report", 1, name),
    };
  });
}

/** Check one proposal call and turn it into a card. Writes nothing. */
export async function buildProposal(name: string, args: Record<string, unknown>, deps: ProposalDeps): Promise<ProposalBuild> {
  if (!proposalsAllowed(deps.tier, deps.guest ?? false)) {
    return { ok: false, message: "Proposal tools are for an Advocate plan or up, and not for client guests." };
  }
  if (isDraftReportTool(name) && !draftReportAllowed(deps.tier, deps.guest ?? false)) {
    return { ok: false, message: "Draft and report proposals are for the Team and Firm plans, and not for client guests." };
  }
  try {
    if (name === "propose_add_to_list") return await buildAddToList(deps, args);
    if (name === "propose_position") return await buildPosition(deps, args);
    if (name === "propose_alert") return await buildAlert(deps, args);
    if (name === "propose_note") return await buildNote(deps, args);
    if (name === "propose_draft") return await buildDraft(deps, args);
    if (name === "propose_report") return await buildReport(deps, args);
    return { ok: false, message: `Unknown proposal tool: ${name}.` };
  } catch (error) {
    if (error instanceof ProposalError) return { ok: false, message: error.message };
    if (error instanceof NotFound) return { ok: false, message: "That workspace is gone or you do not have access." };
    if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
      return { ok: false, message: "Your role does not allow this change." };
    }
    return { ok: false, message: "That proposal could not be checked. Try again." };
  }
}
