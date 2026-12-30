// K-725 routes for subjects beyond bill versions (decision 0702), against the local database, with
// every provider call answered by a recorded fixture (rule 14) and the facts builders stubbed (the
// real ones are K-726). A public subject: lookup and generate, one provider call for two identical
// asks, the shared daily limit, the key never logged or stored, and on-device answers never on the
// public route. A workspace subject: a session, a membership, and a Team or Firm plan; never cached;
// unreadable by a non-member and by another client's guest, through the routes, on one pooled
// connection, and in direct SQL across workspaces.
import type { Client } from "pg";
import { createHash, randomUUID } from "node:crypto";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import { setFactsBuilder, type FactsBuilder } from "@/lib/ai/subjects/facts";
import { SUBJECT_RULES } from "@/lib/ai/subjects/presets";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";
import { fakeFetch } from "./ai-fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: generatePost } = await import("@/app/api/ai/generate/route");
const { POST: privatePost } = await import("@/app/api/ai/private/route");
const { GET: usageGet } = await import("@/app/api/ai/usage/route");
const { GET: inputGet } = await import("@/app/api/ai/input/route");
const { GET: outputsGet } = await import("@/app/api/ai/outputs/route");

const t = tag();
let core: Core;
let db: Client;
/** Ann: a member of the Team workspace. Ben: a member of none. Gus: client A's guest. Gia: client B's guest. */
let ann: string;
let ben: string;
let gus: string;
let gia: string;
let cal: string;
let wsId: string;
let freeWsId: string;
let otherWsId: string;
let clientA: string;
let clientB: string;
const slug = `team-${t}`;
const freeSlug = `free-${t}`;
const otherSlug = `other-${t}`;

const PERSON = randomUUID();
const PERSON_FACTS = "- Primary sponsor of a bill that sets a $2,500 fee\n- Roll calls voted, 2027-28 session: 412";
const SENTINEL = `sk-SENTINEL-${t}-do-not-log`;
// Its own text: bill cache keys hash the text, so the K-700 test's text would share its answers.
const BILL_TEXT = "Sec. 1. A fee of $2,500 is due from each subject applicant.";
const before: Partial<Record<"person" | "ws_insights", FactsBuilder | null>> = {};

/** A person's facts: a fixed block, so the fixture answer's $2,500 is in it. */
const personFacts: FactsBuilder = async (_client, id, ctx) => {
  if (id !== PERSON || ctx.workspace) return null;
  return { label: "Rep. Ana Ruiz (D), District 15", text: PERSON_FACTS, facts: [{ kind: "sponsor", text: "Primary sponsor", href: "/bills/x" }], asOf: "2027-03-01T08:00:00.000Z" };
};

/** A workspace's facts, read inside its transaction: they name the client scope they were read in. */
const wsFacts: FactsBuilder = async (client, id, ctx) => {
  if (!ctx.workspace || ctx.ref.base !== ctx.workspace.id) return null;
  // A read inside the bound transaction: row-level security already limits a guest to their client.
  const { rows } = await client.query<{ n: number }>("select count(*)::int as n from app.clients where workspace_id = $1", [ctx.workspace.id]);
  return {
    label: `Workspace ${ctx.workspace.slug}${ctx.workspace.clientId ? `, client ${ctx.workspace.clientId}` : ""}`,
    text: `- Scope: ${ctx.workspace.clientId ?? "whole workspace"}\n- Clients visible: ${rows[0]!.n}\n- Bills that moved this week: 3; a fee of $2,500`,
    facts: [],
    asOf: "2027-03-02T08:00:00.000Z",
  };
};

const preset = (over: Record<string, string> = {}) => ({
  task: "person_profile",
  audience: "public",
  length: "one_sentence",
  format: "paragraph",
  language: "en",
  ...over,
});

const wsBrief = (over: Record<string, string> = {}) => preset({ task: "ws_brief", ...over });

function post(url: string, body: Record<string, unknown>, key: string | null = "sk-test-key-0001"): Request {
  return new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) },
    body: JSON.stringify(body),
  });
}

const generate = (body: Record<string, unknown>, key: string | null = "sk-test-key-0001") => generatePost(post("http://localhost/api/ai/generate", body, key));

function outputs(params: Record<string, string>, cookie: string | null = null) {
  return outputsGet(
    new Request(`http://localhost/api/ai/outputs?${new URLSearchParams(params)}`, { headers: cookie ? { cookie } : {} }),
  );
}

type Event = { event: string; data: Record<string, unknown> };

async function read(res: Response): Promise<{ status: number; events: Event[]; raw: string }> {
  const raw = await res.text();
  if (!(res.headers.get("content-type") ?? "").startsWith("text/event-stream")) {
    return { status: res.status, events: [{ event: "json", data: JSON.parse(raw) }], raw };
  }
  const events = raw
    .split("\n\n")
    .filter(Boolean)
    .map((block) => ({
      event: /^event: (.*)$/m.exec(block)?.[1] ?? "message",
      data: JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? "{}"),
    }));
  return { status: res.status, events, raw };
}

const answerOf = (r: { events: Event[] }) =>
  (r.events[0]!.event === "json" ? r.events[0]!.data.output : r.events.find((e) => e.event === "done")?.data.output) as
    | Record<string, unknown>
    | undefined;

beforeAll(async () => {
  before.person = setFactsBuilder("person", personFacts);
  before.ws_insights = setFactsBuilder("ws_insights", wsFacts);
  core = await makeCore(t);
  ann = (await makeUser(t, "Ann")).id;
  ben = (await makeUser(t, "Ben")).id;
  gus = (await makeUser(t, "Gus")).id;
  gia = (await makeUser(t, "Gia")).id;
  cal = (await makeUser(t, "Cal")).id;
  wsId = await makeWorkspace(ann, slug, "Team firm");
  freeWsId = await makeWorkspace(ann, freeSlug, "Free firm");
  otherWsId = await makeWorkspace(ben, otherSlug, "Other firm");
  db = await admin();
  await db.query("update app.workspaces set plan = 'team' where id = any($1::uuid[])", [[wsId, otherWsId]]);
  clientA = (await db.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Client A') returning id", [wsId])).rows[0]!.id;
  clientB = (await db.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Client B') returning id", [wsId])).rows[0]!.id;
  await addMember(gus, wsId, "guest", clientA);
  await addMember(gia, wsId, "guest", clientB);
  const sha = createHash("sha256").update(BILL_TEXT).digest("hex");
  await db.query(
    `update core.bill_versions set text_object_key = 'k725/test.txt', text_sha256 = decode($2, 'hex') where id = $1`,
    [core.versionId, sha],
  );
  await db.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', $2, 0, $3)`,
    [core.versionId, BILL_TEXT, BILL_TEXT.length],
  );
});

afterAll(async () => {
  setFactsBuilder("person", before.person ?? null);
  setFactsBuilder("ws_insights", before.ws_insights ?? null);
  const users = [ann, ben, gus, gia, cal];
  await db.query("delete from app.ai_generations where user_id = any($1::uuid[])", [users]);
  await db.query("delete from app.ai_outputs where subject_id = $1 or bill_id = $2 or workspace_id = any($3::uuid[])", [
    PERSON,
    core.bills[0]!.id,
    [wsId, freeWsId, otherWsId],
  ]);
  await db.end();
  await cleanup(t);
});

beforeEach(() => {
  session.userId = ann;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("a public subject", () => {
  it("is generated from its facts with a stubbed provider, then looked up by everyone", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    const body = { subject: `person:${PERSON}`, ...preset(), provider: "anthropic", model: "claude-haiku-5-5" };
    const first = await read(await generate(body));
    expect(first.status).toBe(200);
    const done = answerOf(first)!;
    expect(done).toMatchObject({
      subjectKind: "person",
      subjectId: PERSON,
      task: "person_profile",
      presetVersion: "s1.person.t1.a1.l1.f1.g1",
      factsAsOf: "2027-03-01T08:00:00.000Z",
      visibility: "public",
      mode: "byok",
      body: "The bill sets a $2,500 fee.",
      checks: { ok: true, numbers: { missing: [] }, judging: [] },
    });
    expect(done).not.toHaveProperty("ownerUserId");
    expect(done).not.toHaveProperty("versionId");
    expect(done.factsSha256).toBe(createHash("sha256").update(PERSON_FACTS).digest("hex"));
    // The facts' links are saved with the answer, so a later page render reads none (K-727).
    expect(done.facts).toEqual([{ text: "Primary sponsor", href: "/bills/x" }]);
    // The provider got the rules and the fenced facts, and nothing else to write from.
    const sent = f.calls[0]!.body as { system: string; messages: { content: string }[] };
    expect(sent.system.startsWith(SUBJECT_RULES)).toBe(true);
    expect(sent.messages[0]!.content).toContain(`<facts as_of="2027-03-01T08:00:00.000Z">\n${PERSON_FACTS}\n</facts>`);
    expect(f.calls).toHaveLength(1);

    // A second ask, and another reader's with no key, are served from the stored answer.
    expect(answerOf(await read(await generate(body)))).toMatchObject({ id: done.id });
    session.userId = ben;
    expect(answerOf(await read(await generate(body, null)))).toMatchObject({ id: done.id });
    expect(f.calls).toHaveLength(1);

    // Signed out: the saved answer, with its facts' as-of time, cacheable at the edge.
    session.userId = null;
    const anon = await outputs({ subject: `person:${PERSON}`, ...preset() });
    expect(anon.status).toBe(200);
    expect(anon.headers.get("cache-control")).toBe("public, max-age=0, s-maxage=60");
    const got = (await anon.json()) as { outputs: Record<string, unknown>[] };
    expect(got.outputs).toHaveLength(1);
    expect(got.outputs[0]).toMatchObject({ id: done.id, factsAsOf: "2027-03-01T08:00:00.000Z", subjectKind: "person" });

    const log = await db.query("select task, status, subject_kind, output_id from app.ai_generations where user_id = $1", [ann]);
    expect(log.rows).toEqual([{ task: "person_profile", status: "done", subject_kind: "person", output_id: done.id }]);
  });

  it("makes one provider call when two readers ask at once", async () => {
    const f = fakeFetch({ file: "openai-stream.sse", delayMs: 400 });
    vi.stubGlobal("fetch", f);
    const body = { subject: `person:${PERSON}`, ...preset({ format: "bullets" }), provider: "openai", model: "gpt-4.1-mini" };
    const as = async (userId: string) => {
      session.userId = userId;
      return read(await generate(body));
    };
    const [a, b] = await Promise.all([as(ann), as(ben)]);
    expect(f.calls).toHaveLength(1);
    expect([a, b].map((r) => answerOf(r)?.body)).toEqual(["The bill sets a $2,500 fee.", "The bill sets a $2,500 fee."]);
  });

  it("answers 404 for an unknown subject or a kind with no facts builder yet, and 400 for a bad ask", async () => {
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    expect((await generate({ subject: `person:${randomUUID()}`, ...preset(), provider: "anthropic" })).status).toBe(404);
    expect((await generate({ subject: `vote:${randomUUID()}`, ...preset({ task: "vote_explain" }), provider: "anthropic" })).status).toBe(404);
    expect((await generate({ subject: `person:${PERSON}`, ...preset({ task: "summary" }), provider: "anthropic" })).status).toBe(400);
    expect((await generate({ subject: `person:${PERSON}`, version: core.versionId, ...preset(), provider: "anthropic" })).status).toBe(400);
    expect((await generate({ subject: `person:${PERSON}`, ws: slug, ...preset(), provider: "anthropic" })).status).toBe(400);
    expect((await outputs({ subject: "statute:rcw", ...preset() })).status).toBe(400);
  });
});

describe("the version path", () => {
  it("is the same through subject=bill_version", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    const bill = { task: "summary", audience: "staff", length: "one_sentence", format: "paragraph", language: "en" };
    const viaVersion = answerOf(await read(await generate({ version: core.versionId, ...bill, provider: "anthropic" })))!;
    const viaSubject = answerOf(await read(await generate({ subject: `bill_version:${core.versionId}`, ...bill, provider: "anthropic" })))!;
    expect(viaSubject.id).toBe(viaVersion.id);
    expect(viaVersion).toMatchObject({ versionId: core.versionId, visibility: "public" });
    expect(viaVersion).not.toHaveProperty("subjectKind");
    expect(f.calls).toHaveLength(1);
    const a = await (await outputs({ version: core.versionId, ...bill })).json();
    const b = await (await outputs({ subject: `bill_version:${core.versionId}`, ...bill })).json();
    // Each read bumps the served counter, so compare everything but that bookkeeping.
    const withoutServed = (o: Record<string, unknown>) =>
      Object.fromEntries(Object.entries(o).filter(([k]) => k !== "servedCount" && k !== "lastServedAt"));
    expect(b.outputs.map(withoutServed)).toEqual(a.outputs.map(withoutServed));
    const log = await db.query("select subject_kind from app.ai_generations where output_id = $1", [viaVersion.id]);
    expect(log.rows).toEqual([{ subject_kind: "bill_version" }]);
  });
});

describe("rule 18: a session and the shared daily limit", () => {
  it("answers 401 without a session on generate, input, private, and usage, and on outputs for a workspace subject", async () => {
    session.userId = null;
    const subject = `person:${PERSON}`;
    expect((await generate({ subject, ...preset(), provider: "anthropic" })).status).toBe(401);
    expect((await privatePost(post("http://localhost/api/ai/private", { subject, ...preset(), model: "nano", body: "x" }))).status).toBe(401);
    expect((await inputGet(new Request(`http://localhost/api/ai/input?subject=${subject}&task=person_profile`))).status).toBe(401);
    expect((await usageGet(new Request("http://localhost/api/ai/usage?subject=person"))).status).toBe(401);
    const ws = await outputs({ subject: `ws_insights:${wsId}`, ws: slug, ...wsBrief() });
    expect(ws.status).toBe(401);
    expect(ws.headers.get("cache-control")).toBe("private, no-store");
  });

  it("refuses past one daily limit shared by bills and every subject, with 429", async () => {
    vi.stubEnv("AI_DAILY_LIMIT", "1");
    vi.stubGlobal("fetch", fakeFetch({ file: "gemini-stream.sse" }));
    session.userId = cal;
    const bill = await read(await generate({ version: core.versionId, task: "summary", audience: "advocate", length: "one_sentence", format: "qa", language: "es", provider: "gemini", model: "gemini-3.5-flash-lite" }));
    expect(bill.events.some((e) => e.event === "done")).toBe(true);
    const over = await generate({ subject: `person:${PERSON}`, ...preset({ format: "qa", language: "es" }), provider: "gemini", model: "gemini-3.5-flash-lite" });
    expect(over.status).toBe(429);
    expect(await over.json()).toEqual({ error: "limit_reached" });
    const log = await db.query("select status, subject_kind from app.ai_generations where user_id = $1 order by created_at", [cal]);
    expect(log.rows).toEqual([
      { status: "done", subject_kind: "bill_version" },
      { status: "limited", subject_kind: "person" },
    ]);
  });
});

describe("the key is never logged, stored, or echoed for a subject", () => {
  it("leaves no trace of a sentinel key in any log line, stored row, or answer", async () => {
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((m) =>
      vi.spyOn(console, m).mockImplementation((...args: unknown[]) => {
        lines.push(args.map((a) => (a instanceof Error ? `${a.message} ${a.stack}` : typeof a === "string" ? a : JSON.stringify(a))).join(" "));
      }),
    );
    try {
      const answers: string[] = [];
      vi.stubGlobal("fetch", fakeFetch({ file: "openrouter-stream.sse" }));
      answers.push((await read(await generate({ subject: `person:${PERSON}`, ...preset({ audience: "advocate" }), provider: "openrouter" }, SENTINEL))).raw);
      vi.stubGlobal("fetch", (async (_url: RequestInfo | URL, init?: RequestInit) => {
        const key = new Headers(init?.headers).get("authorization") ?? "";
        return new Response(JSON.stringify({ error: { message: `Incorrect API key provided: ${key}` } }), { status: 401 });
      }) as typeof fetch);
      answers.push((await read(await generate({ subject: `person:${PERSON}`, ...preset({ audience: "lobbyist" }), provider: "openai" }, SENTINEL))).raw);
      answers.push((await read(await generate({ subject: `ws_insights:${wsId}`, ws: slug, ...wsBrief({ audience: "lobbyist" }), provider: "openai" }, SENTINEL))).raw);
      vi.stubGlobal("fetch", (async () => {
        throw new Error(`connect failed for ${SENTINEL}`);
      }) as unknown as typeof fetch);
      answers.push((await read(await generate({ subject: `person:${PERSON}`, ...preset({ audience: "middle_school" }), provider: "anthropic" }, SENTINEL))).raw);

      expect(answers.filter((a) => a.includes('"kind":"key_rejected"'))).toHaveLength(2);
      for (const a of answers) expect(a).not.toContain(SENTINEL);
      for (const l of lines) expect(l).not.toContain(SENTINEL);
      const { rows } = await db.query<{ t: string }>(
        `select coalesce((select string_agg(o::text, ' ') from app.ai_outputs o where o.subject_id = $1 or o.workspace_id = $2), '') ||
                coalesce((select string_agg(g::text, ' ') from app.ai_generations g where g.user_id = $3), '') as t`,
        [PERSON, wsId, ann],
      );
      expect(rows[0]!.t.length).toBeGreaterThan(0);
      expect(rows[0]!.t).not.toContain("SENTINEL");
    } finally {
      for (const s of spies) s.mockRestore();
    }
  });
});

describe("on-device subject answers stay private", () => {
  it("are stored for their owner and never served by the public route", async () => {
    session.userId = ann;
    const res = await privatePost(
      post("http://localhost/api/ai/private", {
        subject: `person:${PERSON}`,
        ...preset({ length: "words_100" }),
        model: "chrome-built-in",
        body: "A private answer about a $2,500 fee.",
        msTotal: 1500,
      }),
    );
    expect(res.status).toBe(200);
    const stored = await db.query(
      "select visibility, mode, owner_user_id, subject_kind, workspace_id, facts from app.ai_outputs where subject_id = $1 and mode = 'on_device'",
      [PERSON],
    );
    expect(stored.rows).toEqual([
      {
        visibility: "private",
        mode: "on_device",
        owner_user_id: ann,
        subject_kind: "person",
        workspace_id: null,
        facts: [{ text: "Primary sponsor", href: "/bills/x" }],
      },
    ]);

    const q = { subject: `person:${PERSON}`, ...preset({ length: "words_100" }) };
    session.userId = null;
    const anon = await outputs(q);
    expect(anon.headers.get("cache-control")).toBe("public, max-age=0, s-maxage=60");
    expect(JSON.stringify(await anon.json())).not.toContain("private answer");
    session.userId = ben;
    const other = await outputs(q, "sb-test-auth-token=1");
    expect(other.headers.get("cache-control")).toBe("private, no-store");
    expect(JSON.stringify(await other.json())).not.toContain("private answer");
    session.userId = ann;
    const own = (await (await outputs(q, "sb-test-auth-token=1")).json()) as { outputs: { mode: string; body: string }[] };
    expect(own.outputs[0]).toMatchObject({ mode: "on_device", body: "A private answer about a $2,500 fee." });
    expect(JSON.stringify(own)).not.toContain(ann);
  });

  it("keeps the facts the browser was given, and refuses a bad shape", async () => {
    session.userId = ben;
    const sent = [
      { text: "Party: Democratic", href: `/people/${PERSON}` },
      { text: "A fact with no page" },
    ];
    const ok = await privatePost(
      post("http://localhost/api/ai/private", {
        subject: `person:${PERSON}`,
        ...preset({ length: "one_sentence", audience: "journalist" }),
        model: "chrome-built-in",
        body: "An answer from the facts the browser saw.",
        facts: sent,
      }),
    );
    expect(ok.status).toBe(200);
    const row = await db.query("select facts from app.ai_outputs where owner_user_id = $1 and body like 'An answer from the facts%'", [ben]);
    expect(row.rows).toEqual([{ facts: sent }]);
    for (const bad of [
      [{ text: "Off site", href: "https://example.test/x" }],
      [{ text: "Protocol relative", href: "//example.test/x" }],
      Array.from({ length: 201 }, (_, i) => ({ text: `Fact ${i}` })),
      [{ text: "x".repeat(401) }],
      [{ text: 3 }],
    ]) {
      const res = await privatePost(
        post("http://localhost/api/ai/private", {
          subject: `person:${PERSON}`,
          ...preset({ length: "one_sentence", audience: "journalist" }),
          model: "chrome-built-in",
          body: "Bad facts",
          facts: bad,
        }),
      );
      expect(res.status, JSON.stringify(bad).slice(0, 60)).toBe(400);
    }
  });

  it("gives the browser's model the facts to write from", async () => {
    session.userId = ann;
    const res = await inputGet(new Request(`http://localhost/api/ai/input?subject=person:${PERSON}&task=person_votes`));
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ task: "person_votes", label: "Rep. Ana Ruiz (D), District 15", facts: { text: PERSON_FACTS, asOf: "2027-03-01T08:00:00.000Z" } });
    expect((await inputGet(new Request(`http://localhost/api/ai/input?subject=person:${PERSON}&task=ws_brief`))).status).toBe(400);
  });
});

describe("a workspace subject", () => {
  const ask = (over: Record<string, string> = {}) => ({ subject: `ws_insights:${wsId}`, ws: slug, ...wsBrief(over) });

  it("is written for a member, shared with the workspace, and never cacheable", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    session.userId = ann;
    const done = answerOf(await read(await generate({ ...ask(), provider: "anthropic" })))!;
    expect(done).toMatchObject({ subjectKind: "ws_insights", subjectId: wsId, visibility: "workspace", clientScoped: false });
    expect(done).not.toHaveProperty("workspaceId");
    const sent = f.calls[0]!.body as { messages: { content: string }[] };
    expect(sent.messages[0]!.content).toContain("- Scope: whole workspace");
    const row = await db.query("select workspace_id, client_id, owner_user_id from app.ai_outputs where id = $1", [done.id]);
    expect(row.rows).toEqual([{ workspace_id: wsId, client_id: null, owner_user_id: null }]);

    const res = await outputs(ask(), "sb-test-auth-token=1");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(((await res.json()) as { outputs: { id: string }[] }).outputs.map((o) => o.id)).toEqual([done.id]);
    // Even with no sign-in cookie, the answer is never public.
    const noCookie = await outputs(ask());
    expect(noCookie.headers.get("cache-control")).toBe("private, no-store");
  });

  it("is unreadable by a non-member, who cannot tell it exists", async () => {
    session.userId = ben;
    const res = await outputs(ask(), "sb-test-auth-token=1");
    expect(res.status).toBe(404);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(JSON.stringify(await res.json())).not.toContain(wsId);
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    expect((await generate({ ...ask(), provider: "anthropic" })).status).toBe(404);
    // Ben's own workspace cannot name Ann's as its subject.
    expect((await outputs({ ...ask(), ws: otherSlug }, "sb-test-auth-token=1")).status).toBe(404);
  });

  it("gives a client guest only their own client's brief", async () => {
    const f = fakeFetch({ file: "anthropic-stream.sse" });
    vi.stubGlobal("fetch", f);
    session.userId = gus;
    // The workspace-wide brief is not Gus's to read.
    expect(((await (await outputs(ask(), "sb-test-auth-token=1")).json()) as { outputs: unknown[] }).outputs).toEqual([]);
    const own = answerOf(await read(await generate({ ...ask(), provider: "anthropic" })))!;
    expect(own).toMatchObject({ visibility: "workspace", clientScoped: true });
    expect((f.calls[0]!.body as { messages: { content: string }[] }).messages[0]!.content).toContain(`- Scope: ${clientA}`);
    const row = await db.query("select client_id from app.ai_outputs where id = $1", [own.id]);
    expect(row.rows).toEqual([{ client_id: clientA }]);
    expect(((await (await outputs(ask(), "sb-test-auth-token=1")).json()) as { outputs: { id: string }[] }).outputs.map((o) => o.id)).toEqual([own.id]);

    // Gia, client B's guest, sees neither client A's brief nor the workspace's.
    session.userId = gia;
    expect(((await (await outputs(ask(), "sb-test-auth-token=1")).json()) as { outputs: unknown[] }).outputs).toEqual([]);
    const giaOwn = answerOf(await read(await generate({ ...ask(), provider: "anthropic" })))!;
    expect(giaOwn.id).not.toBe(own.id);
    expect(f.calls).toHaveLength(2);
  });

  it("needs a Team or Firm plan", async () => {
    session.userId = ann;
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    const free = { subject: `ws_insights:${freeWsId}`, ws: freeSlug, ...wsBrief() };
    const res = await outputs(free, "sb-test-auth-token=1");
    expect(res.status).toBe(403);
    expect(await res.json()).toEqual({ error: "plan_required" });
    expect((await generate({ ...free, provider: "anthropic" })).status).toBe(403);
    expect((await inputGet(new Request(`http://localhost/api/ai/input?${new URLSearchParams({ subject: free.subject, ws: freeSlug, task: "ws_brief" })}`))).status).toBe(403);
  });

  it("keeps an on-device brief its owner's, inside the workspace", async () => {
    session.userId = ann;
    const res = await privatePost(post("http://localhost/api/ai/private", { ...ask({ format: "bullets" }), model: "chrome-built-in", body: "Ann's on-device brief: 3 bills moved." }));
    expect(res.status).toBe(200);
    const row = await db.query("select visibility, owner_user_id, workspace_id from app.ai_outputs where body like 'Ann''s on-device brief%'");
    expect(row.rows).toEqual([{ visibility: "workspace", owner_user_id: ann, workspace_id: wsId }]);
    expect(JSON.stringify(await (await outputs(ask({ format: "bullets" }), "sb-test-auth-token=1")).json())).toContain("Ann's on-device brief");
    session.userId = gus;
    expect(JSON.stringify(await (await outputs(ask({ format: "bullets" }), "sb-test-auth-token=1")).json())).not.toContain("on-device brief");
  });
});

describe("pooled row-level security and workspace isolation", () => {
  it("never shows one user's workspace answers to the next user on one connection", async () => {
    const shared = await webClient();
    try {
      const see = (userId: string | null) =>
        asUser(
          userId,
          async (_db, c) =>
            (await c.query<{ client_id: string | null; workspace_id: string }>(
              "select workspace_id, client_id from app.ai_outputs where visibility = 'workspace' order by client_id nulls first",
            )).rows,
          { client: shared, readOnly: true },
        );
      const annSees = await see(ann);
      expect(annSees.some((r) => r.client_id === null)).toBe(true);
      expect(new Set(annSees.map((r) => r.client_id))).toEqual(new Set([null, clientA, clientB]));
      expect(await see(ben)).toEqual([]);
      const gusSees = await see(gus);
      expect(gusSees.length).toBeGreaterThan(0);
      expect(gusSees.every((r) => r.client_id === clientA)).toBe(true);
      expect((await see(gia)).every((r) => r.client_id === clientB)).toBe(true);
      expect(await see(null)).toEqual([]);
    } finally {
      await shared.end();
    }
  });

  it("returns no answer of a third workspace to a user in two others, in direct SQL", async () => {
    // Ben's workspace gets a brief; Ann is in two workspaces, neither his.
    vi.stubGlobal("fetch", fakeFetch({ file: "anthropic-stream.sse" }));
    session.userId = ben;
    const benBrief = answerOf(await read(await generate({ subject: `ws_insights:${otherWsId}`, ws: otherSlug, ...wsBrief(), provider: "anthropic" })))!;
    expect(benBrief.visibility).toBe("workspace");
    const seen = await asUser(ann, async (_db, c) =>
      (await c.query<{ workspace_id: string }>("select distinct workspace_id::text from app.ai_outputs where workspace_id is not null")).rows.map((r) => r.workspace_id),
    { readOnly: true });
    expect(seen).not.toContain(otherWsId);
    for (const w of seen) expect([wsId, freeWsId]).toContain(w);
    // And no write into it.
    await expect(
      asUser(ann, (_db, c) =>
        c.query(
          `insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
             preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at,
             visibility, workspace_id)
           values ($1, 'ws_insights', $2::text, $3, 'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1', 'openai', 'byok', 'm',
                   't', $3, 1, 1, 'pending', now(), 'workspace', $2::uuid)`,
          ["9".repeat(64), otherWsId, "f".repeat(64)],
        ),
      ),
    ).rejects.toThrow(/row-level security/);
  });
});

describe("GET /api/ai/usage by subject", () => {
  it("narrows the list to one kind, or one subject, and names each row's kind", async () => {
    session.userId = ann;
    const all = (await (await usageGet(new Request("http://localhost/api/ai/usage"))).json()) as { rows: { subjectKind: string | null }[] };
    expect(new Set(all.rows.map((r) => r.subjectKind))).toEqual(new Set(["person", "bill_version", "ws_insights"]));
    const people = (await (await usageGet(new Request("http://localhost/api/ai/usage?subject=person"))).json()) as { rows: { subjectKind: string }[] };
    expect(people.rows.length).toBeGreaterThan(0);
    expect(people.rows.every((r) => r.subjectKind === "person")).toBe(true);
    const one = (await (await usageGet(new Request(`http://localhost/api/ai/usage?subject=person:${PERSON}`))).json()) as { rows: { outputId: string }[] };
    expect(one.rows.length).toBeGreaterThan(0);
    expect(one.rows.every((r) => r.outputId)).toBe(true);
    expect((await usageGet(new Request("http://localhost/api/ai/usage?subject=statute"))).status).toBe(400);
  });
});
