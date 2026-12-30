// Runs `gate` (lib/route.ts) on every request: a session or a public route, then a rate limit.
// It also refreshes the Click session cookies (docs/decisions/0028-click-sign-in.md).
import { NextResponse, type NextRequest } from "next/server";
import { gate, hasBearer, isPrefetch } from "@/lib/route";
import { defaultLimiter } from "@/lib/ratelimit";
import { type Claims, type CookieJar, rememberVerified, authClient, authConfig, accessTokenFromCookies, accessTokenSecondsLeft, verifyAccessToken } from "@/lib/supabase";
import { CURRENT_WORKSPACE_COOKIE, workspaceSlugOf } from "@/lib/data/viewCookie";
import { hasAuthCookie } from "@/lib/edgeCache";

export function logPath(pathname: string): string {
  return pathname.replace(/^(\/(?:api\/)?(?:invite|unsubscribe|calendar)\/)[^/]+/, "$1[redacted]");
}

/** Seconds before expiry from which the middleware lets the Auth client refresh the session. */
const REFRESH_WINDOW_S = 120;

async function sessionUserId(req: NextRequest, res: { current: NextResponse }): Promise<string | null> {
  const config = authConfig();
  if (!config) return null;
  const prefetch = isPrefetch(req.headers);
  // A prefetch must not rotate the refresh token: it would race the real navigation (or its
  // parallel RSC requests) that reads the same token, and a lost race signs the reader out
  // (K-887, decision 0788). The @supabase/ssr client refreshes a token inside the expiry margin
  // even with `autoRefreshToken: false`, because its `onAuthStateChange` handler emits the initial
  // session through `getSession()`. So a prefetch never builds that client: it verifies the access
  // token it already holds against Click's JWKS directly, which cannot call the token endpoint.
  const token = accessTokenFromCookies(() => req.cookies.getAll());
  if (prefetch) {
    const claims = token ? await verifyAccessToken(token, config.url, config.key) : null;
    return claims?.sub ?? null;
  }
  // A token with more than REFRESH_WINDOW_S left needs no refresh (auth-js refreshes only inside
  // its 90-second margin), so it is checked the same way, through the isolate's one-minute cache of
  // confirmed tokens and the retrying fetch, instead of one Auth call per request (decision 0793).
  const secondsLeft = token ? accessTokenSecondsLeft(token) : null;
  if (token && secondsLeft !== null && secondsLeft > REFRESH_WINDOW_S) {
    const claims = await verifyAccessToken(token, config.url, config.key);
    if (claims) return claims.sub;
  }
  // A refresh race can queue a sign-out before getClaims returns. Hold those writes
  // until we know whether the original session still verifies (decision 0811).
  const pending: Parameters<CookieJar["setAll"]>[0] = [];
  const supabase = authClient(config, {
    getAll: () => req.cookies.getAll(),
    setAll(list) { pending.push(...list); },
  });
  const { data, error } = await supabase.auth.getClaims().catch((error: unknown) => ({
    data: null, error: error instanceof Error ? error : new Error(),
  }));
  let claims: Claims | null = error ? null : data?.claims ?? null;
  if (!claims?.sub) {
    console.warn("auth.getClaims failed", {
      name: error?.name ?? "MissingClaims",
      status: error && "status" in error ? error.status : undefined,
      code: error && "code" in error ? error.code : undefined,
      path: logPath(req.nextUrl.pathname),
      prefetch,
    });
    if (token && secondsLeft !== null && secondsLeft > 0 && secondsLeft <= REFRESH_WINDOW_S) {
      claims = await verifyAccessToken(token, config.url, config.key);
      if (claims) {
        // Discard a racing sign-out, but preserve a rotation that succeeded before
        // the claims read failed, including deletions of obsolete cookie chunks.
        if (!pending.some(({ value }) => value)) pending.length = 0;
      }
    }
  }
  if (pending.length) {
    for (const { name, value } of pending) {
      if (value) req.cookies.set(name, value);
      else req.cookies.delete(name);
    }
    res.current = NextResponse.next({ request: req });
    for (const { name, value, options } of pending) res.current.cookies.set(name, value, options);
  }
  if (!claims?.sub) return null;
  // Only bind getClaims to the cookie read by this Supabase project. A second
  // project cookie supplied by the browser must never inherit these claims.
  const storageKey = `sb-${new URL(config.url).hostname.split(".")[0]}-auth-token`;
  const current = accessTokenFromCookies(() => req.cookies.getAll().filter(({ name }) =>
    name === storageKey || name.startsWith(storageKey + ".")));
  if (current) await rememberVerified(current, claims);
  return claims.sub;
}

export default async function middleware(req: NextRequest) {
  req.headers.delete("x-kestrel-path");
  if (req.nextUrl.pathname.startsWith("/w/")) {
    req.headers.set("x-kestrel-path", req.nextUrl.pathname + req.nextUrl.search);
  }
  const res = { current: NextResponse.next({ request: req }) };
  // With no Supabase auth cookie there is no session to verify or refresh, so an anonymous request
  // skips the call to Click's Auth (K-415, decision 0473). gate still answers 401 on a non-public
  // route and applies the rate limit.
  const hasCookie = hasAuthCookie(req.cookies.getAll().map((c) => c.name));
  const userId = hasCookie ? await sessionUserId(req, res) : null;
  const blocked = await gate(
    {
      pathname: req.nextUrl.pathname,
      sessionUserId: userId,
      ip: req.headers.get("cf-connecting-ip") ?? req.headers.get("x-forwarded-for") ?? "unknown",
      wantsJson:
        req.nextUrl.pathname.startsWith("/api/") ||
        (req.headers.get("accept") ?? "").includes("application/json"),
      prefetch: isPrefetch(req.headers),
      search: req.nextUrl.search,
      bearer: hasBearer(req.headers),
      method: req.method,
      origin: req.nextUrl.origin,
    },
    await defaultLimiter(),
  );
  // A page fetched before the reader opens it (a link's prefetch, or Chrome while an address is typed)
  // must not refresh the session (decision 0788), so with a lapsed token it would be drawn signed out,
  // and the reader would be shown that copy (K-1083, decision 0941). Refused, it is dropped, and the
  // request made when the page is really opened refreshes the session. A private route already is.
  if (!blocked && hasCookie && !userId && isPrefetch(req.headers)) {
    return new NextResponse(null, { status: 401, headers: { "cache-control": "private, no-store" } });
  }
  if (!blocked) {
    // The workspace the reader is in, so a public bill page can put the visit in that
    // workspace's view history (K-159, decision 0155). Only a page visit by a signed-in reader.
    const slug = userId && !isPrefetch(req.headers) ? workspaceSlugOf(req.nextUrl.pathname) : null;
    if (slug && req.cookies.get(CURRENT_WORKSPACE_COOKIE)?.value !== slug) {
      res.current.cookies.set(CURRENT_WORKSPACE_COOKIE, slug, {
        path: "/",
        httpOnly: true,
        sameSite: "lax",
        secure: req.nextUrl.protocol === "https:",
        maxAge: 60 * 60 * 24 * 365,
      });
    }
    return res.current;
  }
  // Keep any refreshed session cookies on a 401 or 429 too.
  const out = new NextResponse(blocked.body, { status: blocked.status, headers: blocked.headers });
  for (const c of res.current.cookies.getAll()) out.cookies.set(c);
  return out;
}

// Every path except Next's own static files. MIDDLEWARE_MATCHER is the same pattern; the auth
// sweep test checks every route against it.
export const config = { matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"] };
