// K-729 Ask AI on workspace insights (decision 0709): the ws_insights facts builder, and its route
// boundary. The builder reads the dashboard's own precomputed rows through inWorkspace, so a guest's
// facts hold only their client's rows and a member's hold the workspace. Answers are workspace rows:
// a member reads them, another workspace's user gets nothing, a client guest reads only their own
// client's answer (never the workspace-wide one or another client's), and an Advocate workspace is
// refused before any read. Every count links to /w/<ws>/insights/bills.
import type { Client } from "pg";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { figureHref, type FigureQuery } from "@/lib/data/insights";
import { wsInsightsFacts } from "@/lib/ai/subjects/facts/ws_insights";
import type { FactsContext } from "@/lib/ai/subjects/facts";
import { SUBJECT_KINDS, tasksFor, type SubjectPreset, type SubjectRef } from "@/lib/ai/subjects/presets";
import { subjectForPreset, subjectOutputsUrl, type SubjectMount } from "@/lib/ai/subjects/panel";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";
import { fakeFetch } from "./ai-fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: generatePost } = await import("@/app/api/ai/generate/route");
const { GET: outputsGet } = await import("@/app/api/ai/outputs/route");

const t = tag();
const slug = `team-${t}`;
const otherSlug = `other-${t}`;
const advocateSlug = `adv-${t}`;
const NAME = "Team firm";
const COUNTED = "2027-02-20T18:40:00+00:00";

let core: Core;
let db: Client;
/** Ann owns the Team workspace, Ben another workspace, Gus client A's guest, Gia client B's. */
let ann: string;
let ben: string;
let gus: string;
let gia: string;
let wsId: string;
let otherWsId: string;
let advocateWsId: string;
let clientA: string;
let clientB: string;

const preset = (over: Record<string, string> = {}) => ({
  task: "ws_brief",
  audience: "public",
  length: "words_100",
  format: "paragraph",
  language: "en",
  ...over,
});

/** The facts builder run as the route runs it: inside inWorkspace(..., readOnly), through that tx. */
async function build(userId: string, id: string, ws: string, part: string | null = null) {
  const ref: SubjectRef = { kind: "ws_insights", id: part ? `${id}/${part}` : id, base: id, part };
  return inWorkspace(
    userId,
    ws,
    (tx) => {
      const workspace = {
        id: tx.ws.id,
        slug: tx.ws.slug,
        name: tx.ws.name,
        clientId: tx.ws.role === "guest" ? tx.ws.clientId : null,
        tx,
      } satisfies NonNullable<FactsContext["workspace"]>;
      return wsInsightsFacts(tx.client, ref.id, { ref, workspace });
    },
    { readOnly: true },
  );
}

function outputs(params: Record<string, string>, cookie: string | null = null) {
  return outputsGet(
    new Request(`http://localhost/api/ai/outputs?${new URLSearchParams(params)}`, { headers: cookie ? { cookie } : {} }),
  );
}

function post(body: Record<string, unknown>): Request {
  return new Request("http://localhost/api/ai/generate", {
    method: "POST",
    headers: { "content-type": "application/json", "x-ai-key": "sk-test-key-0001" },
    body: JSON.stringify(body),
  });
}

async function readAnswer(res: Response): Promise<Record<string, unknown> | null> {
  const raw = await res.text();
  if (!(res.headers.get("content-type") ?? "").startsWith("text/event-stream")) {
    const data = JSON.parse(raw) as { output?: Record<string, unknown> };
    return data.output ?? null;
  }
  for (const block of raw.split("\n\n")) {
    if (block.startsWith("event: done")) {
      return (JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? "{}") as { output: Record<string, unknown> }).output;
    }
  }
  return null;
}

beforeAll(async () => {
  core = await makeCore(t);
  ann = (await makeUser(t, "Ann")).id;
  ben = (await makeUser(t, "Ben")).id;
  gus = (await makeUser(t, "Gus")).id;
  gia = (await makeUser(t, "Gia")).id;
  wsId = await makeWorkspace(ann, slug, NAME);
  otherWsId = await makeWorkspace(ben, otherSlug, "Other firm");
  advocateWsId = await makeWorkspace(ann, advocateSlug, "Advocate firm");
  db = await admin();
  await db.query("update app.workspaces set plan = 'team' where id = any($1::uuid[])", [[wsId, otherWsId]]);
  await db.query("update app.workspaces set plan = 'advocate' where id = $1", [advocateWsId]);

  const [b1, b2, b3] = core.bills.map((b) => b.id);
  await inWorkspace(ann, slug, async (tx) => {
    clientA = await addClient(tx, "Tenants Union");
    clientB = await addClient(tx, "Water District");
    // A guest sees only the bills on their client's lists, as the dashboard does (decision 0147).
    const listA = await createList(tx, "Tenants bills", clientA);
    const listB = await createList(tx, "Water bills", clientB);
    await addBills(tx, listA, core.jurisdictionId, "HB 1, HB 2");
    await addBills(tx, listB, core.jurisdictionId, "HB 3");
  });
  await addMember(gus, wsId, "guest", clientA);
  await addMember(gia, wsId, "guest", clientB);
  const src = JSON.stringify([{ adapter: "wa-wslws", as_of: "2027-02-20T18:30:00+00:00" }]);
  const pipeline = [
    [clientA, "passed_origin", "support", [b1, b2], [b1]],
    [clientB, "in_committee", "oppose", [b3], []],
  ] as const;
  for (const [client, stage, position, bills, moved] of pipeline) {
    await db.query(
      `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at,
                                    bill_ids, moved_bill_ids)
       values ($1, $2, $3, $4, $5, $6, $7, $8::uuid[], $9::uuid[])`,
      [wsId, client, stage, position, bills.length, moved.length, COUNTED, bills, moved],
    );
  }

  const panelsA: Record<string, unknown[]> = {
    pipeline: [],
    this_week: [
      {
        kind: "vote",
        at: "2027-02-21T18:00:00+00:00",
        day: "2027-02-21",
        tz: "America/Los_Angeles",
        abbr: "wa",
        legislature: "Washington",
        status: "scheduled",
        location: null,
        committee: "Ways and Means",
        bill_id: b1,
        identifier: "HB 1",
        title: "Concerning tenant protections",
        position: "support",
      },
    ],
    movers: [
      {
        bill_id: b1,
        identifier: "HB 1",
        title: "Concerning tenant protections",
        position: "support",
        value: 0.42,
        change: 0.03,
        as_of: "2027-02-20",
      },
    ],
    scoreboard: [{ position: "support", bill_ids: [b1, b2], moved_bill_ids: [b1] }],
    stale: [
      {
        bill_id: b2,
        identifier: "HB 2",
        title: "Concerning water rights",
        position: "support",
        stage: "in_committee",
        last_action_on: "2027-01-01",
        days: 50,
      },
    ],
    states: [{ abbr: "wa", name: "Washington", position: "support", bill_ids: [b1, b2], moved_bill_ids: [b1] }],
    attention: [{ key: "no_position", bill_ids: [b1] }],
    cutoffs: [
      {
        kind: "upcoming",
        id: "cut-a",
        cutoff_kind: "fiscal",
        chamber: null,
        chamber_name: null,
        on: "2027-02-25",
        label: "Fiscal cutoff",
        exempt_note: null,
        url: null,
        days_left: 5,
        abbr: "wa",
        legislature: "Washington",
        risk_bill_ids: [b1],
        threat_bill_ids: [],
        other_bill_ids: [],
      },
    ],
    districts: [{ layer: "upper", abbr: "wa", bill_ids: [b1, b2], members: 5, bbox: null, unlinked_casts: 0 }],
    votes: [],
    sponsors: [],
    team: [
      {
        kind: "member",
        user_id: ann,
        name: "Ann",
        role: "owner",
        position_bill_ids: [b1],
        note_bill_ids: [],
        contacts_by_bill: {},
        contacts_other: 0,
      },
      { kind: "unassigned", bill_ids: [b2] },
    ],
    allies: [{ org_id: randomUUID(), name: "Tenants Union", same_bill_ids: [b1], other_bill_ids: [], identifier_by_bill: {} }],
  };
  const panelsB: Record<string, unknown[]> = {
    ...panelsA,
    this_week: [],
    movers: [
      {
        bill_id: b3,
        identifier: "HB 3",
        title: "Concerning school levies",
        position: "oppose",
        value: 0.61,
        change: -0.04,
        as_of: "2027-02-20",
      },
    ],
    scoreboard: [{ position: "oppose", bill_ids: [b3], moved_bill_ids: [] }],
    stale: [],
    states: [{ abbr: "or", name: "Oregon", position: "oppose", bill_ids: [b3], moved_bill_ids: [] }],
    attention: [],
    cutoffs: [
      {
        kind: "upcoming",
        id: "cut-b",
        cutoff_kind: "fiscal",
        chamber: null,
        chamber_name: null,
        on: "2027-02-26",
        label: "Oregon cutoff",
        exempt_note: null,
        url: null,
        days_left: 6,
        abbr: "or",
        legislature: "Oregon",
        risk_bill_ids: [],
        threat_bill_ids: [b3],
        other_bill_ids: [],
      },
    ],
    districts: [],
    team: [],
    allies: [{ org_id: randomUUID(), name: "Water District", same_bill_ids: [], other_bill_ids: [b3], identifier_by_bill: {} }],
  };
  for (const [client, rows] of [
    [clientA, panelsA],
    [clientB, panelsB],
  ] as const) {
    for (const [panel, list] of Object.entries(rows)) {
      await db.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
        [wsId, client, panel, JSON.stringify(list), src, COUNTED],
      );
    }
  }

  // Two days of daily rows per client, so the trend has a day-over-day change.
  for (const [client, stage, position, first, second] of [
    [clientA, "passed_origin", "support", [b1], [b1, b2]],
    [clientB, "in_committee", "oppose", [], [b3]],
  ] as const) {
    for (const [day, bills] of [
      ["2027-02-19", first],
      ["2027-02-20", second],
    ] as const) {
      await db.query(
        `insert into app.ws_pipeline_daily (workspace_id, client_id, day, stage, position, bill_count, bill_ids, computed_at)
         values ($1, $2, $3, $4, $5, $6, $7::uuid[], $8)`,
        [wsId, client, day, stage, position, bills.length, bills, COUNTED],
      );
    }
  }
});

afterAll(async () => {
  await db.query("delete from app.ai_outputs where workspace_id = any($1::uuid[])", [[wsId, otherWsId, advocateWsId]]);
  await db.end();
  await cleanup(t);
});

beforeEach(() => {
  session.userId = ann;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the dashboard's panel mount", () => {
  it("puts a part task on the mount's part and keeps the base id for the whole-subject tasks", () => {
    const mount: SubjectMount = { kind: "ws_insights", id: "ws-id", asOf: null, ws: slug, part: "pipeline" };
    const base: SubjectPreset = {
      task: "ws_brief",
      audience: "public",
      length: "words_100",
      format: "paragraph",
      language: "en",
    };
    expect(subjectForPreset(mount, base).id).toBe("ws-id");
    expect(subjectForPreset(mount, { ...base, task: "ws_moved" }).id).toBe("ws-id");
    const panel = subjectForPreset(mount, { ...base, task: "ws_panel" });
    expect(panel.id).toBe("ws-id/pipeline");
    expect(new URL(subjectOutputsUrl(panel, { ...base, task: "ws_panel" }), "http://x").searchParams.get("subject")).toBe(
      "ws_insights:ws-id/pipeline",
    );
  });

  it("keeps every task on the same mount object when the mount names no part (K-728)", () => {
    // A whole-subject task strips an id's part, so a future mount whose id carries one (K-728's
    // dashboard or district-map mounts) would silently point at the base id. These part-free
    // mounts pin today's cache keys: every task returns the object it was given.
    for (const kind of SUBJECT_KINDS) {
      const mount: SubjectMount = { kind, id: `${kind}-id`, asOf: null };
      for (const task of tasksFor(kind)) {
        expect(subjectForPreset(mount, { ...preset(), task } as SubjectPreset)).toBe(mount);
      }
    }
  });

  it("sits in the page's paid branch and reads nothing on the server for AI", () => {
    const page = readFileSync("app/w/[ws]/insights/page.tsx", "utf8");
    expect(page.match(/<AskAiSection/g)).toHaveLength(1);
    expect(page).toContain('part: "pipeline"');
    expect(page).toContain('className="section panel"');
    // The panel is in the paid branch, after the branch that returns the plan note.
    const paid = page.indexOf("if (!data.paid)");
    expect(paid).toBeGreaterThan(-1);
    expect(page.indexOf("<AskAiSection")).toBeGreaterThan(paid);
    // The AI facts are built on every generate request (hit or miss) and the on-device input
    // route, never on page render; the page does not import the builder or read the precomputed
    // tables for it (rule 25).
    expect(page).not.toContain("wsInsightsFacts");
    expect(page).not.toContain("factsBuilder");
    expect(page).not.toMatch(/ws_pipeline_daily|ws_district_figures/);
  });
});

describe("the ws_insights facts builder", () => {
  it("reads the workspace's dashboard for a member, with every count linked to its bills", async () => {
    const built = (await build(ann, wsId, slug))!;
    expect(built.label).toBe(`${NAME} dashboard`);
    expect(built.asOf).toBe(new Date(COUNTED).toISOString());
    expect(built.text).toContain("Tracked bills: 3");
    expect(built.text).toContain("Washington: 2 tracked bills");
    expect(built.text).toContain("Oregon: 1 tracked bills");
    expect(built.text).toContain("Moved forward this week: 1");
    // The seeded cutoff, attention count, and mission-critical trend day are all present.
    expect(built.text).toContain("Cutoff Fiscal cutoff");
    expect(built.text).toContain("Bills with no position: 1");
    expect(built.text).toContain("All positions, tracked bills on Feb 20, 2027: 3");
    const links = built.facts.map((f) => f.href).filter((h): h is string => Boolean(h));
    expect(links).toContain(figureHref(slug, { panel: "pipeline" }));
    expect(links).toContain(figureHref(slug, { panel: "state", state: "wa" }));
    expect(links).toContain(figureHref(slug, { panel: "attention", key: "no_position" }));
    expect(links).toContain(figureHref(slug, { panel: "cutoffs", cutoff: "cut-a", side: "risk" }));
  });

  it("writes the same facts when the job rewrites the same rows in another order", async () => {
    const first = (await build(ann, wsId, slug))!;
    type Pipe = {
      client_id: string | null;
      stage: string;
      position: string;
      bill_count: number;
      moved_this_week: number;
      refreshed_at: Date;
      bill_ids: string[];
      moved_bill_ids: string[];
    };
    const pipeline = await db.query<Pipe>(
      `select client_id, stage, position, bill_count, moved_this_week, refreshed_at, bill_ids, moved_bill_ids
       from app.ws_pipeline where workspace_id = $1`,
      [wsId],
    );
    await db.query("delete from app.ws_pipeline where workspace_id = $1", [wsId]);
    for (const r of [...pipeline.rows].reverse()) {
      await db.query(
        `insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week,
                                      refreshed_at, bill_ids, moved_bill_ids)
         values ($1, $2, $3, $4, $5, $6, $7, $8::uuid[], $9::uuid[])`,
        [wsId, r.client_id, r.stage, r.position, r.bill_count, r.moved_this_week, r.refreshed_at, r.bill_ids, r.moved_bill_ids],
      );
    }
    type Panel = { client_id: string | null; panel: string; rows: unknown; sources: unknown; computed_at: Date };
    const panels = await db.query<Panel>(
      "select client_id, panel, rows, sources, computed_at from app.ws_panels where workspace_id = $1",
      [wsId],
    );
    await db.query("delete from app.ws_panels where workspace_id = $1", [wsId]);
    for (const r of [...panels.rows].reverse()) {
      await db.query(
        `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
         values ($1, $2, $3, $4::jsonb, $5::jsonb, $6)`,
        [wsId, r.client_id, r.panel, JSON.stringify(r.rows), JSON.stringify(r.sources), r.computed_at],
      );
    }
    const again = (await build(ann, wsId, slug))!;
    expect(again.text).toBe(first.text);
  });

  it("gives a client guest only their client's rows, and carries the client into the links", async () => {
    const built = (await build(gus, wsId, slug))!;
    expect(built.text).toContain("Washington: 2 tracked bills");
    // The trend's null client is overridden by scope(), so the guest sees client A's two bills.
    expect(built.text).toContain("All positions, tracked bills on Feb 20, 2027: 2");
    expect(built.text).not.toContain("Oregon");
    expect(built.text).not.toContain("Oregon cutoff");
    expect(built.text).not.toContain("Water District");
    const q: FigureQuery = { panel: "state", state: "wa", client: clientA };
    expect(built.facts.map((f) => f.href)).toContain(figureHref(slug, q));
    // The workspace-wide answer is not what the guest's own facts are.
    const wide = (await build(ann, wsId, slug))!;
    expect(wide.text).not.toBe(built.text);
  });

  it("explains one panel from that panel's rows only", async () => {
    const built = (await build(ann, wsId, slug, "pipeline"))!;
    expect(built.label).toBe(`${NAME}, Pipeline`);
    expect(built.text).toContain("Panel: Pipeline");
    expect(built.text).toContain("Passed origin chamber, Support: 2 bills");
    expect(built.text).not.toContain("Cutoff Fiscal cutoff");
    expect(built.facts.map((f) => f.href)).toContain(
      figureHref(slug, { panel: "pipeline", stage: "passed_origin", position: "support" }),
    );
    const districts = (await build(ann, wsId, slug, "districts"))!;
    expect(districts.text).toContain("State senate district map: 2 tracked bills across 5 districts");
  });
});

describe("a workspace subject through the routes", () => {
  const ask = (over: Record<string, string> = {}) => ({ subject: `ws_insights:${wsId}`, ws: slug, ...preset(over) });

  it("is written for a member, shared with the workspace, and never cacheable", async () => {
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    session.userId = ann;
    const done = (await readAnswer(await generatePost(post({ ...ask(), provider: "anthropic" }))))!;
    expect(done).toMatchObject({ subjectKind: "ws_insights", subjectId: wsId, visibility: "workspace", clientScoped: false });
    expect(done).not.toHaveProperty("workspaceId");
    const row = await db.query("select workspace_id, client_id from app.ai_outputs where id = $1", [done.id]);
    expect(row.rows).toEqual([{ workspace_id: wsId, client_id: null }]);
    const res = await outputs(ask(), "sb-test-auth-token=1");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(((await res.json()) as { outputs: { id: string }[] }).outputs.map((o) => o.id)).toEqual([done.id]);
  });

  it("gives another user nothing, and a guest neither the workspace brief nor the other client's", async () => {
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    session.userId = ben;
    expect((await outputs(ask(), "sb-test-auth-token=1")).status).toBe(404);

    session.userId = gus;
    expect(((await (await outputs(ask(), "sb-test-auth-token=1")).json()) as { outputs: unknown[] }).outputs).toEqual([]);
    const own = (await readAnswer(await generatePost(post({ ...ask(), provider: "anthropic" }))))!;
    expect(own).toMatchObject({ visibility: "workspace", clientScoped: true });
    expect((await db.query("select client_id from app.ai_outputs where id = $1", [own.id])).rows).toEqual([{ client_id: clientA }]);

    session.userId = gia;
    expect(((await (await outputs(ask(), "sb-test-auth-token=1")).json()) as { outputs: unknown[] }).outputs).toEqual([]);
    const other = (await readAnswer(await generatePost(post({ ...ask(), provider: "anthropic" }))))!;
    expect(other.id).not.toBe(own.id);
    expect((await db.query("select client_id from app.ai_outputs where id = $1", [other.id])).rows).toEqual([{ client_id: clientB }]);
  });

  it("refuses an Advocate workspace from generate, before any read", async () => {
    session.userId = ann;
    const res = await generatePost(post({ subject: `ws_insights:${advocateWsId}`, ws: advocateSlug, ...preset(), provider: "anthropic" }));
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ error: "plan_required" });
  });

  it("gives 404 when a member asks for another workspace's subject in their own", async () => {
    session.userId = ann;
    const res = await generatePost(post({ ...ask(), subject: `ws_insights:${otherWsId}`, provider: "anthropic" }));
    expect(res.status).toBe(404);
    expect(await res.json()).toEqual({ error: "not_found" });
  });

  it("does not leak one user's answers to the next on one pooled connection", async () => {
    // Seed rows of this test's own, so the result does not depend on what earlier tests generated.
    const prefix = `${t}dead`;
    for (const [i, client] of ([null, clientA, clientB] as const).entries()) {
      await db.query(
        `insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format,
           language, preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars,
           status, claimed_at, visibility, workspace_id, client_id, body)
         values ($1, 'ws_insights', $2, repeat('f', 64), 'ws_brief', 'public', 'words_100', 'paragraph', 'en',
                 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10, 'done', now(), 'workspace', $3, $4, $5)`,
        [`${prefix}${i}`.padEnd(64, "f"), wsId, wsId, client, `pooled answer ${i}`],
      );
    }
    const shared = await webClient();
    try {
      const see = (userId: string | null) =>
        asUser(
          userId,
          async (_db, c) =>
            (
              await c.query<{ client_id: string | null }>(
                `select client_id from app.ai_outputs
                 where visibility = 'workspace' and cache_key like $1
                 order by client_id nulls first`,
                [`${prefix}%`],
              )
            ).rows.map((r) => r.client_id),
          { client: shared, readOnly: true },
        );
      expect(await see(ben)).toEqual([]);
      expect(await see(gus)).toEqual([clientA]);
      expect(await see(gia)).toEqual([clientB]);
      expect(await see(ann)).toEqual(expect.arrayContaining([null, clientA, clientB]));
    } finally {
      await shared.end();
    }
  });
});
