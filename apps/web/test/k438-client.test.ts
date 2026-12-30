// K-438 (decision 0496): the browser side. A notice from another tab makes one refresh per 300 ms
// burst; this tab's own notice is skipped; a hidden tab or an open dialog waits; a dropped socket
// reconnects with backoff and refreshes once; focus and `online` refresh once; server action
// requests carry the tab's id.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BACKOFF_MS, COALESCE_MS, installTabHeader, LiveClient, MAX_FAILURES } from "@/lib/live/client";
import { TAB_HEADER } from "@/lib/live/notice";
import { browserSocket, flush, newHub, notify } from "./k438-fakes";

const USER = "aaaaaaaa-0000-4000-8000-000000000001";
const LIST = "11111111-2222-4333-8444-555555555555";

function setup(opts: { hidden?: () => boolean; blocked?: () => boolean } = {}) {
  const { hub } = newHub();
  const { Socket, net } = browserSocket(() => hub, { user: USER, client: null });
  let refreshed = 0;
  const client = new LiveClient({
    url: "wss://kestrel.test/w/acme/live",
    tabId: "tab-mine-0001",
    refresh: () => void (refreshed += 1),
    WebSocket: Socket,
    random: () => 1,
    ...opts,
  });
  const send = (actorTab: string | null = "tab-other-01") =>
    notify(hub, { kind: "track", ids: [LIST], actorTab, audience: { to: "members" } });
  return { hub, net, client, send, refreshes: () => refreshed };
}

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("LiveClient", () => {
  it("makes one refresh for a burst of notices", async () => {
    const t = setup();
    t.client.start();
    await flush();
    await t.send();
    await t.send();
    vi.advanceTimersByTime(100);
    await t.send();
    expect(t.refreshes()).toBe(0);
    vi.advanceTimersByTime(COALESCE_MS);
    expect(t.refreshes()).toBe(1);
    vi.advanceTimersByTime(5000);
    expect(t.refreshes()).toBe(1);
  });

  it("skips its own tab's notice", async () => {
    const t = setup();
    t.client.start();
    await flush();
    await t.send("tab-mine-0001");
    vi.advanceTimersByTime(2000);
    expect(t.refreshes()).toBe(0);
  });

  it("ignores a message that is not a notice", async () => {
    const t = setup();
    t.client.start();
    await flush();
    t.net.sockets[0]!.onmessage?.({ data: "pong" });
    t.net.sockets[0]!.onmessage?.({ data: JSON.stringify({ kind: "list", ids: [], html: "<b>x</b>" }).replace('"list"', '"evil"') });
    vi.advanceTimersByTime(2000);
    expect(t.refreshes()).toBe(0);
  });

  it("holds a refresh while the tab is hidden, and makes it when the tab is shown", async () => {
    let hidden = true;
    const t = setup({ hidden: () => hidden });
    t.client.start();
    await flush();
    await t.send();
    vi.advanceTimersByTime(2000);
    expect(t.refreshes()).toBe(0);
    hidden = false;
    t.client.wake();
    vi.advanceTimersByTime(COALESCE_MS);
    expect(t.refreshes()).toBe(1);
  });

  it("waits while a dialog is open, then refreshes once it closes", async () => {
    let open = true;
    const t = setup({ blocked: () => open });
    t.client.start();
    await flush();
    await t.send();
    vi.advanceTimersByTime(3000);
    expect(t.refreshes()).toBe(0);
    open = false;
    vi.advanceTimersByTime(600);
    expect(t.refreshes()).toBe(1);
  });

  it("reconnects with backoff after a drop and refreshes once", async () => {
    const t = setup();
    t.client.start();
    await flush();
    expect(t.net.opened).toBe(1);
    t.net.down = true;
    t.net.sockets[0]!.drop();
    expect(t.client.connected).toBe(false);
    vi.advanceTimersByTime(BACKOFF_MS[0]);
    await flush(); // the first try fails: the network is down
    vi.advanceTimersByTime(BACKOFF_MS[1]);
    await flush();
    expect(t.net.opened).toBe(1);
    t.net.down = false;
    vi.advanceTimersByTime(BACKOFF_MS[2]);
    await flush();
    expect(t.net.opened).toBe(2);
    expect(t.refreshes()).toBe(0);
    vi.advanceTimersByTime(COALESCE_MS);
    expect(t.refreshes()).toBe(1);
  });

  it("stops trying after many failures in a row, and tries again on focus", async () => {
    const t = setup();
    t.net.down = true;
    t.client.start();
    for (let i = 0; i <= MAX_FAILURES + 2; i++) {
      await flush();
      vi.advanceTimersByTime(30_000);
    }
    const tries = t.net.sockets.length;
    expect(tries).toBe(MAX_FAILURES + 1);
    vi.advanceTimersByTime(600_000);
    expect(t.net.sockets.length).toBe(tries);
    t.net.down = false;
    t.client.wake();
    await flush();
    expect(t.net.opened).toBe(1);
  });

  it("refreshes once on focus and visibility together", async () => {
    const t = setup();
    t.client.start();
    await flush();
    t.client.wake();
    t.client.wake();
    vi.advanceTimersByTime(COALESCE_MS);
    expect(t.refreshes()).toBe(1);
  });

  it("stops cleanly", async () => {
    const t = setup();
    t.client.start();
    await flush();
    await t.send();
    t.client.stop();
    vi.advanceTimersByTime(5000);
    expect(t.refreshes()).toBe(0);
    expect(t.client.connected).toBe(false);
  });
});

describe("installTabHeader", () => {
  it("adds the tab id to server action requests only", async () => {
    const seen: Headers[] = [];
    const target = {
      fetch: (async (_input: RequestInfo | URL, init?: RequestInit) => {
        seen.push(new Headers(init?.headers));
        return new Response("ok");
      }) as typeof fetch,
    };
    installTabHeader(target, "tab-mine-0001");
    installTabHeader(target, "tab-mine-0001");
    await target.fetch("/w/acme", { method: "POST", headers: { Accept: "text/x-component", "Next-Action": "abc" } });
    await target.fetch("/w/acme", { method: "POST", headers: [["next-action", "abc"]] });
    await target.fetch("/api/search", { headers: { accept: "application/json" } });
    expect(seen.map((h) => h.get(TAB_HEADER))).toEqual(["tab-mine-0001", "tab-mine-0001", null]);
    expect(seen[0]!.get("next-action")).toBe("abc");
  });
});
