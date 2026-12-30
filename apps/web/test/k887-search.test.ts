// K-887 (decision 0788): a search that 401s marks the session ended (taking precedence over a plain
// failure), a 5xx is an ordinary failure with a retry action, and retry re-runs the current query.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createSearchController,
  EMPTY_SEARCH,
  searchLine,
  type SearchState,
} from "@/lib/assistant/client/search";
import { SessionEndedError, type ThreadSearchResult } from "@/lib/assistant/client/history";
import { CHAT_TOOLS_COPY } from "@/lib/assistant/client/dialog-copy";

const timers = {
  schedule: (run: () => void, ms: number) => setTimeout(run, ms) as unknown,
  clear: (handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

function result(n: number): ThreadSearchResult {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    title: `Result ${n}`,
    updatedAt: "2026-12-11T10:00:00.000Z",
    messageCount: 2,
    workspaceId: null,
    snippet: null,
  };
}

function controller(search: (query: string) => Promise<ThreadSearchResult[]>) {
  let state: SearchState = EMPTY_SEARCH;
  const control = createSearchController({
    search,
    ...timers,
    onChange: (next) => {
      state = next;
    },
  });
  return {
    control,
    get state() {
      return state;
    },
  };
}

describe("the search controller recovers from failures", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("marks a 401 as session-ended, not a plain failure", async () => {
    const search = vi.fn(async () => {
      throw new SessionEndedError();
    });
    const view = controller(search);
    view.control.setQuery("levy");
    await vi.advanceTimersByTimeAsync(250);
    expect(view.state.sessionEnded).toBe(true);
    expect(view.state.failed).toBe(false);
    // The list shows the session-ended block; the search line stays quiet.
    expect(searchLine(view.state)).toBeNull();
  });

  it("marks a 5xx as a plain failure", async () => {
    const search = vi.fn(async () => {
      throw new Error("503");
    });
    const view = controller(search);
    view.control.setQuery("levy");
    await vi.advanceTimersByTimeAsync(250);
    expect(view.state.failed).toBe(true);
    expect(view.state.sessionEnded).toBe(false);
    expect(searchLine(view.state)).toBe(CHAT_TOOLS_COPY.search_failed);
  });

  it("retry re-runs the current query and clears the failure", async () => {
    const search = vi
      .fn<(query: string) => Promise<ThreadSearchResult[]>>()
      .mockRejectedValueOnce(new Error("503"))
      .mockResolvedValueOnce([result(9)]);
    const view = controller(search);
    view.control.setQuery("levy");
    await vi.advanceTimersByTimeAsync(250);
    expect(view.state.failed).toBe(true);

    view.control.retry();
    await vi.advanceTimersByTimeAsync(0);
    expect(search).toHaveBeenCalledTimes(2);
    expect(view.state.failed).toBe(false);
    expect(view.state.results?.map((row) => row.title)).toEqual(["Result 9"]);
  });
});
