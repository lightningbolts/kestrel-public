// K-887: verifiedAccount's user read is one GET to /auth/v1/user with the access token, never a
// call to the token endpoint, so a server component cannot rotate the refresh token (decision 0788).
import { afterEach, describe, expect, it, vi } from "vitest";
import { clearVerifiedTokens, fetchAuthUser, verifyAccessToken } from "@/lib/supabase";

const config = { url: "https://auth.example.test/", key: "pk_test" } as Parameters<typeof fetchAuthUser>[0];

// Each case starts with no confirmed token cached (decision 0793).
afterEach(() => {
  vi.unstubAllGlobals();
  clearVerifiedTokens();
});

describe("fetchAuthUser", () => {
  it("reads the user with the bearer token and never calls the token endpoint", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(url);
      expect((init?.headers as Record<string, string>).authorization).toBe("Bearer tok");
      return new Response(JSON.stringify({ id: "u1", email: "pat@acme.org", email_confirmed_at: "2026-01-01T00:00:00Z" }));
    }));
    expect(await fetchAuthUser(config, "tok")).toEqual({ id: "u1", email: "pat@acme.org", email_confirmed_at: "2026-01-01T00:00:00Z" });
    expect(calls).toEqual(["https://auth.example.test/auth/v1/user"]);
  });
  it("returns null on a refused token or a malformed body", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 401 })));
    expect(await fetchAuthUser(config, "tok")).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
    expect(await fetchAuthUser(config, "tok")).toBeNull();
  });
});

describe("verifyAccessToken for a token with no published key", () => {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const hs = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub: "u1", exp })}.c2ln`;

  it("asks the Auth server once with GET /auth/v1/user, like getClaims, and never refreshes", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      calls.push(url);
      return new Response(JSON.stringify({ id: "u1", email: "pat@acme.org", user_metadata: { full_name: "Pat" } }));
    }));
    expect(await verifyAccessToken(hs, "https://auth.example.test", "pk_test")).toEqual({
      sub: "u1",
      email: "pat@acme.org",
      user_metadata: { full_name: "Pat" },
    });
    expect(calls).toEqual(["https://auth.example.test/auth/v1/user"]);
  });
  it("refuses it when the Auth server does, when it names another user, or with no key", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 401 })));
    expect(await verifyAccessToken(hs, "https://auth.example.test", "pk_test")).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ id: "someone-else" }))));
    expect(await verifyAccessToken(hs, "https://auth.example.test", "pk_test")).toBeNull();
    expect(await verifyAccessToken(hs, "https://auth.example.test")).toBeNull();
  });
});
