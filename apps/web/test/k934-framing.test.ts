// K-934 (decision 0835): every answer of the Worker forbids framing by other sites, except /embed/.
// These tests run worker.ts itself, with the real middleware behind it and a stand-in for the part
// OpenNext builds: a page for whatever the middleware lets through.
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/supabase", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/supabase")>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  accessTokenFromCookies: () => "access-token",
  accessTokenSecondsLeft: () => 3000,
  verifyAccessToken: async () => ({ sub: "click-user-1" }),
}));

const worker = (await import("../worker")).default;
const middleware = (await import("@/middleware")).default;
const { openNext } = await import("./open-next-stub");
const { guardFrames } = await import("@/lib/frameGuard");

const BASE = "https://kestrel.test";
const SIGNED_IN = { cookie: "sb-x-auth-token=abc" };
const page = () => new Response("<h1>Page</h1>", { headers: { "content-type": "text/html; charset=utf-8" } });

const app = vi.spyOn(openNext, "fetch");
let pending: Promise<unknown>[] = [];
const ctx = { waitUntil: (p: Promise<unknown>) => void pending.push(p), passThroughOnException: () => {} };
const env = { PUBLIC_RATE_LIMITER: { limit: async () => ({ success: true }) }, USER_RATE_LIMITER: { limit: async () => ({ success: true }) }, PREFETCH_RATE_LIMITER: { limit: async () => ({ success: true }) } };
const get = (path: string, headers: Record<string, string> = {}) => worker.fetch(new Request(`${BASE}${path}`, { headers }), env, ctx);

function expectGuarded(res: Response) {
  expect(res.headers.get("x-frame-options")).toBe("SAMEORIGIN");
  expect(res.headers.get("content-security-policy")).toBe("frame-ancestors 'self'");
}

function expectFrameable(res: Response) {
  expect(res.headers.has("x-frame-options")).toBe(false);
  expect(res.headers.has("content-security-policy")).toBe(false);
}

beforeEach(() => {
  pending = [];
  app.mockReset().mockImplementation(async (req) => {
    const answer = await middleware(new NextRequest(req));
    return answer.headers.get("x-middleware-next") === "1" ? page() : answer;
  });
  const store = new Map<string, Response>();
  vi.stubGlobal("caches", {
    default: {
      match: async (key: string) => store.get(key)?.clone(),
      put: async (key: string, res: Response) => void store.set(key, res),
    },
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("the Worker's framing headers", () => {
  it("guards a public page and sign-in", async () => {
    for (const path of ["/", "/bills", "/sign-in", "/sign-in?redirect_url=%2Fw%2Facme"]) {
      const res = await get(path);
      expect(res.status, path).toBe(200);
      expectGuarded(res);
    }
  });

  it("guards a workspace page for a signed-in reader", async () => {
    const res = await get("/w/acme/bills", SIGNED_IN);
    expect(res.status).toBe(200);
    expect(await res.clone().text()).toBe("<h1>Page</h1>");
    expectGuarded(res);
  });

  it("guards the redirect to sign-in and a 401", async () => {
    const redirect = await get("/w/acme");
    expect(redirect.status).toBe(302);
    expect(redirect.headers.get("location")).toBe(`${BASE}/sign-in?redirect_url=%2Fw%2Facme`);
    expectGuarded(redirect);
    const refused = await get("/w/acme/live", { accept: "application/json" });
    expect(refused.status).toBe(401);
    expectGuarded(refused);
  });

  it("guards a page served from the edge cache", async () => {
    expectGuarded(await get("/hearings"));
    await Promise.all(pending);
    const hit = await get("/hearings");
    expect(app).toHaveBeenCalledTimes(1);
    expect(await hit.clone().text()).toBe("<h1>Page</h1>");
    expectGuarded(hit);
  });

  it("leaves the link cards under /embed/ open to other sites, cached or not", async () => {
    const path = "/embed/bills/wa/2025-2026/abc";
    expectFrameable(await get(path));
    await Promise.all(pending);
    expectFrameable(await get(path));
    expect(app).toHaveBeenCalledTimes(1);
  });

  it("does not take a look-alike path for /embed/", async () => {
    for (const path of ["/embedded", "/bills?next=/embed/", "/embed/../bills", "/embed/%2e%2e/bills"]) expectGuarded(await get(path, SIGNED_IN));
  });
});

describe("guardFrames", () => {
  const req = new Request(`${BASE}/w/acme/reports/runs/1/inline`);

  it("returns a report file as its route made it, so the in-page viewer still frames it", () => {
    const file = new Response("%PDF", {
      headers: { "content-length": "4", "x-frame-options": "SAMEORIGIN", "content-security-policy": "frame-ancestors 'self'" },
    });
    expect(guardFrames(req, file)).toBe(file);
  });

  it("adds to a policy that says nothing about framing", () => {
    const res = guardFrames(req, new Response("x", { headers: { "content-security-policy": "default-src 'none'" } }));
    expect(res.headers.get("content-security-policy")).toBe("default-src 'none', frame-ancestors 'self'");
  });

  it("keeps the status, the cookies, and an answer with no body", () => {
    const from = new Response(null, { status: 304, headers: [["set-cookie", "a=1"], ["set-cookie", "b=2"]] });
    const res = guardFrames(req, from);
    expect(res.status).toBe(304);
    expect(res.headers.getSetCookie()).toEqual(["a=1", "b=2"]);
    expectGuarded(res);
  });
});
