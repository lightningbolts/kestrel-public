// K-434 (decision 0492): the bell's list appears at once. It is read ahead of the first open and kept
// in a per-user client cache; a second open shows the cached rows with no "Loading alerts..." and
// reads them again behind the panel; marking read updates the count and the list in place; and
// another user never sees the first user's cached rows.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { InboxItem } from "@/lib/inboxKinds";

vi.mock("@/lib/inboxClient", () => ({
  fetchInbox: async () => ({ items: [], unread: 0 }),
  postMarkRead: async () => 0,
  postMarkAllRead: async () => 0,
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/w/x", useRouter: () => ({ push: () => undefined }) }));
const cache = await import("@/lib/inboxCache");
const { AlertBell, BellBody } = await import("@/components/AlertBell");
const { BELL_COPY } = await import("@/lib/inboxKinds");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

const item = (id: string, read = false, workspace = "Click Platforms"): InboxItem => ({
  id,
  workspace,
  slug: "click-platforms",
  billId: `b${id}`,
  identifier: `HB ${id}`,
  text: "Passed the House",
  on: "2026-12-01",
  read,
});

function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

const body = (entry: ReturnType<typeof cache.cachedInbox>, failed = false) =>
  renderToStaticMarkup(<BellBody entry={entry} failed={failed} onRetry={() => undefined} onFollow={() => undefined} />);

beforeEach(() => cache.clearInboxCache());

describe("the second open shows the list at once", () => {
  it("shows Loading alerts... only on a cold miss, then the cached rows on every later open", async () => {
    // First open, nothing cached: the one place the loading line may appear.
    expect(body(cache.cachedInbox("u1"))).toContain(BELL_COPY.loading);
    let calls = 0;
    await cache.loadInbox("u1", async () => {
      calls++;
      return { items: [item("1"), item("2", true)], unread: 1 };
    });
    // Second open: the rows render synchronously from the cache, with no loading line.
    const html = body(cache.cachedInbox("u1"));
    expect(html).not.toContain(BELL_COPY.loading);
    expect(html).toContain("HB 1");
    expect(html).toContain("HB 2");
    expect(html).toContain('class="unread"');
    expect(calls).toBe(1);
  });

  it("keeps the rows on screen while they are read again, and when that read fails", async () => {
    await cache.loadInbox("u1", async () => ({ items: [item("1")], unread: 1 }));
    const slow = deferred<{ items: InboxItem[]; unread: number } | null>();
    const again = cache.loadInbox("u1", () => slow.promise);
    // The revalidation is running, and the panel still draws the cached rows, not a loading line.
    expect(cache.inboxLoading("u1")).toBe(true);
    expect(body(cache.cachedInbox("u1"))).toContain("HB 1");
    expect(body(cache.cachedInbox("u1"))).not.toContain(BELL_COPY.loading);
    // A failed revalidation leaves the cached rows, and the panel shows them under the failure line,
    // so old rows never pass for current ones (K-925).
    slow.resolve(null);
    await again;
    expect(body(cache.cachedInbox("u1"), true)).toContain("HB 1");
    expect(body(cache.cachedInbox("u1"), true)).toContain(BELL_COPY.failed);
    // With nothing cached, a failure says so and offers Try again.
    expect(body(null, true)).toContain(BELL_COPY.retry);
  });

  it("shares one read among calls made at once (idle, hover, and open together)", async () => {
    let calls = 0;
    const slow = deferred<{ items: InboxItem[]; unread: number }>();
    const loader = () => {
      calls++;
      return slow.promise;
    };
    const a = cache.loadInbox("u1", loader);
    const b = cache.loadInbox("u1", loader);
    slow.resolve({ items: [item("1")], unread: 1 });
    await Promise.all([a, b]);
    expect(calls).toBe(1);
  });

  it("counts a list fresh for a minute, and stale at once when the page's unread count disagrees", async () => {
    await cache.loadInbox("u1", async () => ({ items: [item("1")], unread: 1 }), () => 1_000);
    const entry = cache.cachedInbox("u1");
    expect(cache.inboxFresh(entry, 1, 2_000)).toBe(true);
    expect(cache.inboxFresh(entry, 1, 1_000 + cache.INBOX_FRESH_MS)).toBe(false);
    expect(cache.inboxFresh(entry, 2, 2_000)).toBe(false);
    expect(cache.inboxFresh(null, 0, 2_000)).toBe(false);
  });

  it("is wired that way in the component: the open handler never clears the list, and no fetch blocks render", () => {
    const src = read("components/AlertBell.tsx");
    const toggle = src.slice(src.indexOf("function toggle()"), src.indexOf("function setRead("));
    expect(toggle).toContain("refresh(true)");
    expect(toggle).not.toMatch(/setLoad|setOwn\(null\)|await/);
    // The panel body draws from the cached entry; the loading line lives only in BellBody's cold-miss branch.
    expect(src).toContain("<BellBody entry={entry}");
    expect(src.match(/BELL_COPY\.loading/g)).toHaveLength(1);
    expect(src).toMatch(/if \(!entry\) \{[^}]*\{notices\}\s*\{failed \? null : <BellLoading \/>\}/);
    // The list is read ahead of the first open: when idle, and on hover or focus.
    expect(src).toContain("requestIdleCallback");
    expect(src).toContain("onPointerEnter={() => refresh(false)}");
    expect(src).toContain("onFocus={() => refresh(false)}");
    // Server render reads nothing and opens nothing.
    const html = renderToStaticMarkup(<AlertBell unread={3} user="u1" />);
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("bell-panel");
  });
});

describe("marking read keeps the count and the list in step", () => {
  it("marks one row read and takes the server's count, with no reload", async () => {
    await cache.loadInbox("u1", async () => ({ items: [item("1"), item("2")], unread: 2 }));
    cache.markInboxRead("u1", (i) => i.id === "1", 1);
    const e = cache.cachedInbox("u1")!;
    expect(e.unread).toBe(1);
    expect(e.items.map((i) => i.read)).toEqual([true, false]);
    expect(body(e).match(/class="unread"/g)).toHaveLength(1);
    cache.markInboxRead("u1", () => true, 0);
    expect(cache.cachedInbox("u1")!.unread).toBe(0);
    expect(body(cache.cachedInbox("u1"))).not.toContain('class="unread"');
  });

  it("does not let a read that started before the mark put the old read state back", async () => {
    await cache.loadInbox("u1", async () => ({ items: [item("1")], unread: 1 }));
    const slow = deferred<{ items: InboxItem[]; unread: number }>();
    const running = cache.loadInbox("u1", () => slow.promise);
    cache.markInboxRead("u1", () => true, 0);
    slow.resolve({ items: [item("1", false)], unread: 1 });
    await running;
    expect(cache.cachedInbox("u1")!.unread).toBe(0);
    expect(cache.cachedInbox("u1")!.items[0]!.read).toBe(true);
  });

  it("tells subscribers, so the badge and the open panel redraw", async () => {
    let n = 0;
    const off = cache.subscribeInbox(() => n++);
    await cache.loadInbox("u1", async () => ({ items: [item("1")], unread: 1 }));
    const before = n;
    cache.markInboxRead("u1", () => true, 0);
    expect(n).toBeGreaterThan(before);
    off();
  });
});

describe("one user's cache never reaches another (rules 15 and 16)", () => {
  it("returns nothing for a second user, and storing the second user's rows drops the first's", async () => {
    await cache.loadInbox("alice", async () => ({ items: [item("1", false, "Alice's firm")], unread: 1 }));
    // Another account in the same tab: a cold miss, never Alice's rows.
    expect(cache.cachedInbox("bob")).toBeNull();
    expect(body(cache.cachedInbox("bob"))).toContain(BELL_COPY.loading);
    expect(body(cache.cachedInbox("bob"))).not.toContain("Alice");
    await cache.loadInbox("bob", async () => ({ items: [item("9", false, "Bob's group")], unread: 1 }));
    expect(body(cache.cachedInbox("bob"))).toContain("Bob");
    expect(body(cache.cachedInbox("bob"))).not.toContain("Alice");
    // Alice's rows are gone from memory, not only hidden.
    expect(cache.cachedInbox("alice")).toBeNull();
    // A bell with no user key never reads or writes the shared cache.
    expect(cache.cachedInbox("")).toBeNull();
    expect(await cache.loadInbox("", async () => ({ items: [item("1")], unread: 1 }))).toBeNull();
  });

  it("keeps the cache in this tab's memory only: no storage, no shared or HTTP cache", () => {
    const src = read("lib/inboxCache.ts");
    expect(src).not.toMatch(/localStorage|sessionStorage|indexedDB|caches\.|document\.cookie/);
    expect(read("components/AlertBell.tsx")).not.toContain("@/lib/actions/inbox");
    // The original actions remain available to older callers.
    expect(read("lib/actions/inbox.ts")).toMatch(/^"use server";/);
    expect(read("lib/actions/inbox.ts")).toContain("const userId = await currentUserId();");
    // The bar passes the signed-in user's id as the cache key on every workspace page and the picker.
    expect(read("app/w/[ws]/layout.tsx")).toContain("user={userId}");
    expect(read("app/w/page.tsx")).toContain("user={userId}");
  });
});
