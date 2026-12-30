// Saved chats (K-743, decision 0728): a reader's threads and messages in app.ai_threads and
// app.ai_messages. Every call runs inside a transaction lib/db opened (asUser), so row-level
// security binds it; each query also names the user itself, so a missing policy and a missing
// filter would both have to fail before a row leaks (rules 15 and 16).
//
// A thread holds the question and the final answer only. Tool results, handles, code the model
// ran, and the model key are never stored here.
import type { ClientBase } from "pg";
import { AI_MODES, AI_PROVIDERS, type AiMode, type AiProvider } from "@kestrel/schema/ai";
import { ASSISTANT_MAX_STEPS } from "./client/limits";

/** Threads a user may keep, messages a thread may keep, and where the list starts to warn. */
export const MAX_THREADS = 5_000;
export const MAX_MESSAGES = 200;
export const NEAR_CAP = 4_900;
export const THREAD_PAGE = 30;
export const MESSAGE_PAGE = 50;

/** Biggest values the message route accepts (the table repeats the body's own limit). */
export const MAX_BODY_BYTES = 64 * 1024;
/** Step lines one saved message may carry; the same 500-step turn cap (K-769). */
export const MAX_STEPS = ASSISTANT_MAX_STEPS;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(v: unknown): v is string {
  return typeof v === "string" && UUID.test(v);
}

export type ThreadView = {
  id: string;
  title: string;
  updatedAt: string;
  messageCount: number;
  workspaceId: string | null;
  pinned: boolean;
};

/** One search result: a thread plus the first matched body excerpt, or null for a title match. */
export type ThreadSearchView = ThreadView & { snippet: string | null };

export type ThreadPage = {
  threads: ThreadView[];
  next: string | null;
  nearCap: boolean;
};

/** Search accepts 2 to 80 characters and returns up to 30 chat results (K-798). */
export const SEARCH_MIN = 2;
export const SEARCH_MAX = 80;
export const SEARCH_LIMIT = 30;
export const SNIPPET_MAX = 100;

export type ThreadCursor = { pinned?: boolean; updatedAt: string; id: string };

export type MessageRole = "user" | "assistant";

export type MessageView = {
  id: string;
  role: MessageRole;
  body: string;
  sources: unknown;
  steps: unknown;
  checks: unknown;
  provider: AiProvider;
  model: string;
  mode: AiMode;
  createdAt: string;
};

export type MessageInput = {
  role: MessageRole;
  body: string;
  sources: unknown[];
  steps: string[];
  checks: unknown;
  provider: AiProvider;
  model: string;
  mode: AiMode;
};

const UTC_ISO = (column: string) =>
  `to_char(${column} at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`;

function iso(value: unknown): string {
  return value instanceof Date ? value.toISOString() : (value as string);
}

/** An opaque cursor: base64url of the last row's pinned flag, updated_at, and id (K-798). */
export function encodeThreadCursor(pinned: boolean, updatedAt: string, id: string): string {
  return Buffer.from(`${pinned ? "1" : "0"}|${updatedAt}|${id}`).toString("base64url");
}

export function decodeThreadCursor(raw: string | null): ThreadCursor | null {
  if (!raw) return null;
  try {
    const parts = Buffer.from(raw, "base64url").toString("utf8").split("|");
    // The two-part form is an older cursor; it can only name a row in the unpinned group.
    const [pinned, updatedAt, id] = parts.length === 2 ? ["0", parts[0], parts[1]] : parts;
    if ((pinned !== "0" && pinned !== "1") || !updatedAt || !isUuid(id) || Number.isNaN(Date.parse(updatedAt))) {
      return null;
    }
    return { pinned: pinned === "1", updatedAt, id };
  } catch {
    return null;
  }
}

export function encodeMessageCursor(createdAt: string, id: string): string {
  return Buffer.from(`${createdAt}|${id}`).toString("base64url");
}

export function decodeMessageCursor(raw: string | null): { createdAt: string; id: string } | null {
  if (!raw) return null;
  try {
    const [createdAt, id] = Buffer.from(raw, "base64url").toString("utf8").split("|");
    if (!createdAt || !isUuid(id) || Number.isNaN(Date.parse(createdAt))) return null;
    return { createdAt, id };
  } catch {
    return null;
  }
}

/**
 * The user's threads, pinned first and then newest, one keyset page (K-798). The cursor carries
 * the pinned flag, so a page boundary inside the pinned group and one across it both resume at
 * exactly the next row. nearCap is true at 4,900 or more. The count runs only on the first page,
 * and only when it is full (K-741).
 */
export async function threadPage(
  client: ClientBase,
  userId: string,
  cursor: ThreadCursor | null,
): Promise<ThreadPage> {
  const { rows } = await client.query<
    Omit<ThreadView, "updatedAt"> & { updatedAt: Date | string }
  >(
    `select t.id, t.title, ${UTC_ISO("t.updated_at")} as "updatedAt", t.message_count as "messageCount",
            t.workspace_id as "workspaceId", t.pinned
       from app.ai_threads t
      where t.user_id = $1
        and ($2::boolean is null or (t.pinned, t.updated_at, t.id) < ($2::boolean, $3::timestamptz, $4::uuid))
      order by t.pinned desc, t.updated_at desc, t.id desc
      limit ${THREAD_PAGE + 1}`,
    [userId, cursor?.pinned ?? null, cursor?.updatedAt ?? null, cursor?.id ?? null],
  );
  const page = rows.slice(0, THREAD_PAGE).map((r) => ({ ...r, updatedAt: iso(r.updatedAt) }));
  const last = page[page.length - 1];
  const nearCap =
    cursor === null && rows.length >= THREAD_PAGE ? (await threadCount(client, userId)) >= NEAR_CAP : false;
  return {
    threads: page,
    next: rows.length > THREAD_PAGE && last ? encodeThreadCursor(last.pinned, last.updatedAt, last.id) : null,
    nearCap,
  };
}

/**
 * The user's threads whose title or any message body contains the query, case-insensitively,
 * newest first, up to 30 (K-798). The query's `%`, `_`, and `\` are escaped so they match
 * themselves. A title match has no snippet; a body match carries up to 100 characters around the
 * first one, opening with "…" when it starts inside the message (K-1042). Both the query and row-level security name the user.
 */
export async function searchThreads(client: ClientBase, userId: string, query: string): Promise<ThreadSearchView[]> {
  const pattern = `%${escapeLike(query)}%`;
  const { rows } = await client.query<Omit<ThreadSearchView, "updatedAt"> & { updatedAt: Date | string }>(
    `select t.id, t.title, ${UTC_ISO("t.updated_at")} as "updatedAt", t.message_count as "messageCount",
            t.workspace_id as "workspaceId", t.pinned,
            case
              when t.title ilike $2 escape '\\' then null
              else (
                select case when strpos(lower(m.body), lower($3)) > 41 then '…' else '' end
                       || substring(m.body from greatest(1, strpos(lower(m.body), lower($3)) - 40) for ${SNIPPET_MAX - 1})
                  from app.ai_messages m
                 where m.thread_id = t.id and m.user_id = $1
                   and m.body ilike $2 escape '\\'
                 order by m.created_at asc, m.id asc
                 limit 1)
            end as snippet
       from app.ai_threads t
      where t.user_id = $1
        and (t.title ilike $2 escape '\\'
             or exists (select 1 from app.ai_messages m
                         where m.thread_id = t.id and m.user_id = $1
                           and m.body ilike $2 escape '\\'))
      order by t.updated_at desc, t.id desc
      limit ${SEARCH_LIMIT}`,
    [userId, pattern, query],
  );
  return rows.map((r) => ({ ...r, updatedAt: iso(r.updatedAt) }));
}

/** Escape `%`, `_`, and the escape character itself for a LIKE or ILIKE pattern. */
export function escapeLike(value: string): string {
  return value.replace(/[\\%_]/g, "\\$&");
}

/** One indexed count of the user's threads, for the list's nearCap and the account row. */
export async function threadCount(client: ClientBase, userId: string): Promise<number> {
  const { rows } = await client.query<{ n: number }>(
    "select count(*)::int as n from app.ai_threads where user_id = $1",
    [userId],
  );
  return rows[0]?.n ?? 0;
}

/** The title and pin only for a thread the user may read: their own, and still a member when it names workspace data. */
export async function visibleThread(client: ClientBase, userId: string, threadId: string) {
  const { rows } = await client.query<{ id: string; title: string; pinned: boolean }>(
    "select id, title, pinned from app.ai_threads where id = $1 and user_id = $2",
    [threadId, userId],
  );
  return rows[0];
}

export type CreateThread = { title: string; workspaceId: string | null; clientId: string | null };
export type CreateResult = { ok: true; id: string } | { ok: false; reason: "forbidden" };

/**
 * Create a thread. A workspace id must name a workspace the user belongs to; a client id must be
 * the client a guest is limited to. Inserting past MAX_THREADS prunes the user's oldest thread in
 * the same transaction, under an advisory lock so two requests cannot both slip past the cap.
 */
export async function createThread(
  client: ClientBase,
  userId: string,
  input: CreateThread,
): Promise<CreateResult> {
  if (input.workspaceId !== null) {
    const { rows } = await client.query<{ clientId: string | null }>(
      "select client_id as \"clientId\" from app.memberships where user_id = $1 and workspace_id = $2",
      [userId, input.workspaceId],
    );
    const member = rows[0];
    if (!member) return { ok: false, reason: "forbidden" };
    // A guest's thread names their client; anyone else may not name a client.
    if (member.clientId !== input.clientId) return { ok: false, reason: "forbidden" };
  }
  await client.query("select pg_advisory_xact_lock(hashtext('kestrel.ai_threads:' || $1))", [userId]);
  const { rows: count } = await client.query<{ n: number }>(
    "select count(*)::int as n from app.ai_threads where user_id = $1",
    [userId],
  );
  if ((count[0]?.n ?? 0) >= MAX_THREADS) {
    // Drop the oldest unpinned thread. A pinned thread goes only when every thread is pinned.
    await client.query(
      `delete from app.ai_threads where id = (
         select id from app.ai_threads where user_id = $1
          order by pinned asc, updated_at asc, id asc limit 1)`,
      [userId],
    );
  }
  const { rows } = await client.query<{ id: string }>(
    `insert into app.ai_threads (user_id, title, workspace_id, client_id)
     values ($1, $2, $3, $4) returning id`,
    [userId, input.title, input.workspaceId, input.clientId],
  );
  return { ok: true, id: rows[0]!.id };
}

/** Rename a thread the user owns. False when no such thread (never 403: ids do not leak). */
export async function renameThread(client: ClientBase, userId: string, threadId: string, title: string): Promise<boolean> {
  const { rowCount } = await client.query(
    "update app.ai_threads set title = $3 where id = $1 and user_id = $2",
    [threadId, userId, title],
  );
  return (rowCount ?? 0) > 0;
}

/** Pin or unpin a thread the user owns. Pinning never moves updated_at (K-798). */
export async function setThreadPinned(
  client: ClientBase,
  userId: string,
  threadId: string,
  pinned: boolean,
): Promise<boolean> {
  const { rowCount } = await client.query(
    "update app.ai_threads set pinned = $3 where id = $1 and user_id = $2",
    [threadId, userId, pinned],
  );
  return (rowCount ?? 0) > 0;
}

/** Rename and/or pin one thread in one statement. False when no such thread. */
export async function updateThread(
  client: ClientBase,
  userId: string,
  threadId: string,
  fields: { title?: string; pinned?: boolean },
): Promise<boolean> {
  const sets: string[] = [];
  const values: unknown[] = [threadId, userId];
  if (fields.title !== undefined) {
    values.push(fields.title);
    sets.push(`title = $${values.length}`);
  }
  if (fields.pinned !== undefined) {
    values.push(fields.pinned);
    sets.push(`pinned = $${values.length}`);
  }
  if (sets.length === 0) return false;
  const { rowCount } = await client.query(
    `update app.ai_threads set ${sets.join(", ")} where id = $1 and user_id = $2`,
    values,
  );
  return (rowCount ?? 0) > 0;
}

/** Delete one thread and its messages (cascade). False when no such thread. */
export async function deleteThread(client: ClientBase, userId: string, threadId: string): Promise<boolean> {
  const { rowCount } = await client.query(
    "delete from app.ai_threads where id = $1 and user_id = $2",
    [threadId, userId],
  );
  return (rowCount ?? 0) > 0;
}

/** Delete every thread and message the user has, in one statement. */
export async function deleteAllThreads(client: ClientBase, userId: string): Promise<number> {
  const { rowCount } = await client.query("delete from app.ai_threads where user_id = $1", [userId]);
  return rowCount ?? 0;
}

/** One page of a thread's messages, oldest first, after the (created_at, id) cursor. */
export async function messagePage(
  client: ClientBase,
  userId: string,
  threadId: string,
  cursor: { createdAt: string; id: string } | null,
): Promise<{ messages: MessageView[]; next: string | null }> {
  const { rows } = await client.query<Omit<MessageView, "createdAt"> & { createdAt: Date | string }>(
    `select m.id, m.role, m.body, m.sources, m.steps, m.checks, m.provider, m.model, m.mode,
            ${UTC_ISO("m.created_at")} as "createdAt"
       from app.ai_messages m
      where m.thread_id = $1 and m.user_id = $2
        and ($3::timestamptz is null or (m.created_at, m.id) > ($3::timestamptz, $4::uuid))
      order by m.created_at asc, m.id asc
      limit ${MESSAGE_PAGE + 1}`,
    [threadId, userId, cursor?.createdAt ?? null, cursor?.id ?? null],
  );
  const page = rows.slice(0, MESSAGE_PAGE).map((r) => ({ ...r, createdAt: iso(r.createdAt) }));
  const last = page[page.length - 1];
  return {
    messages: page,
    next: rows.length > MESSAGE_PAGE && last ? encodeMessageCursor(last.createdAt, last.id) : null,
  };
}

export type AddResult = { ok: true; id: string } | { ok: false; reason: "not_found" | "thread_full" };

/**
 * Add a question, an answer, or both, and bump the thread's updated_at and message_count in the same
 * transaction: all of them or none. A message past the 200th is refused; a thread the user cannot see
 * is not found. Messages are read by time, so each is a microsecond after the one before it.
 */
export async function addMessages(
  client: ClientBase,
  userId: string,
  threadId: string,
  messages: readonly MessageInput[],
): Promise<AddResult> {
  await client.query("select pg_advisory_xact_lock(hashtext('kestrel.ai_messages:' || $1))", [threadId]);
  const { rows } = await client.query<{ messageCount: number }>(
    `select message_count as "messageCount" from app.ai_threads
      where id = $1 and user_id = $2 for update`,
    [threadId, userId],
  );
  const thread = rows[0];
  if (!thread) return { ok: false, reason: "not_found" };
  if (thread.messageCount + messages.length > MAX_MESSAGES) return { ok: false, reason: "thread_full" };
  let id = "";
  for (const [n, message] of messages.entries()) {
    const inserted = await client.query<{ id: string }>(
      `insert into app.ai_messages
         (thread_id, user_id, role, body, sources, steps, checks, provider, model, mode, created_at)
       values ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb, $8, $9, $10, now() + $11 * interval '1 microsecond')
       returning id`,
      [
        threadId,
        userId,
        message.role,
        message.body,
        JSON.stringify(message.sources),
        JSON.stringify(message.steps),
        message.checks === null ? null : JSON.stringify(message.checks),
        message.provider,
        message.model,
        message.mode,
        n,
      ],
    );
    id = inserted.rows[0]!.id;
  }
  await client.query(
    "update app.ai_threads set updated_at = now(), message_count = message_count + $2 where id = $1",
    [threadId, messages.length],
  );
  return { ok: true, id };
}

/** The closed value sets a message route checks, re-exported from the schema. */
export { AI_MODES, AI_PROVIDERS };

export type DropResult = "deleted" | "no_pair" | "not_found";

/**
 * Drop a thread's final question and answer, so a regenerated or edited last turn replaces its
 * saved pair instead of stacking a second one (K-798). One transaction: the thread's count falls
 * by two and its `updated_at` moves to now. Only the pair at the end goes; a thread whose last two
 * messages are not a user then an assistant message is refused with `no_pair`, and another user's
 * thread is `not_found` (ids never leak a 403).
 */
export async function dropLastPair(
  client: ClientBase,
  userId: string,
  threadId: string,
): Promise<DropResult> {
  await client.query("select pg_advisory_xact_lock(hashtext('kestrel.ai_messages:' || $1))", [threadId]);
  const { rows: threads } = await client.query<{ messageCount: number }>(
    `select message_count as "messageCount" from app.ai_threads
      where id = $1 and user_id = $2 for update`,
    [threadId, userId],
  );
  if (!threads[0]) return "not_found";
  const { rows } = await client.query<{ id: string; role: MessageRole }>(
    `select id, role from app.ai_messages
      where thread_id = $1 and user_id = $2
      order by created_at desc, id desc
      limit 2`,
    [threadId, userId],
  );
  const [answer, question] = rows;
  if (!answer || !question || answer.role !== "assistant" || question.role !== "user") return "no_pair";
  await client.query(
    "delete from app.ai_messages where id = any($1::uuid[]) and thread_id = $2 and user_id = $3",
    [[answer.id, question.id], threadId, userId],
  );
  await client.query(
    `update app.ai_threads
        set message_count = message_count - 2, updated_at = now()
      where id = $1 and user_id = $2`,
    [threadId, userId],
  );
  return "deleted";
}
