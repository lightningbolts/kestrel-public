// Workspace reports (spec section 7, "Report": a saved query plus a template, rendered to PDF,
// DOCX, or CSV on demand or on a schedule; K-16, docs/decisions/0021).
//
// The web app never renders a report. "Run now" inserts a render_report job in ingest.jobs and
// an app.report_runs row that points at it; the report worker on the worker server renders the
// file into R2 (AGENTS.md rule 24). The file route then serves it to members who may read the
// report. Every query runs in inWorkspace: row-level security plus an explicit workspace filter
// (AGENTS.md rules 15 and 16). A client guest reads only reports shared with their client.
import { amendmentLines } from "@/lib/amend/language";
import type { WorkspaceTx } from "@/lib/db";
import { GRADES, isGrade } from "@kestrel/schema/positions";
import { baseText, canDraft, getDraft, STATUS_LABELS, type Draft } from "@/lib/data/drafts";

export const REPORT_KINDS = ["bill_status", "weekly_activity"] as const;
export type ReportKind = (typeof REPORT_KINDS)[number];
export const KIND_LABELS: Record<string, string> = {
  bill_status: "Bill status",
  weekly_activity: "Weekly activity",
  amendment_draft: "Amendment draft (Word)",
};
export const KIND_HELP: Record<ReportKind, string> = {
  bill_status: "One row per bill: stage, position and its reason, client, last action, next hearing",
  weekly_activity: "What happened on these bills in the last 7 days, and hearings ahead",
};

export const FORMATS = ["pdf", "docx", "csv"] as const;
export type Format = (typeof FORMATS)[number];
export const FORMAT_LABELS: Record<Format, string> = { pdf: "PDF", docx: "Word", csv: "CSV" };
export const MEDIA_TYPES: Record<Format, string> = {
  pdf: "application/pdf",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  csv: "text/csv; charset=utf-8",
};

// The fixed scale of decision 0141; a saved query from before K-88 may still say "amend",
// which the worker reads as support if amended.
export const POSITIONS = GRADES;

/** Schedules offered in the form; the worker reads any five-field cron (reports/schedule.py). */
export const SCHEDULES: { value: string; label: string }[] = [
  { value: "", label: "On demand only" },
  { value: "0 7 * * 1", label: "Mondays at 7 AM" },
  { value: "0 16 * * 5", label: "Fridays at 4 PM" },
  { value: "0 7 * * 1-5", label: "Weekdays at 7 AM" },
  { value: "0 7 1 * *", label: "The 1st of each month at 7 AM" },
];

export class ReportError extends Error {}

const UUID = /^[0-9a-f-]{36}$/i;
const CRON_FIELD = /^(\*|\d+(-\d+)?)(\/\d+)?(,(\*|\d+(-\d+)?)(\/\d+)?)*$/;

export function validSchedule(s: string): boolean {
  const parts = s.trim().split(/\s+/);
  return parts.length === 5 && parts.every((p) => CRON_FIELD.test(p));
}

export type SavedQuery = {
  watchlists?: string[];
  positions?: string[];
  timezone?: string;
};

export type ReportRow = {
  id: string;
  name: string;
  kind: string;
  format: Format;
  schedule: string | null;
  clientId: string | null;
  clientName: string | null;
  sharedWithClient: boolean;
  params: SavedQuery;
  createdAt: Date;
};

export type RunRow = {
  id: string;
  reportId: string;
  status: "queued" | "running" | "done" | "failed";
  createdAt: Date;
  finishedAt: Date | null;
  scheduledFor: Date | null;
  renderMs: number | null;
  lastError: string | null;
  format: Format;
  ready: boolean;
};

function guestFilter(tx: WorkspaceTx, params: unknown[], alias = "p"): string {
  if (tx.ws.role !== "guest") return "";
  params.push(tx.ws.clientId);
  return ` and ${alias}.shared_with_client and ${alias}.client_id = $${params.length}`;
}

/** Saved reports (not the per-draft Word exports), newest first. */
export async function listReports(tx: WorkspaceTx): Promise<ReportRow[]> {
  const params: unknown[] = [tx.ws.id];
  const { rows } = await tx.client.query<ReportRow>(
    `select p.id, p.name, p.kind, p.format, p.schedule, p.client_id as "clientId", c.name as "clientName",
            p.shared_with_client as "sharedWithClient", p.params, p.created_at as "createdAt"
       from app.reports p left join app.clients c on c.id = p.client_id
      where p.workspace_id = $1 and p.kind <> 'amendment_draft'${guestFilter(tx, params)}
      order by p.created_at desc`,
    params,
  );
  return rows;
}

/** The latest runs of the workspace's reports (or of one report), newest first. */
export async function listRuns(tx: WorkspaceTx, reportId?: string, limit = 50): Promise<RunRow[]> {
  const params: unknown[] = [tx.ws.id];
  let where = "where r.workspace_id = $1";
  if (reportId) {
    params.push(reportId);
    where += ` and r.report_id = $${params.length}`;
  }
  where += guestFilter(tx, params);
  params.push(limit);
  const { rows } = await tx.client.query<RunRow>(
    `select r.id, r.report_id as "reportId", r.status, r.created_at as "createdAt", r.finished_at as "finishedAt",
            r.scheduled_for as "scheduledFor", r.render_ms as "renderMs", r.last_error as "lastError",
            p.format, (r.status = 'done' and r.object_key is not null) as ready
       from app.report_runs r join app.reports p on p.id = r.report_id and p.workspace_id = r.workspace_id
      ${where}
      order by r.created_at desc limit $${params.length}`,
    params,
  );
  return rows;
}

export type NewReport = {
  name: string;
  kind: string;
  format: string;
  schedule: string;
  clientId: string;
  shared: boolean;
  watchlists: string[];
  positions: string[];
};

export async function createReport(tx: WorkspaceTx, input: NewReport): Promise<string> {
  if (!tx.ws.canEdit) throw new ReportError("Your role does not allow this change.");
  const name = input.name.trim().slice(0, 200);
  if (!name) throw new ReportError("Give the report a name.");
  if (!(REPORT_KINDS as readonly string[]).includes(input.kind)) throw new ReportError("Pick a template.");
  if (!(FORMATS as readonly string[]).includes(input.format)) throw new ReportError("Pick PDF, Word, or CSV.");
  const schedule = input.schedule.trim();
  if (schedule) {
    if (!validSchedule(schedule)) throw new ReportError("That schedule is not one Kestrel can run.");
    if (tx.ws.plan !== "team" && tx.ws.plan !== "firm") {
      throw new ReportError("Scheduled reports are part of the Team and Firm plans.");
    }
  }
  if (input.clientId && !UUID.test(input.clientId)) throw new ReportError("Pick a client from the list.");
  if (input.clientId) {
    const c = await tx.client.query("select 1 from app.clients where workspace_id = $1 and id = $2", [
      tx.ws.id,
      input.clientId,
    ]);
    if (c.rowCount === 0) throw new ReportError("Pick a client from the list.");
  }
  const lists = input.watchlists.filter((id) => UUID.test(id));
  if (lists.length > 0) {
    const l = await tx.client.query(
      "select id from app.watchlists where workspace_id = $1 and id = any($2) and archived_at is null",
      [tx.ws.id, lists],
    );
    if (l.rowCount !== lists.length) throw new ReportError("Pick lists from this workspace.");
  }
  const params: SavedQuery = { timezone: "America/Los_Angeles" };
  if (lists.length) params.watchlists = lists;
  const positions = input.positions.filter((p) => isGrade(p));
  if (positions.length) params.positions = positions;
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.reports (workspace_id, client_id, name, kind, params, format, schedule, shared_with_client, created_by)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9) returning id`,
    [
      tx.ws.id,
      input.clientId || null,
      name,
      input.kind,
      JSON.stringify(params),
      input.format,
      schedule || null,
      Boolean(input.clientId) && input.shared,
      tx.ws.userId,
    ],
  );
  const id = rows[0]!.id;
  await tx.audit({ action: "report.create", targetType: "report", targetId: id, after: { name, kind: input.kind } });
  return id;
}

export async function deleteReport(tx: WorkspaceTx, reportId: string): Promise<void> {
  if (!tx.ws.canEdit) throw new ReportError("Your role does not allow this change.");
  if (!UUID.test(reportId)) throw new ReportError("That report is gone.");
  const res = await tx.client.query("delete from app.reports where workspace_id = $1 and id = $2", [
    tx.ws.id,
    reportId,
  ]);
  if (res.rowCount === 0) throw new ReportError("That report is gone or you do not have access.");
  await tx.audit({ action: "report.delete", targetType: "report", targetId: reportId });
}

/**
 * Queue one render: a render_report job and the run that points at it. `input` is a snapshot
 * the worker needs and may not read itself (an amendment draft). It goes on the run, which row-
 * level security guards, not on the job, whose payload the web role can read for every
 * workspace.
 */
export async function queueRun(tx: WorkspaceTx, reportId: string, input: unknown = null): Promise<string> {
  if (!tx.ws.canEdit) throw new ReportError("Your role does not allow this change.");
  if (!UUID.test(reportId)) throw new ReportError("That report is gone.");
  const own = await tx.client.query("select 1 from app.reports where workspace_id = $1 and id = $2", [
    tx.ws.id,
    reportId,
  ]);
  if (own.rowCount === 0) throw new ReportError("That report is gone or you do not have access.");
  const busy = await tx.client.query(
    `select 1 from app.report_runs where workspace_id = $1 and report_id = $2 and status in ('queued', 'running')
       and created_at > now() - interval '10 minutes' and scheduled_for is null and requested_by = $3`,
    [tx.ws.id, reportId, tx.ws.userId],
  );
  if ((busy.rowCount ?? 0) > 0 && input === null) {
    throw new ReportError("This report is already being made. It will appear below in a moment.");
  }
  const { rows } = await tx.client.query<{ id: string }>("select uuid_v7() as id");
  const runId = rows[0]!.id;
  const job = await tx.client.query<{ id: string }>(
    `insert into ingest.jobs (kind, payload, dedupe_key, priority) values ('render_report', $1, $2, 3) returning id`,
    [JSON.stringify({ run_id: runId }), `render_report:${runId}`],
  );
  await tx.client.query(
    `insert into app.report_runs (id, workspace_id, report_id, job_id, input, requested_by)
     values ($1, $2, $3, $4, $5, $6)`,
    [runId, tx.ws.id, reportId, job.rows[0]!.id, input === null ? null : JSON.stringify(input), tx.ws.userId],
  );
  return runId;
}

/** A finished run's file: its storage key, the report's name, when the file was made, and how the report is shared (K-466, K-921). */
export type RunFile = {
  key: string;
  format: Format;
  filename: string;
  name: string;
  at: Date;
  sharedWithClient: boolean;
  clientName: string | null;
};

/**
 * The stored file of one finished run, when this member may read it. The key must sit under this
 * workspace's prefix, so even a wrong object_key could not serve another workspace's file. The
 * report's sharing flag and client name come from the same authorized read (K-921).
 */
export async function runFile(tx: WorkspaceTx, runId: string): Promise<RunFile | null> {
  if (!UUID.test(runId)) return null;
  const params: unknown[] = [tx.ws.id, runId];
  const guest = guestFilter(tx, params);
  const { rows } = await tx.client.query<{
    key: string | null;
    format: Format;
    name: string;
    at: Date;
    sharedWithClient: boolean;
    clientName: string | null;
  }>(
    `select r.object_key as key, p.format, p.name, coalesce(r.finished_at, r.created_at) as at,
            p.shared_with_client as "sharedWithClient", c.name as "clientName"
       from app.report_runs r
       join app.reports p on p.id = r.report_id and p.workspace_id = r.workspace_id
       left join app.clients c on c.id = p.client_id and c.workspace_id = p.workspace_id
      where r.workspace_id = $1 and r.id = $2 and r.status = 'done'${guest}`,
    params,
  );
  const row = rows[0];
  if (!row?.key || !row.key.startsWith(`reports/${tx.ws.id}/`)) return null;
  if (!(FORMATS as readonly string[]).includes(row.format)) return null;
  const day = new Date(row.at).toISOString().slice(0, 10);
  const base = row.name.replace(/[^A-Za-z0-9 ._-]+/g, "").trim().replace(/\s+/g, "-").slice(0, 80) || "report";
  return {
    key: row.key,
    format: row.format,
    filename: `${base}-${day}.${row.format}`,
    name: row.name,
    at: new Date(row.at),
    sharedWithClient: Boolean(row.sharedWithClient),
    clientName: row.clientName,
  };
}

// ---------------------------------------------------------------------------------------------
// K-17's Word export of an amendment draft, on the report pipeline (decision 0021).
//
// The worker may not read app.amendment_drafts: the draft's row-level security is the member's,
// and the worker's role bypasses it. So the web app computes the amendment lines here, under the
// member's own policies, and stores the snapshot on the run. Each draft has one hidden report of
// kind amendment_draft (never shared with a client's guests); each export is one run of it.

export type DraftSnapshot = {
  kind: "amendment_draft";
  draft: {
    id: string;
    title: string;
    identifier: string;
    billTitle: string;
    versionLabel: string;
    clientName: string | null;
    status: string;
    effect: string | null;
  };
  lines: { heading: string; page: number; line: number; text: string }[];
  source: { label: string; url: string };
  savedAt: string;
};

export async function draftSnapshot(tx: WorkspaceTx, draftId: string): Promise<{ snapshot: DraftSnapshot; draft: Draft }> {
  if (!UUID.test(draftId)) throw new ReportError("That draft is gone or you do not have access.");
  const draft = await getDraft(tx, draftId);
  if (!draft) throw new ReportError("That draft is gone or you do not have access.");
  const base = await baseText(tx, draft.versionId);
  const lines = amendmentLines(base.sections, base.lines, draft.sections).map((l) => ({
    heading: l.heading,
    page: l.page,
    line: l.line,
    text: l.text,
  }));
  return {
    draft,
    snapshot: {
      kind: "amendment_draft",
      draft: {
        id: draft.id,
        title: draft.title,
        identifier: draft.identifier,
        billTitle: draft.billTitle,
        versionLabel: draft.versionLabel,
        clientName: draft.clientName,
        status: STATUS_LABELS[draft.status],
        effect: draft.effect,
      },
      lines,
      source: { label: `The Legislature's printed PDF of the ${draft.versionLabel}`, url: draft.versionUrl },
      savedAt: new Date(draft.updatedAt).toISOString(),
    },
  };
}

async function draftReportId(tx: WorkspaceTx, draftId: string): Promise<string | undefined> {
  const found = await tx.client.query<{ id: string }>(
    `select id from app.reports where workspace_id = $1 and kind = 'amendment_draft' and params->>'draft_id' = $2
      order by created_at limit 1`,
    [tx.ws.id, draftId],
  );
  return found.rows[0]?.id;
}

/** Queue a Word export of one draft. Returns the run id. */
export async function exportDraft(tx: WorkspaceTx, draftId: string): Promise<string> {
  if (!canDraft(tx.ws)) throw new ReportError("Word export is part of the Firm plan, for editors and above.");
  const { snapshot, draft } = await draftSnapshot(tx, draftId);
  let reportId = await draftReportId(tx, draftId);
  if (!reportId) {
    const made = await tx.client.query<{ id: string }>(
      `insert into app.reports (workspace_id, client_id, name, kind, params, format, shared_with_client, created_by)
       values ($1, $2, $3, 'amendment_draft', $4, 'docx', false, $5) returning id`,
      [
        tx.ws.id,
        draft.clientId,
        `${draft.identifier} amendment ${draft.title}`.slice(0, 200),
        JSON.stringify({ draft_id: draftId, timezone: "America/Los_Angeles" }),
        tx.ws.userId,
      ],
    );
    reportId = made.rows[0]!.id;
  }
  const runId = await queueRun(tx, reportId, snapshot);
  await tx.audit({ action: "draft.export", targetType: "amendment_draft", targetId: draftId, after: { runId } });
  return runId;
}

/** The Word exports of one draft, newest first. */
export async function draftExports(tx: WorkspaceTx, draftId: string, limit = 5): Promise<RunRow[]> {
  if (!UUID.test(draftId)) return [];
  const id = await draftReportId(tx, draftId);
  return id ? listRuns(tx, id, limit) : [];
}
