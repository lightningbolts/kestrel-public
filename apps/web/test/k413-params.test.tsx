// K-413 (decision 0471): every public page checks its query and path values before they reach SQL
// or a shared cache key. An invalid query value is dropped and the page shows as if it were
// absent; an invalid path value is a 404; nothing is a 500. Each page runs here with the shared
// cache replaced by a recorder (every key it names, then the read on a client that finds nothing)
// and the data functions behind it spied on, so a test sees whether a junk value got through.
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  permanentRedirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

const rec = vi.hoisted(() => ({ keys: [] as unknown[][] }));
// The client finds nothing, except the list of legislatures Kestrel covers.
const CODES = ["or", "us", "wa"];
const fakeClient = {
  query: async (sql: string) =>
    /select abbr from core\.jurisdictions/.test(sql)
      ? { rows: CODES.map((abbr) => ({ abbr })), rowCount: CODES.length }
      : { rows: [], rowCount: 0 },
};

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[], read: (client: unknown) => Promise<unknown>) => {
    rec.keys.push([...key]);
    return read(fakeClient);
  },
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const WA = {
  id: "ocd-jurisdiction/country:us/state:wa/government",
  abbr: "wa",
  name: "Washington",
  legislatureName: "Washington State Legislature",
  timezone: "America/Los_Angeles",
};

const US = {
  id: "ocd-jurisdiction/country:us/government",
  abbr: "us",
  name: "United States",
  legislatureName: "Congress",
  timezone: "America/New_York",
};

const spies = vi.hoisted(() => ({
  jurisdiction: vi.fn(),
  upcomingHearings: vi.fn(),
  figurePage: vi.fn(),
  orderDetail: vi.fn(),
  orderList: vi.fn(),
  floorVotePage: vi.fn(),
  directoryPage: vi.fn(),
}));

vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  jurisdiction: spies.jurisdiction,
  upcomingHearings: spies.upcomingHearings,
  withPublic: (read: (client: unknown) => Promise<unknown>) => read(fakeClient),
}));
vi.mock("@/lib/data/dashboards", async (orig) => ({ ...(await orig<object>()), figurePage: spies.figurePage }));
vi.mock("@/lib/data/orders", async (orig) => ({
  ...(await orig<object>()),
  orderDetail: spies.orderDetail,
  orderList: spies.orderList,
}));
vi.mock("@/lib/data/floorVotes", async (orig) => {
  const real = await orig<typeof import("@/lib/data/floorVotes")>();
  spies.floorVotePage.mockImplementation(real.floorVotePage);
  return { ...real, floorVotePage: spies.floorVotePage };
});
vi.mock("@/lib/data/directory", async (orig) => {
  const real = await orig<typeof import("@/lib/data/directory")>();
  spies.directoryPage.mockImplementation(real.directoryPage);
  return { ...real, directoryPage: spies.directoryPage };
});

import {
  addDays,
  chamberParam,
  clampedPage,
  dayParam,
  legislatureParam,
  orderNumberParam,
  pageParam,
} from "@/lib/params";
import { knownLegislature } from "@/lib/data/known";
import HearingsPage from "@/app/(public)/hearings/page";
import CivicPage from "@/app/(public)/civic/page";
import FloorVotesPage from "@/app/(public)/votes/page";
import FigurePageView from "@/app/(public)/dashboards/figures/[id]/page";
import ExecutiveOrderPage from "@/app/(public)/executive-orders/[state]/[number]/page";
import ExecutiveOrdersPage from "@/app/(public)/executive-orders/page";
import DashboardPage from "@/app/(public)/dashboards/[scope]/page";
import PeoplePage from "@/app/(public)/people/(index)/page";

type SP = Record<string, string | string[] | undefined>;

const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const sp = (q: SP) => ({ searchParams: Promise.resolve(q) });
/** Every key part the page named, as one string, to look for a junk value in. */
const keyText = () => JSON.stringify(rec.keys);

beforeEach(() => {
  rec.keys.length = 0;
  vi.clearAllMocks();
  spies.jurisdiction.mockImplementation(async (_c: unknown, abbr: string) => (abbr === "wa" ? WA : abbr === "us" ? US : null));
  spies.upcomingHearings.mockResolvedValue([]);
  spies.orderDetail.mockResolvedValue(null);
  spies.orderList.mockImplementation(async (_c: unknown, f: { page: number }) => ({ rows: [], total: 120, page: f.page }));
});

describe("the shared checkers", () => {
  it("accepts a legislature code's shape, and nothing else", () => {
    expect(legislatureParam("WA")).toBe("wa");
    expect(legislatureParam(" us ")).toBe("us");
    expect(legislatureParam(["pr", "wa"])).toBe("pr");
    for (const bad of ["constructor", "__proto__", "w", "wash", "", "wa'--", undefined, null]) {
      expect(legislatureParam(bad)).toBeNull();
    }
  });

  it("accepts only a legislature core.jurisdictions holds", async () => {
    expect(await knownLegislature("WA")).toBe("wa");
    expect(await knownLegislature("us")).toBe("us");
    expect(await knownLegislature("zz")).toBeNull();
    expect(await knownLegislature("constructor")).toBeNull();
  });

  it("accepts lower or upper as a chamber", () => {
    expect(chamberParam("Upper")).toBe("upper");
    expect(chamberParam("lower")).toBe("lower");
    expect(chamberParam("joint")).toBeNull();
    expect(chamberParam("x".repeat(500))).toBeNull();
  });

  it("accepts a real calendar date inside its window", () => {
    expect(dayParam("2026-02-28")).toBe("2026-02-28");
    expect(dayParam("2026-13-45")).toBeNull();
    expect(dayParam("2026-02-31")).toBeNull();
    expect(dayParam("2026-02-29")).toBeNull();
    expect(dayParam("9999-01-01")).toBeNull();
    expect(dayParam("2026-03-01", { min: "2026-03-02" })).toBeNull();
    expect(dayParam("2026-03-01", { max: "2026-02-28" })).toBeNull();
    expect(addDays("2026-02-28", 1)).toBe("2026-03-01");
  });

  it("reads a page number as 1 or more", () => {
    expect(pageParam("3")).toBe(3);
    expect(pageParam("0")).toBe(1);
    expect(pageParam("-2")).toBe(1);
    expect(pageParam("1e9")).toBe(1);
    expect(pageParam("99999999")).toBe(1);
  });

  it("clamps a page past the end to the last page, reading the first page first", async () => {
    const read = vi.fn(async (page: number) => ({ page, total: 120 }));
    const out = await clampedPage(999_999, read, (d) => Math.ceil(d.total / 50));
    expect(out.page).toBe(3);
    expect(read.mock.calls.map((c) => c[0])).toEqual([1, 3]);
    const miss = await clampedPage(4, async () => null, () => 9);
    expect(miss).toEqual({ page: 1, data: null });
  });

  it("accepts an executive order number as sources write it", () => {
    for (const ok of ["14438", "25-01", "06-05-43", "JBE 2016-01", "2025%2D01"]) expect(orderNumberParam(ok)).not.toBeNull();
    expect(orderNumberParam("2025%2D01")).toBe("2025-01");
    for (const bad of ["", " ", "<script>", "a".repeat(41), "x\u0000y", "../etc", "%"]) {
      expect(orderNumberParam(bad)).toBeNull();
    }
  });
});

describe("/hearings", () => {
  it.each(["2026-13-45", "2026-02-31", "not-a-date", "1900-01-01", "2099-01-01"])(
    "?from=%s shows the default week, with no 500 and no junk in a key",
    async (from) => {
      const page = await html(HearingsPage(sp({ from })));
      expect(page).toContain("next 7 days");
      expect(keyText()).not.toContain(from);
      expect(spies.upcomingHearings).toHaveBeenCalledTimes(1);
      expect(spies.upcomingHearings.mock.calls[0]![1].fromDay).toBeNull();
    },
  );

  it("still reads a later week the address asks for", async () => {
    const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());
    const from = addDays(today, 7);
    await html(HearingsPage(sp({ from })));
    expect(spies.upcomingHearings.mock.calls[0]![1].fromDay).toBe(from);
    expect(rec.keys).toContainEqual(["hearings", "all", from]);
  });

  it("drops an unknown legislature and shows all legislatures", async () => {
    await html(HearingsPage(sp({ state: "zz<b>" })));
    expect(keyText()).not.toContain("zz");
    expect(spies.jurisdiction).not.toHaveBeenCalled();
  });
});

describe("/civic", () => {
  it("drops an unknown legislature before it names a key", async () => {
    await html(CivicPage(sp({ state: "x".repeat(200) })));
    expect(keyText()).not.toContain("xxx");
    // With no district cookie the page asks for a legislature instead of assuming one (K-598).
    expect(rec.keys).toContainEqual(["civic", "states"]);
    expect(spies.jurisdiction.mock.calls.every((c) => c[1] === "wa")).toBe(true);
  });
});

describe("/votes", () => {
  it("drops an unknown legislature and a chamber that is not lower or upper", async () => {
    await html(FloorVotesPage(sp({ state: "qq", chamber: "anything-at-all" })));
    expect(keyText()).not.toContain("qq");
    expect(keyText()).not.toContain("anything-at-all");
    expect(rec.keys).toContainEqual(["floor-votes", "us", null, 1]);
  });

  it("keeps lower or upper", async () => {
    await html(FloorVotesPage(sp({ chamber: "upper" })));
    expect(rec.keys).toContainEqual(["floor-votes", "us", "upper", 1]);
  });

  it("shows the last page for a page past it, under no key of its own", async () => {
    await html(FloorVotesPage(sp({ page: "9999" })));
    expect(keyText()).not.toContain("9999");
    expect(spies.floorVotePage.mock.calls.map((c) => c[2].page)).toEqual([1]);
  });
});

describe("/dashboards/figures/[id]", () => {
  const ID = "01900000-0000-7000-8000-0000000f0001";
  const figure = (page: number) => ({
    figure: {
      id: ID,
      chamberId: null,
      grp: "all",
      label: "Bills introduced",
      measure: "introduced",
      value: 150,
      kind: "bills",
      ord: 1,
      scope: "wa",
      panel: "activity",
      total: 150,
    },
    panel: {
      scope: "wa",
      panel: "activity",
      jurisdictionId: WA.id,
      sessionId: "s",
      sessionName: "2025-2026",
      sessionIdentifier: "2025",
      computedAt: new Date("2026-11-30T12:00:00Z"),
      sources: [],
      facts: {},
      figures: [],
      timeZone: WA.timezone,
    },
    legislature: { abbr: "wa", title: "Washington State Legislature" },
    chamberName: null,
    bills: [],
    members: [],
    page,
    pageSize: 50,
  });

  it("?page=999999 shows the last page and names no key for the junk page", async () => {
    spies.figurePage.mockImplementation(async (_c: unknown, _id: string, page: number) => figure(page));
    const page = await html(FigurePageView({ params: Promise.resolve({ id: ID }), ...sp({ page: "999999" }) }));
    expect(page).toContain("101 to 150 of 150");
    expect(page).not.toContain("99,999,801");
    expect(spies.figurePage.mock.calls.map((c) => c[2])).toEqual([1, 3]);
    expect(keyText()).not.toContain("999999");
  });

  it("a figure id that is not a UUID is a 404 with no read", async () => {
    await expect(FigurePageView({ params: Promise.resolve({ id: "nope" }), ...sp({}) })).rejects.toThrow("notFound");
    expect(rec.keys.filter((k) => k[0] !== "legislature-codes")).toEqual([]);
    expect(spies.figurePage).not.toHaveBeenCalled();
  });
});

describe("/executive-orders/[state]/[number]", () => {
  it.each([
    ["zz", "25-01"],
    ["wa", "x".repeat(40) + "y"],
    ["wa", "<script>"],
    ["constructor", "1"],
  ])("%s / %s is a 404 with no read and no key", async (state, number) => {
    await expect(ExecutiveOrderPage({ params: Promise.resolve({ state, number }) })).rejects.toThrow("notFound");
    expect(rec.keys.filter((k) => k[0] !== "legislature-codes")).toEqual([]);
    expect(spies.orderDetail).not.toHaveBeenCalled();
  });

  it("a well-formed number that is not on file is a 404", async () => {
    await expect(ExecutiveOrderPage({ params: Promise.resolve({ state: "WA", number: "25-99" }) })).rejects.toThrow("notFound");
    expect(spies.orderDetail.mock.calls[0]!.slice(1)).toEqual(["wa", "25-99"]);
  });
});

describe("/executive-orders", () => {
  it("drops an unknown legislature and clamps a page past the end", async () => {
    await html(ExecutiveOrdersPage(sp({ j: "zz,wa", page: "500000" })));
    expect(keyText()).not.toContain("zz");
    expect(keyText()).not.toContain("500000");
    expect(spies.orderList.mock.calls.map((c) => [c[1].j, c[1].page])).toEqual([
      [["wa"], 1],
      [["wa"], 3],
    ]);
  });
});

describe("/dashboards/[scope]", () => {
  it("a scope that is no legislature is a 404 with no read", async () => {
    await expect(DashboardPage({ params: Promise.resolve({ scope: "zz" }), ...sp({}) })).rejects.toThrow("notFound");
    expect(rec.keys.filter((k) => k[0] !== "legislature-codes")).toEqual([]);
  });

  it("a ?state= that is no legislature is dropped, not followed", async () => {
    await expect(DashboardPage({ params: Promise.resolve({ scope: "zz" }), ...sp({ state: "qq" }) })).rejects.toThrow("notFound");
    await DashboardPage({ params: Promise.resolve({ scope: "wa" }), ...sp({ state: "qq" }) }).catch((e: Error) => {
      expect(e.message).not.toContain("redirect");
    });
  });
});

describe("/people", () => {
  it("drops an unknown legislature, and a search names no shared key", async () => {
    await html(PeoplePage(sp({ leg: "zz", q: "smith-unique-words" })));
    expect(keyText()).not.toContain("zz");
    expect(keyText()).not.toContain("smith-unique-words");
    expect(spies.directoryPage).toHaveBeenCalled();
    expect(spies.directoryPage.mock.calls.every((c) => c[1].leg.length === 0)).toBe(true);
  });
});
