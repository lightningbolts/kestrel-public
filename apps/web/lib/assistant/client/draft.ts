// The composer's drafts, one per chat (K-798): the typed text in sessionStorage under
// `kestrel.ask.draft.<threadId|new>`. Only the text is ever stored; a browser without storage, or
// one that throws on access, simply has no draft. Wrapped in try/catch throughout, and the storage
// is injected so both the working and the throwing case are tested with no browser.

export type DraftStore = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
};

const PREFIX = "kestrel.ask.draft.";

export function draftKey(threadId: string | null): string {
  return `${PREFIX}${threadId ?? "new"}`;
}

/** The browser's sessionStorage, or null when it is missing or refuses to be read. */
function defaultStore(): DraftStore | null {
  try {
    if (typeof window === "undefined") return null;
    return window.sessionStorage ?? null;
  } catch {
    return null;
  }
}

/** One chat's draft access, bound to the storage the caller supplies (or none). */
export function createDraftStore(storage: DraftStore | null) {
  return {
    key: draftKey,
    /** The typed text for a chat, or "" when there is none (or no storage). */
    read(threadId: string | null): string {
      try {
        return storage?.getItem(draftKey(threadId)) ?? "";
      } catch {
        return "";
      }
    },
    /** Save the typed text; an empty draft is removed rather than kept as an empty string. */
    write(threadId: string | null, text: string): void {
      try {
        if (!storage) return;
        const key = draftKey(threadId);
        if (text) storage.setItem(key, text);
        else storage.removeItem(key);
      } catch {
        // Storage is a convenience, never a requirement for the composer.
      }
    },
    /** Clear a chat's draft, on send or when its chat is deleted. */
    clear(threadId: string | null): void {
      try {
        if (storage) storage.removeItem(draftKey(threadId));
      } catch {
        // Storage is a convenience, never a requirement for the composer.
      }
    },
  };
}

export type DraftHandle = ReturnType<typeof createDraftStore>;

/** The drawer's drafts in this browser's sessionStorage, or nothing when it has none. */
export function browserDraftStore(): DraftHandle {
  return createDraftStore(defaultStore());
}

/** The typed text for a chat, or "" when there is none (or no storage). */
export function readDraft(threadId: string | null, store: DraftStore | null = defaultStore()): string {
  return createDraftStore(store).read(threadId);
}

/** Save the typed text; an empty draft is removed rather than kept as an empty string. */
export function writeDraft(threadId: string | null, text: string, store: DraftStore | null = defaultStore()): void {
  createDraftStore(store).write(threadId, text);
}

/** Clear a chat's draft, on send or when its chat is deleted. */
export function clearDraft(threadId: string | null, store: DraftStore | null = defaultStore()): void {
  createDraftStore(store).clear(threadId);
}
