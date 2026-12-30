// K-887 (decision 0788): a 401 on the saved-chats list or search surfaces a "session ended" state
// after one retry, never an empty list, and the 5 s abort is gone so a slow read still renders.
// Also the chat-title and snippet helpers live together here with a unit test for the title rewrite.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";
import {
  chatTitle,
  createThreadList,
  loadThreadPage,
  loadThreadSearch,
  plainSnippet,
  SessionEndedError,
  storedTitle,
  threadTitle,
  type ThreadSummary,
} from "@/lib/assistant/client/history";

function summary(n: number): ThreadSummary {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    title: `Chat ${n}`,
    updatedAt: "2026-12-11T10:00:00.000Z",
    messageCount: 2,
    workspaceId: null,
  };
}

function page(threads: ThreadSummary[]): { threads: ThreadSummary[]; next: null; nearCap: false } {
  return { threads, next: null, nearCap: false };
}

async function flush() {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("the saved-chat list on a 401", () => {
  it("retries once and renders the page when the retry lands", async () => {
    let calls = 0;
    const fetcher = (async () => {
      calls += 1;
      return calls === 1 ? new Response("{}", { status: 401 }) : Response.json(page([summary(1)]));
    }) as typeof fetch;
    const result = await loadThreadPage(fetcher, null);
    expect(calls).toBe(2);
    expect(result.threads.map((thread) => thread.title)).toEqual(["Chat 1"]);
  });

  it("throws SessionEndedError when both attempts answer 401", async () => {
    const fetcher = (async () => new Response("{}", { status: 401 })) as typeof fetch;
    await expect(loadThreadPage(fetcher, null)).rejects.toBeInstanceOf(SessionEndedError);
  });

  it("flips the list to the session state, not an empty list", async () => {
    const fetcher = (async () => new Response("{}", { status: 401 })) as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);
    list.show();
    await flush();
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(list.state.status).toBe("session");
    expect(list.state.threads).toEqual([]);
  });

  it("surfaces the same state from a search that 401s", async () => {
    const fetcher = (async () => new Response("{}", { status: 401 })) as typeof fetch;
    await expect(loadThreadSearch(fetcher, "housing")).rejects.toBeInstanceOf(SessionEndedError);
  });

  it("retries from the session state, not only from an error (K-887 review)", async () => {
    let calls = 0;
    const fetcher = (async () => {
      calls += 1;
      return calls <= 2 ? new Response("{}", { status: 401 }) : Response.json(page([summary(4)]));
    }) as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);
    list.show();
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(list.state.status).toBe("session");
    list.retry();
    await new Promise((resolve) => setTimeout(resolve, 600));
    expect(calls).toBe(3);
    expect(list.state.status).toBe("ready");
    expect(list.state.threads.map((thread) => thread.title)).toEqual(["Chat 4"]);
  });

  it("drops a list result that lands after the session ended (K-887 review)", async () => {
    let release!: (response: Response) => void;
    const fetcher = (() => new Promise<Response>((resolve) => { release = resolve; })) as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);
    list.show();
    await flush();
    list.sessionEnded();
    release(Response.json(page([summary(5)])));
    await flush();
    expect(list.state.status).toBe("session");
    expect(list.state.threads).toEqual([]);
  });
});

describe("a malformed 200 is a failure, not an empty list (K-887 review)", () => {
  it("rejects a thread page whose body is not a threads shape", async () => {
    const fetcher = (async () => new Response("{}", { status: 200 })) as typeof fetch;
    await expect(loadThreadPage(fetcher, null)).rejects.toThrow("invalid thread response");
  });

  it("rejects a search whose body is not a threads shape", async () => {
    const fetcher = (async () => new Response("{}", { status: 200 })) as typeof fetch;
    await expect(loadThreadSearch(fetcher, "housing")).rejects.toThrow("invalid thread response");
  });
});

describe("a slow read is not aborted", () => {
  it("passes no abort signal and still renders when the read arrives", async () => {
    const signals: unknown[] = [];
    const fetcher = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      signals.push(init?.signal ?? null);
      await new Promise((resolve) => setTimeout(resolve, 10));
      return Response.json(page([summary(2)]));
    }) as typeof fetch;
    const result = await loadThreadPage(fetcher, null);
    expect(result.threads).toHaveLength(1);
    expect(signals).toEqual([null]);
  });

  it("no longer arms the 5 s timeout", () => {
    const source = readFileSync(join(__dirname, "..", "lib/assistant/client/history.ts"), "utf8");
    expect(source).not.toContain("AbortSignal.timeout");
  });

  it("renders a read that takes longer than five seconds", async () => {
    vi.useFakeTimers();
    try {
      const fetcher = (async () => {
        await new Promise((resolve) => setTimeout(resolve, 6000));
        return Response.json(page([summary(3)]));
      }) as typeof fetch;
      const pending = loadThreadPage(fetcher, null);
      await vi.advanceTimersByTimeAsync(6000);
      expect((await pending).threads).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("the title and snippet helpers in one module", () => {
  it("rewrites a raw-question title with the page subject, and leaves a real title alone", () => {
    expect(storedTitle("who sponsored it?", "HB 1000")).toBe("Who sponsored HB 1000?");
    expect(storedTitle("Housing levy vote", "HB 1000")).toBe("Housing levy vote");
    expect(chatTitle("who sponsored it?", "HB 1000")).toBe("Who sponsored HB 1000?");
  });

  it("trims and cuts a title at 60 characters", () => {
    expect(threadTitle("  How did HB 1000 vote?  ")).toBe("How did HB 1000 vote?");
    expect(threadTitle("a".repeat(150))).toHaveLength(60);
  });

  it("drops what an excerpt's cut leaves of an address or a word (K-1042)", () => {
    // Both openings are what the live drawer showed for "washington".
    expect(plainSnippet("…15f-b3b0-7028-9be9-aaa83e090010) in the Washington House of Representatives")).toBe(
      "…in the Washington House of Representatives",
    );
    expect(plainSnippet("…26/hb-2695) (in committee)\n- HR 4675\n- Washington national guard")).toBe(
      "…(in committee) · HR 4675 · Washington national guard",
    );
    expect(plainSnippet("…ouse passed the Washington budget")).toBe("…passed the Washington budget");
    expect(plainSnippet("…the Act](/bills/us/119/hr-1) in Washington")).toBe("…Act in Washington");
    expect(plainSnippet("- Jurisdiction: Washington (wa)\n- Session: 2025-2026")).toBe("Jurisdiction: Washington (wa) · Session: 2025-2026");
    expect(plainSnippet("See [HB 1](/bills/wa/2025-20")).toBe("See HB 1");
    expect(plainSnippet("…Washington")).toBe("…Washington");
    // The word searched for stays, even inside a long unbroken run or after a message's own ellipsis.
    // K-1046: inside a run the cut opened, the excerpt starts at the match, not at the run's cut end.
    expect(plainSnippet(`…${"x".repeat(40)}Washington passed`, "Washington")).toBe("…Washington passed");
    expect(plainSnippet("…Washington State passed", "washington state")).toBe("…Washington State passed");
    expect(plainSnippet("…")).toBeNull();
  });

  it("strips Markdown links and formatting from a snippet", () => {
    expect(plainSnippet("**Nay:** [H.R. 185: Epstein Files Transparency Act II](https://kestrel.joinclick")).toBe(
      "Nay: H.R. 185: Epstein Files Transparency Act II",
    );
    expect(plainSnippet(null)).toBeNull();
  });
});
