// K-925 (decision 0826): the inbox client sends a 401 again once before it gives up, and a mark that
// cannot be saved says so with a retry. The bell never goes to sign-in on its own.
import type { ReactElement, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { elements, harness, mockReact, render, settle, text } from "./k435-hooks";
import type { InboxItem } from "@/lib/inboxKinds";

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => <a href={href}>{children}</a>,
  useLinkStatus: () => ({ pending: false }),
}));
const router = vi.hoisted(() => ({ push: vi.fn(), prefetch: vi.fn(), replace: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  usePathname: () => "/w/x",
  useSearchParams: () => new URLSearchParams(),
}));
const act = vi.hoisted(() => ({ read: vi.fn(), unread: vi.fn(), all: vi.fn(), fetch: vi.fn() }));
vi.mock("@/lib/inboxClient", async (orig) => {
  const real = await orig<typeof import("@/lib/inboxClient")>();
  return { ...real, postMarkRead: act.read, postMarkUnread: act.unread, postMarkAllRead: act.all, fetchInbox: act.fetch };
});

import { AlertBell, BellBody } from "@/components/AlertBell";
import { BELL_COPY } from "@/lib/inboxKinds";
import { cachedInbox, clearInboxCache, loadInbox } from "@/lib/inboxCache";

const realClient = await vi.importActual<typeof import("@/lib/inboxClient")>("@/lib/inboxClient");

const reply = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status });

describe("inboxClient", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("retries a 401 once and uses the second answer", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(reply(401)).mockResolvedValueOnce(reply(200, { items: [], unread: 0 }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await realClient.fetchInbox()).toEqual({ items: [], unread: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("gives up after the second 401, with no third try", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply(401));
    vi.stubGlobal("fetch", fetchMock);
    expect(await realClient.fetchInbox()).toBeNull();
    expect(await realClient.postMarkRead("1")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("retries a mark's 401 with the same body, and never retries another failure", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(reply(401)).mockResolvedValueOnce(reply(200, { unread: 3 }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await realClient.postMarkUnread("9")).toBe(3);
    const bodies = fetchMock.mock.calls.map((c) => (c[1] as RequestInit).body);
    expect(bodies).toEqual([JSON.stringify({ action: "unread", id: "9" }), JSON.stringify({ action: "unread", id: "9" })]);
    fetchMock.mockReset().mockResolvedValue(reply(500));
    expect(await realClient.postMarkRead("1")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("the bell after a save fails", () => {
  type El = ReactElement<Record<string, unknown>>;
  const item = (id: string, read = false): InboxItem =>
    ({ id, workspace: "Acme", slug: "acme", billId: `b${id}`, identifier: `HB ${id}`, title: "A bill", text: "Passed", on: "2026-12-01", read }) as InboxItem;
  const draw = () => elements(render(AlertBell, { unread: 2, user: "u1" }));
  const body = () => draw().find((e) => e.type === BellBody) as El | undefined;
  const open = () => {
    (draw().find((e) => e.props.className === "bell-button")!.props.onClick as () => void)();
    return body()!;
  };

  beforeEach(async () => {
    harness.reset();
    clearInboxCache();
    router.push.mockReset();
    for (const m of [act.read, act.unread, act.all, act.fetch]) m.mockReset();
    act.fetch.mockResolvedValue({ items: [item("1"), item("2")], unread: 2 });
    vi.stubGlobal("window", { localStorage: { getItem: () => null, setItem: () => undefined } });
    await loadInbox("u1", async () => ({ items: [item("1"), item("2")], unread: 2 }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("says the change was not saved, offers a retry, and sends the mark again", async () => {
    act.read.mockResolvedValueOnce(null).mockResolvedValueOnce(1);
    act.fetch.mockResolvedValue({ items: [item("1"), item("2")], unread: 2 });
    const toggle = open().props.onToggleRead as (i: InboxItem) => Promise<void>;
    await toggle(cachedInbox("u1")!.items[0]!);
    await settle();
    const shown = body()!;
    expect(shown.props.saveFailed).toBe(true);
    const html = elements(BellBody(shown.props as Parameters<typeof BellBody>[0]));
    expect(html.some((e) => e.props.children === BELL_COPY.retry && e.props.onClick === shown.props.onRetrySave)).toBe(true);

    (shown.props.onRetrySave as () => void)();
    await settle();
    expect(act.read).toHaveBeenCalledTimes(2);
    expect(body()!.props.saveFailed).toBe(false);
    expect(router.push).not.toHaveBeenCalled();
  });

  it("stays quiet when the save works", async () => {
    act.read.mockResolvedValueOnce(1);
    const toggle = open().props.onToggleRead as (i: InboxItem) => Promise<void>;
    await toggle(cachedInbox("u1")!.items[0]!);
    await settle();
    expect(body()!.props.saveFailed).toBe(false);
  });

  const deferred = () => {
    let resolve!: (n: number | null) => void;
    const promise = new Promise<number | null>((r) => (resolve = r));
    return { promise, resolve };
  };
  const row = (id: string) => cachedInbox("u1")!.items.find((i) => i.id === id)!;
  // Opens the panel once; later calls read the open panel's handlers.
  const toggleOf = () => (body() ?? open()).props.onToggleRead as (i: InboxItem) => Promise<void>;
  const markAllOf = () => draw().find((e) => e.props.children === BELL_COPY.markAll)!.props.onClick as () => Promise<void>;
  const retryOf = () => body()!.props.onRetrySave as () => void;

  it("sends one row's marks in the order they were made, even when the first answers last", async () => {
    const first = deferred();
    act.read.mockReturnValueOnce(first.promise);
    act.unread.mockResolvedValueOnce(2);
    const toggle = toggleOf();
    const a = toggle(row("1"));
    const b = toggle(row("1"));
    await settle();
    expect(act.read).toHaveBeenCalledTimes(1);
    expect(act.unread).not.toHaveBeenCalled();
    first.resolve(1);
    await Promise.all([a, b]);
    await settle();
    expect(act.unread).toHaveBeenCalledTimes(1);
    expect(row("1").read).toBe(false);
  });

  it("orders Mark all read after a mark still on its way", async () => {
    const first = deferred();
    act.unread.mockReturnValueOnce(first.promise);
    act.all.mockResolvedValueOnce(0);
    await loadInbox("u1", async () => ({ items: [item("1", true), item("2")], unread: 1 }));
    const toggle = toggleOf();
    const a = toggle(row("1"));
    const b = markAllOf()();
    await settle();
    expect(act.all).not.toHaveBeenCalled();
    first.resolve(2);
    await Promise.all([a, b]);
    expect(act.all).toHaveBeenCalledTimes(1);
  });

  it("remembers two failed marks, sends both on retry, and reads the list once when they finish", async () => {
    act.read.mockResolvedValueOnce(null).mockResolvedValueOnce(null);
    act.fetch.mockResolvedValue({ items: [item("1"), item("2")], unread: 2 });
    const toggle = toggleOf();
    await toggle(row("1"));
    await settle();
    await toggle(row("2"));
    await settle();
    expect(body()!.props.saveFailed).toBe(true);
    const reads = act.fetch.mock.calls.length;
    act.read.mockResolvedValueOnce(1).mockResolvedValueOnce(0);
    act.fetch.mockResolvedValue({ items: [item("1", true), item("2", true)], unread: 0 });
    retryOf()();
    await settle();
    expect(act.read.mock.calls.map((c) => c[0])).toEqual(["1", "2", "1", "2"]);
    expect(act.fetch.mock.calls.length).toBe(reads + 1);
    expect(body()!.props.saveFailed).toBe(false);
    expect(row("1").read && row("2").read).toBe(true);
  });

  it("shows every retried row as saved even when the reload after the retry fails", async () => {
    act.read.mockResolvedValueOnce(null).mockResolvedValueOnce(null);
    act.fetch.mockResolvedValue({ items: [item("1"), item("2")], unread: 2 });
    const toggle = toggleOf();
    await toggle(row("1"));
    await settle();
    await toggle(row("2"));
    await settle();
    act.read.mockResolvedValueOnce(1).mockResolvedValueOnce(0);
    act.fetch.mockResolvedValue(null);
    retryOf()();
    await settle();
    expect(body()!.props.saveFailed).toBe(false);
    expect([row("1").read, row("2").read]).toEqual([true, true]);
  });

  it("drops a failed mark when the row is changed by hand, so a retry cannot replay it", async () => {
    act.read.mockResolvedValueOnce(null).mockResolvedValueOnce(null);
    act.unread.mockResolvedValueOnce(2);
    // Another device already read row 1, so the reload shows it read and the next choice is "unread".
    act.fetch.mockResolvedValue({ items: [item("1", true), item("2")], unread: 1 });
    const toggle = toggleOf();
    await toggle(row("1"));
    await settle();
    await toggle(row("2"));
    await settle();
    const stale = retryOf();
    await toggleOf()(row("1"));
    await settle();
    expect(body()!.props.saveFailed).toBe(true);
    act.read.mockResolvedValueOnce(1);
    stale();
    await settle();
    expect(act.read.mock.calls.map((c) => c[0])).toEqual(["1", "2", "2"]);
    expect(act.unread).toHaveBeenCalledTimes(1);
    expect(body()!.props.saveFailed).toBe(false);
  });

  it("clears the notice when Mark all read replaces the failed marks", async () => {
    act.read.mockResolvedValueOnce(null);
    act.all.mockResolvedValueOnce(0);
    act.fetch.mockResolvedValue({ items: [item("1"), item("2")], unread: 2 });
    await toggleOf()(row("1"));
    await settle();
    expect(body()!.props.saveFailed).toBe(true);
    await markAllOf()();
    await settle();
    expect(body()!.props.saveFailed).toBe(false);
    retryOf()();
    await settle();
    expect(act.read).toHaveBeenCalledTimes(1);
  });

  it("does not let a retry of a failed Mark all read undo a later choice on a row", async () => {
    const sent: string[] = [];
    const slow = deferred();
    act.all.mockImplementationOnce(() => (sent.push("all"), slow.promise)).mockImplementationOnce(() => (sent.push("all"), Promise.resolve(0)));
    act.unread.mockImplementation(async () => (sent.push("unread"), 1));
    const toggle = toggleOf();
    const a = markAllOf()();
    // Row 1 shows read now; the reader unreads it while Mark all read is still on its way.
    const b = toggle({ ...row("1"), read: true });
    slow.resolve(null);
    await Promise.all([a, b]);
    await settle();
    expect(body()!.props.saveFailed).toBe(true);
    retryOf()();
    await settle();
    expect(sent).toEqual(["all", "unread", "all", "unread"]);
    expect(act.read).not.toHaveBeenCalled();
    expect(body()!.props.saveFailed).toBe(false);
  });

  it("shows the failed save and the failed reload together when the list is gone", async () => {
    act.read.mockResolvedValueOnce(null);
    act.fetch.mockResolvedValue(null);
    await toggleOf()(row("1"));
    await settle();
    const shown = body()!;
    expect(cachedInbox("u1")).toBeNull();
    expect(shown.props.saveFailed).toBe(true);
    expect(shown.props.failed).toBe(true);
    const html = text(BellBody(shown.props as Parameters<typeof BellBody>[0]));
    expect(html).toContain(BELL_COPY.saveFailed);
    expect(html).toContain(BELL_COPY.failed);
  });

  it("says the list did not load above cached rows after two 401s", async () => {
    const stub = vi.fn().mockResolvedValue(reply(401));
    vi.stubGlobal("fetch", stub);
    act.fetch.mockImplementation(realClient.fetchInbox);
    // Rows read long ago, so the open reads them again behind the shown list.
    await loadInbox("u1", async () => ({ items: [item("1"), item("2")], unread: 2 }), () => 0);
    const shown = open();
    await settle();
    expect(stub).toHaveBeenCalledTimes(2);
    expect(cachedInbox("u1")!.items).toHaveLength(2);
    const now = body()!;
    expect(now.props.failed).toBe(true);
    const out = BellBody(now.props as Parameters<typeof BellBody>[0]);
    expect(text(out)).toContain(BELL_COPY.failed);
    expect(text(out)).toContain("HB 1");
    expect(shown).toBeDefined();
  });

  it("never navigates to sign-in itself", async () => {
    act.read.mockResolvedValue(null);
    act.fetch.mockResolvedValue(null);
    const toggle = open().props.onToggleRead as (i: InboxItem) => Promise<void>;
    await toggle(cachedInbox("u1")!.items[0]!);
    await settle();
    expect(router.push).not.toHaveBeenCalled();
    expect(router.replace).not.toHaveBeenCalled();
  });
});
