// The browser's side of the saved chats (K-743): the thread list, one thread's messages, and the
// one post that follows a finished turn. Everything here runs in the lazy drawer chunk;
// no first-load file imports it.
//
// A saved message holds the question or the final answer only. Tool results, handles, code, and
// the reader's model key are never part of a body, so a save can fail without touching the chat.
import { chartsOf } from "../chart";
import { parseAssistantSubject } from "../rules";
import type { AiMode, AiProvider } from "@kestrel/schema/ai";
import type { AssistantChecksView, AssistantMessage } from "./turn";

/** A new chat's automatic title: 60 characters or fewer, cut cleanly at a word (K-798). */
export const THREAD_TITLE_MAX = 60;

export type ThreadSummary = {
  id: string;
  title: string;
  updatedAt: string;
  messageCount: number;
  workspaceId: string | null;
  pinned?: boolean;
  snippet?: string | null;
};

export type ThreadSearchResult = ThreadSummary & { snippet: string | null };

export type ThreadPage = {
  threads: ThreadSummary[];
  next: string | null;
  nearCap: boolean;
};

export type SavedMessage = {
  id: string;
  role: "user" | "assistant";
  body: string;
  sources: { href: string; label: string }[];
  steps: string[];
  checks: AssistantChecksView | null;
  provider: AiProvider;
  model: string;
  mode: AiMode;
  createdAt: string;
};

export type SavedTurn = {
  subjectTitle?: string;
  question: string;
  answer: string;
  checks: AssistantChecksView;
  steps: string[];
  sources: { href: string; label: string }[];
  provider: AiProvider;
  model: string;
  mode: AiMode;
};

export type WorkspaceFields = { workspaceId: string | null; clientId: string | null };

export type ThreadListState = {
  status: "idle" | "loading" | "ready" | "error" | "session";
  threads: ThreadSummary[];
  next: string | null;
  nearCap: boolean;
};

export const EMPTY_THREAD_LIST: ThreadListState = {
  status: "idle",
  threads: [],
  next: null,
  nearCap: false,
};

/** Use the page subject only for a follow-up that would otherwise lose its referent. */
export function chatTitle(question: string, subject?: string): string {
  const text = question.trim().replace(/^[a-z]/, letter => letter.toUpperCase());
  return threadTitle(subject ? text.replace(/\b(?:it|this bill)\b/i, () => subject) : text);
}

/**
 * A stored title that is still the raw question (it ends with "?") gets the page subject, so a
 * follow-up such as "who sponsored it?" reads "Who sponsored HB 1000?" in the list (K-887).
 */
export function storedTitle(title: string, subject?: string): string {
  return title.endsWith("?") ? chatTitle(title, subject) : title;
}

/**
 * A title is the first question (K-798): whitespace collapsed, the first 60 characters, cut back
 * to the last word if the cut lands inside one (unless that leaves under 20 characters), trailing
 * punctuation and spaces removed, and an ellipsis added only when text was cut. No model call.
 */
export function threadTitle(question: string): string {
  const text = question.replace(/\s+/g, " ").trim();
  if (!text) return "";
  const chars = Array.from(text);
  if (chars.length <= THREAD_TITLE_MAX) return text;

  let cut = chars.slice(0, THREAD_TITLE_MAX);
  const next = chars[THREAD_TITLE_MAX];
  const last = cut[cut.length - 1];
  if (next && last && !/\s/u.test(next) && !/\s/u.test(last)) {
    const space = cut.findLastIndex((char) => /\s/u.test(char));
    if (space >= 20) cut = cut.slice(0, space + 1);
  }
  let out = cut.join("").replace(/[\s.,;:!?…]+$/u, "");
  if (!out) out = cut.join("").trim();
  // Keep the ellipsis inside the 60-character budget.
  const body = Array.from(out);
  if (body.length >= THREAD_TITLE_MAX) out = body.slice(0, THREAD_TITLE_MAX - 1).join("");
  return `${out}…`;
}

/**
 * The workspace fields a workspace page sends with a new thread. A page outside /w/ sends none, so
 * a public chat is never tagged with workspace data. The server still verifies the membership.
 */
export function workspaceFields(pathname: string, read: (name: "workspaceId" | "clientId") => string | null): WorkspaceFields {
  if (!/^\/w\/[^/?#]+/.test(pathname)) return { workspaceId: null, clientId: null };
  const workspaceId = read("workspaceId");
  return { workspaceId, clientId: workspaceId ? read("clientId") : null };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function links(value: unknown): { href: string; label: string }[] {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (item): item is { href: string; label: string } =>
      isRecord(item) && typeof item.href === "string" && typeof item.label === "string",
  );
}

function checksOf(value: unknown): AssistantChecksView | null {
  if (!isRecord(value) || !isRecord(value.links) || !isRecord(value.numbers)) return null;
  if (!Array.isArray(value.links.unverified) || !Array.isArray(value.numbers.missing)) return null;
  const subject = parseAssistantSubject(value.subject);
  const charts = chartsOf(value.charts);
  return {
    ...(subject && isRecord(value.subject) ? { subject: {
      ...subject,
      state: typeof value.subject.state === "string" ? value.subject.state : undefined,
      workspace: typeof value.subject.workspace === "string" ? value.subject.workspace : undefined,
    } } : {}),
    ok: value.ok === true,
    nonEmpty: value.nonEmpty === true,
    links: {
      checked: typeof value.links.checked === "number" ? value.links.checked : 0,
      unverified: strings(value.links.unverified),
    },
    numbers: {
      checked: typeof value.numbers.checked === "number" ? value.numbers.checked : 0,
      missing: strings(value.numbers.missing),
    },
    voteWords: value.voteWords === true,
    ...(charts.length ? { charts } : {}),
  };
}

function threadOf(value: unknown): ThreadSummary | null {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.title !== "string") return null;
  return {
    id: value.id,
    title: value.title,
    updatedAt: typeof value.updatedAt === "string" ? value.updatedAt : new Date(0).toISOString(),
    messageCount: typeof value.messageCount === "number" ? value.messageCount : 0,
    workspaceId: typeof value.workspaceId === "string" ? value.workspaceId : null,
    pinned: value.pinned === true,
    snippet: typeof value.snippet === "string" ? value.snippet : null,
  };
}

function pageOf(value: unknown): ThreadPage {
  if (!isRecord(value)) return { threads: [], next: null, nearCap: false };
  return {
    threads: Array.isArray(value.threads) ? value.threads.map(threadOf).filter((t): t is ThreadSummary => t !== null) : [],
    next: typeof value.next === "string" ? value.next : null,
    nearCap: value.nearCap === true,
  };
}

function messageOf(value: unknown): SavedMessage | null {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.body !== "string") return null;
  if (value.role !== "user" && value.role !== "assistant") return null;
  return {
    id: value.id,
    role: value.role,
    body: value.body,
    sources: links(value.sources),
    steps: strings(value.steps),
    checks: checksOf(value.checks),
    provider: (typeof value.provider === "string" ? value.provider : "anthropic") as AiProvider,
    model: typeof value.model === "string" ? value.model : "",
    mode: (value.mode === "on_device" ? "on_device" : "byok") as AiMode,
    createdAt: typeof value.createdAt === "string" ? value.createdAt : new Date(0).toISOString(),
  };
}

function postJson(body: unknown): RequestInit {
  return { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) };
}

/** One message body; never a key, a tool result, a handle, or code. */
export function messageBody(
  role: "user" | "assistant",
  turn: SavedTurn,
  body: string,
  sources: { href: string; label: string }[],
  steps: string[],
  checks: AssistantChecksView | null,
): Record<string, unknown> {
  return {
    role,
    body,
    sources,
    steps,
    checks,
    provider: turn.provider,
    model: turn.model,
    mode: turn.mode,
  };
}

/** Browsers finish at most 64 KB of requests for a page that has closed. */
const KEEPALIVE_BYTES = 60 * 1024;

/** A save the browser finishes even when the reader leaves the page as it starts. */
function postLasting(body: unknown): RequestInit {
  const init = postJson(body);
  return { ...init, keepalive: new TextEncoder().encode(String(init.body)).byteLength <= KEEPALIVE_BYTES };
}

/** POST one message pair after a done turn, creating the thread on the first saved turn. */
export class ChatWriter {
  private thread: string | null;
  private queue: Promise<boolean> = Promise.resolve(true);

  constructor(thread: string | null = null) {
    this.thread = thread;
  }

  get threadId(): string | null {
    return this.thread;
  }

  /** Continue an existing thread chosen from the list. */
  adopt(thread: string | null): void {
    this.thread = thread;
  }

  /** Start a new conversation; the next done turn creates a thread. */
  reset(): void {
    this.thread = null;
  }

  /**
   * Save one finished turn. Saves run in order, so a quick second turn waits for the first turn's
   * thread id instead of creating a second thread. False is the one quiet note on that turn.
   */
  save(fetcher: typeof fetch, turn: SavedTurn, fields: WorkspaceFields): Promise<boolean> {
    const next = this.queue.then(
      () => this.write(fetcher, turn, fields),
      () => this.write(fetcher, turn, fields),
    );
    this.queue = next.catch(() => false);
    return next;
  }

  private async write(fetcher: typeof fetch, turn: SavedTurn, fields: WorkspaceFields): Promise<boolean> {
    // The question and the answer go together, with the chat itself on its first turn (K-1131): sent one
    // after another, a reader who left as the answer came kept a chat with the question alone.
    const messages = [
      messageBody("user", turn, turn.question, [], [], null),
      messageBody("assistant", turn, turn.answer, turn.sources, turn.steps, turn.checks),
    ];
    try {
      if (this.thread) return (await fetcher(`/api/assistant/threads/${this.thread}/messages`, postLasting({ messages }))).ok;
      const title = chatTitle(turn.question, turn.subjectTitle);
      if (!title) return false;
      const created = await fetcher(
        "/api/assistant/threads",
        postLasting({ title, workspaceId: fields.workspaceId, clientId: fields.clientId, messages }),
      );
      if (!created.ok) return false;
      const data = (await created.json().catch(() => null)) as { id?: unknown; saved?: unknown } | null;
      if (!data || typeof data.id !== "string") return false;
      this.thread = data.id;
      return data.saved === messages.length;
    } catch {
      return false;
    }
  }
}

/**
 * A search excerpt as plain text. It is cut out of a message, so it can open inside a word or a
 * link: what is left of that address, or that part of a word, goes (K-1042). A link keeps its label
 * and loses its address, whole or cut off, and list items are parted by a middle dot. The words
 * searched for (`query`) are never part of what goes with a cut word, and the excerpt starts at a
 * word close enough before them that they show in its two lines (K-1046).
 */
export function plainSnippet(text: string | null, query = ""): string | null {
  if (!text) return null;
  const cut = text.startsWith("…");
  let clean = cut ? text.slice(1) : text;
  if (cut) {
    // "26/hb-2695) (in committee)" opens inside an address; "ouse Bill" and "bel](/x) y" in words.
    const address = /^[^\s()[\]]*\)/.exec(clean);
    const word = /^\S*\s+(?=\S)/.exec(clean)?.[0] ?? "";
    const found = query.trim().toLowerCase();
    if (address) clean = clean.slice(address[0].length);
    else if (!found || !word.toLowerCase().includes(found.split(/\s+/)[0]!)) clean = clean.slice(word.length);
  }
  clean = clean
    .replace(/\[([^\]]+)\]\([^)]*\)?/g, "$1")
    .replace(/\]\([^\s)]*\)?/g, "")
    .replace(/[*_`~]+/g, "")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^\s*[-•]\s+/, "")
    .replace(/\s*\n\s*[-•]\s+/g, " · ")
    .replace(/\s+/g, " ")
    .trim();
  if (!clean) return null;
  const lead = matchLead(clean, query, cut);
  if (lead > 0) return `…${clean.slice(lead)}`;
  return cut ? `…${clean}` : clean;
}

/** At most this many characters come before the match, about one line of the drawer's excerpt. */
export const SNIPPET_LEAD = 24;

/**
 * Where an excerpt should start so the matched word shows in its two lines (K-1046): at a word, at
 * most SNIPPET_LEAD characters before the word that holds the match. A match inside a word the cut
 * opened in (the word's start is not in the excerpt) starts at the match itself. 0 keeps the start.
 */
function matchLead(clean: string, query: string, cut: boolean): number {
  const found = query.trim().toLowerCase().split(/\s+/)[0];
  if (!found) return 0;
  const at = clean.toLowerCase().indexOf(found);
  if (at < 0) return 0;
  const space = clean.lastIndexOf(" ", at - 1);
  // The word that holds the match starts after the last space before it, or at the excerpt's start.
  if (space < 0) return cut && at > 0 ? at : 0;
  const word = space + 1;
  if (word <= SNIPPET_LEAD) return 0;
  // The first word that starts within SNIPPET_LEAD characters of the matched word.
  const from = clean.indexOf(" ", word - SNIPPET_LEAD - 1);
  return from >= 0 && from < word ? from + 1 : word;
}

/**
 * Thrown when the reader's session is gone: a 401 on the saved-chats list or search that survives
 * the one retry. The drawer shows "Your session ended" with a Sign in link, never an empty list.
 */
export class SessionEndedError extends Error {
  constructor() {
    super("session ended");
    this.name = "SessionEndedError";
  }
}

/** How long to wait before the one retry of a 401, so a refresh already in flight can land. */
const RETRY_AFTER_401_MS = 500;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** One GET; a 401 waits a moment and tries once more, in case a refresh is already in flight. */
async function getOnce(fetcher: typeof fetch, path: string): Promise<Response> {
  const first = await fetcher(path, { method: "GET" });
  if (first.status !== 401) return first;
  await sleep(RETRY_AFTER_401_MS);
  return fetcher(path, { method: "GET" });
}

/** A 200 whose body is not a `{ threads: [...] }` shape: a response-contract failure, not an empty list. */
function invalidResponse(): Error {
  return new Error("invalid thread response");
}

/** The first (or next) page of the reader's threads, newest first. */
export async function loadThreadPage(fetcher: typeof fetch, cursor: string | null): Promise<ThreadPage> {
  const path = cursor
    ? `/api/assistant/threads?cursor=${encodeURIComponent(cursor)}`
    : "/api/assistant/threads";
  const res = await getOnce(fetcher, path);
  if (res.status === 401) throw new SessionEndedError();
  if (!res.ok) throw new Error(String(res.status));
  const data = (await res.json()) as unknown;
  // A malformed 200 must look like a failure, never "No saved chats yet." (K-887 review).
  if (!isRecord(data) || !Array.isArray(data.threads)) throw invalidResponse();
  return pageOf(data);
}

/** Chats whose title or any message body matches, newest first, with a body snippet (K-798). */
export async function loadThreadSearch(fetcher: typeof fetch, query: string): Promise<ThreadSearchResult[]> {
  const res = await getOnce(fetcher, `/api/assistant/threads?q=${encodeURIComponent(query)}`);
  if (res.status === 401) throw new SessionEndedError();
  if (!res.ok) throw new Error(String(res.status));
  const data = (await res.json()) as unknown;
  if (!isRecord(data) || !Array.isArray(data.threads)) throw invalidResponse();
  return data.threads
    .map(threadOf)
    .filter((t): t is ThreadSummary => t !== null)
    .map((t) => ({ ...t, snippet: plainSnippet(t.snippet ?? null, query) }));
}

/** Every page of one thread's messages, oldest first (at most 200 rows). */
export async function loadThreadMessages(fetcher: typeof fetch, threadId: string): Promise<SavedMessage[]> {
  return (await loadThread(fetcher, threadId)).messages;
}

/** A direct link may point outside the loaded sidebar page. */
export async function loadThread(fetcher: typeof fetch, threadId: string) {
  let thread: ThreadSummary | null = null;
  const out: SavedMessage[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < 10; page += 1) {
    const path = cursor
      ? `/api/assistant/threads/${threadId}/messages?cursor=${encodeURIComponent(cursor)}`
      : `/api/assistant/threads/${threadId}/messages`;
    const res = await fetcher(path, { method: "GET" });
    if (!res.ok) throw new Error(String(res.status));
    const data = (await res.json()) as unknown;
    if (page === 0 && isRecord(data)) thread = threadOf(data.thread);
    const rows = isRecord(data) && Array.isArray(data.messages) ? data.messages : [];
    out.push(...rows.map(messageOf).filter((m): m is SavedMessage => m !== null));
    cursor = isRecord(data) && typeof data.next === "string" ? data.next : null;
    if (!cursor) break;
  }
  return { thread, messages: out };
}

/** The conversation the next turn sends: every saved message, oldest first. */
export function messageContext(messages: readonly SavedMessage[]): AssistantMessage[] {
  return messages.map((message) => ({ role: message.role, text: message.body }));
}

/**
 * Drop a thread's last saved question and answer (K-798), before Regenerate or Edit runs the same
 * turn again. False keeps the turn running; the caller shows the existing save-failed note.
 */
export async function dropLastPair(fetcher: typeof fetch, threadId: string): Promise<boolean> {
  try {
    const res = await fetcher(`/api/assistant/threads/${threadId}/messages/last`, { method: "DELETE" });
    return res.ok;
  } catch {
    return false;
  }
}

export type PastTurn = {
  id: string;
  question: string;
  steps: string[];
  draft: string;
  answer: string;
  checks: AssistantChecksView | null;
  running: boolean;
  stopped: boolean;
  error: null;
  model: string;
  asOf: string | null;
  sources: { href: string; label: string }[];
};

/** One question and its answer as a past turn; a lone message still draws as a turn. */
export function turnViews(messages: readonly SavedMessage[]): PastTurn[] {
  const out: PastTurn[] = [];
  let open: PastTurn | null = null;
  for (const message of messages) {
    if (message.role === "user") {
      if (open) out.push(open);
      open = {
        id: message.id,
        question: message.body,
        steps: [],
        draft: "",
        answer: "",
        checks: null,
        running: false,
        stopped: false,
        error: null,
        model: "",
        asOf: null,
        sources: [],
      };
      continue;
    }
    if (!open) {
      open = {
        id: message.id,
        question: "",
        steps: [],
        draft: "",
        answer: "",
        checks: null,
        running: false,
        stopped: false,
        error: null,
        model: "",
        asOf: null,
        sources: [],
      };
    }
    open = {
      ...open,
      answer: message.body,
      steps: message.steps,
      checks: message.checks,
      model: message.model,
      asOf: message.createdAt,
      sources: message.sources,
    };
    out.push(open);
    open = null;
  }
  if (open) out.push(open);
  return out;
}

export type ThreadList = {
  readonly state: ThreadListState;
  /** Load the first page, once, the first time the list is shown. */
  show(): void;
  more(): void;
  retry(): void;
  remove(id: string): void;
  rename(id: string, title: string): void;
  /** Pin or unpin a row and move it to its new place (K-798). */
  pin(id: string, pinned: boolean): void;
  reset(): void;
  /** Flip to the sign-in state after a search returned 401 (K-887). */
  sessionEnded(): void;
};

/** The server's order: pinned first, then newest, ties by id. */
export function threadOrder(a: ThreadSummary, b: ThreadSummary): number {
  if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1;
  if (a.updatedAt !== b.updatedAt) return a.updatedAt < b.updatedAt ? 1 : -1;
  if (a.id !== b.id) return a.id < b.id ? 1 : -1;
  return 0;
}

/**
 * The list's one loader. Nothing is fetched until show(), and More appends one page at a time; a
 * second click while a page is on its way is ignored, so the rows never duplicate.
 */
export function createThreadList(
  fetcher: typeof fetch,
  onChange: (state: ThreadListState) => void,
): ThreadList {
  let state = EMPTY_THREAD_LIST;
  // Each load takes the current generation; a session-ended or reset bumps it so a result that
  // belongs to an obsolete request is dropped instead of overwriting the newer state (K-887 review).
  let generation = 0;
  const emit = (next: ThreadListState) => {
    state = next;
    onChange(next);
  };

  async function load(cursor: string | null, append: boolean): Promise<void> {
    const before = state;
    const gen = ++generation;
    emit({ ...before, status: "loading" });
    try {
      const page = await loadThreadPage(fetcher, cursor);
      if (gen !== generation) return;
      emit({
        status: "ready",
        threads: append ? [...before.threads, ...page.threads] : page.threads,
        next: page.next,
        nearCap: page.nearCap,
      });
    } catch (error) {
      if (gen !== generation) return;
      // A 401 means the session ended; show the sign-in state rather than an empty list (K-887).
      if (error instanceof SessionEndedError) {
        emit({ status: "session", threads: [], next: null, nearCap: false });
        return;
      }
      emit({ ...before, status: before.threads.length > 0 ? "ready" : "error" });
    }
  }

  return {
    get state() {
      return state;
    },
    show() {
      if (state.status === "idle") void load(null, false);
    },
    more() {
      if (state.status === "ready" && state.next) void load(state.next, true);
    },
    retry() {
      // A Retry reloads the list from either an error or a lost session (K-887 review).
      if (state.status === "error" || state.status === "session") void load(null, false);
    },
    /** The search's own 401: the sidebar flips to the sign-in state at once (K-887). */
    sessionEnded() {
      generation++;
      emit({ status: "session", threads: [], next: null, nearCap: false });
    },
    remove(id: string) {
      emit({ ...state, threads: state.threads.filter((thread) => thread.id !== id) });
    },
    rename(id: string, title: string) {
      emit({ ...state, threads: state.threads.map((thread) => (thread.id === id ? { ...thread, title } : thread)) });
    },
    pin(id: string, pinned: boolean) {
      emit({
        ...state,
        threads: state.threads
          .map((thread) => (thread.id === id ? { ...thread, pinned } : thread))
          .sort(threadOrder),
      });
    },
    reset() {
      generation++;
      emit({ status: "ready", threads: [], next: null, nearCap: false });
    },
  };
}
