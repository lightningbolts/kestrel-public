type Recovery = import("./recovery").Recovery;
type TurnView = import("@/components/assistant/DrawerView").TurnView;
import type { PageSubject } from "./suggestion";
type ChatWriter = import("./history").ChatWriter;
type AssistantMessage = import("./turn").AssistantMessage;

export type LiveChat = {
  recovery?: Recovery;
  restoring?: boolean;
  id: string;
  threadId: string | null;
  turns: TurnView[];
  question: string;
  /** The question a page's own Ask button wrote in this chat (K-920), to tell it from a typed draft. */
  prompt?: string;
  subject: PageSubject | null;
  page: string | null;
  queued: boolean;
  unread: boolean;
  phase?: import("@/components/assistant/DrawerView").DrawerState;
  /** Metadata from the messages read, separate from pending edits sent on first save. */
  saved?: Pick<import("./history").ThreadSummary, "id" | "title" | "pinned">;
  title?: string;
  pinned?: boolean;
  hidden?: boolean;
};
type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;
type Job = { id: string; run: (signal: AbortSignal) => Promise<void>; controller: AbortController };

export class AssistantStore {
  private chats = new Map<string, LiveChat>();
  private writers = new Map<string, ChatWriter>();
  private conversations = new Map<string, { current: AssistantMessage[] }>();
  private listeners = new Set<() => void>();
  private jobs: Job[] = [];
  private active = new Map<string, Job>();
  private loading = new Map<string, Promise<LiveChat>>();
  private storage?: Storage;
  private storageKey = "";
  /** True once a signed-in reader's chats are loaded (K-802: the site search adds their chats). */
  get signedIn() { return this.storageKey !== ""; }
  private revision = 0;
  private suspending = false;
  suspendPersistence() { this.suspending = true; }
  resumePersistence() {
    this.suspending = false;
    for (const chat of this.all()) {
      if (!chat.recovery || this.running(chat.id) || chat.turns.at(-1)?.stopped) continue;
      this.patch(chat.id, { restoring: true, turns: chat.turns.map((turn) => turn.id === chat.recovery!.turnId ? { ...turn, running: true } : turn) });
    }
  }
  private visible = new Map<string, number>();
  currentId: string | null = null;
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  snapshot = () => this.revision;
  serverSnapshot = () => 0;
  private emit() {
    this.revision++;
    try { if (!this.suspending) this.storage?.setItem(this.storageKey, JSON.stringify([...this.chats.values()])); } catch { /* Storage can be full or disabled. */ }
    this.listeners.forEach((fn) => fn());
  }
  hydrate(storage: Storage, user: string) {
    const key = "kestrel.assistant.live." + user;
    if (this.storageKey === key) return;
    if (this.storageKey) {
      this.active.forEach((job) => job.controller.abort());
      this.jobs = []; this.chats.clear(); this.writers.clear(); this.conversations.clear(); this.currentId = null;
    }
    this.storage = storage;
    this.storageKey = key;
    try {
      const saved: LiveChat[] = JSON.parse(storage.getItem(key) ?? "[]");
      for (const chat of saved) {
        chat.queued = false; chat.unread = false;
        chat.restoring = chat.turns.some((turn) => turn.running);
        // Keep running state visible while the root runner loads the saved model and checkpoint.

        this.chats.set(chat.id, chat);
        this.currentId = chat.id;
      }
    } catch { /* An older or incomplete cache cannot restore a running request. */ }
    this.emit();
  }
  all() { return [...this.chats.values()]; }
  get(id: string) { return this.chats.get(id) ?? this.all().find((chat) => chat.threadId === id); }
  create(subject: PageSubject | null = null, page: string | null = null, notify = true) {
    const chat: LiveChat = { id: crypto.randomUUID(), threadId: null, turns: [], question: "", subject, page, queued: false, unread: false };
    this.chats.set(chat.id, chat); this.currentId = chat.id; if (notify) this.emit();
    return chat;
  }
  patch(id: string, patch: Partial<LiveChat>) {
    const chat = this.get(id);
    if (!chat) return;
    const turns = patch.turns?.map((turn) => turn.running ? turn : { ...turn,
      activity: turn.activity?.map((step) => step.status === "running" ? { ...step, status: "failed" as const, reason: turn.stopped ? "Stopped" : "Could not complete this step" } : step) });
    this.chats.set(chat.id, { ...chat, ...patch, ...(turns ? { turns } : {}) });
    this.emit();
  }
  update(id: string, turnId: string, change: (turn: TurnView) => TurnView) {
    const chat = this.get(id);
    if (!chat) return;
    this.patch(id, { turns: chat.turns.map((turn) => turn.id === turnId ? change(turn) : turn) });
  }
  writer(id: string, create: (threadId: string | null) => ChatWriter) {
    const chat = this.get(id)!;
    if (!this.writers.has(chat.id)) this.writers.set(chat.id, create(chat.threadId));
    return this.writers.get(chat.id)!;
  }
  conversation(id: string) {
    const chat = this.get(id)!;
    if (!this.conversations.has(chat.id)) this.conversations.set(chat.id, { current: chat.turns.filter((t) => t.answer && !t.stopped)
      .flatMap((t): AssistantMessage[] => [{ role: "user", text: t.question }, { role: "assistant", text: t.answer }]) });
    return this.conversations.get(chat.id)!;
  }
  async open(id: string) {
    const existing = this.get(id);
    if (existing) return existing;
    if (this.loading.has(id)) return this.loading.get(id)!;
    const pending = (async () => {
      const { loadThread, messageContext, turnViews } = await import("./history");
      const { thread, messages } = await loadThread(fetch, id);
      // Only watch() selects a loaded chat. A slower read must not undo a newer choice.
      const chat: LiveChat = {
        id: crypto.randomUUID(), threadId: id, turns: turnViews(messages), saved: thread ?? undefined,
        subject: null, page: null, question: "", queued: false, unread: false,
      };
      this.chats.set(chat.id, chat);
      this.emit();
      this.conversation(chat.id).current = messageContext(messages);
      return this.get(chat.id)!;
    })();
    this.loading.set(id, pending);
    try { return await pending; } finally { this.loading.delete(id); }
  }
  watch(id: string | null) {
    if (id === null) { this.visible.clear(); return () => {}; }
    const chat = this.get(id)!;
    this.currentId = chat.id;
    this.visible.set(chat.id, (this.visible.get(chat.id) ?? 0) + 1);
    if (chat.unread) this.patch(chat.id, { unread: false });
    return () => {
      const count = (this.visible.get(chat.id) ?? 1) - 1;
      if (count) this.visible.set(chat.id, count); else this.visible.delete(chat.id);
    };
  }
  running(id: string) { return this.active.has(id) || this.jobs.some((job) => job.id === id); }
  status(): "working" | "ready" | "idle" {
    return this.active.size || this.jobs.length || this.all().some((chat) => chat.restoring) ? "working" : this.all().some((chat) => chat.unread) ? "ready" : "idle";
  }
  enqueue(id: string, run: Job["run"]) {
    if (this.active.has(id) || this.jobs.some((job) => job.id === id)) return;
    const job = { id, run, controller: new AbortController() };
    this.jobs.push(job);
    this.patch(id, { queued: this.active.size >= 2 });
    this.drain();
  }
  private drain() {
    while (this.active.size < 2 && this.jobs.length) {
      const job = this.jobs.shift()!;
      this.active.set(job.id, job);
      this.patch(job.id, { queued: false });
      void job.run(job.controller.signal).catch(() => {
        const chat = this.get(job.id);
        if (chat) this.patch(job.id, { turns: chat.turns.map((turn) => turn.running
          ? { ...turn, running: false, stopped: job.controller.signal.aborted, error: null, resumeError: job.controller.signal.aborted ? undefined : "The answer could not continue. Retry from the saved step." } : turn) });
      }).finally(() => {
        this.active.delete(job.id);
        const chat = this.get(job.id);
        if (chat) this.patch(job.id, { unread: !job.controller.signal.aborted && !this.visible.has(job.id) && Boolean(chat.turns.at(-1)?.answer) });
        if (chat?.hidden) this.remove(job.id);
        this.drain();
      });
    }
  }
  stop(id: string) {
    this.active.get(id)?.controller.abort();
    this.jobs = this.jobs.filter((job) => job.id !== id);
    const chat = this.get(id);
    if (chat) this.patch(id, { recovery: undefined, restoring: false, queued: false, turns: chat.turns.map((t) => t.running ? { ...t, running: false, stopped: true } : t) });
  }
  remove(id: string) {
    const chat = this.get(id);
    if (!chat) return;
    this.chats.delete(chat.id); this.writers.delete(chat.id); this.conversations.delete(chat.id);
    this.emit();
  }
}
