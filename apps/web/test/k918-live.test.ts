import { expect, it, vi } from "vitest";
import { LiveClient, COALESCE_MS } from "@/lib/live/client";
import { NOTICE_KINDS, type NoticeKind } from "@/lib/live/notice";
import { browserSocket, flush, newHub, notify } from "./k438-fakes";

it("reads the current route on each notice without reconnecting or dropping layout changes", async () => {
  vi.useFakeTimers();
  const { hub } = newHub();
  const { Socket } = browserSocket(() => hub, { user: "aaaaaaaa-0000-4000-8000-000000000001", client: null });
  let path = "/w/reports/insights";
  const refresh = vi.fn();
  const client = new LiveClient({ url: "wss://kestrel.test/w/reports/live", tabId: "my-tab-123",
    pathname: () => path, WebSocket: Socket, refresh });
  async function check(kind: NoticeKind, expected: boolean) {
    refresh.mockClear();
    await notify(hub, { kind, ids: [], actorTab: null, audience: { to: "members" } });
    vi.advanceTimersByTime(COALESCE_MS);
    expect(refresh, path + " " + kind).toHaveBeenCalledTimes(Number(expected));
  }
  try {
    client.start();
    await flush();
    for (const route of ["", "/insights", "/reports/1", "/lobbying", "/conflicts", "/bills/1", "/reports-old"]) {
      path = "/w/reports" + route;
      for (const kind of NOTICE_KINDS) {
        const expected = kind === "report" ? route === "/reports/1"
          : kind === "lobbying" ? route === "/lobbying"
          : kind === "conflict" ? ["/conflicts", "/bills/1"].includes(route) : true;
        await check(kind, expected);
      }
    }
  } finally {
    client.stop();
    vi.useRealTimers();
  }
});
