// K-887 (decision 0788): a Next prefetch with a valid access token verifies the JWT against Click's
// JWKS without ever calling the token endpoint, so it cannot rotate the refresh token and race the
// real navigation. This test runs the real @supabase/ssr + auth-js client (for the navigation path)
// and the middleware's own JWT verification (for the prefetch path) against a mocked fetch, so it
// proves the prefetch never refreshes even for a token inside the 90 s expiry margin.
import { generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { markPrefetch, PREFETCH_MARK } from "@/lib/route";

process.env.CLICK_SUPABASE_URL = "https://auth.test";
process.env.CLICK_SUPABASE_PUBLISHABLE_KEY = "test-publishable-key";

const middleware = (await import("@/middleware")).default;

const KID = "test-kid";
// The @supabase/ssr default storage key is `sb-<projectref>-auth-token`; for `https://auth.test`
// the ref is "auth", so the real client reads the session from this exact cookie name.
const AUTH_COOKIE = "sb-auth-auth-token";
let privateKey: KeyObject;
let publicJwk: Record<string, unknown>;

function base64url(value: string): string {
  return Buffer.from(value).toString("base64url");
}

function makeToken(sub: string, expiresInSeconds: number, url = "https://auth.test"): string {
  const now = Math.floor(Date.now() / 1000);
  const header = base64url(JSON.stringify({ alg: "RS256", typ: "JWT", kid: KID }));
  const payload = base64url(
    JSON.stringify({ sub, role: "authenticated", exp: now + expiresInSeconds, iat: now, iss: `${url}/auth/v1` }),
  );
  const signature = sign("RSA-SHA256", Buffer.from(`${header}.${payload}`), privateKey).toString("base64url");
  return `${header}.${payload}.${signature}`;
}

function sessionCookie(sub: string, expiresInSeconds: number): string {
  const now = Math.floor(Date.now() / 1000);
  const session = {
    access_token: makeToken(sub, expiresInSeconds),
    refresh_token: "refresh-token-value",
    expires_at: now + expiresInSeconds,
    token_type: "bearer",
    user: { id: sub },
  };
  return `base64-${base64url(JSON.stringify(session))}`;
}

function request(path: string, sub = "click-user-1", expiresInSeconds = 30, headers: Record<string, string> = {}) {
  return new NextRequest(`https://kestrel.test${path}`, {
    headers: {
      cookie: `${AUTH_COOKIE}=${sessionCookie(sub, expiresInSeconds)}`,
      "cf-connecting-ip": "203.0.113.9",
      ...headers,
    },
  });
}

const tokenCalls: string[] = [];

beforeAll(() => {
  const { privateKey: priv, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  privateKey = priv;
  publicJwk = { ...publicKey.export({ format: "jwk" }), kid: KID, alg: "RS256", use: "sig" };
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/token")) {
      tokenCalls.push(url);
      // A 400 is a non-retryable failure, so the navigation path's refresh settles instead of
      // looping through auth-js's exponential backoff.
      return new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 });
    }
    if (url.includes("/.well-known/jwks.json")) {
      return Response.json({ keys: [publicJwk] });
    }
    return new Response("not found", { status: 404 });
  });
});

beforeEach(() => {
  tokenCalls.length = 0;
});

describe("middleware token refresh", () => {
  it("verifies a prefetch access token within the expiry margin without calling the token endpoint", async () => {
    const res = await middleware(request("/w/acme", "click-user-1", 30, { "next-router-prefetch": "1" }));
    // The one forbidden outcome: a refresh call that would rotate the token out from under the
    // real navigation.
    expect(tokenCalls).toEqual([]);
    // The session was recognised, so the private route is not bounced to sign-in.
    expect(res.headers.get("location")).toBeNull();
    expect(res.status).toBe(200);
  });

  it("never refreshes a prefetch, even one whose access token has expired", async () => {
    const res = await middleware(request("/w/acme", "click-user-1", -10, { "next-router-prefetch": "1" }));
    expect(tokenCalls).toEqual([]);
    // An expired token is not recognised, and the prefetch is refused without a redirect (K-922).
    expect(res.status).toBe(401);
    expect(res.headers.get("location")).toBeNull();
  });

  it("answers an expired prefetch of a workspace tab with 401, and only its navigation with sign-in", async () => {
    const path = "/w/acme/insights";
    const prefetch = await middleware(request(path, "click-user-1", -10, { "next-router-prefetch": "1", rsc: "1" }));
    expect(prefetch.status).toBe(401);
    expect(prefetch.headers.get("location")).toBeNull();
    expect(prefetch.headers.get("cache-control")).toBe("private, no-store");
    // It must not clear the session either: the click that follows still needs the refresh token.
    expect(prefetch.cookies.getAll()).toEqual([]);
    expect(tokenCalls).toEqual([]);
    // The mocked refresh fails, so a real visit is signed out: it is redirected, and never cached.
    const visit = await middleware(request(path, "click-user-1", -10));
    expect(visit.status).toBe(302);
    expect(visit.headers.get("location")).toBe(`https://kestrel.test/sign-in?redirect_url=${encodeURIComponent(path)}`);
    expect(visit.headers.get("cache-control")).toBe("private, no-store");
  });

  // K-1083: the reader was shown a signed-out home page, drawn before they opened it.
  it.each([
    ["Chrome's prerender of a typed address", { "sec-purpose": "prefetch;prerender" }],
    ["a link's prefetch", { "next-router-prefetch": "1", rsc: "1" }],
  ])("never draws a public page signed out for %s with a lapsed token", async (_name, headers) => {
    const early = await middleware(request("/", "click-user-1", -10, headers as Record<string, string>));
    expect(early.status).toBe(401);
    expect(early.headers.get("cache-control")).toBe("private, no-store");
    expect(early.cookies.getAll()).toEqual([]);
    expect(tokenCalls).toEqual([]);
    // With a live token, and for a reader with no session at all, the page is still fetched early.
    expect((await middleware(request("/", "click-user-1", 600, headers as Record<string, string>))).status).toBe(200);
    expect((await middleware(new NextRequest("https://kestrel.test/", { headers: headers as Record<string, string> }))).status).toBe(200);
  });

  // Next deletes `next-router-prefetch` before middleware runs, so in the built app only the mark
  // worker.ts sets can say that a request is a prefetch (K-922).
  it("still knows a prefetch once Next has removed its header", async () => {
    const path = "/w/acme/insights";
    const sent = markPrefetch(new Request(`https://kestrel.test${path}`, { headers: { rsc: "1", "next-router-prefetch": "1" } }));
    const left = Object.fromEntries([...sent.headers].filter(([name]) => !["rsc", "next-router-prefetch"].includes(name)));
    const res = await middleware(request(path, "click-user-1", -10, left));
    expect(res.status).toBe(401);
    expect(res.headers.get("location")).toBeNull();
    expect(tokenCalls).toEqual([]);
  });

  it("marks only a prefetch, and keeps the rest of the request", () => {
    const visit = new Request("https://kestrel.test/w/acme", { headers: { rsc: "1" } });
    expect(markPrefetch(visit)).toBe(visit);
    const marked = markPrefetch(new Request("https://kestrel.test/w/acme?_rsc=x", { headers: { rsc: "1", cookie: "a=b", "next-router-prefetch": "1" } }));
    expect(marked.url).toBe("https://kestrel.test/w/acme?_rsc=x");
    expect(Object.fromEntries(marked.headers)).toMatchObject({ rsc: "1", cookie: "a=b", [PREFETCH_MARK]: "1" });
  });

  it("marks requests in the Worker's entry, before Next sees them", () => {
    const worker = readFileSync(join(__dirname, "..", "worker.ts"), "utf8");
    expect(worker).toContain("open.fetch(markPrefetch(req), env, ctx)");
  });

  it("may refresh on a real navigation within the expiry margin", async () => {
    await middleware(request("/w/acme", "click-user-1", 30));
    // A real navigation is allowed to rotate the refresh token, so the token endpoint is called.
    expect(tokenCalls.some((url) => url.includes("/token"))).toBe(true);
  });
});

it("keeps the verified cookie after a rejected refresh and replaces a spoofed return path", async () => {
  const path = "/w/acme/insights?dmap=a%2Fb&filter=x&filter=y";
  const req = request(path, "reader", 30, { "x-kestrel-path": "//evil.test" });
  const original = req.headers.get("cookie");
  const res = await middleware(req);
  expect(res.status).toBe(200);
  expect(res.headers.get("x-middleware-request-cookie")).toBe(original);
  expect(res.cookies.get(AUTH_COOKIE)).toBeUndefined();
  expect(res.headers.get("x-middleware-request-x-kestrel-path")).toBe(path);
});

it("coalesces a cold JWKS failure and retries on the next request", async () => {
  const { verifyAccessToken } = await import("@/lib/supabase");
  const url = "https://cold.test";
  const token = makeToken("cold", 3600, url);
  const read = vi.spyOn(globalThis, "fetch");
  try {
    read.mockRejectedValue(new Error("offline"));
    expect(await Promise.all([verifyAccessToken(token, url), verifyAccessToken(token, url)])).toEqual([null, null]);
    expect(read).toHaveBeenCalledTimes(3);
    read.mockImplementation(async () => Response.json({ keys: [publicJwk] }));
    expect((await verifyAccessToken(token, url))?.sub).toBe("cold");
    expect(read).toHaveBeenCalledTimes(4);
  } finally {
    read.mockRestore();
  }
});

it("uses stale keys across failures until a successful replacement", async () => {
  const { verifyAccessToken } = await import("@/lib/supabase");
  const url = "https://auth.test";
  const token = makeToken("reader", 3600);
  expect((await verifyAccessToken(token, url))?.sub).toBe("reader");
  vi.setSystemTime(Date.now() + 610_000);
  const read = vi.spyOn(globalThis, "fetch");
  try {
    read.mockRejectedValue(new Error("offline"));
    expect((await verifyAccessToken(token, url))?.sub).toBe("reader");
    expect(read).toHaveBeenCalledTimes(3);
    vi.setSystemTime(Date.now() + 29_000);
    expect((await verifyAccessToken(token, url))?.sub).toBe("reader");
    expect(read).toHaveBeenCalledTimes(3);
    vi.setSystemTime(Date.now() + 1_000);
    read.mockImplementation(async () => new Response(null, { status: 503 }));
    const concurrent = await Promise.all([verifyAccessToken(token, url), verifyAccessToken(token, url)]);
    expect(concurrent.map(c => c?.sub)).toEqual(["reader", "reader"]);
    expect(read).toHaveBeenCalledTimes(6);
    expect((await verifyAccessToken(token, url))?.sub).toBe("reader");
    expect(read).toHaveBeenCalledTimes(6);
    vi.setSystemTime(Date.now() + 30_000);
    read.mockImplementation(async () => Response.json({ keys: [] }));
    expect(await verifyAccessToken(token, url)).toBeNull();
    expect(read).toHaveBeenCalledTimes(7);
  } finally {
    read.mockRestore();
    vi.useRealTimers();
  }
});
