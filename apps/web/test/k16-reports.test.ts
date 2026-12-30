// K-16 through the web app's own code (docs/decisions/0021):
// - a report file is served only to members who may read it (and a guest only for their client);
// - queueing writes a render_report job and a run, and nothing else (the worker renders);
// - row-level security on report_runs inserts;
// - the draft Word export: the web app snapshots the amendment lines onto the run, the report
//   worker (run here as kestrel_ingest, in Python) renders it, and the download is a valid DOCX;
// - Slack connections are stored encrypted and only owners and admins manage them.
// No test calls Slack or R2: files go to a temporary directory.
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { inflateRawSync } from "node:zlib";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { createDraft, saveSection } from "@/lib/data/drafts";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { createReport, draftExports, exportDraft, queueRun, ReportError, runFile } from "@/lib/data/reports";
import { connectSlack, createSlackRule, disableSlack, isWebhookUrl, SlackError, slackConnections } from "@/lib/data/slack";
import { localStore, setReportStore, validKey } from "@/lib/reports/store";
import { serveRunFile } from "@/lib/reports/serve";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k16-${t}`;
const otherSlug = `k16o-${t}`;
const dir = mkdtempSync(path.join(tmpdir(), "kestrel-k16-"));
const REPO = path.resolve(__dirname, "../../..");
const DB = process.env.KESTREL_DB_NAME ?? "kestrel";
const SLACK_KEY = `test-key-${t}`;

let core: Core;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest1: { id: string };
let guest2: { id: string };
let outsider: { id: string };
let wsId: string;
let otherWsId: string;
let c1: string;
let c2: string;
let shared1: string;
let internal1: string;

async function setPlan(s: string, plan: string): Promise<void> {
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = $1 where slug = $2", [plan, s]);
  } finally {
    await c.end();
  }
}

/** Stand in for the report worker: mark a run done and write its file. */
async function finish(runId: string, workspaceId: string, body: string, fmt = "pdf"): Promise<string> {
  const key = `reports/${workspaceId}/${runId}.${fmt}`;
  mkdirSync(path.join(dir, "reports", workspaceId), { recursive: true });
  writeFileSync(path.join(dir, key), body);
  const c = await admin();
  try {
    await c.query("update app.report_runs set status = 'done', object_key = $2, finished_at = now() where id = $1", [
      runId,
      key,
    ]);
  } finally {
    await c.end();
  }
  return key;
}

async function bodyText(res: Response): Promise<string> {
  return Buffer.from(await res.arrayBuffer()).toString("utf8");
}

/** The entries of a ZIP file (enough of the format to check a DOCX). */
function unzip(buf: Buffer): Map<string, Buffer> {
  const out = new Map<string, Buffer>();
  // End of central directory: the last "PK\x05\x06".
  const eocd = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  if (eocd < 0) throw new Error("not a zip file");
  const count = buf.readUInt16LE(eocd + 10);
  let at = buf.readUInt32LE(eocd + 16);
  for (let i = 0; i < count; i++) {
    if (buf.readUInt32LE(at) !== 0x02014b50) throw new Error("bad central directory");
    const method = buf.readUInt16LE(at + 10);
    const size = buf.readUInt32LE(at + 20);
    const nameLen = buf.readUInt16LE(at + 28);
    const extraLen = buf.readUInt16LE(at + 30);
    const commentLen = buf.readUInt16LE(at + 32);
    const local = buf.readUInt32LE(at + 42);
    const name = buf.subarray(at + 46, at + 46 + nameLen).toString("utf8");
    const dataAt = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
    const data = buf.subarray(dataAt, dataAt + size);
    out.set(name, method === 8 ? inflateRawSync(data) : Buffer.from(data));
    at += 46 + nameLen + extraLen + commentLen;
  }
  return out;
}

beforeAll(async () => {
  process.env.SLACK_WEBHOOK_KEY = SLACK_KEY;
  setReportStore(localStore(dir));
  core = await makeCore(t);
  owner = await makeUser(t, "Opal");
  editor = await makeUser(t, "Eddie");
  viewer = await makeUser(t, "Vic");
  guest1 = await makeUser(t, "Gina");
  guest2 = await makeUser(t, "Gabe");
  outsider = await makeUser(t, "Ozzie");
  wsId = await makeWorkspace(owner.id, slug, "Report firm");
  otherWsId = await makeWorkspace(outsider.id, otherSlug, "Other firm");
  await setPlan(slug, "firm");
  await setPlan(otherSlug, "firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    const l1 = await createList(tx, "Tenants bills", c1);
    await addBills(tx, l1, core.jurisdictionId, "HB 1");
    shared1 = await createReport(tx, {
      name: "Tenants weekly",
      kind: "bill_status",
      format: "pdf",
      schedule: "",
      clientId: c1,
      shared: true,
      watchlists: [],
      positions: [],
    });
    internal1 = await createReport(tx, {
      name: "Tenants internal",
      kind: "bill_status",
      format: "csv",
      schedule: "0 7 * * 1",
      clientId: c1,
      shared: false,
      watchlists: [],
      positions: [],
    });
  });
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  await addMember(guest1.id, wsId, "guest", c1);
  await addMember(guest2.id, wsId, "guest", c2);
});

afterAll(async () => {
  setReportStore(undefined);
  rmSync(dir, { recursive: true, force: true });
  const c = await admin();
  try {
    await c.query(
      `delete from ingest.jobs where kind = 'render_report' and dedupe_key in
         (select 'render_report:' || id from app.report_runs where workspace_id in ($1, $2))`,
      [wsId, otherWsId],
    );
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("report runs", () => {
  it("queues a job and a run, and renders nothing in the request", async () => {
    const runId = await inWorkspace(editor.id, slug, (tx) => queueRun(tx, shared1));
    const c = await admin();
    try {
      const run = await c.query("select status, object_key, requested_by, job_id from app.report_runs where id = $1", [runId]);
      expect(run.rows[0]).toMatchObject({ status: "queued", object_key: null, requested_by: editor.id });
      const job = await c.query("select kind, payload, dedupe_key, status from ingest.jobs where id = $1", [
        run.rows[0].job_id,
      ]);
      expect(job.rows[0]).toMatchObject({
        kind: "render_report",
        payload: { run_id: runId },
        dedupe_key: `render_report:${runId}`,
      });
    } finally {
      await c.end();
    }
  });

  it("refuses viewers, a free plan's schedule, and a bad schedule", async () => {
    await expect(inWorkspace(viewer.id, slug, (tx) => queueRun(tx, shared1))).rejects.toThrow(ReportError);
    await expect(
      inWorkspace(owner.id, slug, (tx) =>
        createReport(tx, {
          name: "x",
          kind: "bill_status",
          format: "pdf",
          schedule: "every monday",
          clientId: "",
          shared: false,
          watchlists: [],
          positions: [],
        }),
      ),
    ).rejects.toThrow(/schedule/);
    await setPlan(otherSlug, "advocate");
    await expect(
      inWorkspace(outsider.id, otherSlug, async (tx) => {
        return createReport(tx, {
          name: "x",
          kind: "bill_status",
          format: "pdf",
          schedule: "0 7 * * 1",
          clientId: "",
          shared: false,
          watchlists: [],
          positions: [],
        });
      }),
    ).rejects.toThrow(/Team and Firm/);
    await setPlan(otherSlug, "firm");
  });

  it("enforces row-level security on report_runs inserts and keeps status the worker's", async () => {
    // A viewer writing SQL directly, and an editor naming someone else as the requester.
    const insert = (who: string, requester: string) =>
      asUser(who, async (_db, client) => {
        await client.query(
          "insert into app.report_runs (workspace_id, report_id, requested_by) values ($1, $2, $3)",
          [wsId, shared1, requester],
        );
      });
    await expect(insert(viewer.id, viewer.id)).rejects.toThrow(/row-level security/);
    await expect(insert(editor.id, owner.id)).rejects.toThrow(/row-level security/);
    await expect(insert(outsider.id, outsider.id)).rejects.toThrow(/row-level security/);
    // The web role cannot mark a run done or point it at a file.
    await expect(
      asUser(owner.id, async (_db, client) => {
        await client.query("update app.report_runs set status = 'done' where workspace_id = $1", [wsId]);
      }),
    ).rejects.toThrow(/permission denied/);
  });
});

describe("report files", () => {
  let sharedRun: string;
  let internalRun: string;

  beforeAll(async () => {
    sharedRun = await inWorkspace(owner.id, slug, (tx) => queueRun(tx, shared1, { note: "shared" }));
    internalRun = await inWorkspace(owner.id, slug, (tx) => queueRun(tx, internal1));
    await finish(sharedRun, wsId, "%PDF-1.4 shared report");
    await finish(internalRun, wsId, "Bill,Title\r\n", "csv");
  });

  it("serves the file to members", async () => {
    for (const who of [owner, editor, viewer]) {
      const res = await serveRunFile(who.id, slug, sharedRun);
      expect(res.status).toBe(200);
      expect(res.headers.get("content-type")).toBe("application/pdf");
      expect(res.headers.get("content-disposition")).toMatch(/^attachment; filename="Tenants-weekly-\d{4}-\d{2}-\d{2}\.pdf"$/);
      expect(res.headers.get("cache-control")).toBe("private, no-store");
      expect(await bodyText(res)).toBe("%PDF-1.4 shared report");
    }
  });

  it("serves a client's guest only the reports shared with that client", async () => {
    expect((await serveRunFile(guest1.id, slug, sharedRun)).status).toBe(200);
    expect((await serveRunFile(guest1.id, slug, internalRun)).status).toBe(404);
    expect((await serveRunFile(guest2.id, slug, sharedRun)).status).toBe(404);
  });

  it("gives outsiders the same 404 as a missing run", async () => {
    expect((await serveRunFile(outsider.id, slug, sharedRun)).status).toBe(404);
    // Through their own workspace, naming this workspace's run.
    expect((await serveRunFile(outsider.id, otherSlug, sharedRun)).status).toBe(404);
    expect((await serveRunFile(owner.id, slug, "00000000-0000-0000-0000-000000000000")).status).toBe(404);
    expect((await serveRunFile(owner.id, slug, "../../etc/passwd")).status).toBe(404);
  });

  it("never serves a key outside the workspace's prefix", async () => {
    const other = await inWorkspace(outsider.id, otherSlug, (tx) =>
      createReport(tx, {
        name: "Other",
        kind: "bill_status",
        format: "pdf",
        schedule: "",
        clientId: "",
        shared: false,
        watchlists: [],
        positions: [],
      }),
    );
    const otherRun = await inWorkspace(outsider.id, otherSlug, (tx) => queueRun(tx, other));
    const otherKey = await finish(otherRun, otherWsId, "%PDF-1.4 other firm");
    // A run in this workspace whose key points at the other workspace's file.
    const c = await admin();
    try {
      await c.query("update app.report_runs set object_key = $2 where id = $1", [internalRun, otherKey]);
    } finally {
      await c.end();
    }
    expect((await serveRunFile(owner.id, slug, internalRun)).status).toBe(404);
    expect(await inWorkspace(owner.id, slug, (tx) => runFile(tx, internalRun))).toBeNull();
    expect(validKey(otherKey)).toBe(true);
    expect(validKey("reports/../x.pdf")).toBe(false);
  });

  it("keeps a run's file hidden until the worker finishes it", async () => {
    const queued = await inWorkspace(owner.id, slug, (tx) => queueRun(tx, shared1, { again: true }));
    expect((await serveRunFile(owner.id, slug, queued)).status).toBe(404);
  });

  // K-466 (decision 0519): a PDF opens in the browser; every other format still downloads.
  it("serves a PDF inline for viewing, framed only by Kestrel's own pages", async () => {
    for (const who of [owner, editor, viewer, guest1]) {
      const res = await serveRunFile(who.id, slug, sharedRun, { inline: true });
      expect(res.status).toBe(200);
      expect(res.headers.get("content-type")).toBe("application/pdf");
      expect(res.headers.get("content-disposition")).toMatch(/^inline; filename="Tenants-weekly-\d{4}-\d{2}-\d{2}\.pdf"$/);
      expect(res.headers.get("cache-control")).toBe("private, no-store");
      expect(res.headers.get("x-frame-options")).toBe("SAMEORIGIN");
      expect(res.headers.get("content-security-policy")).toBe("frame-ancestors 'self'");
      expect(await bodyText(res)).toBe("%PDF-1.4 shared report");
    }
  });

  it("keeps the guest boundary and the outsider's 404 when viewing", async () => {
    expect((await serveRunFile(guest1.id, slug, internalRun, { inline: true })).status).toBe(404);
    expect((await serveRunFile(guest2.id, slug, sharedRun, { inline: true })).status).toBe(404);
    expect((await serveRunFile(outsider.id, slug, sharedRun, { inline: true })).status).toBe(404);
    expect((await serveRunFile(outsider.id, otherSlug, sharedRun, { inline: true })).status).toBe(404);
  });

  it("never serves a file that is not a PDF inline", async () => {
    // A fresh run of the CSV report (the prefix test above repointed internalRun's key).
    const csvRun = await inWorkspace(owner.id, slug, (tx) => queueRun(tx, internal1, { again: "csv" }));
    await finish(csvRun, wsId, "Bill,Title\r\n", "csv");
    const res = await serveRunFile(owner.id, slug, csvRun, { inline: true });
    expect(res.status).toBe(200);
    expect(res.headers.get("content-disposition")).toMatch(/^attachment; /);
  });

  it("names the report and the time its file was made", async () => {
    const file = await inWorkspace(owner.id, slug, (tx) => runFile(tx, sharedRun));
    expect(file?.name).toBe("Tenants weekly");
    expect(file?.format).toBe("pdf");
    expect(file?.at).toBeInstanceOf(Date);
    expect(await inWorkspace(guest2.id, slug, (tx) => runFile(tx, sharedRun)).catch(() => null)).toBeNull();
  });
});

describe("draft Word export", () => {
  let draftId: string;
  let sectionId: string;

  beforeAll(async () => {
    const c = await admin();
    try {
      const s = await c.query<{ id: string }>(
        `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
         values ($1, 0, 'Sec. 1.', 'A landlord must give 60 days notice of a rent increase.', 0, 56) returning id`,
        [core.versionId],
      );
      sectionId = s.rows[0]!.id;
      await c.query(
        `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
         values ($1, '{2}', '{7}', '{0}', '{56}')`,
        [core.versionId],
      );
    } finally {
      await c.end();
    }
    draftId = await inWorkspace(owner.id, slug, (tx) =>
      createDraft(tx, { versionId: core.versionId, title: "Notice period amendment", clientId: c1 }),
    );
    await inWorkspace(owner.id, slug, (tx) =>
      saveSection(
        tx,
        draftId,
        sectionId,
        "A landlord must give 90 days notice of a rent increase.",
        "A landlord must give 60 days notice of a rent increase.",
      ),
    );
  });

  it("is refused to viewers and outside the Firm plan", async () => {
    await expect(inWorkspace(viewer.id, slug, (tx) => exportDraft(tx, draftId))).rejects.toThrow(ReportError);
    await expect(inWorkspace(outsider.id, slug, (tx) => exportDraft(tx, draftId))).rejects.toThrow();
  });

  it("snapshots the amendment lines, and the worker's file is a valid DOCX", async () => {
    const runId = await inWorkspace(editor.id, slug, (tx) => exportDraft(tx, draftId));
    const c = await admin();
    let input: { kind: string; draft: { title: string }; lines: { page: number; line: number; text: string }[] };
    try {
      const r = await c.query("select input from app.report_runs where id = $1", [runId]);
      input = r.rows[0].input;
    } finally {
      await c.end();
    }
    expect(input.kind).toBe("amendment_draft");
    expect(input.draft.title).toBe("Notice period amendment");
    expect(input.lines.length).toBeGreaterThan(0);
    expect(input.lines[0]).toMatchObject({ page: 2, line: 7 });
    expect(input.lines[0]!.text).toMatch(/90/);

    // The report worker, as kestrel_ingest, renders exactly this run into the same directory.
    const script = [
      "import sys, pg8000.dbapi",
      "from pathlib import Path",
      "from kestrel_ingest.pipeline.raw_store import LocalRawStore",
      "from kestrel_ingest.reports.job import render_run",
      "conn = pg8000.dbapi.connect(host='localhost', database=sys.argv[1], user='kestrel_ingest', password='kestrel_ingest')",
      "print(render_run(conn, LocalRawStore(Path(sys.argv[2])), sys.argv[3]))",
    ].join("\n");
    execFileSync("uv", ["run", "--project", path.join(REPO, "services/ingest"), "python", "-c", script, DB, dir, runId], {
      stdio: "pipe",
      timeout: 120_000,
    });

    const exports = await inWorkspace(owner.id, slug, (tx) => draftExports(tx, draftId));
    expect(exports[0]).toMatchObject({ id: runId, status: "done", ready: true, format: "docx" });
    const res = await serveRunFile(owner.id, slug, runId);
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toMatch(/wordprocessingml\.document/);
    const parts = unzip(Buffer.from(await res.arrayBuffer()));
    for (const name of ["[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml"]) {
      expect(parts.has(name)).toBe(true);
    }
    const doc = parts.get("word/document.xml")!.toString("utf8");
    expect(doc).toContain("Notice period amendment");
    expect(doc).toContain("page 2");
    // The guest of the draft's client does not get the internal export.
    expect((await serveRunFile(guest1.id, slug, runId)).status).toBe(404);
  });
});

describe("Slack connections", () => {
  const url = `https://hooks.slack.com/services/T000/B000/${t}`;

  it("checks the webhook URL the way the dispatcher does", () => {
    expect(isWebhookUrl(url)).toBe(true);
    for (const bad of [
      "http://hooks.slack.com/services/x",
      "https://hooks.slack.com.evil.test/services/x",
      "https://hooks.slack.com:8443/services/x",
      "https://user:pw@hooks.slack.com/services/x",
      "https://hooks.slack.com/workflows/x",
      "not a url",
    ]) {
      expect(isWebhookUrl(bad)).toBe(false);
    }
  });

  it("stores the URL encrypted and lets only owners and admins manage it", async () => {
    await expect(inWorkspace(editor.id, slug, (tx) => connectSlack(tx, "leg", url))).rejects.toThrow(SlackError);
    await expect(inWorkspace(owner.id, slug, (tx) => connectSlack(tx, "leg", "https://example.test/x"))).rejects.toThrow(
      SlackError,
    );
    const id = await inWorkspace(owner.id, slug, (tx) => connectSlack(tx, "#leg-alerts", url));
    const c = await admin();
    try {
      const r = await c.query<{ raw: Buffer; plain: string; channel_name: string }>(
        "select webhook_url_encrypted as raw, pgp_sym_decrypt(webhook_url_encrypted, $2) as plain, channel_name from app.slack_connections where id = $1",
        [id, SLACK_KEY],
      );
      expect(r.rows[0]!.channel_name).toBe("leg-alerts");
      expect(r.rows[0]!.plain).toBe(url);
      expect(r.rows[0]!.raw.includes(Buffer.from("hooks.slack.com"))).toBe(false);
    } finally {
      await c.end();
    }
    expect(await inWorkspace(editor.id, slug, (tx) => slackConnections(tx))).toEqual([]);
    const direct = await asUser(editor.id, async (_db, client) =>
      (await client.query("select id from app.slack_connections")).rows,
    );
    expect(direct).toEqual([]);

    const rule = await inWorkspace(owner.id, slug, (tx) =>
      createSlackRule(tx, { connectionId: id, watchlists: [], clientId: c1, eventTypes: ["stage.changed", "bogus"] }),
    );
    const c2c = await admin();
    try {
      const r = await c2c.query("select channel, cadence, event_types, scope, slack_connection_id from app.alert_rules where id = $1", [
        rule,
      ]);
      expect(r.rows[0]).toMatchObject({
        channel: "slack",
        cadence: "instant",
        event_types: ["stage.changed"],
        scope: { client: [c1] },
        slack_connection_id: id,
      });
    } finally {
      await c2c.end();
    }
    // Another workspace's channel cannot be named in a rule.
    await expect(
      inWorkspace(outsider.id, otherSlug, (tx) =>
        createSlackRule(tx, { connectionId: id, watchlists: [], clientId: "", eventTypes: ["stage.changed"] }),
      ),
    ).rejects.toThrow(SlackError);
    await inWorkspace(owner.id, slug, (tx) => disableSlack(tx, id));
    const listed = await inWorkspace(owner.id, slug, (tx) => slackConnections(tx));
    expect(listed[0]!.disabledAt).not.toBeNull();
  });
});
