// K-887 (decision 0788): a server-component session read (`sessionClaims`) must never refresh the
// token, because a server component cannot write the rotated cookies and would throw them away,
// signing the reader out on the next real navigation. It verifies the access token it already holds
// against Click's JWKS, exactly like the middleware prefetch path. This test runs the real
// @supabase/ssr + auth-js packages (only their fetch is mocked), so it proves the read never calls
// `/auth/v1/token` even for a token inside the 90 s expiry margin, that the claims carry the email,
// and that a wrong issuer or an alg mismatch is rejected.
import { generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

process.env.CLICK_SUPABASE_URL = "https://auth.test";
process.env.CLICK_SUPABASE_PUBLISHABLE_KEY = "test-publishable-key";

const KID = "test-kid";
// The @supabase/ssr default storage key is `sb-<projectref>-auth-token`; for `https://auth.test`
// the ref is "auth", so the session cookie reads from this exact name.
const AUTH_COOKIE = "sb-auth-auth-token";

let jar: { name: string; value: string }[] = [];
vi.mock("next/headers", () => ({
  cookies: async () => ({ getAll: () => jar, get: () => undefined, set: () => undefined }),
}));

let privateKey: KeyObject;
let publicJwk: Record<string, unknown>;
let publishedKeys: Record<string, unknown>[];
const tokenCalls: string[] = [];

function base64url(value: string): string {
  return Buffer.from(value).toString("base64url");
}

/** A valid access token signed with the test key, `iss` defaulting to Click's own issuer. */
function makeToken(claims: Record<string, unknown>, expiresInSeconds: number): string {
  const now = Math.floor(Date.now() / 1000);
  const header = base64url(JSON.stringify({ alg: "RS256", typ: "JWT", kid: KID }));
  const payload = base64url(
    JSON.stringify({ iat: now, exp: now + expiresInSeconds, iss: "https://auth.test/auth/v1", ...claims }),
  );
  const signature = sign("RSA-SHA256", Buffer.from(`${header}.${payload}`), privateKey).toString("base64url");
  return `${header}.${payload}.${signature}`;
}

function sessionCookie(claims: Record<string, unknown>, expiresInSeconds: number): string {
  const now = Math.floor(Date.now() / 1000);
  const session = {
    access_token: makeToken(claims, expiresInSeconds),
    refresh_token: "refresh-token-value",
    expires_at: now + expiresInSeconds,
    token_type: "bearer",
    user: { id: claims.sub },
  };
  return `base64-${base64url(JSON.stringify(session))}`;
}

const CLAIMS = { sub: "click-user-1", email: "ada@kestrel.test", user_metadata: { full_name: "Ada Lovelace" }, role: "authenticated" };

beforeAll(() => {
  const { privateKey: priv, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  privateKey = priv;
  publicJwk = { ...publicKey.export({ format: "jwk" }), kid: KID, alg: "RS256", use: "sig" };
  publishedKeys = [publicJwk];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/token")) {
      tokenCalls.push(url);
      // A 400 is a non-retryable failure, so any refresh would settle instead of retrying.
      return new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 });
    }
    if (url.includes("/.well-known/jwks.json")) {
      return Response.json({ keys: publishedKeys });
    }
    return new Response("not found", { status: 404 });
  });
});

beforeEach(() => {
  tokenCalls.length = 0;
  publishedKeys = [publicJwk];
  jar = [];
  vi.resetModules();
});

/** A fresh module, so React's `cache` holds nothing from an earlier test. */
async function sessionProfile() {
  const auth = await import("@/lib/auth");
  return auth.sessionProfile();
}

async function hasSession() {
  const auth = await import("@/lib/auth");
  return auth.hasSession();
}

describe("server-component session reads", () => {
  it("verifies a session 30 s from expiry without calling the token endpoint", async () => {
    jar = [{ name: AUTH_COOKIE, value: sessionCookie(CLAIMS, 30) }];
    expect(await hasSession()).toBe(true);
    // The one forbidden outcome: a refresh call that rotates the token and loses it.
    expect(tokenCalls).toEqual([]);
  });

  it("carries the email in the verified claims", async () => {
    jar = [{ name: AUTH_COOKIE, value: sessionCookie(CLAIMS, 300) }];
    expect(await sessionProfile()).toEqual({
      email: "ada@kestrel.test",
      name: "Ada Lovelace",
      avatarUrl: null,
    });
    expect(tokenCalls).toEqual([]);
  });

  it("rejects a token minted for another issuer", async () => {
    jar = [{ name: AUTH_COOKIE, value: sessionCookie({ ...CLAIMS, iss: "https://evil.test/auth/v1" }, 300) }];
    expect(await hasSession()).toBe(false);
    expect(await sessionProfile()).toEqual({ email: null, name: null, avatarUrl: null });
  });

  it("rejects a token whose header alg differs from the published key's alg", async () => {
    publishedKeys = [{ ...publicJwk, alg: "RS384" }];
    jar = [{ name: AUTH_COOKIE, value: sessionCookie(CLAIMS, 300) }];
    expect(await hasSession()).toBe(false);
  });
});
