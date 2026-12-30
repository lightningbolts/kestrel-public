import { afterEach, expect, it, vi } from "vitest";
import { loadWorkspace } from "@/lib/page";
import { accessTokenFromCookies, authFetch, clearVerifiedTokens, verifyAccessToken } from "@/lib/supabase";
import { hasSession, requireUserId } from "@/lib/auth";

let token = "";
let path = "";
vi.mock("next/headers", () => ({
  cookies: async () => ({ getAll: () => [{ name: "sb-session-auth-token", value: JSON.stringify({ access_token: token }) }] }),
  headers: async () => new Headers({ "x-kestrel-path": path }),
}));
vi.mock("next/navigation", () => ({ redirect: (url: string) => { throw new Error(url); } }));
vi.mock("@/lib/db", () => ({}));
vi.stubEnv("CLICK_SUPABASE_URL", "https://session.test");
vi.stubEnv("CLICK_SUPABASE_PUBLISHABLE_KEY", "pk");
afterEach(() => {
  clearVerifiedTokens();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each(["GET", "HEAD"])("retries 429 and 503 on %s", async (method) => {
  const read = vi.fn().mockResolvedValueOnce(new Response(null, { status: 429 }))
    .mockResolvedValueOnce(new Response(null, { status: 503 })).mockResolvedValueOnce(new Response());
  vi.stubGlobal("fetch", read);
  expect((await authFetch("https://session.test", { method })).status).toBe(200);
  expect(read).toHaveBeenCalledTimes(3);
});

const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
const jwt = (alg: string, exp: number) =>
  `${encode({ alg, kid: alg })}.${encode({ exp, sub: "private", iss: "https://session.test/auth/v1" })}.c2ln`;
const future = Date.now() / 1000 + 600;
it.each([
  ["malformed", ""],
  ["malformed", "secret"],
  ["expired", jwt("HS256", 1)],
  ["auth-user-failed", jwt("HS256", future)],
  ["no-key", jwt("RS256", future)],
  ["bad-signature", jwt("ES256", future)],
])("warns once with only the reason %s", async (reason, value) => {
  token = value;
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  vi.stubGlobal("fetch", async (url: string) => url.endsWith("jwks.json")
    ? Response.json({ keys: [{ kid: "ES256", alg: "ES256" }] })
    : new Response(null, { status: 401 }));
  expect(await hasSession()).toBe(false);
  expect(warn.mock.calls).toEqual([["auth.sessionClaims failed", { reason }]]);
});

it.each(["/w/acme/insights?dmap=a%2Fb&filter=x&filter=y", "//evil.test"])("validates workspace return path %s", async (requested) => {
  path = requested;
  token = "";
  const back = path.startsWith("//") ? "/w/acme" : path;
  await expect(requireUserId("/w/acme")).rejects.toThrow(`/sign-in?redirect_url=${encodeURIComponent(back)}`);
});

it.each(["throw", "empty", "error", "rotated"])("reuses fallback verification in the same module when refresh fails (%s)", async (mode) => {
  const { NextRequest } = await import("next/server");
  const auth = await import("@/lib/supabase");
  token = jwt("HS256", Date.now() / 1000 + 60);
  vi.stubGlobal("fetch", async () => Response.json({ id: "private" }));
  const rotated = JSON.stringify({ access_token: jwt("HS256", future), refresh_token: "fresh" });
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  vi.spyOn(auth, "authClient").mockImplementation((_, jar) => ({
    auth: { getClaims: async () => {
      jar.setAll([{ name: "sb-session-auth-token", value: mode === "rotated" ? rotated : "", options: {} }]);
      if (mode === "throw") throw new Error(token);
      return { data: null, error: mode === "error" ? { code: "refresh_token_already_used" } : null };
    } },
  }) as unknown as ReturnType<typeof auth.authClient>);
  const middleware = (await import("@/middleware")).default;
  const req = new NextRequest("https://kestrel.test/w/acme");
  req.cookies.set("sb-session-auth-token", JSON.stringify({ access_token: token }));
  const res = await middleware(req);
  expect(res.status).toBe(200);
  expect(res.cookies.get("sb-session-auth-token")?.value).toBe(mode === "rotated" ? rotated : undefined);
  expect(req.cookies.get("sb-session-auth-token")?.value).toContain(mode === "rotated" ? rotated : token);
  expect(warn).toHaveBeenCalledOnce();
  expect(JSON.stringify(warn.mock.calls)).not.toContain(token);
  const offline = vi.fn(async () => new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", offline);
  token = accessTokenFromCookies(() => req.cookies.getAll())!;
  expect(await hasSession()).toBe(true);
  expect(offline).not.toHaveBeenCalled();
});

it("keeps the map and filters when loadWorkspace redirects", async () => {
  token = "";
  path = "/w/acme/insights?dmap=a%2Fb&filter=x&filter=y";
  await expect(loadWorkspace("acme", "/w/acme/insights", vi.fn())).rejects.toThrow(
    `/sign-in?redirect_url=${encodeURIComponent(path)}`,
  );
});

it("returns the third 5xx response", async () => {
  const last = new Response(null, { status: 504 });
  const read = vi.fn().mockResolvedValueOnce(new Response(null, { status: 502 }))
    .mockResolvedValueOnce(new Response(null, { status: 503 })).mockResolvedValue(last);
  vi.stubGlobal("fetch", read);
  expect(await authFetch("https://session.test")).toBe(last);
  expect(read).toHaveBeenCalledTimes(3);
});

it.each([400, 401])("returns Auth read status %i without retrying", async (status) => {
  const read = vi.fn(async () => new Response(null, { status }));
  vi.stubGlobal("fetch", read);
  expect((await authFetch("https://session.test/auth/v1/user")).status).toBe(status);
  expect(read).toHaveBeenCalledTimes(1);
});

it("never replays a refresh POST after a 503", async () => {
  const post = vi.fn(async () => new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", post);
  const url = "https://session.test/auth/v1/token?grant_type=refresh_token";
  expect((await authFetch(url, { method: "POST" })).status).toBe(503);
  expect(post).toHaveBeenCalledTimes(1);
});

it.each([true, false])("drops a try that hangs after 2.5 s, within one 6 s budget, and respects caller abort (%s)", async (abort) => {
  vi.useFakeTimers();
  vi.spyOn(AbortSignal, "timeout").mockImplementation(ms => {
    const timer = new AbortController();
    setTimeout(() => timer.abort(new Error("timeout")), ms);
    return timer.signal;
  });
  const caller = new AbortController();
  const read = vi.fn((_: unknown, { signal }: { signal: AbortSignal }) =>
    new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason))));
  if (!abort) read.mockResolvedValueOnce(new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", read);
  const result = authFetch("https://session.test", { signal: caller.signal });
  const check = expect(result).rejects.toThrow(abort ? "cancelled" : "did not answer");
  if (abort) caller.abort(new Error("cancelled"));
  // 503 at once, 50 ms, a second try that hangs for 2.5 s, 150 ms, a third that hangs for 2.5 s.
  await vi.advanceTimersByTimeAsync(5_199);
  expect(read).toHaveBeenCalledTimes(abort ? 1 : 3);
  expect(read.mock.calls.at(-1)![1].signal.aborted).toBe(abort);
  await vi.advanceTimersByTimeAsync(1);
  expect(AbortSignal.timeout).toHaveBeenCalledExactlyOnceWith(6_000);
  expect(read).toHaveBeenCalledTimes(abort ? 1 : 3);
  await check;
});

it.each([true, false])("checks SSR session writes and same-module verification on refresh (success %s)", async (success) => {
  const { NextRequest } = await import("next/server");
  const middleware = (await import("@/middleware")).default;
  const req = new NextRequest("https://kestrel.test/w/acme");
  const name = "sb-session-auth-token";
  const expires = Math.floor(Date.now() / 1000) + (success ? 30 : -10);
  req.cookies.set(name, "base64-" + encode({
    access_token: jwt("HS256", expires), expires_at: expires, refresh_token: "old",
    token_type: "bearer", user: { id: "private" },
  }));
  const rotated = jwt("HS256", Math.floor(future));
  const read = vi.fn(async (url: string) => {
    if (url.includes("/token")) return success
      ? Response.json({ access_token: rotated, refresh_token: "new", expires_in: 600,
          token_type: "bearer", user: { id: "private" } })
      : Response.json({ error: "invalid_grant" }, { status: 400 });
    return Response.json({ id: "private" });
  });
  vi.stubGlobal("fetch", read);
  const res = await middleware(req);
  expect(read.mock.calls.filter(([url]) => url.includes("/token"))).toHaveLength(1);
  if (!success) {
    expect(res.headers.get("location")).toContain("/sign-in");
    expect(res.cookies.get(name)).toMatchObject({ value: "", maxAge: 0 });
    return;
  }
  expect(res.status).toBe(200);
  expect(accessTokenFromCookies(() => res.cookies.getAll())).toBe(rotated);
  token = accessTokenFromCookies(() => req.cookies.getAll())!;
  expect(token).toBe(rotated);
  const offline = vi.fn(async () => new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", offline);
  expect(await hasSession()).toBe(true);
  expect(await verifyAccessToken(token, "https://session.test", "pk")).toMatchObject({ sub: "private" });
  expect(offline).not.toHaveBeenCalled();
});

it("reuses middleware claims in the same module before looking up an asymmetric key", async () => {
  vi.stubEnv("CLICK_SUPABASE_URL", "https://session.asymmetric.test");
  const { NextRequest } = await import("next/server");
  const auth = await import("@/lib/supabase");
  const middleware = (await import("@/middleware")).default;
  token = jwt("RS256", Date.now() / 1000 + 60);
  const req = new NextRequest("https://kestrel.test/w/acme");
  req.cookies.set("sb-session-auth-token", JSON.stringify({ access_token: token }));
  vi.spyOn(auth, "authClient").mockReturnValue({
    auth: { getClaims: async () => ({ data: { claims: { sub: "private" } }, error: null }) },
  } as unknown as ReturnType<typeof auth.authClient>);
  expect((await middleware(req)).status).toBe(200);
  const offline = vi.fn(async () => new Response(null, { status: 503 }));
  vi.stubGlobal("fetch", offline);
  expect(await hasSession()).toBe(true);
  expect(offline).not.toHaveBeenCalled();
});
