// Auth sweep (AGENTS.md section 6): every non-public route returns 401 without a session, and the
// public routes are exactly the ones marked with route.public(...).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it } from "vitest";
import { MIDDLEWARE_MATCHER } from "@/lib/middleware-matcher";
import { memoryLimiter, LIMITS } from "@/lib/ratelimit";
import {
  BEARER_ROUTES,
  PUBLIC_FILES,
  PUBLIC_ROUTES,
  gate,
  isBearerPath,
  isKnownPath,
  isPrefetch,
  isPublicPath,
} from "@/lib/route";
import { existsSync } from "node:fs";

const APP = join(__dirname, "..", "app");

type RouteFile = { file: string; path: string };

/** Every page.tsx and route.ts under app/, with its app-directory path. */
function routeFiles(dir = APP): RouteFile[] {
  const out: RouteFile[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) out.push(...routeFiles(full));
    else if (/^(page|route)\.(tsx?|jsx?)$/.test(name)) {
      const segs = relative(APP, dir).split(sep).filter((s) => s && !/^\(.*\)$/.test(s));
      out.push({ file: full, path: "/" + segs.join("/") });
    }
  }
  return out;
}

/** A concrete URL for an app-directory path: each dynamic segment becomes a sample value. */
function sample(path: string): string {
  return (
    path
      .split("/")
      .filter(Boolean)
      .map((seg) => (/^\[\[\.\.\..+\]\]$/.test(seg) ? "" : /^\[.+\]$/.test(seg) ? "sample-1" : seg))
      .filter(Boolean)
      .map((s) => "/" + s)
      .join("") || "/"
  );
}

const routes = routeFiles();

describe("auth sweep", () => {
  it("opens only the assistant preview and protects chats and tools", () => {
    expect(routes.map((r) => r.path)).toEqual(expect.arrayContaining(["/assistant", "/assistant/[chatId]"]));
    expect(isPublicPath("/assistant")).toBe(true);
    for (const path of ["/assistant/chat-1", "/api/assistant/turn", "/api/assistant/threads", "/api/assistant/tool"]) {
      expect(isKnownPath(path)).toBe(true);
      expect(isPublicPath(path)).toBe(false);
    }
  });
  it("includes the inbox in the session and rate-limit sweep", () => {
    expect(routes.map((r) => r.path)).toContain("/api/inbox");
    expect(isPublicPath("/api/inbox")).toBe(false);
    expect(isBearerPath("/api/inbox")).toBe(false);
  });

  it("finds the app's routes", () => {
    expect(routes.length).toBeGreaterThan(5);
  });

  it("keeps every bearer route out of the public list", () => {
    for (const p of BEARER_ROUTES) {
      expect(routes.map((r) => r.path)).toContain(p);
      expect(PUBLIC_ROUTES as readonly string[]).not.toContain(p);
    }
  });

  it("lists exactly the routes marked route.public(...)", () => {
    const marked = routes
      .filter((r) => readFileSync(r.file, "utf8").includes("route.public("))
      .map((r) => r.path);
    expect([...new Set(marked)].sort()).toEqual([...PUBLIC_ROUTES].sort());
  });

  const gated = routes.filter((r) => !(PUBLIC_ROUTES as readonly string[]).includes(r.path));

  it.each(gated.map((r) => [r.path, sample(r.path)]))(
    "%s answers 401 to JSON and sends a page to sign-in without a session",
    async (_path, url) => {
      expect(isPublicPath(url)).toBe(false);
      const limiter = memoryLimiter();
      // A bearer route (the MCP endpoint, K-160) takes a token, never a session: it keeps its 401
      // challenge for every caller. Every other private route answers JSON with 401 and sends a
      // page request on to sign-in with the address it asked for (K-601, finding #1).
      const bearer = isBearerPath(url);
      // A private API route (K-700's /api/ai routes, the first) is never a page: it answers 401 to
      // every caller, as the gate does for any /api/ path, and never redirects to sign-in.
      const api = url.startsWith("/api/");
      for (const wantsJson of [true, false]) {
        const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.1", wantsJson }, limiter);
        if (bearer || wantsJson || api) expect(res?.status).toBe(401);
        else {
          expect(res?.status).toBe(302);
          expect(res?.headers.get("location")).toBe(`/sign-in?redirect_url=${encodeURIComponent(url)}`);
        }
      }
      const withSession = await gate({ pathname: url, sessionUserId: "user_1", ip: "198.51.100.1", wantsJson: false }, limiter);
      if (bearer) expect(withSession?.status).toBe(401);
      else expect(withSession).toBeNull();
      if (bearer) {
        const ok = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.1", wantsJson: true, bearer: true }, limiter);
        expect(ok).toBeNull();
      }
    },
  );

  it.each(PUBLIC_ROUTES.map((p) => [p, sample(p)]))("%s opens without a session", async (_p, url) => {
    const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.2", wantsJson: false }, memoryLimiter());
    expect(res).toBeNull();
  });

  it("opens only the metadata files that exist in app/", async () => {
    const files: Record<string, string> = { "/icon.svg": "icon.svg", "/robots.txt": "robots.ts" };
    expect(Object.keys(files).sort()).toEqual([...PUBLIC_FILES].sort());
    for (const [url, file] of Object.entries(files)) {
      expect(existsSync(join(APP, file)), file).toBe(true);
      const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.8", wantsJson: false }, memoryLimiter());
      expect(res, url).toBeNull();
    }
    // Only the exact paths: nothing under them opens.
    expect(isPublicPath("/robots.txt/x")).toBe(false);
    expect(isPublicPath("/w/robots.txt")).toBe(false);
  });

  it("lets a path with no route reach Next for its 404", async () => {
    for (const url of ["/nowhere", "/this-page-does-not-exist", "/api/anything", "/healthz"]) {
      const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.3", wantsJson: true }, memoryLimiter());
      expect(res, url).toBeNull();
    }
    // A real workspace route, including the catch-all under /w/<ws>, is still gated.
    for (const url of ["/w/x/unknown", "/invite/abc/accept"]) {
      const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.3", wantsJson: true }, memoryLimiter());
      expect(res?.status, url).toBe(401);
    }
  });

  it("knows every route the app has, and no address that has none", () => {
    for (const r of routes) expect(isKnownPath(sample(r.path)), r.path).toBe(true);
    expect(isKnownPath("/this-page-does-not-exist")).toBe(false);
  });

  it("runs middleware on every route", () => {
    const source = readFileSync(join(__dirname, "..", "middleware.ts"), "utf8");
    expect(source).toContain(JSON.stringify(MIDDLEWARE_MATCHER));
    // Next.js wraps the matcher as ^<pattern>$.
    const re = new RegExp(`^${MIDDLEWARE_MATCHER}$`);
    for (const r of routes) expect(re.test(sample(r.path)), r.path).toBe(true);
    expect(re.test("/_next/static/chunk.js")).toBe(false);
  });

  it("rate-limits signed-in users and public callers", async () => {
    let now = 0;
    const limiter = memoryLimiter(() => now);
    const user = { pathname: "/w", sessionUserId: "user_1", ip: "198.51.100.4", wantsJson: true };
    for (let i = 0; i < LIMITS.user.limit; i++) expect(await gate(user, limiter)).toBeNull();
    const limited = await gate(user, limiter);
    expect(limited?.status).toBe(429);
    expect(limited?.headers.get("retry-after")).toBe("60");
    const pub = { pathname: "/health", sessionUserId: null, ip: "198.51.100.5", wantsJson: false };
    for (let i = 0; i < LIMITS.public.limit; i++) expect(await gate(pub, limiter)).toBeNull();
    expect((await gate(pub, limiter))?.status).toBe(429);
    now += 60_000;
    expect(await gate(user, limiter)).toBeNull();
  });

  it("counts prefetches apart from page views (decision 0037)", async () => {
    const limiter = memoryLimiter(() => 0);
    const page = { pathname: "/bills", sessionUserId: null, ip: "198.51.100.6", wantsJson: false };
    const prefetch = { ...page, prefetch: true };
    // A list page prefetches every link in view; that must not use up the page limit.
    for (let i = 0; i < LIMITS.prefetch.limit; i++) expect(await gate(prefetch, limiter)).toBeNull();
    expect((await gate(prefetch, limiter))?.status).toBe(429);
    expect(await gate(page, limiter)).toBeNull();
    // A signed-in member's prefetches have their own bucket too.
    const member = { pathname: "/w", sessionUserId: "user_2", ip: "198.51.100.7", wantsJson: false };
    for (let i = 0; i < LIMITS.user.limit; i++) expect(await gate({ ...member, prefetch: true }, limiter)).toBeNull();
    expect(await gate(member, limiter)).toBeNull();
    // Without a session, a prefetch of a members' page is a 401, never a redirect that Next's
    // router would keep as the page (K-922, decision 0823).
    const refused = await gate({ ...member, sessionUserId: null, prefetch: true }, limiter);
    expect(refused?.status).toBe(401);
    expect(refused?.headers.get("location")).toBeNull();
  });

  it("recognizes Next.js and speculation prefetches", () => {
    expect(isPrefetch(new Headers({ "next-router-prefetch": "1" }))).toBe(true);
    expect(isPrefetch(new Headers({ "sec-purpose": "prefetch;prerender" }))).toBe(true);
    expect(isPrefetch(new Headers({ purpose: "prefetch" }))).toBe(true);
    expect(isPrefetch(new Headers({ rsc: "1" }))).toBe(false);
    expect(isPrefetch(new Headers())).toBe(false);
  });
});
