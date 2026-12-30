// K-415 (decision 0473): the edge cache for anonymous public pages. A public page asked for with no
// auth, district, or workspace cookie is cacheable for at most 60 seconds; everything else is
// `private, no-store`. A cached page never carries a reader's data: the test renders the public
// layout anonymously as the page and checks the stored copy.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [], get: () => undefined, set: () => undefined }) }));
const authClient = vi.fn();
vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  authClient,
}));

const { deployedVersion, EDGE_CACHE_CONTROL, EDGE_TTL, DISTRICT_COOKIE_NAME, edgeCacheable, edgeKey, serveWithEdgeCache, settle } = await import("@/lib/edgeCache");
const { DISTRICT_COOKIE } = await import("@/lib/data/districts");
const { memoryLimiter } = await import("@/lib/ratelimit");
const PublicLayout = (await import("@/app/(public)/layout")).default;

const URL_BASE = "https://kestrel.test";
const get = (path: string, headers: Record<string, string> = {}) => new Request(`${URL_BASE}${path}`, { headers });
const html = (body: string, headers: Record<string, string> = {}) =>
  new Response(body, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "private, no-cache, no-store, max-age=0, must-revalidate", ...headers } });

/**
 * An in-memory stand-in for the Workers Cache API, keyed by URL. Like Cloudflare, it raises a stored
 * copy's max-age to the zone's Browser Cache TTL when it answers (seen in production, K-933).
 */
function memoryCache() {
  const store = new Map<string, Response>();
  return {
    store,
    async match(key: RequestInfo | URL) {
      const kept = store.get(String(key))?.clone();
      if (!kept) return undefined;
      const hit = new Response(kept.body, kept);
      hit.headers.set("cache-control", (hit.headers.get("cache-control") ?? "").replace(/(^|, )max-age=\d+/, "$1max-age=14400"));
      hit.headers.set("cf-cache-status", "HIT");
      return hit;
    },
    async put(key: RequestInfo | URL, res: Response) {
      store.set(String(key), res);
    },
  } as unknown as Cache & { store: Map<string, Response> };
}

function context() {
  const pending: Promise<unknown>[] = [];
  return { pending, waitUntil: (p: Promise<unknown>) => void pending.push(p) };
}

describe("which requests are cacheable", () => {
  it("allows an anonymous GET for a public page", () => {
    for (const p of ["/", "/bills", "/bills?state=wa", "/dashboards", "/dashboards/districts/wa-lower", "/votes/abc", "/people"]) {
      expect(edgeCacheable(get(p)), p).toBe(true);
    }
    expect(edgeCacheable(get("/bills", { cookie: "__cf_bm=x; kestrel-bill-open=panel" }))).toBe(true);
  });

  it("refuses an auth, district, or workspace cookie", () => {
    expect(edgeCacheable(get("/bills", { cookie: "sb-x-auth-token=abc" }))).toBe(false);
    expect(edgeCacheable(get("/bills", { cookie: "sb-x-auth-token.0=abc" }))).toBe(false);
    expect(edgeCacheable(get("/reps", { cookie: `${DISTRICT_COOKIE}=wa%7Ccongress%3AWA-7` }))).toBe(false);
    expect(edgeCacheable(get("/bills", { cookie: "kestrel_ws=acme" }))).toBe(false);
  });

  it("refuses workspace routes, sign-in, APIs, other methods, and client navigations", () => {
    for (const p of ["/w", "/w/acme", "/w/acme/bills", "/account", "/sign-in", "/sign-up", "/auth/callback", "/api/search?q=x", "/health", "/oauth/token", "/invite/t"]) {
      expect(edgeCacheable(get(p)), p).toBe(false);
    }
    expect(edgeCacheable(new Request(`${URL_BASE}/bills`, { method: "POST" }))).toBe(false);
    expect(edgeCacheable(get("/bills?_rsc=1x2y"))).toBe(false);
    expect(edgeCacheable(get("/bills", { rsc: "1" }))).toBe(false);
    expect(edgeCacheable(get("/bills", { "next-router-prefetch": "1" }))).toBe(false);
  });

  it("keeps the district cookie's name in step with the finder", () => {
    expect(DISTRICT_COOKIE_NAME).toBe(DISTRICT_COOKIE);
  });
});

describe("headers", () => {
  it("caches for at most 60 seconds, and never in the browser", () => {
    expect(EDGE_TTL).toBeLessThanOrEqual(60);
    expect(EDGE_CACHE_CONTROL).toMatch(/^public, max-age=0, s-maxage=(\d+)$/);
    expect(Number(EDGE_CACHE_CONTROL.match(/s-maxage=(\d+)/)![1])).toBeLessThanOrEqual(60);
  });

  it("tells the browser to keep no page, and stores one only for a cacheable 200 that sets no cookie", () => {
    expect(settle(true, html("x")).res.headers.get("cache-control")).toBe("private, no-store");
    expect(settle(true, html("x")).store).toBe(true);
    expect(settle(false, html("x")).res.headers.get("cache-control")).toBe("private, no-store");
    expect(settle(true, html("x", { "set-cookie": "a=b" })).res.headers.get("cache-control")).toBe("private, no-store");
    expect(settle(true, new Response("x", { status: 404, headers: { "content-type": "text/html" } })).res.headers.get("cache-control")).toBe("private, no-store");
    expect(settle(true, html("x", { "set-cookie": "a=b" })).store).toBe(false);
  });

  it("leaves a JSON route's own header alone", () => {
    const json = Response.json({}, { headers: { "cache-control": "public, max-age=300" } });
    expect(settle(true, json).res.headers.get("cache-control")).toBe("public, max-age=300");
    expect(settle(true, json).store).toBe(false);
  });
});

describe("serveWithEdgeCache", () => {
  it("stores an anonymous public page, serves it again, and it holds no reader's data", async () => {
    const cache = memoryCache();
    const ctx = context();
    // The page as an anonymous reader gets it: the public layout with no session.
    const page = renderToStaticMarkup(await PublicLayout({ children: <p>Bills</p> }));
    const next = vi.fn(async () => html(page));
    const first = await serveWithEdgeCache(get("/bills"), next, { cache, limiter: memoryLimiter(), ctx, version: "v1" });
    await Promise.all(ctx.pending);
    expect(first.headers.get("cache-control")).toBe("private, no-store");
    expect(cache.store.get(edgeKey(`${URL_BASE}/bills`, "v1"))!.headers.get("cache-control")).toBe(EDGE_CACHE_CONTROL);
    const stored = await cache.match(edgeKey(`${URL_BASE}/bills`, "v1"));
    expect(stored).toBeDefined();
    const body = await stored!.text();
    // The header's button is the layout's one session-dependent mark (the footer always links /w).
    expect(body).toContain('class="btn link" href="/sign-in">Sign in</a>');
    expect(body).not.toContain(">Workspace</a>");
    expect(body).not.toMatch(/Sign out|sb-[a-z0-9]+-auth-token/);
    expect(authClient).not.toHaveBeenCalled();

    const second = await serveWithEdgeCache(get("/bills"), next, { cache, limiter: memoryLimiter(), ctx, version: "v1" });
    expect(next).toHaveBeenCalledTimes(1);
    expect(await second.text()).toBe(page);
  });

  it("counts a cache hit against the public rate limit", async () => {
    const cache = memoryCache();
    const ctx = context();
    const limiter = { allow: vi.fn(async () => true) };
    await serveWithEdgeCache(get("/hearings"), async () => html("h"), { cache, limiter, ctx, version: "v1" });
    await Promise.all(ctx.pending);
    expect(limiter.allow).not.toHaveBeenCalled(); // a miss is limited by the middleware
    await serveWithEdgeCache(get("/hearings", { "cf-connecting-ip": "203.0.113.5" }), async () => html("h"), { cache, limiter, ctx, version: "v1" });
    expect(limiter.allow).toHaveBeenCalledWith("public", "203.0.113.5");
    limiter.allow.mockResolvedValueOnce(false);
    const blocked = await serveWithEdgeCache(get("/hearings"), async () => html("h"), { cache, limiter, ctx, version: "v1" });
    expect(blocked.status).toBe(429);
    expect(blocked.headers.get("cache-control")).toBe("private, no-store");
  });

  it("never stores or serves a page for a reader with an auth or district cookie, or a workspace page", async () => {
    const cache = memoryCache();
    const ctx = context();
    await serveWithEdgeCache(get("/bills"), async () => html("anonymous"), { cache, limiter: memoryLimiter(), ctx, version: "v1" });
    await Promise.all(ctx.pending);
    for (const [path, cookie] of [
      ["/bills", "sb-x-auth-token=abc"],
      ["/bills", "kestrel_districts=wa%7Clower%3A34"],
      ["/w/acme", ""],
    ] as const) {
      const res = await serveWithEdgeCache(get(path, cookie ? { cookie } : {}), async () => html("mine"), { cache, limiter: memoryLimiter(), ctx, version: "v1" });
      expect(res.headers.get("cache-control"), `${path} ${cookie}`).toBe("private, no-store");
      expect(await res.text()).toBe("mine");
    }
    await Promise.all(ctx.pending);
    expect([...cache.store.keys()]).toEqual([edgeKey(`${URL_BASE}/bills`, "v1")]);
  });

  it("does not store a page that sets a cookie", async () => {
    const cache = memoryCache();
    const ctx = context();
    const res = await serveWithEdgeCache(get("/bills"), async () => html("x", { "set-cookie": "kestrel_ws=acme" }), { cache, limiter: memoryLimiter(), ctx, version: "v1" });
    await Promise.all(ctx.pending);
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(cache.store.size).toBe(0);
  });
});

describe("what a browser may keep (K-933, decision 0834)", () => {
  it("never lets a browser keep a page, on a miss or on a hit Cloudflare re-labelled", async () => {
    const cache = memoryCache();
    const ctx = context();
    const serve = () => serveWithEdgeCache(get("/dashboards"), async () => html("signed out"), { cache, limiter: memoryLimiter(), ctx, version: "v1" });
    const miss = await serve();
    await Promise.all(ctx.pending);
    const hit = await serve();
    expect(hit.headers.get("cf-cache-status")).toBe("HIT");
    for (const res of [miss, hit]) expect(res.headers.get("cache-control")).toBe("private, no-store");
    expect(await hit.text()).toBe("signed out");
  });

  it("does not serve one deploy's page after the next deploy, whose styles are different files", async () => {
    const cache = memoryCache();
    const ctx = context();
    const serve = (version: string) =>
      serveWithEdgeCache(get("/bills?q=tax"), async () => html(`styles of ${version}`), { cache, limiter: memoryLimiter(), ctx, version });
    await serve("v1");
    await Promise.all(ctx.pending);
    expect(await (await serve("v2")).text()).toBe("styles of v2");
    expect(await (await serve("v1")).text()).toBe("styles of v1");
  });

  it("keeps two addresses apart even when one names our own key", () => {
    const keys = ["/bills", "/bills?__kestrel_version=v1", "/bills?q=a", "/bills?q=b"].map((p) => edgeKey(`${URL_BASE}${p}`, "v1"));
    expect(new Set(keys).size).toBe(keys.length);
  });
});

describe("the Worker entry", () => {
  it("runs the edge cache in front of OpenNext", () => {
    const wrangler = readFileSync(join(__dirname, "..", "wrangler.jsonc"), "utf8");
    expect(wrangler).toMatch(/"main": "worker\.ts"/);
    const worker = readFileSync(join(__dirname, "..", "worker.ts"), "utf8");
    expect(worker).toContain('from "./.open-next/worker.js"');
    expect(worker).toContain("serveWithEdgeCache(");
    // Each deploy's id reaches the cache key through this binding (K-933).
    expect(wrangler).toMatch(/"version_metadata": \{ "binding": "CF_VERSION_METADATA" \}/);
    expect(worker).toContain("version: deployedVersion(env)");
    expect(deployedVersion({ CF_VERSION_METADATA: { id: "v7", tag: "", timestamp: "" } })).toBe("v7");
  });
});
