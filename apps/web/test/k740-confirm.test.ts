// K-740: Confirm on a draft card writes exactly what the bill page's New draft button writes, and
// Confirm on a report card queues exactly the job the Reports page's Save report and Run now
// buttons queue. Both go through the existing server actions, so the same rows and audit entries
// appear, and the draft result yields its page.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import { IN_PLACE } from "@/lib/inPlace";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  requireUserId: async () => session.userId,
  currentUserId: async () => session.userId,
}));
vi.mock("next/cache", () => ({ revalidatePath: () => undefined, revalidateTag: () => undefined }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
}));
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "localhost:3000" }) }));

const { runProposalItem } = await import("@/lib/assistant/client/proposalActions");
const { createDraftAction } = await import("@/lib/actions/drafts");
const { createReportAction, runReportAction } = await import("@/lib/actions/reports");

const t = tag();
let core: Core;
let owner: { id: string };
let slug: string;
let workspaceId: string;
let clientId: string;

async function makeDraftable(versionId: string): Promise<void> {
  const c = await admin();
  try {
    const body = "The legislature finds that tenant protections are needed.";
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', $2, 0, $3)`,
      [versionId, body, body.length],
    );
    await c.query(
      `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
       values ($1, '{1}', '{1}', '{0}', array[$2::integer])`,
      [versionId, body.length],
    );
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  await makeDraftable(core.versionId);
  owner = await makeUser(t, "Owen");
  session.userId = owner.id;
  slug = `confirm-${t}`;
  workspaceId = await makeWorkspace(owner.id, slug, "Confirm test");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [workspaceId]);
    const row = await c.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [
      workspaceId,
      `Acme ${t}`,
    ]);
    clientId = row.rows[0]!.id;
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `delete from ingest.jobs where kind = 'render_report' and dedupe_key in
         (select 'render_report:' || id from app.report_runs where workspace_id = $1)`,
      [workspaceId],
    );
  } finally {
    await c.end();
  }
  await cleanup(t);
});

function draftForm(title: string): FormData {
  const form = new FormData();
  form.set("title", title);
  form.set("versionId", core.versionId);
  form.set("clientId", clientId);
  return form;
}

function reportForm(name: string): FormData {
  const form = new FormData();
  form.set("name", name);
  form.set("kind", "bill_status");
  form.set("format", "pdf");
  form.set("schedule", "");
  form.set("clientId", "");
  form.set("watchlist", "");
  form.set("position", "");
  return form;
}

function inPlace(): FormData {
  const form = new FormData();
  form.set(IN_PLACE, "1");
  return form;
}

describe("Confirm on a draft card", () => {
  it("writes the same draft row and audit entry as the New draft button, and yields its page", async () => {
    const result = await runProposalItem({
      kind: "draft",
      label: "Start HB 1 draft: Tenant protections",
      args: {
        slug,
        billId: core.bills[0]!.id,
        versionId: core.versionId,
        title: "Tenant protections",
        clientId,
      },
    });
    expect(result).toMatchObject({ ok: true, message: "Draft started" });
    expect(result.navigate).toMatch(new RegExp(`^/w/${slug}/drafts/[0-9a-f-]{36}$`));
    const id = result.navigate!.split("/").at(-1)!;

    const c = await admin();
    try {
      const card = await c.query(
        `select d.id, d.title, d.bill_version_id as "versionId", d.client_id as "clientId", d.author_id as "authorId",
                d.status, d.workspace_id as "workspaceId"
           from app.amendment_drafts d where d.id = $1`,
        [id],
      );
      expect(card.rows[0]).toMatchObject({
        id,
        title: "Tenant protections",
        versionId: core.versionId,
        clientId,
        authorId: owner.id,
        status: "drafting",
        workspaceId,
      });
      const audit = await c.query<{ action: string; target_type: string; target_id: string }>(
        "select action, target_type, target_id from app.audit_log where workspace_id = $1 and action = 'draft.created'",
        [workspaceId],
      );
      expect(audit.rows).toHaveLength(1);
      expect(audit.rows[0]).toMatchObject({ action: "draft.created", target_type: "amendment_draft", target_id: id });

      // The page's own button, through the same action with the same fields, writes the same shape.
      // The action redirects to the new draft, as it does for the button; the test reads that URL.
      let directId = "";
      try {
        await createDraftAction(slug, core.bills[0]!.id, undefined, draftForm("A second draft"));
      } catch (error) {
        const digest = String((error as { digest?: string }).digest ?? "");
        directId = digest.split(";")[2]?.split("/").at(-1) ?? "";
      }
      expect(directId).toMatch(/^[0-9a-f-]{36}$/);
      const button = await c.query(
        `select d.title, d.bill_version_id as "versionId", d.client_id as "clientId", d.author_id as "authorId",
                d.status, d.workspace_id as "workspaceId"
           from app.amendment_drafts d where d.id = $1`,
        [directId],
      );
      expect(button.rows[0]).toMatchObject({
        title: "A second draft",
        versionId: core.versionId,
        clientId,
        authorId: owner.id,
        status: "drafting",
        workspaceId,
      });
      const audits = await c.query<{ n: number }>(
        "select count(*)::int as n from app.audit_log where workspace_id = $1 and action = 'draft.created'",
        [workspaceId],
      );
      expect(audits.rows[0]!.n).toBe(2);
    } finally {
      await c.end();
    }
  });
});

describe("Confirm on a report card", () => {
  it("queues the same render job the Reports page's buttons queue", async () => {
    const result = await runProposalItem({
      kind: "report",
      label: "Queue the Weekly client update report",
      args: {
        slug,
        form: {
          name: "Weekly client update",
          kind: "bill_status",
          format: "pdf",
          schedule: "",
          clientId: "",
          shared: "",
          watchlist: [],
          position: [],
        },
      },
    });
    expect(result).toMatchObject({ ok: true, message: "Report queued. It will be ready on the Reports page in a minute or two." });

    const c = await admin();
    try {
      const reports = await c.query<{ id: string; name: string; kind: string; format: string; params: unknown }>(
        "select id, name, kind, format, params from app.reports where workspace_id = $1 and name = $2",
        [workspaceId, "Weekly client update"],
      );
      expect(reports.rows).toHaveLength(1);
      const report = reports.rows[0]!;
      expect(report).toMatchObject({ kind: "bill_status", format: "pdf" });

      const runs = await c.query<{ id: string; report_id: string; status: string; job_id: string; requested_by: string }>(
        "select id, report_id, status, job_id, requested_by from app.report_runs where workspace_id = $1 and report_id = $2",
        [workspaceId, report.id],
      );
      expect(runs.rows).toHaveLength(1);
      expect(runs.rows[0]).toMatchObject({ report_id: report.id, status: "queued", requested_by: owner.id });
      const run = runs.rows[0]!;

      const jobs = await c.query<{ kind: string; payload: { run_id: string }; dedupe_key: string; priority: number }>(
        "select kind, payload, dedupe_key, priority from ingest.jobs where id = $1",
        [run.job_id],
      );
      expect(jobs.rows[0]).toMatchObject({
        kind: "render_report",
        payload: { run_id: run.id },
        dedupe_key: `render_report:${run.id}`,
        priority: 3,
      });

      // The Reports page's own buttons: Save report, then Run now, in place.
      const created = await createReportAction(slug, reportForm("A second report"), { returnId: true });
      expect(created).toMatchObject({ ok: true });
      expect(created.id).toBeTruthy();
      const queued = await runReportAction(slug, created.id!, inPlace());
      expect(queued).toMatchObject({ ok: true, message: "Report queued. It will be ready below in a minute or two." });

      const directReport = await c.query<{ kind: string; format: string; params: unknown }>(
        "select kind, format, params from app.reports where workspace_id = $1 and id = $2",
        [workspaceId, created.id],
      );
      expect(directReport.rows[0]).toMatchObject({ kind: report.kind, format: report.format, params: report.params });

      const directRun = await c.query<{ id: string; job_id: string }>(
        "select id, job_id from app.report_runs where workspace_id = $1 and report_id = $2",
        [workspaceId, created.id],
      );
      expect(directRun.rows).toHaveLength(1);
      const directJob = await c.query<{ kind: string; payload: { run_id: string }; dedupe_key: string; priority: number }>(
        "select kind, payload, dedupe_key, priority from ingest.jobs where id = $1",
        [directRun.rows[0]!.job_id],
      );
      expect(directJob.rows[0]).toMatchObject({
        kind: jobs.rows[0]!.kind,
        payload: { run_id: directRun.rows[0]!.id },
        dedupe_key: `render_report:${directRun.rows[0]!.id}`,
        priority: jobs.rows[0]!.priority,
      });

      const audits = await c.query<{ n: number }>(
        "select count(*)::int as n from app.audit_log where workspace_id = $1 and action = 'report.create'",
        [workspaceId],
      );
      expect(audits.rows[0]!.n).toBe(2);
    } finally {
      await c.end();
    }
  });
});
