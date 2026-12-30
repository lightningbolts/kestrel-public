// The answers of the sections a page asks for after it loads, kept in this tab's memory (K-1029,
// decision 0900). Back restores a page from the router's cache in one commit, but a section that
// fetched its rows in an effect came back empty: the page's first frame was shorter than the one the
// reader left, the browser clamped the scroll position, and the rows then popped in. A section that
// reads through useRemembered draws its last answer in its very first render, so the page returns
// whole, at full height, and asks the server nothing while that answer is fresh.
//
// - Memory only, per tab: a module map, gone on a full load. Nothing is written to storage.
// - Small and bounded: the newest MAX_KEPT answers; the oldest goes first.
// - Keyed by the request's address. Only public reads are kept (the bill's lobbying, sign-ins and
//   rules), and a caller keeps only what it draws, so no workspace's or reader's data is held, and
//   nothing is shared between tabs, users or workspaces.
// - Never on the server, where a module map would be shared by every request.
import { useEffect, useRef, useState } from "react";

/** How many answers the tab keeps. */
export const MAX_KEPT = 24;
/** How long an answer is fresh: no request is made for it (the router's own staleTimes.dynamic). */
export const FRESH_MS = 60_000;

type Entry = { at: number; value: unknown };
const kept = new Map<string, Entry>();
const onServer = () => typeof window === "undefined";

/** A kept answer and whether it is still fresh, or undefined. */
export function recall<T>(key: string, now = Date.now()): { value: T; fresh: boolean } | undefined {
  if (onServer()) return undefined;
  const e = kept.get(key);
  return e ? { value: e.value as T, fresh: now - e.at < FRESH_MS } : undefined;
}

/** Keeps an answer, newest last; past MAX_KEPT the oldest is dropped. */
export function remember(key: string, value: unknown, now = Date.now()): void {
  if (onServer()) return;
  kept.delete(key);
  kept.set(key, { at: now, value });
  while (kept.size > MAX_KEPT) kept.delete(kept.keys().next().value!);
}

/** For tests. */
export function forgetAll(): void {
  kept.clear();
}

export type Remembered<T> = { value: T | undefined; failed: boolean; loading: boolean };

/**
 * The answer for `key`: the kept one at once, then a fresh one when the kept one is stale or
 * missing. A stale answer stays on screen while the new one comes. `load` returns what the caller
 * draws (never more), and it is what is kept.
 */
export function useRemembered<T>(key: string | null, load: (signal: AbortSignal) => Promise<T>): Remembered<T> {
  const [state, setState] = useState(() => {
    const r = key ? recall<T>(key) : undefined;
    return { key, value: r?.value, failed: false, loading: !r?.fresh && key !== null };
  });
  const loader = useRef(load);
  loader.current = load;
  // A new key in the same component: its own kept answer, or nothing, in this render.
  let current = state;
  if (state.key !== key) {
    const r = key ? recall<T>(key) : undefined;
    current = { key, value: r?.value, failed: false, loading: !r?.fresh && key !== null };
    setState(current);
  }
  useEffect(() => {
    if (!key) return;
    const r = recall<T>(key);
    if (r?.fresh) {
      setState((s) => (s.key === key && s.value === r.value && !s.loading ? s : { key, value: r.value, failed: false, loading: false }));
      return;
    }
    const controller = new AbortController();
    loader
      .current(controller.signal)
      .then((value) => {
        if (controller.signal.aborted) return;
        remember(key, value);
        setState({ key, value, failed: false, loading: false });
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setState((s) => (s.key === key ? { ...s, failed: true, loading: false } : s));
      });
    return () => controller.abort();
  }, [key]);
  return current;
}
