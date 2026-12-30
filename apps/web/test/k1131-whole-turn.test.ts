// K-1131 (decision 0953): a finished turn is one write. The chat, its question and its answer are all
// saved or none is, the answer always reads after the question, and a page opened before this still
// saves one message at a time.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { MAX_MESSAGES } from "@/lib/assistant/history";
import { admin, cleanup, makeUser, tag } from "./fixtures";

const session: { userId: string | null } = { userId: null };
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));
const { POST: createPost } = await import("@/app/api/assistant/threads/route");
const { GET: messagesGet, POST: messagePost } = await import("@/app/api/assistant/threads/[id]/messages/route");

const t = tag();
let db: Client;
let ann: { id: string };
let ben: { id: string };
const at = (id: string) => ({ params: Promise.resolve({ id }) });
const post = (body: unknown, key?: string) =>
  new Request("http://localhost/api/assistant/threads", { method: "POST", headers: { "content-type": "application/json", ...(key ? { "x-ai-key": key } : {}) }, body: JSON.stringify(body) });
const message = (role: string, body: string) => ({ role, body, sources: [], steps: [], checks: null, provider: "anthropic", model: "claude-haiku-5-5", mode: "byok" });
const turn = (n: number) => [message("user", `Question ${n}`), message("assistant", `Answer ${n}`)];
const threads = async (title: string) => (await db.query<{ n: number }>("select message_count as n from app.ai_threads where user_id = $1 and title = $2", [ann.id, title])).rows;
const create = async (title: string, messages?: unknown) => createPost(post({ title, messages }));

beforeAll(async () => {
  [ann, ben] = await Promise.all([makeUser(t, "Ann"), makeUser(t, "Ben")]);
  db = await admin();
  session.userId = ann.id;
});
afterAll(async () => {
  await db.query("delete from app.ai_threads where user_id = any($1::uuid[])", [[ann.id, ben.id]]);
  await db.end();
  await cleanup(t);
});

describe("a finished turn", () => {
  it("is saved with its new chat, and later ones after it, each answer under its question", async () => {
    const res = await create("Whole", turn(0));
    const { id, saved } = (await res.json()) as { id: string; saved: number };
    expect([res.status, saved]).toEqual([200, 2]);
    // Ids made in one millisecond sort at random, so the order has to come from the time.
    for (let n = 1; n <= 20; n++) expect((await messagePost(post({ messages: turn(n) }), at(id))).status).toBe(200);
    const page = (await (await messagesGet(new Request("http://localhost/x"), at(id))).json()) as { messages: { body: string }[] };
    expect(page.messages.map((m) => m.body)).toEqual(Array.from({ length: 21 }, (_, n) => [`Question ${n}`, `Answer ${n}`]).flat());
    expect(await threads("Whole")).toEqual([{ n: 42 }]);
  });

  it("leaves nothing behind when half of it is refused", async () => {
    const bad = [
      [message("user", "Q"), { ...message("assistant", "A"), model: "" }],
      [message("user", "Q")],
      [message("assistant", "A"), message("user", "Q")],
      "text",
    ];
    for (const messages of bad) expect((await create("Half", messages)).status).toBe(400);
    expect(await threads("Half")).toEqual([]);
  });

  it("does not go over the limit of a chat, nor into another reader's", async () => {
    const { id } = (await (await create("Full", turn(0))).json()) as { id: string };
    await db.query("update app.ai_threads set message_count = $2 where id = $1", [id, MAX_MESSAGES - 1]);
    expect((await messagePost(post({ messages: turn(1) }), at(id))).status).toBe(409);
    const { rows } = await db.query("select 1 from app.ai_messages where thread_id = $1", [id]);
    expect(rows).toHaveLength(2);
    session.userId = ben.id;
    expect((await messagePost(post({ messages: turn(1) }), at(id))).status).toBe(404);
    session.userId = ann.id;
  });

  it("never holds the reader's key", async () => {
    const res = await createPost(post({ title: "Key", messages: [message("user", "Q"), message("assistant", "sk-SENTINEL")] }, "sk-SENTINEL"));
    expect(res.status).toBe(400);
    expect(await threads("Key")).toEqual([]);
  });

  it("still takes one message at a time from a page opened earlier", async () => {
    const { id, saved } = (await (await create("Earlier page")).json()) as { id: string; saved: number };
    expect(saved).toBe(0);
    for (const m of turn(0)) expect((await messagePost(post(m), at(id))).status).toBe(200);
    expect(await threads("Earlier page")).toEqual([{ n: 2 }]);
  });
});
