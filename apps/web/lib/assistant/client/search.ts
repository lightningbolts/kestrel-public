// The saved-chat search (K-798): a 250 ms debounce, one request in flight, and the newest query
// kept for after it. Clearing the field returns to the loaded list at once with no fetch, and a
// stale answer never replaces the current one. The timer and the fetcher are injected, so the
// whole exchange is tested with no browser.
import { CHAT_TOOLS_COPY } from "./dialog-copy";
import { SessionEndedError, type ThreadSearchResult } from "./history";

export type SearchState = {
  /** The input's text, before trimming. */
  query: string;
  /** The last answer for the current query; null means "the loaded list". */
  results: ThreadSearchResult[] | null;
  searching: boolean;
  failed: boolean;
  /** A 401 on the search: the reader's session ended (takes precedence over a plain failure). */
  sessionEnded: boolean;
};

export const EMPTY_SEARCH: SearchState = { query: "", results: null, searching: false, failed: false, sessionEnded: false };

export type SearchDeps = {
  /** Omitted when the drawer cannot search; typing then leaves the loaded list alone. */
  search?: (query: string) => Promise<ThreadSearchResult[]>;
  schedule: (run: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
  onChange: (state: SearchState) => void;
  delay?: number;
};

/** True once the field holds any text; the results replace the loaded list then. */
export function searchActive(state: SearchState): boolean {
  return state.query.trim().length > 0;
}

/** The rows a search draws: none for an empty field or one under two characters. */
export function searchRows(state: SearchState): ThreadSearchResult[] {
  const query = state.query.trim();
  if (query.length < 2) return [];
  return state.results ?? [];
}

/** The one line under the field: short, searching, failed, or nothing matches. */
export function searchLine(state: SearchState): string | null {
  const query = state.query.trim();
  if (query.length === 0) return null;
  if (query.length < 2) return CHAT_TOOLS_COPY.search_short;
  if (state.searching) return CHAT_TOOLS_COPY.searching;
  // The session-ended state is the list's own block; the search line stays quiet for it (K-887).
  if (state.sessionEnded) return null;
  if (state.failed) return CHAT_TOOLS_COPY.search_failed;
  if (state.results !== null && state.results.length === 0) return CHAT_TOOLS_COPY.search_empty;
  return null;
}

export function createSearchController(deps: SearchDeps) {
  let state: SearchState = EMPTY_SEARCH;
  let handle: unknown | null = null;
  let inFlight = false;
  let queued: string | null = null;

  const delay = deps.delay ?? 250;

  function publish(patch: Partial<SearchState>): void {
    state = { ...state, ...patch };
    deps.onChange(state);
  }

  async function run(value: string): Promise<void> {
    const search = deps.search;
    if (!search) return;
    inFlight = true;
    publish({ searching: true });
    try {
      const rows = await search(value);
      if (state.query.trim() === value) publish({ results: rows, failed: false, sessionEnded: false });
    } catch (error) {
      if (state.query.trim() === value) {
        // A lost session outranks an ordinary failure (K-887 review).
        if (error instanceof SessionEndedError) publish({ results: [], failed: false, sessionEnded: true });
        else publish({ results: [], failed: true, sessionEnded: false });
      }
    } finally {
      inFlight = false;
      publish({ searching: false });
      const next = queued;
      queued = null;
      if (next !== null && state.query.trim() === next) void run(next);
    }
  }

  function clearTimer(): void {
    if (handle === null) return;
    deps.clear(handle);
    handle = null;
  }

  function setQuery(raw: string): void {
    const value = raw.trim();
    clearTimer();
    if (value.length === 0) {
      publish({ query: raw, results: null, searching: false, failed: false, sessionEnded: false });
      return;
    }
    if (value.length < 2) {
      publish({ query: raw, results: [], searching: false, failed: false, sessionEnded: false });
      return;
    }
    publish({ query: raw });
    handle = deps.schedule(() => {
      handle = null;
      if (!deps.search) return;
      if (inFlight) {
        queued = value;
        return;
      }
      void run(value);
    }, delay);
  }

  /** Re-run the current query at once, from a failed search (K-887 review). */
  function retry(): void {
    const value = state.query.trim();
    if (value.length < 2) return;
    clearTimer();
    if (inFlight) {
      queued = value;
      return;
    }
    void run(value);
  }

  function setResults(results: ThreadSearchResult[] | null): void {
    publish({ results });
  }

  return {
    setQuery,
    setResults,
    retry,
    dispose: clearTimer,
    get state(): SearchState {
      return state;
    },
  };
}
