// K-413 (decision 0471): the rest of the decision's table. Every public route whose values were
// already checked before K-413 gets a junk value here, and the test shows it is a 404 or is dropped
// before any shared cache key or data read. The shared cache is replaced by a recorder, and the
// public connection by one that fails the test if anything reaches it.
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

const rec = vi.hoisted(() => ({ keys: [] as unknown[][], reads: 0 }));
// The client finds nothing, except the list of legislatures Kestrel covers, which is the one read
// a junk value may cost (one entry shared by every page); every other read is counted.
const CODES = ["or", "us", "wa"];
const fakeClient = {
  query: async (sql: string) => {
    if (/select abbr from core\.jurisdictions/.test(sql)) return { rows: CODES.map((abbr) => ({ abbr })), rowCount: 3 };
    rec.reads += 1;
    return { rows: [], rowCount: 0 };
  },
};

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[], read: (client: unknown) => Promise<unknown>) => {
    rec.keys.push([...key]);
    return read(fakeClient);
  },
}));
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  withPublic: (read: (client: unknown) => Promise<unknown>) => read(fakeClient),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));

type SP = Record<string, string | string[] | undefined>;
const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const sp = (q: SP) => ({ searchParams: Promise.resolve(q) });
const params = <T,>(p: T) => ({ params: Promise.resolve(p) });
const keyText = () => JSON.stringify(rec.keys);

beforeEach(() => {
  rec.keys.length = 0;
  rec.reads = 0;
});

async function expect404(run: () => Promise<unknown>) {
  await expect(run()).rejects.toThrow("notFound");
  expect(rec.keys.filter((k) => k[0] !== "legislature-codes")).toEqual([]);
  expect(rec.reads).toBe(0);
}

describe("path values: an invalid one is a 404 with no key and no read", () => {
  it("/committees/[id]", async () => {
    const { default: Page } = await import("@/app/(public)/committees/[id]/page");
    await expect404(() => Page(params({ id: "not-a-uuid" })));
  });

  it("/people/[id]", async () => {
    const { default: Page } = await import("@/app/(public)/people/[id]/page");
    await expect404(() => Page({ ...params({ id: "'; drop table" }), ...sp({}) }));
  });

  it("/reps/[id]", async () => {
    const { default: Page } = await import("@/app/(public)/reps/[id]/page");
    await expect404(() => Page(params({ id: "x" })));
  });

  it("/votes/[id]", async () => {
    const { default: Page } = await import("@/app/(public)/votes/[id]/page");
    await expect404(() => Page({ ...params({ id: "123" }), ...sp({}) }));
  });

  it("/dashboards/districts/[map]", async () => {
    const { default: Page } = await import("@/app/(public)/dashboards/districts/[map]/page");
    await expect404(() => Page({ ...params({ map: "../../etc" }), ...sp({}) }));
  });

  it.each([
    ["zz", "2025-2026", "hb-1000"],
    ["wa", "2025-2026", "not a bill"],
    ["wa", "x".repeat(90), "hb-1000"],
  ])("/bills/%s/%s/%s, its text page, and its embed card", async (state, session, id) => {
    const { default: Bill } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const { default: Text } = await import("@/app/(public)/bills/[state]/[session]/[id]/text/page");
    const { default: Embed } = await import("@/app/embed/bills/[state]/[session]/[id]/page");
    await expect404(() => Bill({ ...params({ state, session, id }), ...sp({}) }));
    // An old ?version= address of the right shape is sent on to the text page with no read
    // (decision 0413), which then 404s; one of the wrong shape is a 404 at once.
    if (state === "zz") {
      rec.keys.length = 0;
      rec.reads = 0;
      await expect(Bill({ ...params({ state, session, id }), ...sp({ version: "v1" }) })).rejects.toThrow("redirect");
      expect(rec.keys).toEqual([]);
      expect(rec.reads).toBe(0);
    } else {
      await expect404(() => Bill({ ...params({ state, session, id }), ...sp({ version: "v1" }) }));
    }
    await expect404(() => Text({ ...params({ state, session, id }), ...sp({}) }));
    await expect404(() => Embed(params({ state, session, id })));
  });

  it("/bills/[state] (a redirect route)", async () => {
    const { GET } = await import("@/app/(public)/bills/[state]/route");
    const res = (await GET(new Request("https://k.test/bills/zz"), params({ state: "zz" }))) as Response;
    expect(res.status).toBe(404);
    expect(rec.keys).toEqual([]);
  });

  it("/votes/[id]/map (a JSON route)", async () => {
    const { GET } = await import("@/app/(public)/votes/[id]/map/route");
    const res = (await GET(new Request("https://k.test/votes/x/map"), params({ id: "x" }))) as Response;
    expect(res.status).toBe(404);
    expect(rec.keys).toEqual([]);
  });

  it("/dashboards/layers/[layer] (a JSON route)", async () => {
    const { GET } = await import("@/app/(public)/dashboards/layers/[layer]/route");
    const res = (await GET(new Request("https://k.test/dashboards/layers/zzz"), params({ layer: "zzz" }))) as Response;
    expect(res.status).toBe(404);
    expect(rec.keys).toEqual([]);
  });
});

describe("query values: an invalid one is dropped before any key", () => {
  it("/bills drops an unknown legislature, chamber, and date", async () => {
    const { default: Page } = await import("@/app/(public)/bills/(index)/page");
    await html(Page(sp({ state: "zz", chamber: "middle", from: "2026-13-45", page: "abc", after: "nope" })));
    for (const junk of ["zz", "middle", "2026-13-45", "nope"]) expect(keyText()).not.toContain(junk);
  });

  it("/compare drops a bill id that is not a UUID", async () => {
    const { default: Page } = await import("@/app/(public)/compare/page");
    await html(Page(sp({ bills: "abc,<x>,1" })));
    for (const junk of ["abc", "<x>"]) expect(keyText()).not.toContain(junk);
  });

  it("/dashboards drops an unknown sort", async () => {
    const { default: Page } = await import("@/app/(public)/dashboards/(index)/page");
    // The page's empty test data cannot render a full dashboard index; only its keys matter here.
    await html(Page(sp({ sort: "evil", dir: "sideways" }))).catch(() => null);
    expect(rec.keys.length).toBeGreaterThan(0);
    expect(keyText()).not.toContain("evil");
    expect(keyText()).not.toContain("sideways");
  });

  it("/reps drops a cursor that is not a UUID", async () => {
    const { default: Page } = await import("@/app/(public)/reps/(index)/page");
    await html(Page(sp({ older: "junk", usOlder: "junk", mine: "-4" })));
    expect(keyText()).not.toContain("junk");
  });

  it("/api/search reads nothing for a query too short to search", async () => {
    const { GET } = await import("@/app/api/search/route");
    const res = (await GET(new Request("https://k.test/api/search?q=%20a%20"))) as Response;
    expect(res.status).toBe(200);
    expect(rec.reads).toBe(0);
  });
});
