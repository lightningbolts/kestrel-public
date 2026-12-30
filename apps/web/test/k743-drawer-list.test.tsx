// K-743: the list is fetched only when it is shown, More appends one page and keeps its slot, and
// choosing a thread draws its saved turns with the same link filter as a live answer.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ChatsList } from "@/components/assistant/ChatsList";
import { DrawerView, type TurnView } from "@/components/assistant/DrawerView";
import {
  createThreadList,
  turnViews,
  type SavedMessage,
  type ThreadListState,
  type ThreadPage,
} from "@/lib/assistant/client/history";
import { CHAT_COPY } from "@/lib/assistant/client/copy";

async function flush() {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function summary(n: number) {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    title: `Chat ${n}`,
    updatedAt: "2026-12-11T10:00:00.000Z",
    messageCount: 2,
    workspaceId: null,
  };
}

function page(threads: ReturnType<typeof summary>[], next: string | null): ThreadPage {
  return { threads, next, nearCap: false };
}

describe("the thread list loads only when shown", () => {
  it("offers retry when the saved chats request fails", async () => {
    const list = createThreadList((async () => {
      throw new Error("network down");
    }) as typeof fetch, () => {});
    list.show();
    await flush();
    expect(list.state.status).toBe("error");
  });

  it("does not fetch until show(), and show() fetches one page only once", async () => {
    const calls: string[] = [];
    const fetcher = (async (input: RequestInfo | URL) => {
      calls.push(String(input));
      return Response.json(page([summary(1)], null));
    }) as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);
    expect(calls).toEqual([]);
    expect(list.state.status).toBe("idle");

    list.show();
    await flush();
    expect(calls).toEqual(["/api/assistant/threads"]);
    expect(list.state.status).toBe("ready");

    list.show();
    await flush();
    expect(calls).toHaveLength(1);
  });

  it("appends the next page and ignores a second click while one is on its way", async () => {
    const calls: string[] = [];
    const fetcher = (async (input: RequestInfo | URL) => {
      const url = String(input);
      calls.push(url);
      if (url.includes("cursor=c2")) {
        await new Promise((resolve) => setTimeout(resolve, 5));
        return Response.json(page([summary(3)], null));
      }
      return Response.json(page([summary(1), summary(2)], "c2"));
    }) as typeof fetch;
    const list = createThreadList(fetcher, () => undefined);

    list.show();
    await flush();
    expect(list.state.threads.map((thread) => thread.title)).toEqual(["Chat 1", "Chat 2"]);
    expect(list.state.next).toBe("c2");

    list.more();
    list.more();
    await flush();
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(calls.filter((url) => url.includes("cursor=c2"))).toHaveLength(1);
    expect(list.state.threads.map((thread) => thread.title)).toEqual(["Chat 1", "Chat 2", "Chat 3"]);
    expect(list.state.next).toBeNull();
  });

  it("has no other show() call in the drawer", () => {
    const source = readFileSync(join(__dirname, "..", "components/assistant/Drawer.tsx"), "utf8");
    expect(source.match(/threadList\.show\(\)/g)).toHaveLength(1);
    expect(source.indexOf("threadList.show()")).toBeGreaterThan(source.indexOf("const showList"));
  });

  it("hides the cached sidebar and turns once the list reports a lost session (K-887 review)", () => {
    const source = readFileSync(join(__dirname, "..", "components/assistant/Drawer.tsx"), "utf8");
    // The session-ended state is derived from the list, not the mount-time sign-in cookie.
    expect(source).toContain('const sessionEnded = list.status === "session"');
    expect(source).toContain("const signedIn = viewer.signedIn && !sessionEnded");
    // Cached conversations and search results are hidden: no turns, no sidebar, sign-out state.
    expect(source).toContain("turns={sessionEnded ? [] : turns}");
    expect(source).toContain("signedIn={signedIn}");
    expect(source).toContain('state={sessionEnded ? "signed_out" : state}');
  });
});

function list(state: ThreadListState) {
  return renderToStaticMarkup(
    <ChatsList
      state={state}
      onNew={() => undefined}
      onChoose={() => undefined}
      onMore={() => undefined}
      onRetry={() => undefined}
      onRename={async () => true}
      onDelete={async () => true}
      onDeleteAll={async () => true}
    />,
  );
}

describe("the More button keeps its place", () => {
  it("is present while the next page loads and keeps its reserved slot when there is none", () => {
    const loading = list({ status: "loading", threads: [summary(1)], next: "c2", nearCap: false });
    expect(loading).toContain(CHAT_COPY.more);
    expect(loading).toContain("disabled");
    expect(loading).toContain('class="ask-chats-more"');

    const ready = list({ status: "ready", threads: [summary(1)], next: "c2", nearCap: false });
    expect(ready).toContain(CHAT_COPY.more);
    expect(ready).not.toContain("disabled");

    const end = list({ status: "ready", threads: [summary(1)], next: null, nearCap: false });
    expect(end).not.toContain(CHAT_COPY.more);
    expect(end).toContain('class="ask-chats-more"');
  });
});

function draw(turns: TurnView[], over: Record<string, unknown> = {}) {
  return renderToStaticMarkup(
    <DrawerView
      id="ask-kestrel-drawer"
      state="ready"
      turns={turns}
      question=""
      suggestion={null}
      busy={false}
      signInHref="/sign-in"
      origin="https://kestrel.test"
      onQuestion={() => undefined}
      onSubmit={() => undefined}
      onStop={() => undefined}
      onClose={() => undefined}
      onRetry={() => undefined}
      {...over}
    />,
  );
}

describe("a chosen thread", () => {
  const messages: SavedMessage[] = [
    {
      id: "m1",
      role: "user",
      body: "How did HB 1000 vote?",
      sources: [],
      steps: [],
      checks: null,
      provider: "anthropic",
      model: "claude-haiku-5-5",
      mode: "byok",
      createdAt: "2026-12-10T18:00:00.000Z",
    },
    {
      id: "m2",
      role: "assistant",
      body: "See [HB 1000](/bills/wa/2025-2026/hb-1000) and [outside](https://example.com/x).",
      sources: [{ href: "/bills/wa/2025-2026/hb-1000", label: "/bills/wa/2025-2026/hb-1000" }],
      steps: ["Step 1 of 20", "Read a roll call"],
      checks: {
        ok: false,
        nonEmpty: true,
        links: { checked: 1, unverified: ["https://example.com/x"] },
        numbers: { checked: 1, missing: [] },
        voteWords: false,
      },
      provider: "anthropic",
      model: "claude-haiku-5-5",
      mode: "byok",
      createdAt: "2026-12-10T18:01:00.000Z",
    },
  ];

  it("draws its question, answer, steps, sources, model, and as-of time", () => {
    const html = draw(turnViews(messages));
    expect(html).toContain("How did HB 1000 vote?");
    expect(html).toContain('href="/bills/wa/2025-2026/hb-1000"');
    expect(html).toContain("outside");
    expect(html).not.toContain('href="https://example.com/x"');
    expect(html).toContain("Worked through 1 step");
    expect(html).toContain("Read a roll call");
    expect(html).not.toContain("Step 1 of 20");
    expect(html).toContain("claude-haiku-5-5");
    expect(html).toContain("<time");
  });
});
