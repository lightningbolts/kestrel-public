// Decision 0793: a read from Click's Auth server that fails before any response is retried, a
// write never is, and a confirmed token is checked once per isolate minute, so a dropped network
// call no longer reads as "signed out".
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { accessTokenSecondsLeft, authFetch, clearVerifiedTokens, verifyAccessToken } from "@/lib/supabase";

const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
const hsToken = (exp: number, sub = "u1") => `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub, exp })}.c2ln`;
const inAnHour = () => Math.floor(Date.now() / 1000) + 3600;
const user = () => new Response(JSON.stringify({ id: "u1", email: "pat@acme.org" }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  clearVerifiedTokens();
});

describe("authFetch", () => {
  it("retries a GET that fails before a response, up to two more times", async () => {
    const fetch = vi.fn().mockRejectedValueOnce(new TypeError("network")).mockRejectedValueOnce(new TypeError("network")).mockResolvedValueOnce(user());
    vi.stubGlobal("fetch", fetch);
    expect((await authFetch("https://auth.test/auth/v1/user")).status).toBe(200);
    expect(fetch).toHaveBeenCalledTimes(3);
  });
  it("gives up after three failed tries", async () => {
    const fetch = vi.fn().mockRejectedValue(new TypeError("network"));
    vi.stubGlobal("fetch", fetch);
    await expect(authFetch("https://auth.test/auth/v1/user")).rejects.toThrow("network");
    expect(fetch).toHaveBeenCalledTimes(3);
  });
  it("never retries a POST, so a refresh token is sent once", async () => {
    const fetch = vi.fn().mockRejectedValue(new TypeError("network"));
    vi.stubGlobal("fetch", fetch);
    await expect(authFetch("https://auth.test/auth/v1/token?grant_type=refresh_token", { method: "POST", body: "{}" })).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("returns any response as it is, a refusal included, without retrying", async () => {
    const fetch = vi.fn().mockResolvedValue(new Response("{}", { status: 401 }));
    vi.stubGlobal("fetch", fetch);
    expect((await authFetch("https://auth.test/auth/v1/user")).status).toBe(401);
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});

describe("verifyAccessToken through the Auth server", () => {
  it("survives one dropped call", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new TypeError("network")).mockResolvedValue(user()));
    expect(await verifyAccessToken(hsToken(inAnHour()), "https://auth.test", "pk")).toEqual({ sub: "u1", email: "pat@acme.org" });
  });
  it("asks once for repeated checks of one token within a minute, then again after it", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const fetch = vi.fn(async () => user());
    vi.stubGlobal("fetch", fetch);
    const token = hsToken(inAnHour());
    for (let i = 0; i < 5; i++) expect((await verifyAccessToken(token, "https://auth.test", "pk"))?.sub).toBe("u1");
    expect(fetch).toHaveBeenCalledTimes(1);
    vi.setSystemTime(Date.now() + 61_000);
    await verifyAccessToken(token, "https://auth.test", "pk");
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it("does not cache a refusal, and a cached token never outlives its expiry", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 401 })));
    const soon = hsToken(Math.floor(Date.now() / 1000) + 20);
    expect(await verifyAccessToken(soon, "https://auth.test", "pk")).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => user()));
    expect((await verifyAccessToken(soon, "https://auth.test", "pk"))?.sub).toBe("u1");
    vi.setSystemTime(Date.now() + 25_000);
    expect(await verifyAccessToken(soon, "https://auth.test", "pk")).toBeNull();
  });
  it("hands each caller its own copy of the claims", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => user()));
    const token = hsToken(inAnHour());
    const first = await verifyAccessToken(token, "https://auth.test", "pk");
    first!.sub = "changed";
    expect((await verifyAccessToken(token, "https://auth.test", "pk"))?.sub).toBe("u1");
  });
});

describe("accessTokenSecondsLeft", () => {
  it("reads exp without trusting the token, and null for anything unreadable", () => {
    const now = Date.UTC(2026, 11, 19, 12);
    expect(accessTokenSecondsLeft(hsToken(now / 1000 + 300), now)).toBe(300);
    expect(accessTokenSecondsLeft("not-a-jwt", now)).toBeNull();
    expect(accessTokenSecondsLeft(`${b64({ alg: "HS256" })}.${b64({ sub: "u1" })}.x`, now)).toBeNull();
  });
});

describe("middleware", () => {
  it("checks a token far from expiry without building the Auth client, and lets one near expiry refresh", async () => {
    vi.resetModules();
    const getClaims = vi.fn(async () => ({ data: { claims: { sub: "u1" } }, error: null }));
    const authClient = vi.fn(() => ({ auth: { getClaims } }));
    let token = hsToken(inAnHour());
    vi.doMock("@/lib/supabase", async (importActual) => ({
      ...(await importActual<typeof import("@/lib/supabase")>()),
      authConfig: () => ({ url: "https://auth.test", key: "pk", cookieDomain: undefined }),
      authClient,
      accessTokenFromCookies: () => token,
    }));
    vi.stubGlobal("fetch", vi.fn(async () => user()));
    const { default: middleware } = await import("@/middleware");
    const req = () => new NextRequest("https://kestrel.test/api/assistant/threads", { headers: { cookie: "sb-x-auth-token=abc" } });
    expect((await middleware(req())).status).not.toBe(401);
    expect(authClient).not.toHaveBeenCalled();
    token = hsToken(Math.floor(Date.now() / 1000) + 60);
    expect((await middleware(req())).status).not.toBe(401);
    expect(authClient).toHaveBeenCalledTimes(1);
    vi.doUnmock("@/lib/supabase");
  });
});
