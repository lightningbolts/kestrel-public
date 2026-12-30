// K-743 saved chats (decision 0728) against the local database: a user reads only their own
// threads and messages, the list is keyset-paged, create/rename/delete and Delete all work, the
// caps prune and refuse, a workspace or client id is checked, the key sentinel never reaches a row,
// and every route needs a session and the middleware's rate limit.
import type { Client } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { addClient } from "@/lib/data/members";
import { asUser, inWorkspace } from "@/lib/db";
import { gate } from "@/lib/route";
import { LIMITS, memoryLimiter } from "@/lib/ratelimit";
import {
  MAX_MESSAGES,
  MAX_THREADS,
  NEAR_CAP,
  threadCount,
  threadPage,
} from "@/lib/assistant/history";
import { admin, addMember, cleanup, makeUser, makeWorkspace, tag, webClient } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { GET: listGet, POST: createPost, DELETE: deleteAll } = await import("@/app/api/assistant/threads/route");
const { PATCH: rename, DELETE: deleteOne } = await import("@/app/api/assistant/threads/[id]/route");
const { GET: messagesGet, POST: messagePost } = await import("@/app/api/assistant/threads/[id]/messages/route");

const t = tag();
const SENTINEL = `sk-SENTINEL-${t}-do-not-log`;
let db: Client;
type U = { id: string; email: string };
let ann: U;
let ben: U;
let guestA: U;
let guestB: U;
let cap: U;
let near: U;
let ws: string;
let clientA: string;
let clientB: string;

const thread = (id: string) => ({ params: Promise.resolve({ id }) });
const url = (path: string) => new Request(`http://localhost${path}`);
const post = (path: string, body: unknown, key?: string) =>
  new Request(`http://localhost${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) },
    body: JSON.stringify(body),
  });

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

async function create(title: string, over: Record<string, unknown> = {}): Promise<string> {
  const res = await createPost(post("/api/assistant/threads", { title, ...over }));
  expect(res.status).toBe(200);
  return ((await res.json()) as { id: string }).id;
}

beforeAll(async () => {
  const users = (await Promise.all(
    ["Ann", "Ben", "Gia", "Gus", "Cap", "Near"].map((n) => makeUser(t, n)),
  )) as U[];
  [ann, ben, guestA, guestB, cap, near] = [users[0]!, users[1]!, users[2]!, users[3]!, users[4]!, users[5]!];
  db = await admin();
  ws = await makeWorkspace(ann.id, `firm-${t}`, "Chat firm");
  await inWorkspace(ann.id, `firm-${t}`, async (tx) => {
    clientA = await addClient(tx, "Tenants Union");
    clientB = await addClient(tx, "Water District");
  });
  await addMember(guestA.id, ws, "guest", clientA);
  await addMember(guestB.id, ws, "guest", clientB);
});

afterAll(async () => {
  await db.query("delete from app.ai_threads where user_id = any($1::uuid[])", [[ann.id, ben.id, guestA.id, guestB.id, cap.id, near.id]]);
  await db.end();
  await cleanup(t);
});

afterEach(() => {
  session.userId = null;
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("a session is required and the middleware limits it", () => {
  it("answers 401 without one on every new route", async () => {
    session.userId = null;
    expect((await listGet(url("/api/assistant/threads"))).status).toBe(401);
    expect((await createPost(post("/api/assistant/threads", { title: "x" }))).status).toBe(401);
    expect((await deleteAll()).status).toBe(401);
    expect((await rename(post("/api/assistant/threads/x", { title: "x" }), thread("00000000-0000-7000-8000-000000000001"))).status).toBe(401);
    expect((await deleteOne(url("/api/assistant/threads/x"), thread("00000000-0000-7000-8000-000000000001"))).status).toBe(401);
    expect((await messagesGet(url("/api/assistant/threads/x/messages"), thread("00000000-0000-7000-8000-000000000001"))).status).toBe(401);
    expect((await messagePost(post("/api/assistant/threads/x/messages", ask), thread("00000000-0000-7000-8000-000000000001"))).status).toBe(401);
  });

  it("is rate-limited by the same per-user gate as every private route", async () => {
    let now = 0;
    const limiter = memoryLimiter(() => now);
    const req = { pathname: "/api/assistant/threads", sessionUserId: "user_1", ip: "198.51.100.9", wantsJson: true };
    for (let i = 0; i < LIMITS.user.limit; i++) expect(await gate(req, limiter)).toBeNull();
    expect((await gate(req, limiter))?.status).toBe(429);
    now += 60_000;
    expect(await gate(req, limiter)).toBeNull();
  });
});

describe("threads and messages", () => {
  it("keeps one user's threads and messages to that user", async () => {
    session.userId = ann.id;
    const a = await create("Ann's chat");
    expect((await messagePost(post(`/api/assistant/threads/${a}/messages`, { ...ask, body: "Ann question" }), thread(a))).status).toBe(200);

    session.userId = ben.id;
    const b = await create("Ben's chat");
    expect((await messagePost(post(`/api/assistant/threads/${b}/messages`, { ...ask, body: "Ben question" }), thread(b))).status).toBe(200);
    const found = (await (await listGet(url("/api/assistant/threads"))).json()) as { threads: { id: string }[] };
    expect(found.threads.map((x) => x.id)).toEqual([b]);
    const other = await messagesGet(url(`/api/assistant/threads/${a}/messages`), thread(a));
    expect(other.status).toBe(404);

    session.userId = ann.id;
    const own = (await (await listGet(url("/api/assistant/threads"))).json()) as { threads: { id: string }[] };
    expect(own.threads.map((x) => x.id)).toEqual([a]);
    const messages = (await (await messagesGet(url(`/api/assistant/threads/${a}/messages`), thread(a))).json()) as {
      messages: { body: string }[];
    };
    expect(messages.messages.map((m) => m.body)).toEqual(["Ann question"]);
  });

  it("renames and deletes one thread, and Delete all removes every row", async () => {
    session.userId = ann.id;
    const first = await create("First");
    const second = await create("Second");
    expect((await messagePost(post(`/api/assistant/threads/${first}/messages`, { ...ask, body: "goes with it" }), thread(first))).status).toBe(200);
    expect((await messagePost(post(`/api/assistant/threads/${second}/messages`, { ...ask, body: "also goes" }), thread(second))).status).toBe(200);
    expect((await rename(post(`/api/assistant/threads/${first}`, { title: "  Renamed  " }), thread(first))).status).toBe(200);
    const renamed = (await (await listGet(url("/api/assistant/threads"))).json()) as { threads: { id: string; title: string }[] };
    expect(renamed.threads.find((x) => x.id === first)?.title).toBe("Renamed");
    expect((await deleteOne(url(`/api/assistant/threads/${first}`), thread(first))).status).toBe(200);
    expect((await deleteOne(url(`/api/assistant/threads/${first}`), thread(first))).status).toBe(404);
    const cascade = await db.query("select count(*)::int as n from app.ai_messages where thread_id = $1", [first]);
    expect(cascade.rows[0].n).toBe(0);
    expect((await deleteAll()).status).toBe(200);
    const left = (await (await listGet(url("/api/assistant/threads"))).json()) as { threads: unknown[] };
    expect(left.threads).toEqual([]);
    const messages = await db.query("select count(*)::int as n from app.ai_messages where user_id = $1", [ann.id]);
    expect(messages.rows[0].n).toBe(0);
    expect(second).toBeTruthy();
  });

  it("pages threads and messages without repeats when a new thread arrives mid-paging", async () => {
    session.userId = ann.id;
    // 35 threads with distinct update times, oldest last, so the first page is the newest 30.
    await db.query(
      `insert into app.ai_threads (user_id, title, created_at, updated_at)
       select $1, 'paged ' || n, now() - (n || ' minutes')::interval, now() - (n || ' minutes')::interval
         from generate_series(1, 35) n`,
      [ann.id],
    );
    const first = (await (await listGet(url("/api/assistant/threads"))).json()) as {
      threads: { id: string }[];
      next: string | null;
    };
    expect(first.threads).toHaveLength(30);
    expect(first.next).toBeTruthy();
    const newer = await create("Arrived mid-paging");
    const second = (await (await listGet(url(`/api/assistant/threads?cursor=${encodeURIComponent(first.next!)}`))).json()) as {
      threads: { id: string }[];
      next: string | null;
    };
    expect(second.threads).toHaveLength(5);
    const ids = [...first.threads, ...second.threads].map((x) => x.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids).not.toContain(newer);
  });

  it("pages 60 messages oldest first, 50 a page", async () => {
    session.userId = ann.id;
    const id = await create("Long chat");
    await db.query(
      `insert into app.ai_messages (thread_id, user_id, role, body, provider, model, mode, created_at)
       select $1, $2, 'user', 'm' || n, 'anthropic', 'm', 'byok', now() + (n || ' seconds')::interval
         from generate_series(1, 60) n`,
      [id, ann.id],
    );
    await db.query("update app.ai_threads set message_count = 60 where id = $1", [id]);
    const first = (await (await messagesGet(url(`/api/assistant/threads/${id}/messages`), thread(id))).json()) as {
      messages: { body: string }[];
      next: string | null;
    };
    expect(first.messages).toHaveLength(50);
    expect(first.messages[0]!.body).toBe("m1");
    const second = (await (
      await messagesGet(url(`/api/assistant/threads/${id}/messages?cursor=${encodeURIComponent(first.next!)}`), thread(id))
    ).json()) as { messages: { body: string }[]; next: string | null };
    expect(second.messages).toHaveLength(10);
    expect(second.messages.at(-1)!.body).toBe("m60");
    expect(second.next).toBeNull();
  });
});

describe("workspace and guest boundaries", () => {
  it("creates a workspace thread only for a member, and a client thread only for that guest", async () => {
    session.userId = ann.id;
    const own = await create("Firm chat", { workspaceId: ws });
    session.userId = ben.id;
    expect((await createPost(post("/api/assistant/threads", { title: "Not mine", workspaceId: ws }))).status).toBe(403);
    session.userId = guestA.id;
    await create("Client A chat", { workspaceId: ws, clientId: clientA });
    expect(
      (await createPost(post("/api/assistant/threads", { title: "Client B chat", workspaceId: ws, clientId: clientB }))).status,
    ).toBe(403);
    expect((await createPost(post("/api/assistant/threads", { title: "No workspace", clientId: clientA }))).status).toBe(400);
    expect(own).toBeTruthy();
  });

  it("hides a former member's workspace thread by direct SQL on one pooled connection", async () => {
    const pooled = await webClient();
    try {
      session.userId = ann.id;
      const hidden = await create("Will hide", { workspaceId: ws });
      const seen = await asUser(ann.id, (_db, c) => threadPage(c, ann.id, null), { client: pooled, readOnly: true });
      expect(seen.threads.map((x) => x.id)).toContain(hidden);

      // Ann and Ben share the connection, and each sees only their own rows.
      const annOnly = await asUser(ann.id, (_db, c) => c.query("select user_id from app.ai_threads"), { client: pooled });
      expect(new Set(annOnly.rows.map((r) => r.user_id))).toEqual(new Set([ann.id]));
      const benOnly = await asUser(ben.id, (_db, c) => c.query("select user_id from app.ai_threads"), { client: pooled });
      expect(new Set(benOnly.rows.map((r) => r.user_id))).toEqual(new Set([ben.id]));
      expect(benOnly.rows.map((r) => r.user_id)).not.toContain(ann.id);

      // Ann leaves the workspace; its thread is hidden, but the row stays.
      await db.query("delete from app.memberships where user_id = $1 and workspace_id = $2", [ann.id, ws]);
      const after = await asUser(ann.id, (_db, c) => c.query("select id from app.ai_threads where id = $1", [hidden]), {
        client: pooled,
      });
      expect(after.rows).toEqual([]);
      const direct = await db.query("select id from app.ai_threads where id = $1", [hidden]);
      expect(direct.rows).toHaveLength(1);
    } finally {
      await pooled.end();
    }
  });

  it("keeps a guest to their own client, and loses the thread when the guest is removed", async () => {
    session.userId = guestA.id;
    const own = await create("Guest A chat", { workspaceId: ws, clientId: clientA });
    session.userId = guestB.id;
    const other = await create("Guest B chat", { workspaceId: ws, clientId: clientB });

    const pooled = await webClient();
    try {
      const asA = await asUser(guestA.id, (_db, c) => c.query("select id from app.ai_threads"), { client: pooled });
      expect(asA.rows.map((r) => r.id)).toContain(own);
      expect(asA.rows.map((r) => r.id)).not.toContain(other);
      const asB = await asUser(guestB.id, (_db, c) => c.query("select id from app.ai_threads"), { client: pooled });
      expect(asB.rows.map((r) => r.id)).toContain(other);
      expect(asB.rows.map((r) => r.id)).not.toContain(own);

      await db.query("delete from app.memberships where user_id = $1 and workspace_id = $2", [guestA.id, ws]);
      const gone = await asUser(guestA.id, (_db, c) => c.query("select id from app.ai_threads"), { client: pooled });
      expect(gone.rows).toEqual([]);
    } finally {
      await pooled.end();
    }
  });
});

describe("caps, nearCap, and the key sentinel", () => {
  it("prunes the oldest thread when the 5,001st is created", async () => {
    session.userId = cap.id;
    await db.query(
      `insert into app.ai_threads (user_id, title, updated_at)
       select $1, 'old ' || n, now() - (n || ' seconds')::interval from generate_series(1, ${MAX_THREADS}) n`,
      [cap.id],
    );
    const id = await create("The new one");
    const { rows } = await db.query("select count(*)::int as n from app.ai_threads where user_id = $1", [cap.id]);
    expect(rows[0].n).toBe(MAX_THREADS);
    const pruned = await db.query("select title from app.ai_threads where user_id = $1 and title = 'old 5000'", [cap.id]);
    expect(pruned.rows).toEqual([]);
    expect(id).toBeTruthy();
  });

  it("refuses the 201st message with thread_full", async () => {
    session.userId = ann.id;
    const id = await create("Full chat");
    await db.query(
      `insert into app.ai_messages (thread_id, user_id, role, body, provider, model, mode)
       select $1, $2, 'user', 'm', 'anthropic', 'm', 'byok' from generate_series(1, $3)`,
      [id, ann.id, MAX_MESSAGES - 1],
    );
    await db.query("update app.ai_threads set message_count = $2 where id = $1", [id, MAX_MESSAGES - 1]);
    expect((await messagePost(post(`/api/assistant/threads/${id}/messages`, ask), thread(id))).status).toBe(200);
    expect((await messagePost(post(`/api/assistant/threads/${id}/messages`, ask), thread(id))).status).toBe(409);
  });

  it("sets nearCap at 4,900 threads and clears it below", async () => {
    session.userId = near.id;
    await db.query(
      `insert into app.ai_threads (user_id, title) select $1, 'n' || n from generate_series(1, $2) n`,
      [near.id, NEAR_CAP - 1],
    );
    let page = (await (await listGet(url("/api/assistant/threads"))).json()) as { nearCap: boolean };
    expect(page.nearCap).toBe(false);
    await db.query("insert into app.ai_threads (user_id, title) values ($1, 'the 4,900th')", [near.id]);
    page = (await (await listGet(url("/api/assistant/threads"))).json()) as { nearCap: boolean };
    expect(page.nearCap).toBe(true);
    expect(await asUser(near.id, (_db, c) => threadCount(c, near.id), { readOnly: true })).toBe(NEAR_CAP);
  });

  it("never stores the key sentinel: an echoed body is refused, and a clean one stores nothing", async () => {
    session.userId = ann.id;
    const id = await create("Secret chat");
    const lines: string[] = [];
    const spies = (["log", "error", "warn", "info", "debug"] as const).map((method) =>
      vi.spyOn(console, method).mockImplementation((...args: unknown[]) => {
        lines.push(args.map((a) => (typeof a === "string" ? a : JSON.stringify(a))).join(" "));
      }),
    );
    try {
      const echoed = await messagePost(
        post(`/api/assistant/threads/${id}/messages`, { ...ask, body: `my key is ${SENTINEL}` }, SENTINEL),
        thread(id),
      );
      expect(echoed.status).toBe(400);
      const clean = await messagePost(post(`/api/assistant/threads/${id}/messages`, ask, SENTINEL), thread(id));
      expect(clean.status).toBe(200);
      const text = await clean.text();
      expect(text).not.toContain(SENTINEL);
      expect(lines.join("\n")).not.toContain(SENTINEL);
      const { rows } = await db.query<{ t: string }>(
        `select coalesce(string_agg(m::text, ' '), '') as t from app.ai_messages m where m.user_id = $1`,
        [ann.id],
      );
      expect(rows[0]!.t).not.toContain(SENTINEL);
      const threadRows = await db.query<{ t: string }>(
        "select coalesce(string_agg(t::text, ' '), '') as t from app.ai_threads t where t.user_id = $1",
        [ann.id],
      );
      expect(threadRows.rows[0]!.t).not.toContain(SENTINEL);
    } finally {
      for (const spy of spies) spy.mockRestore();
    }
  });
});
