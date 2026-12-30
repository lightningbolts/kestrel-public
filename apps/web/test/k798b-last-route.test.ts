// K-798: DELETE /api/assistant/threads/[id]/messages/last drops only the final question and
// answer, in one transaction, and only when that is what the last two messages are. Another
// user's thread is a 404, a lone or reordered tail is a 409, and row-level security still hides
// the rows from everyone else.
import type { Client } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import { admin, cleanup, makeUser, tag } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const { POST: createPost } = await import("@/app/api/assistant/threads/route");
const { POST: messagePost } = await import("@/app/api/assistant/threads/[id]/messages/route");
const { DELETE: dropLast } = await import("@/app/api/assistant/threads/[id]/messages/last/route");

const t = tag();
let db: Client;
type U = { id: string; email: string };
let ann: U;
let ben: U;

const thread = (id: string) => ({ params: Promise.resolve({ id }) });
const json = (method: string, body: unknown) =>
  new Request("http://localhost/api/assistant/threads", {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
const drop = (id: string) => dropLast(new Request(`http://localhost${id}`, { method: "DELETE" }), thread(id));

const base = {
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

async function add(id: string, role: "user" | "assistant", body: string): Promise<void> {
  const res = await messagePost(json("POST", { ...base, role, body }), thread(id));
  expect(res.status).toBe(200);
}

async function counts(id: string): Promise<{ messageCount: number; bodies: string[] }> {
  const threadRow = await db.query<{ messageCount: number }>(
    "select message_count as \"messageCount\" from app.ai_threads where id = $1",
    [id],
  );
  const rows = await db.query<{ body: string }>(
    "select body from app.ai_messages where thread_id = $1 order by created_at asc, id asc",
    [id],
  );
  return { messageCount: threadRow.rows[0]?.messageCount ?? -1, bodies: rows.rows.map((row) => row.body) };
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

describe("the session and the id", () => {
  it("answers 401 without a session and 400 for an id that is not a uuid", async () => {
    session.userId = null;
    expect((await drop("00000000-0000-4000-8000-000000000001")).status).toBe(401);
    session.userId = ann.id;
    expect((await drop("not-a-uuid")).status).toBe(400);
  });
});

describe("ownership", () => {
  it("is a 404 for another user's thread and deletes nothing", async () => {
    session.userId = ann.id;
    const id = await create("Ann's chat");
    await add(id, "user", "What passed?");
    await add(id, "assistant", "The levy passed.");

    session.userId = ben.id;
    expect((await drop(id)).status).toBe(404);

    session.userId = ann.id;
    expect(await counts(id)).toMatchObject({ messageCount: 2, bodies: ["What passed?", "The levy passed."] });
  });
});

describe("only the last pair", () => {
  it("is a 409 for an empty thread or a lone user message", async () => {
    session.userId = ann.id;
    const empty = await create("Empty");
    const conflict = await drop(empty);
    expect(conflict.status).toBe(409);
    expect(await conflict.json()).toEqual({ error: "no_pair" });
    expect((await counts(empty)).messageCount).toBe(0);

    const lone = await create("Lone");
    await add(lone, "user", "Only a question.");
    expect((await drop(lone)).status).toBe(409);
    expect(await counts(lone)).toMatchObject({ messageCount: 1, bodies: ["Only a question."] });
  });

  it("is a 409 when the tail is not a user then an assistant message", async () => {
    session.userId = ann.id;
    const id = await create("Dangling");
    await add(id, "user", "First?");
    await add(id, "assistant", "First answer.");
    await add(id, "user", "Second?");
    expect((await drop(id)).status).toBe(409);
    expect(await counts(id)).toMatchObject({ messageCount: 3, bodies: ["First?", "First answer.", "Second?"] });
  });

  it("drops the last pair, decrements the count, and leaves the earlier turn and the thread", async () => {
    session.userId = ann.id;
    const id = await create("Two turns");
    await add(id, "user", "First?");
    await add(id, "assistant", "First answer.");
    await add(id, "user", "Second?");
    await add(id, "assistant", "Second answer.");

    const res = await drop(id);
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ deleted: true });
    expect(await counts(id)).toMatchObject({ messageCount: 2, bodies: ["First?", "First answer."] });

    // The thread stays, and its automatic title does not change.
    const title = await db.query<{ title: string }>("select title from app.ai_threads where id = $1", [id]);
    expect(title.rows[0]?.title).toBe("Two turns");
  });
});

describe("row-level security", () => {
  it("shows the thread's rows to its owner and none to another user", async () => {
    session.userId = ann.id;
    const id = await create("Private");
    await add(id, "user", "A question.");
    await add(id, "assistant", "An answer.");

    const own = await asUser(ann.id, async (_db, c) => {
      const res = await c.query<{ n: number }>("select count(*)::int as n from app.ai_messages where thread_id = $1", [id]);
      return res.rows[0]?.n ?? 0;
    });
    const other = await asUser(ben.id, async (_db, c) => {
      const res = await c.query<{ n: number }>("select count(*)::int as n from app.ai_messages where thread_id = $1", [id]);
      return res.rows[0]?.n ?? 0;
    });
    expect(own).toBe(2);
    expect(other).toBe(0);
  });
});
