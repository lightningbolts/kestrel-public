// The six-second Undo window for a deleted saved chat (K-798). The row leaves the list at once and
// the DELETE waits for the toast: it is sent only on expiry, on a second delete, on close, or on
// pagehide. The controller owns the one pending entry and the one timer, so every one of those
// paths is one claim and never a second DELETE. Timers are injected, so the timing is tested with
// no browser.
import { CHAT_COPY } from "./copy";

export type UndoEntry = { id: string; title: string; wasOpen: boolean };

export type UndoUpdate = UndoEntry | null | ((current: UndoEntry | null) => UndoEntry | null);

export type UndoDeps = {
  /** Hold the DELETE for this long; six seconds unless a caller says otherwise. */
  delay?: number;
  schedule: (run: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
  /** Send the held DELETE; true when the server accepted it. */
  remove: (id: string) => Promise<boolean>;
  /** The row left the list now, before its DELETE was sent. */
  onPending: (update: UndoUpdate) => void;
  /** The row just left the list, before the timer starts. */
  onStart?: (id: string) => void;
  /** Undo put the row back; reopen the chat when it was the open one. */
  onUndo?: (id: string, wasOpen: boolean) => void;
  /** The DELETE failed, so the row comes back and the note says so. */
  onFailed?: () => void;
};

/** The rows still shown while one delete waits behind its toast. */
export function withoutPending<T extends { id: string }>(rows: readonly T[], pending: UndoEntry | null): T[] {
  return pending ? rows.filter((row) => row.id !== pending.id) : [...rows];
}

export function createUndoController(deps: UndoDeps) {
  let entry: UndoEntry | null = null;
  let timer: unknown | null = null;

  const delay = deps.delay ?? 6_000;

  function clearTimer(): void {
    if (timer === null) return;
    deps.clear(timer);
    timer = null;
  }

  function setEntry(next: UndoEntry | null): void {
    entry = next;
    deps.onPending(next);
  }

  async function flush(): Promise<void> {
    const current = entry;
    if (!current) return;
    // Claim the entry first, so the timer and a pagehide cannot both send the same DELETE.
    entry = null;
    clearTimer();
    const ok = await deps.remove(current.id);
    // A new delete may have started while this one was on its way.
    deps.onPending((pending) => (pending?.id === current.id ? null : pending));
    if (!ok) deps.onFailed?.();
  }

  function start(next: UndoEntry): void {
    // Only one delete waits at a time; a second one sends the first now.
    if (entry) void flush();
    setEntry(next);
    deps.onStart?.(next.id);
    clearTimer();
    timer = deps.schedule(() => {
      timer = null;
      void flush();
    }, delay);
  }

  function undo(): void {
    const current = entry;
    if (!current) return;
    entry = null;
    clearTimer();
    deps.onPending(null);
    deps.onUndo?.(current.id, current.wasOpen);
  }

  return {
    start,
    undo,
    flush,
    pending: (): UndoEntry | null => entry,
    /** The note the component shows when the held DELETE fails. */
    failureNote: CHAT_COPY.delete_failed,
  };
}
