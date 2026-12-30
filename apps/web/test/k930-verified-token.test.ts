// K-930 (decision 0831): a token that passes the local ES256 check is remembered by its exact
// bytes, so the checks of one request (and the next requests in the isolate) verify it once. The
// entry ends at the token's own expiry or ten minutes (the signing keys' own cache life),
// whichever is first; the cache is bounded; a changed token is never served from it.
import { generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { clearVerifiedTokens, verifyAccessToken } from "@/lib/supabase";

const URL_ = "https://auth.keys.test";
const KID = "k930";
let privateKey: KeyObject;
let jwk: Record<string, unknown>;

// The key set is cached per URL for the life of the module, so a test about it takes its own URL.
let urlCount = 0;
const freshUrl = () => `https://auth${++urlCount}.keys.test`;

const b64 = (value: string) => Buffer.from(value).toString("base64url");

function token(claims: Record<string, unknown> = {}, expiresIn = 3600): string {
  const now = Math.floor(Date.now() / 1000);
  const header = b64(JSON.stringify({ alg: "ES256", typ: "JWT", kid: KID }));
  const payload = b64(JSON.stringify({ sub: "u1", iat: now, exp: now + expiresIn, iss: `${URL_}/auth/v1`, ...claims }));
  const signature = sign("SHA256", Buffer.from(`${header}.${payload}`), { key: privateKey, dsaEncoding: "ieee-p1363" });
  return `${header}.${payload}.${signature.toString("base64url")}`;
}

beforeAll(() => {
  const pair = generateKeyPairSync("ec", { namedCurve: "P-256" });
  privateKey = pair.privateKey;
  jwk = { ...pair.publicKey.export({ format: "jwk" }), kid: KID, alg: "ES256", use: "sig" };
});

let verifyCalls: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  clearVerifiedTokens();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ keys: [jwk] }))));
  verifyCalls = vi.spyOn(crypto.subtle, "verify");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("a locally verified ES256 token", () => {
  it("is verified once, then answered from the cache with its claims", async () => {
    const t = token({ email: "pat@acme.org" });
    const first = await verifyAccessToken(t, URL_, "pk");
    const second = await verifyAccessToken(t, URL_, "pk");
    expect(first).toEqual({ sub: "u1", email: "pat@acme.org" });
    expect(second).toEqual(first);
    expect(verifyCalls).toHaveBeenCalledTimes(1);
  });

  it("hands each caller its own copy of the claims", async () => {
    const t = token();
    const a = await verifyAccessToken(t, URL_, "pk");
    a!.sub = "someone-else";
    expect((await verifyAccessToken(t, URL_, "pk"))!.sub).toBe("u1");
  });

  it("never lends its result to a token with another signature or payload", async () => {
    const t = token();
    await verifyAccessToken(t, URL_, "pk");
    const [h, p, s] = t.split(".");
    const flipped = Buffer.from(s!, "base64url");
    flipped[flipped.length - 1]! ^= 0x01; // one known bit of the signature
    expect(flipped.equals(Buffer.from(s!, "base64url"))).toBe(false);
    const forgedSig = `${h}.${p}.${flipped.toString("base64url")}`;
    const forgedPayload = `${h}.${b64(JSON.stringify({ sub: "u2", exp: Math.floor(Date.now() / 1000) + 3600, iss: `${URL_}/auth/v1` }))}.${s}`;
    expect(await verifyAccessToken(forgedSig, URL_, "pk")).toBeNull();
    expect(await verifyAccessToken(forgedPayload, URL_, "pk")).toBeNull();
  });

  it("does not cache a refused token", async () => {
    const wrongIssuer = token({ iss: "https://elsewhere.test/auth/v1" });
    expect(await verifyAccessToken(wrongIssuer, URL_, "pk")).toBeNull();
    expect(await verifyAccessToken(wrongIssuer, URL_, "pk")).toBeNull();
    const [h, p] = token().split(".");
    const badSignature = `${h}.${p}.${Buffer.alloc(64).toString("base64url")}`;
    expect(await verifyAccessToken(badSignature, URL_, "pk")).toBeNull();
    expect(await verifyAccessToken(badSignature, URL_, "pk")).toBeNull();
    expect(verifyCalls).toHaveBeenCalledTimes(2);
  });

  it("stops at the token's own expiry", async () => {
    const t = token({}, 30);
    expect(await verifyAccessToken(t, URL_, "pk")).not.toBeNull();
    const real = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(real + 31_000);
    expect(await verifyAccessToken(t, URL_, "pk")).toBeNull();
  });

  it("is checked again after ten minutes, the life of the signing keys' own cache", async () => {
    const t = token();
    await verifyAccessToken(t, URL_, "pk");
    const real = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(real + 9 * 60_000);
    await verifyAccessToken(t, URL_, "pk");
    expect(verifyCalls).toHaveBeenCalledTimes(1);
    vi.spyOn(Date, "now").mockReturnValue(real + 10 * 60_000 + 1);
    await verifyAccessToken(t, URL_, "pk");
    expect(verifyCalls).toHaveBeenCalledTimes(2);
  });

  it("is dropped when its key set is replaced without the key, though ten minutes have not passed", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const url = freshUrl();
    const iss = `${url}/auth/v1`;
    // The key set is loaded now; a token checked nine minutes later is tied to a set with a minute left.
    await verifyAccessToken(token({ iss, sub: "early" }), url, "pk");
    vi.setSystemTime(Date.now() + 9 * 60_000);
    const t = token({ iss, sub: "late" });
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(verifyCalls).toHaveBeenCalledTimes(2);
    // The key is removed upstream; two minutes on (inside ten minutes of the check) it is refused.
    vi.setSystemTime(Date.now() + 2 * 60_000);
    vi.stubGlobal("fetch", vi.fn(async (u: string) =>
      String(u).includes("/jwks.json") ? new Response(JSON.stringify({ keys: [] })) : new Response(null, { status: 401 })));
    expect(await verifyAccessToken(t, url, "pk")).toBeNull();
    vi.useRealTimers();
  });

  it("is not served from the entry after the key set's own expiry, even while an outage keeps the old keys", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const url = freshUrl();
    const t = token({ iss: `${url}/auth/v1` });
    await verifyAccessToken(t, url, "pk");
    vi.setSystemTime(Date.now() + 10 * 60_000 + 1_000);
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 503 })));
    const before = verifyCalls.mock.calls.length;
    // Keys are kept for checking, but each answer is a real check, never the remembered one.
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(verifyCalls.mock.calls.length).toBe(before + 2);
    vi.useRealTimers();
  });

  it("is checked again once the key set is replaced by one that still holds the key", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const url = freshUrl();
    const t = token({ iss: `${url}/auth/v1` });
    await verifyAccessToken(t, url, "pk");
    vi.setSystemTime(Date.now() + 10 * 60_000 + 1);
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(verifyCalls).toHaveBeenCalledTimes(2);
    // Served from memory against the new set, which has its own ten minutes.
    vi.setSystemTime(Date.now() + 5 * 60_000);
    expect(await verifyAccessToken(t, url, "pk")).not.toBeNull();
    expect(verifyCalls).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it("keeps a bounded number of tokens", async () => {
    const first = token({ sub: "first" });
    await verifyAccessToken(first, URL_, "pk");
    for (let i = 0; i < 1100; i++) await verifyAccessToken(token({ sub: `u${i}` }), URL_, "pk");
    const before = verifyCalls.mock.calls.length;
    await verifyAccessToken(first, URL_, "pk");
    expect(verifyCalls.mock.calls.length).toBe(before + 1);
  }, 30_000);
});
