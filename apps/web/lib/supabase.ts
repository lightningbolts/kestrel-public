// Sign-in goes through Click's Supabase Auth (docs/decisions/0028-click-sign-in.md). People sign in
// with their Click account; Kestrel keeps its own users, memberships, and roles in app tables.
// The URL and publishable key are public values, read at run time so one build serves every
// environment.
import { createServerClient, type CookieOptions } from "@supabase/ssr";

export type AuthConfig = { url: string; key: string; cookieDomain: string | undefined };

/** Click's Supabase project, or null when it is not configured (sign-in is then unavailable). */
export function authConfig(env: Record<string, string | undefined> = process.env): AuthConfig | null {
  const url = env.CLICK_SUPABASE_URL?.trim();
  const key = env.CLICK_SUPABASE_PUBLISHABLE_KEY?.trim();
  if (!url || !key) return null;
  // AUTH_COOKIE_DOMAIN=.joinclick.co shares one session with joinclick.co. Leave it unset until
  // Click sets the same domain, or the two sites write two cookies with one name.
  return { url, key, cookieDomain: env.AUTH_COOKIE_DOMAIN?.trim() || undefined };
}

export type CookieJar = {
  getAll(): { name: string; value: string }[];
  setAll(cookies: { name: string; value: string; options: CookieOptions }[]): void;
};

/** A Supabase client that reads and writes the session cookies through `jar`. */
export function authClient(
  config: AuthConfig,
  jar: CookieJar,
) {
  return createServerClient(config.url, config.key, {
    cookies: jar,
    global: { fetch: authFetch },
    cookieOptions: config.cookieDomain ? { domain: config.cookieDomain } : undefined,
  });
}

/** The `base64-` prefix @supabase/ssr writes before a base64url-encoded cookie value. */
const BASE64_PREFIX = "base64-";

/** A base64url string back to UTF-8 text (Web Crypto only, so it runs on Workers and Node). */
function fromBase64Url(text: string): string | null {
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  try {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  } catch {
    return null;
  }
}

/** The Supabase session storage key (`sb-<project>-auth-token`) among the request's cookie names. */
function authStorageKey(names: string[]): string | null {
  // Only the session cookie itself (`sb-<ref>-auth-token`) or one of its `.N` chunks. A PKCE
  // leftover such as `sb-<ref>-auth-token-code-verifier` or `sb-<ref>-auth-token-flow-…-code-verifier`
  // also contains "-auth-token" and must never be read as the session (decision 0792).
  for (const name of names) {
    const match = /^(sb-[^.]+-auth-token)(?:\.(?:0|[1-9][0-9]*))?$/.exec(name);
    if (match) return match[1]!;
  }
  return null;
}

/**
 * The access token carried by a Supabase session cookie, without touching the Auth client. The
 * cookie holds the base64url-encoded session JSON (or, rarely, raw JSON), possibly split into
 * `sb-...-auth-token.N` chunks. Returns null when there is no session cookie to read.
 *
 * A Next prefetch verifies this token through `getClaims(token)` instead of `getClaims()`, because
 * the latter reads the session via `getSession()`, which refreshes a token inside the expiry margin
 * even when `autoRefreshToken` is off (K-887, decision 0788).
 */
export function accessTokenFromCookies(
  getAll: () => { name: string; value: string }[],
): string | null {
  const cookies = getAll();
  const key = authStorageKey(cookies.map((cookie) => cookie.name));
  if (!key) return null;
  const byName = new Map(cookies.map((cookie) => [cookie.name, cookie.value]));
  let value: string | null = byName.get(key) ?? null;
  if (value == null) {
    const parts: string[] = [];
    for (let i = 0; ; i++) {
      const chunk = byName.get(`${key}.${i}`);
      if (chunk == null) break;
      parts.push(chunk);
    }
    value = parts.length ? parts.join("") : null;
  }
  if (!value) return null;
  let json = value;
  if (value.startsWith(BASE64_PREFIX)) {
    const decoded = fromBase64Url(value.slice(BASE64_PREFIX.length));
    if (decoded == null) return null;
    json = decoded;
  }
  try {
    const session = JSON.parse(json) as { access_token?: unknown };
    return typeof session.access_token === "string" && session.access_token !== "" ? session.access_token : null;
  } catch {
    return null;
  }
}

/** A base64url string back to its raw bytes (the signature), for Web Crypto's verify. */
function base64UrlToBytes(text: string): Uint8Array<ArrayBuffer> | null {
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  try {
    return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  } catch {
    return null;
  }
}

function verifyAlgorithm(alg: unknown): { name: string; hash?: string; namedCurve?: string } | null {
  if (alg === "RS256") return { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" };
  if (alg === "ES256") return { name: "ECDSA", namedCurve: "P-256", hash: "SHA-256" };
  return null;
}

/** Tries for one read from Click's Auth server: the first and two retries. */
const AUTH_READ_ATTEMPTS = 3;
const AUTH_RETRY_DELAYS_MS = [50, 150];
/** One try's own limit (K-1083): a connection that hangs is dropped and tried again, not waited out. */
export const AUTH_ATTEMPT_MS = 2_500;
/** The limit on all of a read's tries together. */
const AUTH_READ_MS = 6_000;

function isReadRequest(input: RequestInfo | URL, init?: RequestInit): boolean {
  const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
  return method === "GET" || method === "HEAD";
}

/** Retry transient Auth reads only. A refresh-token POST must never be replayed (0811). */
export async function authFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!isReadRequest(input, init)) return fetch(input, init);
  const caller = init?.signal ?? (input instanceof Request ? input.signal : undefined);
  caller?.throwIfAborted();
  const timeout = AbortSignal.timeout(AUTH_READ_MS);
  const combined = caller && !AbortSignal.any ? new AbortController() : undefined;
  const cancel = () => combined?.abort(caller?.reason ?? timeout.reason);
  if (combined) {
    caller?.addEventListener("abort", cancel, { once: true });
    timeout.addEventListener("abort", cancel, { once: true });
  }
  const signal = combined?.signal ?? (caller ? AbortSignal.any([caller, timeout]) : timeout);
  try {
    for (let attempt = 0; ; attempt++) {
      if (attempt > 0) await new Promise((resolve) => setTimeout(resolve, AUTH_RETRY_DELAYS_MS[attempt - 1]));
      signal.throwIfAborted();
      const own = new AbortController();
      const drop = () => own.abort(signal.reason);
      const limit = setTimeout(() => own.abort(new DOMException("The sign-in server did not answer", "TimeoutError")), AUTH_ATTEMPT_MS);
      signal.addEventListener("abort", drop, { once: true });
      try {
        const response = await fetch(input instanceof Request ? input.clone() : input, { ...init, signal: own.signal });
        if (attempt === AUTH_READ_ATTEMPTS - 1 || (response.status !== 429 && response.status < 500)) return response;
        await response.body?.cancel();
      } catch (error) {
        signal.throwIfAborted();
        if (attempt === AUTH_READ_ATTEMPTS - 1) throw error;
      } finally {
        clearTimeout(limit);
        signal.removeEventListener("abort", drop);
      }
    }
  } finally {
    if (combined) caller?.removeEventListener("abort", cancel);
  }
}

/**
 * Tokens Click's Auth server confirmed (a minute), or that passed the local check (ten minutes),
 * kept in the isolate, never past the token's own expiry, so a page's burst of requests checks a
 * token once instead of once each.
 * Keyed by the token's SHA-256, never the token itself.
 */
const verifiedTokens = new Map<string, { claims: Claims; until: number; keys?: { url: string; set: SigningKeys } }>();
const VERIFIED_TTL_MS = 60 * 1000;
const VERIFIED_MAX = 1000;

async function tokenDigest(token: string): Promise<string> {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token)));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Seconds until the access token's `exp`, read without checking its signature, or null when it
 * cannot be read. Only for choosing whether a refresh may be due; never for trusting the token.
 */
export function accessTokenSecondsLeft(token: string, nowMs = Date.now()): number | null {
  const exp = tokenExpiry(token);
  return exp === null ? null : exp - Math.floor(nowMs / 1000);
}

function tokenExpiry(token: string): number | null {
  const payloadText = fromBase64Url(token.split(".")[1] ?? "");
  if (!payloadText) return null;
  try {
    const exp = (JSON.parse(payloadText) as { exp?: unknown }).exp;
    return typeof exp === "number" ? exp : null;
  } catch {
    return null;
  }
}

/**
 * A token checked here against Click's published keys is tied to the key set it was checked
 * against (K-930, decision 0831). It is served only while that same set is the cached one and is
 * fresh, and never past the set's own expiry or the token's `exp`. When the set is replaced, or
 * goes stale (an outage keeps the old keys for checking but does not extend this), the entry is
 * dropped, so removing a key takes effect when the key set refreshes. A server-confirmed token
 * stays at one minute.
 */
function cacheVerified(
  digest: string,
  claims: Claims,
  expiresAt: number,
  ttlMs = VERIFIED_TTL_MS,
  keys?: { url: string; set: SigningKeys; cachedAt: number },
) {
  const lifeEnd = keys ? Math.min(expiresAt, keys.cachedAt + JWKS_TTL_MS) : expiresAt;
  if (keys && lifeEnd <= Date.now()) return;
  if (keys) ttlMs = lifeEnd - Date.now();
  verifiedTokens.delete(digest);
  if (verifiedTokens.size >= VERIFIED_MAX) {
    const now = Date.now();
    for (const [key, entry] of verifiedTokens) if (entry.until <= now) verifiedTokens.delete(key);
  }
  if (verifiedTokens.size >= VERIFIED_MAX) {
    const oldest = verifiedTokens.keys().next().value;
    if (oldest !== undefined) verifiedTokens.delete(oldest);
  }
  verifiedTokens.set(digest, {
    claims,
    until: Math.min(Date.now() + ttlMs, expiresAt),
    keys: keys && { url: keys.url, set: keys.set },
  });
}

/** Reuse middleware verification only within this isolate and module instance. */
export async function rememberVerified(token: string, claims: Claims): Promise<void> {
  const exp = tokenExpiry(token);
  if (exp === null || exp * 1000 <= Date.now()) return;
  cacheVerified(await tokenDigest(token), claims, exp * 1000);
}

/** Clears the confirmed-token cache; for tests. */
export function clearVerifiedTokens(): void {
  verifiedTokens.clear();
}

/** Click's signing keys, cached in the isolate for 10 minutes like auth-js's own JWKS cache. */
type SigningKeys = Record<string, unknown>[];
const jwksCache = new Map<string, { cachedAt: number; retryAt: number; keys: SigningKeys }>();
const jwksPending = new Map<string, Promise<KeySet>>();
const JWKS_TTL_MS = 10 * 60 * 1000;

type KeySet = { cachedAt: number; keys: SigningKeys };

async function fetchJwks(url: string): Promise<KeySet> {
  const cached = jwksCache.get(url);
  if (cached && (cached.cachedAt + JWKS_TTL_MS > Date.now() || cached.retryAt > Date.now())) return cached;
  const pending = jwksPending.get(url);
  if (pending) return pending;
  const read = refreshJwks(url).finally(() => jwksPending.delete(url));
  jwksPending.set(url, read);
  return read;
}

/** True while `set` is still the cached key set for its URL and that set is within its own life. */
function keysStillCurrent(keys: { url: string; set: SigningKeys }): boolean {
  const current = jwksCache.get(keys.url);
  return !!current && current.keys === keys.set && current.cachedAt + JWKS_TTL_MS > Date.now();
}

async function refreshJwks(url: string): Promise<KeySet> {
  try {
    const res = await authFetch(`${url}/auth/v1/.well-known/jwks.json`);
    if (!res.ok) throw new Error("JWKS unavailable");
    const data = (await res.json()) as { keys?: unknown };
    const keys = Array.isArray(data?.keys)
      ? data.keys.filter((key): key is Record<string, unknown> => typeof key === "object" && key !== null)
      : [];
    const fresh = { cachedAt: Date.now(), retryAt: 0, keys };
    jwksCache.set(url, fresh);
    return fresh;
  } catch {
    const stale = jwksCache.get(url);
    if (!stale?.keys.length) return { cachedAt: 0, keys: [] };
    jwksCache.set(url, { ...stale, retryAt: Date.now() + 30_000 });
    return stale;
  }
}

type VerificationFailure = "expired" | "no-key" | "bad-signature" | "auth-user-failed" | "malformed";

/**
 * Verify one access token against Click's published signing keys and return its claims (`sub`,
 * `email`, `user_metadata`, ...), or null. This is the prefetch's and the server component's own
 * copy of auth-js `getClaims(jwt)`'s verification: it checks the signature and expiry without ever
 * touching the Auth client, so it never calls `getSession()` and therefore never rotates the refresh
 * token (K-887, decision 0788). With no usable public key, use the read-only Auth user endpoint.
 */
export async function verifyAccessToken(
  token: string,
  url: string,
  key?: string,
  onFailure?: (reason: VerificationFailure) => void,
): Promise<Claims | null> {
  function fail(reason: VerificationFailure) {
    onFailure?.(reason);
    return null;
  }
  const parts = token.split(".");
  if (parts.length !== 3) return fail("malformed");
  const [rawHeader, rawPayload, rawSignature] = parts;
  if (!rawHeader || !rawPayload || !rawSignature) return fail("malformed");
  const headerText = fromBase64Url(rawHeader);
  const payloadText = fromBase64Url(rawPayload);
  const signature = base64UrlToBytes(rawSignature);
  if (!headerText || !payloadText || !signature) return fail("malformed");
  let header: { alg?: unknown; kid?: unknown };
  let payload: Record<string, unknown>;
  try {
    header = JSON.parse(headerText);
    payload = JSON.parse(payloadText);
  } catch {
    return fail("malformed");
  }
  if (!header || typeof payload?.exp !== "number") return fail("malformed");
  const exp = payload.exp;
  const expired = () => exp <= Math.floor(Date.now() / 1000);
  if (expired()) return fail("expired");
  const digest = await tokenDigest(token);
  const hit = verifiedTokens.get(digest);
  const base = url.replace(/\/+$/, "");
  if (hit && hit.until > Date.now() && (!hit.keys || keysStillCurrent(hit.keys))) return { ...hit.claims };
  if (hit) verifiedTokens.delete(digest);
  // Like auth-js getClaims: a token with no asymmetric key to check it locally (a symmetric HS256
  // project, or a key id not in the published set) is checked by the Auth server instead, with one
  // GET to /auth/v1/user. That is a read, never a refresh, so the refresh token is never rotated.
  const algorithm = verifyAlgorithm(header.alg);
  const keySet = algorithm && typeof header.kid === "string" ? await fetchJwks(base) : undefined;
  const jwk = keySet?.keys.find((k) => k.kid === header.kid);
  if (!algorithm || !jwk) {
    if (!key) return fail("no-key");
    const user = await fetchAuthUser({ url: base, key, cookieDomain: undefined }, token, true);
    if (!user || (typeof payload.sub === "string" && payload.sub !== user.id)) {
      return fail(algorithm && !jwk ? "no-key" : "auth-user-failed");
    }
    if (expired()) return fail("expired");
    const claims: Claims = { sub: user.id };
    if (user.email) claims.email = user.email;
    if (user.user_metadata) claims.user_metadata = user.user_metadata;
    cacheVerified(digest, claims, exp * 1000);
    return { ...claims };
  }
  // A token minted by another Supabase project must not pass for this one (K-887 review).
  if (payload.iss !== `${base}/auth/v1`) return fail("malformed");
  // A key published under a different algorithm than the header claims is a mismatch (K-887 review).
  if (typeof jwk.alg === "string" && jwk.alg !== header.alg) return fail("bad-signature");
  try {
    const key = await crypto.subtle.importKey("jwk", jwk as JsonWebKey, algorithm, true, ["verify"]);
    const data = new TextEncoder().encode(`${rawHeader}.${rawPayload}`);
    const valid = await crypto.subtle.verify(algorithm, key, signature, data);
    if (!valid) return fail("bad-signature");
  } catch {
    return fail("bad-signature");
  }
  if (expired()) return fail("expired");
  if (typeof payload.sub !== "string") return fail("malformed");
  const claims: Claims = { sub: payload.sub };
  if (typeof payload.email === "string") claims.email = payload.email;
  if (typeof payload.user_metadata === "object" && payload.user_metadata !== null) {
    claims.user_metadata = payload.user_metadata as Record<string, unknown>;
  }
  cacheVerified(digest, claims, exp * 1000, VERIFIED_TTL_MS, { url: base, set: keySet!.keys, cachedAt: keySet!.cachedAt });
  return { ...claims };
}

/**
 * Where to send someone after sign-in: a path on this site, never another host. The candidate is
 * parsed the way a browser would (which drops tabs and newlines and reads a backslash as a slash),
 * and only its path, query, and fragment are kept.
 */
export function safeNext(candidate: string | null | undefined, fallback = "/w"): string {
  if (!candidate || !candidate.startsWith("/")) return fallback;
  const base = "https://kestrel.invalid";
  let url: URL;
  try {
    url = new URL(candidate, base);
  } catch {
    return fallback;
  }
  if (url.origin !== base) return fallback;
  const path = url.pathname + url.search + url.hash;
  return path.startsWith("//") ? fallback : path;
}

/**
 * The return path from the OAuth cookie, decoded and checked. A malformed escape ("%E0%A4%A")
 * makes decodeURIComponent throw; it gets the fallback, never a 500 (decision 0396).
 */
export function decodeNext(raw: string | null | undefined, fallback = "/w"): string {
  if (!raw) return safeNext(null, fallback);
  try {
    return safeNext(decodeURIComponent(raw), fallback);
  } catch {
    return safeNext(null, fallback);
  }
}

/** The cookie that carries the return path through the OAuth round trip. */
export const NEXT_COOKIE = "kestrel_next";

export type Claims = { sub: string; email?: string; user_metadata?: Record<string, unknown> };

/** The display name Google or Apple gave Click, if any. */
export function nameFromClaims(claims: Claims): string | null {
  const meta = claims.user_metadata ?? {};
  for (const key of ["full_name", "name"]) {
    const v = meta[key];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

/** The profile picture URL from Click's Supabase Auth metadata (uploaded in Click or from OAuth). */
export function avatarFromClaims(claims: Claims): string | null {
  const meta = claims.user_metadata ?? {};
  for (const key of ["avatar_url", "picture", "avatar", "photo_url"]) {
    const v = meta[key];
    if (typeof v === "string") {
      const trimmed = v.trim();
      if (/^https:\/\//i.test(trimmed) && trimmed.length <= 2048) return trimmed;
    }
  }
  return null;
}

/** The Auth server's user record for an access token, read with one GET and never a refresh. */
export async function fetchAuthUser(
  config: AuthConfig,
  token: string,
  withMetadata = false,
): Promise<{
  id: string;
  email: string | null;
  email_confirmed_at: string | null;
  user_metadata?: Record<string, unknown>;
} | null> {
  try {
    const res = await authFetch(`${config.url.replace(/\/+$/, "")}/auth/v1/user`, {
      headers: { apikey: config.key, authorization: `Bearer ${token}` },
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { id?: unknown; email?: unknown; email_confirmed_at?: unknown; user_metadata?: unknown };
    if (typeof data?.id !== "string") return null;
    const user: { id: string; email: string | null; email_confirmed_at: string | null; user_metadata?: Record<string, unknown> } = {
      id: data.id,
      email: typeof data.email === "string" && data.email ? data.email : null,
      email_confirmed_at: typeof data.email_confirmed_at === "string" ? data.email_confirmed_at : null,
    };
    if (withMetadata && typeof data.user_metadata === "object" && data.user_metadata !== null) {
      user.user_metadata = data.user_metadata as Record<string, unknown>;
    }
    return user;
  } catch {
    return null;
  }
}
