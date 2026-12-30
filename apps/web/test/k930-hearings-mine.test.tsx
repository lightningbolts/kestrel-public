// K-930 (decision 0831): /hearings?mine=committees read up to 300 rows for each committee plus one, on
// two connections one after the other. It now reads on one connection, up to 300 rows in all, and
// says so when it reaches them.
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const spy = vi.hoisted(() => ({ upcoming: [] as Record<string, unknown>[], rows: 0, seatsClient: null as unknown, listClient: null as unknown }));

vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined, has: () => false, getAll: () => [], set: () => {}, delete: () => {} }),
  headers: async () => new Headers(),
}));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/hearings",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({
  ...(await orig<object>()),
  readDistrictCookie: async () => ({ stateAbbr: "zz", districts: [{ kind: "lower", code: "1" }] }),
}));
vi.mock("@/lib/data/people", async (orig) => ({
  ...(await orig<object>()),
  membersFor: async (client: unknown) => {
    spy.seatsClient = client;
    return [{ personId: "p1" }, { personId: "p2" }];
  },
  committeesFor: async () =>
    new Map([
      ["p1", Array.from({ length: 30 }, (_, i) => ({ committeeId: `c${i}` }))],
      ["p2", Array.from({ length: 10 }, (_, i) => ({ committeeId: `c${i + 25}` }))],
    ]),
}));
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  withPublic: async (fn: (client: unknown) => Promise<unknown>) => {
    return fn({ query: async () => ({ rows: [] }) });
  },
  upcomingHearings: async (client: unknown, opts: Record<string, unknown>) => {
    spy.listClient = client;
    spy.upcoming.push(opts);
    return Array.from({ length: spy.rows }, (_, i) => ({
      id: `h${i}`, sourceKey: `s${i}`, day: "2027-02-01", startsAt: new Date("2027-02-01T17:00:00Z"), timeZone: "UTC", kind: "committee",
      committeeId: "c1", committeeName: "Committee", chamberName: "House", location: null, status: "scheduled", agendaUrl: null,
      abbr: "zz", items: [], adapter: null, asOf: null, time: "9 AM",
    }));
  },
}));

import * as hearingsModule from "@/app/(public)/hearings/page";

const render = async () =>
  renderToStaticMarkup((await hearingsModule.default({ searchParams: Promise.resolve({ mine: "committees" }) })) as ReactNode);

beforeEach(() => {
  spy.seatsClient = null;
  spy.listClient = null;
  spy.upcoming = [];
  spy.rows = 2;
});

describe("/hearings?mine=committees", () => {
  it("reads once, on one connection, up to 300 rows however many committees there are", async () => {
    await render();
    // The committees and the hearings are read on the same connection.
    expect(spy.seatsClient).not.toBeNull();
    expect(spy.listClient).toBe(spy.seatsClient);
    expect(spy.upcoming).toHaveLength(1);
    expect(spy.upcoming[0]!.limit).toBe(300);
    expect((spy.upcoming[0]!.anyOf as { committeeIds: string[] }).committeeIds).toHaveLength(35);
  });

  it("says so when the list reaches the ceiling, and not before", async () => {
    expect(await render()).not.toContain("Showing the first 300 hearings");
    spy.rows = 300;
    expect(await render()).toContain("Showing the first 300 hearings");
  });
});
