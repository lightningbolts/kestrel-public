// The Workers cache stores anonymous public documents for EDGE_TTL seconds (decision 0473).
// A district cookie bypasses it except on exact paths verified by k918-cache (decision 0819).
import { CURRENT_WORKSPACE_COOKIE } from "./data/viewCookie";
import type { Limiter } from "./ratelimit";
import { gate, isPrefetch, isPublicPath } from "./route";

/** At most 60 seconds, so the owner's 5-minute freshness goal holds with the shared reads behind it. */
export const EDGE_TTL = 60;

/**
 * The header on the stored copy only. It never reaches a browser: Cloudflare raises a stored page's
 * max-age to the zone's Browser Cache TTL (4 hours) when it serves a hit, so readers kept a
 * signed-out page after signing in, and a page whose styles the next deploy had deleted (K-933,
 * decision 0834). Every page answer leaves with PRIVATE_CACHE_CONTROL instead.
 */
export const EDGE_CACHE_CONTROL = `public, max-age=0, s-maxage=${EDGE_TTL}`;
export const PRIVATE_CACHE_CONTROL = "private, no-store";

/** The district finder's cookie (lib/data/districts.ts, DISTRICT_COOKIE), kept here so the edge
 * code imports no database module. A test checks the two agree. */
export const DISTRICT_COOKIE_NAME = "kestrel_districts";

const DISTRICT_AGNOSTIC = new Set([
  "/for-organizations", "/bot", "/privacy", "/terms", "/law", "/compare", "/executive-orders",
]);

/**
 * A Supabase Auth session cookie: `sb-<project>-auth-token`, split into `.0`, `.1`, ... when long,
 * and `-code-verifier` during an OAuth round trip (@supabase/ssr). Without one, getClaims finds no
 * session, so the auth call can be skipped.
 */
export function isAuthCookie(name: string): boolean {
  return name.startsWith("sb-") && name.includes("-auth-token");
}

export function hasAuthCookie(names: Iterable<string>): boolean {
  for (const n of names) if (isAuthCookie(n)) return true;
  return false;
}

/** Cookie names from a Cookie header. */
export function cookieNames(header: string | null): string[] {
  if (!header) return [];
  return header
    .split(";")
    .map((part) => part.split("=")[0]!.trim())
    .filter(Boolean);
}

/** Public paths that are not pages for reading, or that start or end a sign-in. */
const NEVER_CACHED = /^\/(?:api|auth|oauth|\.well-known|invite|unsubscribe|sign-in|sign-up|health)(?:\/|$)/;

/**
 * True when this request's answer may come from, and go into, the edge cache: a GET for a public
 * page, as a full document (not a client navigation's RSC payload), without private state.
 */
export function edgeCacheable(req: Request): boolean {
  if (req.method !== "GET") return false;
  const url = new URL(req.url);
  if (NEVER_CACHED.test(url.pathname) || !isPublicPath(url.pathname)) return false;
  if (url.searchParams.has("_rsc") || req.headers.has("rsc") || req.headers.has("next-router-state-tree")) return false;
  if (req.headers.has("next-router-prefetch") || req.headers.has("authorization")) return false;
  const names = cookieNames(req.headers.get("cookie"));
  if (hasAuthCookie(names) || names.includes(CURRENT_WORKSPACE_COOKIE)) return false;
  return !names.includes(DISTRICT_COOKIE_NAME) || DISTRICT_AGNOSTIC.has(url.pathname);
}

function isPage(res: Response): boolean {
  const type = res.headers.get("content-type") ?? "";
  return type.startsWith("text/html") || type.startsWith("text/x-component");
}

/**
 * The response with its cache header settled, and whether a copy may be stored. Every page answer
 * is `private, no-store` for the browser. It may be stored at the edge only when the request was
 * cacheable, the status is 200, and it sets no cookie. Other answers (JSON, images) keep the header
 * their route chose.
 */
export function settle(cacheable: boolean, res: Response): { res: Response; store: boolean } {
  if (!isPage(res)) return { res, store: false };
  const store = cacheable && res.status === 200 && !res.headers.has("set-cookie");
  return { res: withCacheControl(res, PRIVATE_CACHE_CONTROL), store };
}

function withCacheControl(res: Response, value: string): Response {
  const out = new Response(res.body, res);
  out.headers.set("cache-control", value);
  return out;
}

/** The deployed version's id, from the version_metadata binding (wrangler.jsonc). */
export function deployedVersion(env: Record<string, unknown>): string {
  return (env.CF_VERSION_METADATA as { id?: string } | undefined)?.id ?? "none";
}

/**
 * The key of a stored page: its address and the deployed version. A page names its own build's
 * styles and scripts, and a deploy deletes the last build's, so a new version starts with no pages.
 */
export function edgeKey(url: string, version: string): string {
  const key = new URL(url);
  key.searchParams.append("__kestrel_version", version);
  return key.href;
}

export type EdgeContext = { waitUntil(p: Promise<unknown>): void };

/**
 * Serve one request: from the edge cache when it may, otherwise through `next` (OpenNext, with the
 * middleware's session check and rate limit). A cache hit skips the middleware, so it is counted
 * against the same public or prefetch limit here first (AGENTS.md rule 17).
 */
export async function serveWithEdgeCache(
  req: Request,
  next: () => Promise<Response>,
  { cache, limiter, ctx, version }: { cache: Cache | null; limiter: Limiter | null; ctx: EdgeContext; version: string },
): Promise<Response> {
  const cacheable = cache !== null && limiter !== null && edgeCacheable(req);
  const key = edgeKey(req.url, version);
  if (cacheable) {
    const hit = await cache.match(key);
    if (hit) {
      const url = new URL(req.url);
      const blocked = await gate(
        {
          pathname: url.pathname,
          sessionUserId: null,
          ip: req.headers.get("cf-connecting-ip") ?? req.headers.get("x-forwarded-for") ?? "unknown",
          wantsJson: (req.headers.get("accept") ?? "").includes("application/json"),
          prefetch: isPrefetch(req.headers),
          search: url.search,
        },
        limiter,
      );
      return withCacheControl(blocked ?? hit, PRIVATE_CACHE_CONTROL);
    }
  }
  const { res, store } = settle(cacheable, await next());
  if (cacheable && store) ctx.waitUntil(cache.put(key, withCacheControl(res.clone(), EDGE_CACHE_CONTROL)));
  return res;
}
