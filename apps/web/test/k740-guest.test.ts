// K-740: a client guest is never offered a draft or report proposal, and a card cannot reach
// another workspace. A tampered card fails at Confirm with the action's own error and writes
// nothing in app.amendment_drafts, app.reports, app.report_runs, app.audit_log, or ingest.jobs.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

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
const { toolDefsFor } = await import("@/lib/assistant/tools");

const t = tag();
let core: Core;
let owner: { id: string };
let other: { id: string };
let slug: string;
let otherSlug: string;
let workspaceId: string;
let otherWorkspaceId: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  other = await makeUser(t, "Olive");
  session.userId = owner.id;
  slug = `guest-a-${t}`;
  otherSlug = `guest-b-${t}`;
  workspaceId = await makeWorkspace(owner.id, slug, "Owner workspace");
  otherWorkspaceId = await makeWorkspace(other.id, otherSlug, "Other workspace");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = any($1::uuid[])", [[workspaceId, otherWorkspaceId]]);
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `delete from ingest.jobs where kind = 'render_report' and dedupe_key in
         (select 'render_report:' || id from app.report_runs where workspace_id in ($1, $2))`,
      [workspaceId, otherWorkspaceId],
    );
  } finally {
    await c.end();
  }
  await cleanup(t);
});

async function counts(): Promise<Record<string, number>> {
  const c = await admin();
  try {
    const out: Record<string, number> = {};
    for (const table of ["amendment_drafts", "reports", "report_runs", "audit_log"]) {
      const r = await c.query<{ n: number }>(`select count(*)::int as n from app.${table} where workspace_id = any($1::uuid[])`, [
        [workspaceId, otherWorkspaceId],
      ]);
      out[table] = r.rows[0]!.n;
    }
    const jobs = await c.query<{ n: number }>(
      `select count(*)::int as n from ingest.jobs j
        where exists (select 1 from app.report_runs r where r.workspace_id = any($1::uuid[]) and r.job_id = j.id)`,
      [[workspaceId, otherWorkspaceId]],
    );
    out.jobs = jobs.rows[0]!.n;
    return out;
  } finally {
    await c.end();
  }
}

describe("a client guest", () => {
  it("is never offered a proposal tool", () => {
    const names = toolDefsFor("firm", false, true, true).map((tool) => tool.name);
    for (const tool of ["propose_draft", "propose_report", "propose_add_to_list", "propose_note"]) {
      expect(names).not.toContain(tool);
    }
  });
});

describe("a card naming another workspace", () => {
  it("refuses a draft in a workspace the reader does not belong to", async () => {
    const before = await counts();
    const result = await runProposalItem({
      kind: "draft",
      label: "Start HB 1 draft: Cross-workspace draft",
      args: { slug: otherSlug, billId: core.bills[0]!.id, versionId: core.versionId, title: "Cross-workspace draft", clientId: null },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/gone or you do not have access/);
    expect(await counts()).toEqual(before);
  });

  it("refuses a report in a workspace the reader does not belong to", async () => {
    const before = await counts();
    const result = await runProposalItem({
      kind: "report",
      label: "Queue the Weekly report",
      args: { slug: otherSlug, form: { name: "Cross-workspace report", kind: "bill_status", format: "pdf" } },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/gone or you do not have access/);
    expect(await counts()).toEqual(before);
  });

  it("refuses another workspace's report id and writes nothing", async () => {
    const c = await admin();
    let otherReport = "";
    try {
      const row = await c.query<{ id: string }>(
        `insert into app.reports (workspace_id, name, kind, params, format, created_by)
         values ($1, $2, 'bill_status', '{"timezone":"America/Los_Angeles"}', 'pdf', $3) returning id`,
        [otherWorkspaceId, `Other report ${t}`, other.id],
      );
      otherReport = row.rows[0]!.id;
    } finally {
      await c.end();
    }
    const before = await counts();
    const result = await runProposalItem({
      kind: "report",
      label: "Queue the Weekly report",
      args: { slug, reportId: otherReport },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/That report is gone or you do not have access/);
    expect(await counts()).toEqual(before);
  });

  it("refuses another workspace's client on a report and writes nothing", async () => {
    const c = await admin();
    let otherClient = "";
    try {
      const row = await c.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [
        otherWorkspaceId,
        `Other client ${t}`,
      ]);
      otherClient = row.rows[0]!.id;
    } finally {
      await c.end();
    }
    const before = await counts();
    const result = await runProposalItem({
      kind: "report",
      label: "Queue the Weekly report",
      args: {
        slug,
        form: { name: "Bad client report", kind: "bill_status", format: "pdf", clientId: otherClient },
      },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/Pick a client/);
    expect(await counts()).toEqual(before);
  });

  it("refuses a version from another bill on a draft and writes nothing", async () => {
    const before = await counts();
    const result = await runProposalItem({
      kind: "draft",
      label: "Start HB 2 draft: Wrong version draft",
      args: {
        slug,
        billId: core.bills[1]!.id,
        versionId: core.versionId,
        title: "Wrong version draft",
        clientId: null,
      },
    });
    expect(result.ok).toBe(false);
    expect(result.message).toMatch(/Pick the version to amend/);
    expect(await counts()).toEqual(before);
  });
});
