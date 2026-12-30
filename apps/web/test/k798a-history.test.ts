// K-798 saved chats against the local database: pinned chats come first and the keyset page
// crosses the pinned boundary without a repeat, a pin leaves updated_at alone, the prune spares a
// pinned chat until every chat is pinned, and search matches titles and bodies for one user only,
// escapes %, and returns a short snippet.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import {
  MAX_THREADS,
  createThread,
  decodeThreadCursor,
  searchThreads,
  setThreadPinned,
  threadPage,
} from "@/lib/assistant/history";
import { createThreadList } from "@/lib/assistant/client/history";
import { admin, cleanup, makeUser, tag } from "./fixtures";

const t = tag();
let db: Client;
type U = { id: string; email: string };
let alice: U;
let bob: U;
let prune: U;
let pinnedOnly: U;
let searcher: U;

async function addThread(
  userId: string,
  title: string,
  over: { pinned?: boolean; updatedAt?: string } = {},
): Promise<string> {
  const { rows } = await db.query<{ id: string }>(
    `insert into app.ai_threads (user_id, title, pinned, updated_at)
     values ($1, $2, $3, coalesce($4::timestamptz, now())) returning id`,
    [userId, title, over.pinned ?? false, over.updatedAt ?? null],
  );
  return rows[0]!.id;
}

async function addMessage(threadId: string, userId: string, body: string, at: string): Promise<void> {
  await db.query(
    `insert into app.ai_messages (thread_id, user_id, role, body, provider, model, mode, created_at)
     values ($1, $2, 'user', $3, 'anthropic', 'm', 'byok', $4)`,
    [threadId, userId, body, at],
  );
}

beforeAll(async () => {
  db = await admin();
  [alice, bob, prune, pinnedOnly, searcher] = (await Promise.all(
    ["Alice", "Bob", "Prune", "Pinned", "Search"].map((name) => makeUser(t, name)),
  )) as [U, U, U, U, U];
});

afterAll(async () => {
  await db.query("delete from app.ai_threads where user_id = any($1::uuid[])", [
    [alice.id, bob.id, prune.id, pinnedOnly.id, searcher.id],
  ]);
  await db.end();
  await cleanup(t);
});

describe("pinned order and keyset paging", () => {
  it("keeps pinned chats first and pages across the pinned boundary without repeats", async () => {
    await db.query(
      `insert into app.ai_threads (user_id, title, pinned, updated_at)
       select $1, 'pinned ' || n, true, now() - (n || ' minutes')::interval
         from generate_series(1, 35) n`,
      [alice.id],
    );
    await db.query(
      `insert into app.ai_threads (user_id, title, pinned, updated_at)
       select $1, 'unpinned ' || n, false, now() + (n || ' minutes')::interval
         from generate_series(1, 10) n`,
      [alice.id],
    );
    const first = await asUser(alice.id, (_db, c) => threadPage(c, alice.id, null));
    expect(first.threads).toHaveLength(30);
    expect(first.threads.every((thread) => thread.pinned)).toBe(true);
    expect(first.next).toBeTruthy();

    const cursor = decodeThreadCursor(first.next);
    expect(cursor).not.toBeNull();
    expect(cursor!.pinned).toBe(true);
    const second = await asUser(alice.id, (_db, c) => threadPage(c, alice.id, cursor));
    expect(second.threads).toHaveLength(15);
    expect(second.threads.slice(0, 5).every((thread) => thread.pinned)).toBe(true);
    expect(second.threads.slice(5).every((thread) => !thread.pinned)).toBe(true);

    const ids = [...first.threads, ...second.threads].map((thread) => thread.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (let i = 1; i < second.threads.length; i += 1) {
      const before = second.threads[i - 1]!;
      const after = second.threads[i]!;
      if (before.pinned === after.pinned) expect(before.updatedAt >= after.updatedAt).toBe(true);
    }
  });

  it("does not move updated_at when a chat is pinned", async () => {
    const id = await addThread(alice.id, "Pin only", { updatedAt: "2026-12-01T00:00:00.000Z" });
    const ok = await asUser(alice.id, (_db, c) => setThreadPinned(c, alice.id, id, true));
    expect(ok).toBe(true);
    const { rows } = await db.query<{ pinned: boolean; updatedAt: Date }>(
      'select pinned, updated_at as "updatedAt" from app.ai_threads where id = $1',
      [id],
    );
    expect(rows[0]!.pinned).toBe(true);
    expect(rows[0]!.updatedAt.toISOString()).toBe("2026-12-01T00:00:00.000Z");
  });

  it("moves a row to the top in the client list without a refetch", async () => {
    const older = {
      id: "00000000-0000-4000-8000-00000000c001",
      title: "Older",
      updatedAt: "2026-12-01T00:00:00.000Z",
      messageCount: 2,
      workspaceId: null,
      pinned: false,
    };
    const newer = { ...older, id: "00000000-0000-4000-8000-00000000c002", title: "Newer", updatedAt: "2026-12-02T00:00:00.000Z" };
    const fetcher = (async () =>
      Response.json({ threads: [newer, older], next: null, nearCap: false })) as unknown as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);
    list.show();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(list.state.threads.map((thread) => thread.title)).toEqual(["Newer", "Older"]);
    list.pin(older.id, true);
    expect(list.state.threads.map((thread) => thread.title)).toEqual(["Older", "Newer"]);
    expect(list.state.threads[0]!.pinned).toBe(true);
  });
});

describe("the oldest-thread prune", () => {
  it("removes an unpinned chat first, even when a pinned chat is older", async () => {
    await db.query(
      `insert into app.ai_threads (user_id, title, pinned, updated_at)
       select $1, 'old pinned', true, now() - interval '100 years'
        where not exists (select 1 from app.ai_threads where user_id = $1 and title = 'old pinned')`,
      [prune.id],
    );
    await db.query(
      `insert into app.ai_threads (user_id, title, pinned, updated_at)
       select $1, 'unpinned ' || n, false, now() - (n || ' seconds')::interval
         from generate_series(1, $2) n`,
      [prune.id, MAX_THREADS - 1],
    );
    await asUser(prune.id, (_db, c) =>
      createThread(c, prune.id, { title: "the new one", workspaceId: null, clientId: null }),
    );
    const { rows } = await db.query<{ pinned: boolean; title: string }>(
      "select pinned, title from app.ai_threads where user_id = $1",
      [prune.id],
    );
    expect(rows).toHaveLength(MAX_THREADS);
    expect(rows.some((row) => row.pinned && row.title === "old pinned")).toBe(true);
  });

  it("removes the oldest pinned chat only when every chat is pinned", async () => {
    const { rows: oldest } = await db.query<{ id: string }>(
      `insert into app.ai_threads (user_id, title, pinned, updated_at)
       select $1, 'pinned ' || n, true, now() - (n || ' seconds')::interval
         from generate_series(1, $2) n
       returning id`,
      [pinnedOnly.id, MAX_THREADS],
    );
    const { rows: before } = await db.query<{ id: string }>(
      "select id from app.ai_threads where user_id = $1 order by updated_at asc limit 1",
      [pinnedOnly.id],
    );
    await asUser(pinnedOnly.id, (_db, c) =>
      createThread(c, pinnedOnly.id, { title: "the new one", workspaceId: null, clientId: null }),
    );
    const { rows } = await db.query<{ n: number; pinned: number }>(
      "select count(*)::int as n, count(*) filter (where pinned)::int as pinned from app.ai_threads where user_id = $1",
      [pinnedOnly.id],
    );
    // The new chat starts unpinned, so the room it made came from the oldest pinned chat.
    expect(rows[0]).toEqual({ n: MAX_THREADS, pinned: MAX_THREADS - 1 });
    const { rows: after } = await db.query<{ id: string }>(
      "select id from app.ai_threads where id = $1",
      [before[0]!.id],
    );
    expect(after).toEqual([]);
    expect(oldest.length).toBe(MAX_THREADS);
  });
});

describe("search", () => {
  it("matches a title or a body, newest first, with a body snippet", async () => {
    const titleId = await addThread(searcher.id, "Housing levy vote", { updatedAt: "2026-12-01T10:00:00.000Z" });
    await addMessage(titleId, searcher.id, "Nothing relevant here.", "2026-12-01T10:00:00.000Z");
    const bodyId = await addThread(searcher.id, "Budget question", { updatedAt: "2026-12-02T10:00:00.000Z" });
    await addMessage(
      bodyId,
      searcher.id,
      `${"word ".repeat(30)}the housing levy passed the House ${"after ".repeat(30)}`,
      "2026-12-02T10:00:00.000Z",
    );
    const rows = await asUser(searcher.id, (_db, c) => searchThreads(c, searcher.id, "housing"));
    expect(rows.map((row) => row.id)).toEqual([bodyId, titleId]);
    expect(rows[0]!.snippet).toContain("housing levy");
    // Cut out of the message, so it says so (K-1042).
    expect(rows[0]!.snippet!.startsWith("…")).toBe(true);
    expect(rows[0]!.snippet!.length).toBeLessThanOrEqual(100);
    expect(rows[1]!.snippet).toBeNull();
  });

  it("treats % and _ as literal characters", async () => {
    const percent = await addThread(searcher.id, "Rate change", { updatedAt: "2026-12-03T10:00:00.000Z" });
    await addMessage(percent, searcher.id, "The rate rose 100% this year.", "2026-12-03T10:00:00.000Z");
    const thousand = await addThread(searcher.id, "A vote", { updatedAt: "2026-12-03T09:00:00.000Z" });
    await addMessage(thousand, searcher.id, "A 1000 vote.", "2026-12-03T09:00:00.000Z");
    const snake = await addThread(searcher.id, "Snake", { updatedAt: "2026-12-03T08:00:00.000Z" });
    await addMessage(snake, searcher.id, "The snake_case name.", "2026-12-03T08:00:00.000Z");

    const percentRows = await asUser(searcher.id, (_db, c) => searchThreads(c, searcher.id, "100%"));
    expect(percentRows.map((row) => row.id)).toEqual([percent]);
    const snakeRows = await asUser(searcher.id, (_db, c) => searchThreads(c, searcher.id, "e_c"));
    expect(snakeRows.map((row) => row.id)).toEqual([snake]);
  });

  it("never returns another user's chats", async () => {
    const mine = await addThread(searcher.id, "Shared word", { updatedAt: "2026-12-04T10:00:00.000Z" });
    const theirs = await addThread(bob.id, "Shared word", { updatedAt: "2026-12-05T10:00:00.000Z" });
    await addMessage(theirs, bob.id, "Shared word in a body.", "2026-12-05T10:00:00.000Z");
    const rows = await asUser(searcher.id, (_db, c) => searchThreads(c, searcher.id, "Shared word"));
    expect(rows.map((row) => row.id)).toEqual([mine]);
  });

  it("returns at most 30 chats", async () => {
    const rows = await db.query<{ id: string }>(
      `insert into app.ai_threads (user_id, title, updated_at)
       select $1, 'Limit ' || n, now() - (n || ' seconds')::interval
         from generate_series(1, 35) n
       returning id`,
      [searcher.id],
    );
    expect(rows.rowCount).toBe(35);
    const found = await asUser(searcher.id, (_db, c) => searchThreads(c, searcher.id, "Limit"));
    expect(found).toHaveLength(30);
  });
});
