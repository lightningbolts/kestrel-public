import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { edgeCacheable, serveWithEdgeCache } from "@/lib/edgeCache";
import { memoryLimiter } from "@/lib/ratelimit";
import Layout from "@/app/(public)/layout";
import Organizations from "@/app/(public)/for-organizations/page";
import Privacy from "@/app/(public)/privacy/page";
import Terms from "@/app/(public)/terms/page";
import Bot from "@/app/(public)/bot/page";
import Compare from "@/app/(public)/compare/page";
import Orders from "@/app/(public)/executive-orders/page";
import Law from "@/app/(public)/law/page";

let district = "";
vi.mock("next/headers", () => ({ cookies: async () => ({
  getAll: () => [{ name: "kestrel_districts", value: district }],
  get: (name: string) => name === "kestrel_districts" ? { name, value: district } : undefined,
}) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({}), usePathname: () => "/", useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/cache", async (original) => ({
  ...await original<typeof import("@/lib/cache")>(),
  sharedRead: async ([key]: string[]) => {
    if (key === "executive-orders") return { places: [], page: 1, total: 0, rows: [] };
    if (key === "law") return {
      codes: [], bills: { total: 0, enacted: 0, jurisdictions: 0 }, votes: { legislatures: 0 },
      orders: { total: 0, jurisdictions: 0 }, hearings: { upcoming: 0, past: 0, jurisdictions: 0 },
      rules: { codes: 0, sections: 0 }, lobbying: { jurisdictions: 0 },
    };
    return [];
  },
}));

const req = (path: string, cookie: string) => new Request("https://kestrel.test" + path, { headers: { cookie } });
const readers = ["wa|congress:WA-7", "or|congress:OR-1"];
const pages = { "/for-organizations": Organizations, "/privacy": Privacy, "/terms": Terms,
  "/bot": Bot, "/compare": Compare, "/law": Law, "/executive-orders": Orders };

for (const [path, page] of Object.entries(pages)) {
  it(`renders identical anonymous documents for both districts on ${path}`, async () => {
    const bodies = [];
    for (district of readers) {
      const children = await page({ searchParams: Promise.resolve({}) });
      bodies.push(renderToStaticMarkup(await Layout({ children })));
      const cookie = "kestrel_districts=" + encodeURIComponent(district);
      expect(edgeCacheable(req(path + "/detail", cookie))).toBe(false);
      for (const privateCookie of ["kestrel_ws=acme", "sb-x-auth-token.0=xyz", "sb-x-auth-token=abc"]) {
        expect(edgeCacheable(req(path, cookie + "; " + privateCookie))).toBe(false);
      }
    }
    expect(bodies[0]).toBe(bodies[1]);
    expect(edgeCacheable(req(path, "kestrel_districts=wa"))).toBe(true);
  });
}

it("shares organizations across districts and bypasses even a warm cache for private readers", async () => {
  const store = new Map<string, Response>();
  const cache = {
    match: async (url: string) => store.get(url)?.clone(),
    put: async (url: string, response: Response) => store.set(url, response),
  } as unknown as Cache;
  const opts = { cache, limiter: memoryLimiter(), ctx: { waitUntil: () => {} }, version: "v1" };
  const serve = (path: string, cookie: string, body: string) => serveWithEdgeCache(req(path, cookie),
    async () => new Response(body, { headers: { "content-type": "text/html" } }), opts);
  for (const [i, value] of readers.entries()) {
    const cookie = "kestrel_districts=" + encodeURIComponent(value);
    expect(await (await serve("/for-organizations", cookie, "shared" + i)).text()).toBe("shared0");
    for (const extra of ["kestrel_ws=w" + i, "sb-x-auth-token=" + i]) {
      expect(await (await serve("/for-organizations", cookie + "; " + extra, value)).text()).toBe(value);
    }
    for (const path of ["/votes", "/people", "/civic", "/reps", "/", "/hearings", "/bills/wa/2025/hb1"]) {
      const response = await serve(path, cookie, value);
      expect(response.headers.get("cache-control")).toBe("private, no-store");
      expect(await response.text()).toBe(value);
    }
  }
  expect(store.size).toBe(1);
});
