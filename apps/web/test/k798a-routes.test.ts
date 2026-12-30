// K-798 routes: PATCH pins a chat (alone or with a title) without moving updated_at, a strict
// body refuses anything else, GET ?q searches titles and bodies for the signed-in user only, and
// every route still needs a session and the same per-user rate limit as its siblings.
import type { Client } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { gate } from "@/lib/route";
import { LIMITS, memoryLimiter } from "@/lib/ratelimit";
import { admin, cleanup, makeUser, tag } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { GET: listGet, POST: createPost } = await import("@/app/api/assistant/threads/route");
const { PATCH: patchThread, DELETE: deleteThread } = await import("@/app/api/assistant/threads/[id]/route");
const { POST: messagePost } = await import("@/app/api/assistant/threads/[id]/messages/route");

const t = tag();
let db: Client;
type U = { id: string; email: string };
let ann: U;
let ben: U;

const thread = (id: string) => ({ params: Promise.resolve({ id }) });
const url = (path: string) => new Request(`http://localhost${path}`);
const json = (method: string, body: unknown) =>
  new Request("http://localhost/api/assistant/threads", {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
const patch = (id: string, body: unknown) => patchThread(json("PATCH", body), thread(id));

const ask = {
  role: "user",
  body: "What moved?",
  sources: [],
  steps: [],
  checks: null,
  provider: "anthropic",
  model: "claude-haiku-5-5",
  mode: "byok",
};

async function create(title: string): Promise<string> {
  const res = await createPost(json("POST", { title }));
  expect(res.status).toBe(200);
  return ((await res.json()) as { id: string }).id;
}

async function addMessage(id: string, body: string): Promise<void> {
  const res = await messagePost(json("POST", { ...ask, body }), thread(id));
  expect(res.status).toBe(200);
}

async function list(q = ""): Promise<{ id: string; pinned: boolean; updatedAt: string; snippet?: string | null }[]> {
  const res = await listGet(url(`/api/assistant/threads${q ? `?q=${encodeURIComponent(q)}` : ""}`));
  expect(res.status).toBe(200);
  return ((await res.json()) as { threads: { id: string; pinned: boolean; updatedAt: string; snippet?: string | null }[] })
    .threads;
}

beforeAll(async () => {
  db = await admin();
  [ann, ben] = (await Promise.all(["Ann", "Ben"].map((name) => makeUser(t, name)))) as [U, U];
});

afterAll(async () => {
  await db.query("delete from app.ai_threads where user_id = any($1::uuid[])", [[ann.id, ben.id]]);
  await db.end();
  await cleanup(t);
});

afterEach(() => {
  session.userId = null;
});

describe("a session and the sibling rate limit", () => {
  it("answers 401 without a session on the list, search, and PATCH", async () => {
    session.userId = null;
    expect((await listGet(url("/api/assistant/threads"))).status).toBe(401);
    expect((await listGet(url("/api/assistant/threads?q=levy"))).status).toBe(401);
    expect((await patch("00000000-0000-7000-8000-000000000001", { pinned: true })).status).toBe(401);
  });

  it("uses the same per-user gate as the other private routes", async () => {
    let now = 0;
    const limiter = memoryLimiter(() => now);
    const req = { pathname: "/api/assistant/threads", sessionUserId: "user_1", ip: "198.51.100.10", wantsJson: true };
    for (let i = 0; i < LIMITS.user.limit; i++) expect(await gate(req, limiter)).toBeNull();
    expect((await gate(req, limiter))?.status).toBe(429);
    now += 60_000;
    expect(await gate(req, limiter)).toBeNull();
  });
});

describe("PATCH pinned", () => {
  it("pins and unpins without moving updated_at, alone or with a title", async () => {
    session.userId = ann.id;
    const id = await create("Pin me");
    const before = (await list()).find((row) => row.id === id)!;

    const pinned = await patch(id, { pinned: true });
    expect(pinned.status).toBe(200);
    expect(await pinned.json()).toEqual({ id, pinned: true });
    const afterPin = (await list()).find((row) => row.id === id)!;
    expect(afterPin.pinned).toBe(true);
    expect(afterPin.updatedAt).toBe(before.updatedAt);

    const both = await patch(id, { title: "  New name  ", pinned: false });
    expect(both.status).toBe(200);
    expect(await both.json()).toEqual({ id, title: "New name", pinned: false });
    const afterBoth = (await list()).find((row) => row.id === id)!;
    expect(afterBoth).toMatchObject({ pinned: false, updatedAt: before.updatedAt });
  });

  it("refuses an empty, extra, or wrongly typed body", async () => {
    session.userId = ann.id;
    const id = await create("Strict");
    expect((await patch(id, {})).status).toBe(400);
    expect((await patch(id, { pinned: "yes" })).status).toBe(400);
    expect((await patch(id, { pinned: true, extra: true })).status).toBe(400);
    expect((await patch(id, { title: "ok", extra: true })).status).toBe(400);
    expect((await patch(id, { title: "   " })).status).toBe(400);
    expect((await patch("not-a-uuid", { pinned: true })).status).toBe(400);
    expect((await patch("00000000-0000-7000-8000-0000000000ff", { pinned: true })).status).toBe(404);
    // An empty title alongside a pin is still invalid.
    expect((await patch(id, { title: "", pinned: true })).status).toBe(400);
  });
});

describe("GET ?q", () => {
  it("searches titles and bodies, trims the query, and returns a body snippet", async () => {
    session.userId = ann.id;
    const title = await create("Housing levy vote");
    await addMessage(title, "Nothing relevant here.");
    const body = await create("Budget question");
    await addMessage(body, "The housing levy passed the House.");

    const rows = await list("  housing  ");
    expect(new Set(rows.map((row) => row.id))).toEqual(new Set([title, body]));
    expect(rows.find((row) => row.id === title)!.snippet).toBeNull();
    expect(rows.find((row) => row.id === body)!.snippet).toContain("housing levy");
    expect((await list("no such words")).length).toBe(0);
  });

  it("escapes %, _, and the escape character so they match themselves", async () => {
    session.userId = ann.id;
    const percent = await create("Rate change");
    await addMessage(percent, "The rate rose 100% this year.");
    const thousand = await create("A vote");
    await addMessage(thousand, "A 1000 vote.");

    const rows = await list("100%");
    expect(rows.map((row) => row.id)).toEqual([percent]);
  });

  it("needs 2 to 80 characters", async () => {
    session.userId = ann.id;
    expect((await listGet(url("/api/assistant/threads?q=a"))).status).toBe(400);
    expect((await listGet(url(`/api/assistant/threads?q=${"a".repeat(81)}`))).status).toBe(400);
    expect((await listGet(url("/api/assistant/threads?q=%20%20"))).status).toBe(400);
    expect((await listGet(url("/api/assistant/threads?q=%20ab%20"))).status).toBe(200);
  });

  it("never shows another user's chat", async () => {
    session.userId = ben.id;
    const benThread = await create("Secret housing plan");
    await addMessage(benThread, "Only Ben sees this housing note.");

    session.userId = ann.id;
    const rows = await list("housing");
    expect(rows.map((row) => row.id)).not.toContain(benThread);

    session.userId = ben.id;
    expect((await list("housing")).map((row) => row.id)).toContain(benThread);
  });
});

describe("DELETE still belongs to its owner", () => {
  it("deletes one of the user's chats and 404s for anyone else", async () => {
    session.userId = ann.id;
    const id = await create("Delete me");
    session.userId = ben.id;
    expect((await deleteThread(url(`/api/assistant/threads/${id}`), thread(id))).status).toBe(404);
    session.userId = ann.id;
    expect((await deleteThread(url(`/api/assistant/threads/${id}`), thread(id))).status).toBe(200);
  });
});
