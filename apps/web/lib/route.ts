// Route access (AGENTS.md rule 17). Every route requires a session and a rate limit unless it
// opts out with `route.public(...)`. middleware.ts runs `gate` on every request; the marker on
// the page or handler and the PUBLIC_ROUTES list below must agree, and the auth sweep test
// checks that they do. CI lists every public route in the pull request
// (scripts/checks/public_routes.py).
//
// `public` is a reserved word, so it is exported under that name and called as `route.public`:
//   import * as route from "@/lib/route";
//   export default route.public(function Page() { ... });
import { BRAND_MARK_CSS, BRAND_MARK_SVG } from "./brandMark";
import type { Limiter } from "./ratelimit";
import { THEME_SCRIPT } from "./theme";

const PUBLIC = Symbol.for("kestrel.route.public");

type Marked<T> = T & { [PUBLIC]: true };

function publicRoute<T extends object>(handler: T): Marked<T> {
  return Object.assign(handler, { [PUBLIC]: true as const });
}

export function isPublic(handler: unknown): boolean {
  return typeof handler === "function" && PUBLIC in handler;
}

export { publicRoute as public };

/**
 * Every route that opts out of the session check, as app-directory paths. Keep in step with the
 * `route.public(` markers; the auth sweep test fails when the two differ.
 */
export const PUBLIC_ROUTES = [
  "/",
  "/.well-known/oauth-authorization-server",
  "/.well-known/oauth-protected-resource/[[...rest]]",
  "/api/address-suggestions",
  "/api/ai/outputs",
  "/api/bills/[id]/graph",
  "/api/calendar/[token]",
  "/api/cache/purge",
  "/api/connections",
  "/api/hearings/[id]/ics",
  "/api/search",
  "/api/share",
  "/api/rules/[state]/children",
  "/api/statutes/[state]/children",
  "/api/stripe/webhook",
  "/api/text-request",
  "/api/unsubscribe/[token]",
  "/auth/callback",
  "/bills",
  "/bills/[state]",
  "/bills/[state]/[session]/[id]",
  "/bills/[state]/[session]/[id]/text",
  "/bot",
  "/civic",
  "/committees/[id]",
  "/compare",
  "/connections",
  "/dashboards",
  "/dashboards/[scope]",
  "/dashboards/districts/[map]",
  "/dashboards/figures/[id]",
  "/dashboards/layers/[layer]",
  "/dashboards/range/[abbr]",
  "/dashboards/topics",
  "/dashboards/weeks",
  "/embed/bills/[state]/[session]/[id]",
  "/executive-orders",
  "/executive-orders/[state]/[number]",
  "/find",
  "/for-organizations",
  "/health",
  "/hearings",
  "/invite/[token]",
  "/law",
  "/law/[state]",
  "/law/[state]/[cite]",
  "/legislators/[[...rest]]",
  "/lobbying",
  "/lobbying/bills/[id]",
  "/lobbying/csv",
  "/lobbying/lobbyists/[id]",
  "/lobbying/orgs/[id]",
  "/oauth/register",
  "/oauth/token",
  "/people",
  "/people/[id]",
  "/privacy",
  "/reps",
  "/rules",
  "/rules/[state]",
  "/rules/[state]/[cite]",
  "/rules/agencies/[id]",
  "/rules/api/bill/[id]",
  "/rules/filings/[id]",
  "/rules/filings/[id]/ics",
  "/reps/[id]",
  "/assistant",
  "/sign-in",
  "/sign-up",
  "/sitemap.xml",
  "/sitemaps/[file]",
  "/statutes",
  "/terms",
  "/unsubscribe/[token]",
  "/votes",
  "/votes/[id]",
  "/votes/[id]/map",
] as const;

/**
 * Metadata files Next.js serves from app/ (robots.ts, icon.svg). They are not pages or
 * route handlers, so they carry no marker; the auth sweep test checks each one has its file.
 */
export const PUBLIC_FILES = ["/icon.svg", "/robots.txt"] as const;

/** A regular expression for one app-directory path: [x] is one segment, [[...x]] is any. */
export function routePattern(path: string): RegExp {
  const body = path
    .split("/")
    .filter(Boolean)
    .map((seg) => {
      if (/^\[\[\.\.\..+\]\]$/.test(seg)) return "(?:/.*)?";
      if (/^\[\.\.\..+\]$/.test(seg)) return "/.+";
      if (/^\[.+\]$/.test(seg)) return "/[^/]+";
      return "/" + seg.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    })
    .join("");
  return new RegExp(`^${body || "/"}/?$`);
}

const publicPatterns = PUBLIC_ROUTES.map(routePattern);

/**
 * Routes that take a bearer token instead of a session (the MCP endpoint, decision 0157). The gate
 * lets a request through only when it carries a token, and the route's OAuth provider checks it
 * and answers 401 for a missing, expired, or revoked one. Without a token the gate answers 401
 * itself, with the challenge that tells an assistant where to sign in. These are not public.
 */
export const BEARER_ROUTES = ["/mcp"] as const;

export function isBearerPath(pathname: string): boolean {
  return (BEARER_ROUTES as readonly string[]).some((p) => routePattern(p).test(pathname));
}

/** True for an `Authorization: Bearer ...` header. */
export function hasBearer(headers: Headers): boolean {
  return /^bearer\s+\S/i.test(headers.get("authorization") ?? "");
}

export function isPublicPath(pathname: string): boolean {
  return (PUBLIC_FILES as readonly string[]).includes(pathname) || publicPatterns.some((p) => p.test(pathname));
}

/**
 * Every real route that needs a session, as app-directory paths. The workspace catch-all covers
 * every address under /w/<ws>, including a mistyped folder, because that route exists to answer
 * 404 inside the workspace frame (K-441). The auth sweep checks this list against the app's files,
 * so a new private route cannot be left out and become a 404 by accident.
 */
export const PRIVATE_ROUTES = [
  "/assistant/[chatId]",
  "/account",
  // AI models (K-702): signed-in members only, like the rest of /account.
  "/account/ai",
  // Following a rule, agency, or organization (K-944, decision 0845).
  "/account/follow",
  // Bring-your-own-model AI (K-700, decision 0681): a language model route needs a session (rule 18).
  "/api/ai/generate",
  // The assistant's tool loop, its on-device tool route (K-735, decision 0718), and the action
  // card's Confirm and Undo (K-846).
  "/api/assistant/proposal",
  "/api/assistant/tool",
  "/api/assistant/turn",
  // Saved chats (K-743, decision 0728): a reader's own threads and messages.
  "/api/assistant/threads",
  "/api/assistant/threads/[id]",
  "/api/assistant/threads/[id]/messages",
  "/api/assistant/threads/[id]/messages/last",
  // What Chrome's built-in model writes from (K-701, decision 0682); it calls no model.
  "/api/ai/input",
  "/api/ai/private",
  "/api/ai/test-key",
  "/api/ai/usage",
  "/api/inbox",
  // The law on a topic, read with the reader's own model (K-1082, decision 0940; rule 18).
  "/api/topics/law",
  "/auth/sign-out",
  "/invite/[token]/accept",
  "/oauth/authorize",
  "/w",
  "/w/[ws]",
  "/w/[ws]/[...missing]",
] as const;

const privatePatterns = PRIVATE_ROUTES.map(routePattern);

export function isPrivatePath(pathname: string): boolean {
  return privatePatterns.some((p) => p.test(pathname));
}

/**
 * Whether the app has a route for this address. A path that matches no route must reach Next so
 * it renders the styled 404 (finding #1); only a real route may be held back for sign-in.
 */
export function isKnownPath(pathname: string): boolean {
  return isPublicPath(pathname) || isBearerPath(pathname) || isPrivatePath(pathname);
}

export type GateRequest = {
  pathname: string;
  /** The Click account id from a verified session, or null. */
  sessionUserId: string | null;
  ip: string;
  /** True for API-style requests that want JSON rather than a page. */
  wantsJson: boolean;
  /** True for a Next.js link prefetch or a browser speculation prefetch (isPrefetch). */
  prefetch?: boolean;
  /** The query string, with its "?", kept in the sign-in link so a page opens as it was asked for. */
  search?: string;
  /** True when the request carries a bearer token (hasBearer). Only BEARER_ROUTES read it. */
  bearer?: boolean;
  method?: string;
  /** The site's origin, for the bearer challenge's metadata link. */
  origin?: string;
};

/**
 * Set by worker.ts on a <Link> prefetch. Next deletes `next-router-prefetch` before middleware and
 * pages can read it, so in a built app that header alone never shows here (K-922, decision 0823).
 */
export const PREFETCH_MARK = "x-kestrel-prefetch";

/**
 * A Next.js <Link> prefetch (`next-router-prefetch`, or the mark worker.ts sets for it) or a browser
 * speculation-rules prefetch or prerender (`Sec-Purpose`, or the older `Purpose`). These count
 * against their own, larger limit (decision 0037). A client can send the headers itself; that only
 * moves it to that bucket.
 */
export function isPrefetch(headers: Headers): boolean {
  if (headers.has(PREFETCH_MARK) || headers.has("next-router-prefetch")) return true;
  const purpose = `${headers.get("sec-purpose") ?? ""} ${headers.get("purpose") ?? ""}`.toLowerCase();
  return purpose.includes("prefetch") || purpose.includes("prerender");
}

/** The request with PREFETCH_MARK when it is a GET/HEAD prefetch; strips any client-supplied mark. */
export function markPrefetch(req: Request): Request {
  const hasIncoming = req.headers.has(PREFETCH_MARK);
  const safeMethod = req.method === "GET" || req.method === "HEAD";
  const stripped = hasIncoming ? new Headers(req.headers) : null;
  if (stripped) stripped.delete(PREFETCH_MARK);
  const shouldMark = safeMethod && isPrefetch(stripped ?? req.headers);
  if (!shouldMark && !hasIncoming) return req;
  const headers = stripped ?? new Headers(req.headers);
  if (shouldMark) headers.set(PREFETCH_MARK, "1");
  return new Request(req, { headers });
}

// The signed-out page's look (K-433, decision 0491): the site's colors in light and dark, its font
// stacks, and the header's brand link, all inline, because middleware answers it before any app code
// or stylesheet runs. The tokens are the design spec's (section 3); the saved Light or Dark choice
// applies through the same head script the site runs.
const SIGN_IN_CSS =
  ":root{color-scheme:light dark;--bg:#f4f2ee;--surface:#faf9f7;--raised:#ffffff;--ink:#1a2332;--ink-2:#3a4556;" +
  "--line:#dcd8d0;--header-line:rgb(26 35 50/0.08);--navy:#1f3d61;--navy-hover:#12263f;" +
  '--serif:"Source Serif 4",Georgia,serif;--sans:"DM Sans",system-ui,sans-serif}' +
  ":root[data-theme=light]{color-scheme:light}" +
  ":root[data-theme=dark]{color-scheme:dark}" +
  "@media (prefers-color-scheme:dark){:root:not([data-theme=light]){" +
  "--bg:#14181e;--surface:#181c23;--raised:#1b2029;--ink:#e7eaef;--ink-2:#c2c8d1;--line:#313844;" +
  "--header-line:rgb(0 0 0/0.28);--navy:#93b4dd;--navy-hover:#bcd1ea}}" +
  ":root[data-theme=dark]{--bg:#14181e;--surface:#181c23;--raised:#1b2029;--ink:#e7eaef;--ink-2:#c2c8d1;" +
  "--line:#313844;--header-line:rgb(0 0 0/0.28);--navy:#93b4dd;--navy-hover:#bcd1ea}" +
  "html{background:var(--bg);color:var(--ink);scrollbar-gutter:stable}" +
  "body{margin:0;font:15px/1.5 var(--sans);-webkit-font-smoothing:antialiased}" +
  "header{border-bottom:1px solid var(--header-line)}" +
  "header div,main{max-width:1240px;margin:0 auto;padding:0 28px}" +
  "header div{min-height:56px;display:flex;align-items:center}" +
  ".brand{font:600 20px var(--serif);letter-spacing:-0.01em;color:var(--ink);text-decoration:none}" +
  BRAND_MARK_CSS +
  "main{max-width:820px;padding-top:80px;padding-bottom:80px}" +
  "h1{margin:0 0 16px;font:600 56px/1.06 var(--serif);letter-spacing:-0.02em;text-wrap:balance}" +
  "p{margin:0;font-size:18px;color:var(--ink-2)}" +
  "a{color:var(--navy)}a:hover{color:var(--navy-hover)}" +
  ":focus-visible{outline:2px solid var(--navy);outline-offset:2px}" +
  "@media (max-width:900px){header div,main{padding-left:16px;padding-right:16px}main{padding-top:48px}h1{font-size:36px}p{font-size:17px}}";

/** A page answered before any app code runs: a heading and one line, in the site's own look. */
export function plainPage(title: string, line: string): string {
  return (
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${title}</title>` +
    '<meta name="viewport" content="width=device-width, initial-scale=1">' +
    `<script>${THEME_SCRIPT}</script><style>${SIGN_IN_CSS}</style></head>` +
    '<body><header><div><a class="brand" href="/">' + BRAND_MARK_SVG + 'Kestrel</a></div></header>' +
    `<main id="main"><h1>${title}</h1><p>${line}</p></main></body></html>`
  );
}

function signInPage(pathname: string, search = ""): string {
  const back = encodeURIComponent(pathname + search);
  return plainPage(
    "Sign in to continue",
    `This page is for signed-in members. <a href="/sign-in?redirect_url=${back}">Sign in</a>`,
  );
}

/** Send a signed-out page visit to sign-in, keeping the address it asked for. */
function signInRedirect(req: GateRequest): Response {
  const back = req.pathname + (req.search ?? "");
  const path = `/sign-in?redirect_url=${encodeURIComponent(back)}`;
  // Next's response wrapper needs an absolute address to parse, so use the request's origin when
  // the middleware gave one. A direct gate call keeps the path, which is what the page reads.
  return new Response(null, {
    status: 302,
    headers: {
      location: req.origin ? new URL(path, req.origin).toString() : path,
      // A redirect that outlives the sign-in would bounce a signed-in reader (K-922).
      "cache-control": "private, no-store",
    },
  });
}

/**
 * Decide one request. Returns a response to send instead of the route (302, 401, or 429), or null
 * to let the route run.
 */
export async function gate(req: GateRequest, limiter: Limiter): Promise<Response | null> {
  if (isBearerPath(req.pathname)) {
    // A CORS preflight carries no token; the provider answers it. Every bearer request also counts
    // against the per-IP public limit, so bad or revoked tokens cannot hammer KV without bound; the
    // per-user tool limits run in the route once the token checks out (decision 0262, point 2).
    if (req.bearer || req.method === "OPTIONS") {
      if (await limiter.allow("public", req.ip)) return null;
      return tooMany({ ...req, wantsJson: true });
    }
    const metadata = `${req.origin ?? ""}/.well-known/oauth-protected-resource${req.pathname}`;
    return Response.json(
      { error: "invalid_token", error_description: "Sign in through your assistant to connect Kestrel." },
      {
        status: 401,
        headers: {
          "www-authenticate": `Bearer realm="OAuth", resource_metadata="${metadata}"`,
          "access-control-allow-origin": "*",
          "access-control-expose-headers": "WWW-Authenticate",
        },
      },
    );
  }
  if (!isKnownPath(req.pathname)) {
    // No route will run, so let Next answer with its 404. A typo must not tell a reader to sign
    // in, and the footer's prefetch of /w must not log a 401 on every public page (finding #34).
    const bucket = req.prefetch ? "prefetch" : req.sessionUserId ? "user" : "public";
    if (await limiter.allow(bucket, req.sessionUserId ?? req.ip)) return null;
    return tooMany(req);
  }
  if (isPublicPath(req.pathname)) {
    if (await limiter.allow(req.prefetch ? "prefetch" : "public", req.ip)) return null;
    return tooMany(req);
  }
  if (!req.sessionUserId) {
    // A page navigation to a real private route goes to sign-in and comes back; a JSON or API
    // caller keeps the 401 answer. The path and its query ride in redirect_url, which the sign-in
    // page already reads (finding #1).
    if (req.wantsJson || req.pathname.startsWith("/api/")) {
      return Response.json({ error: "sign in required" }, { status: 401 });
    }
    // Never a redirect for a prefetch (K-922, decision 0823). A prefetch may not refresh an expired
    // access token, so a signed-in reader's prefetch can arrive here; Next's router would follow the
    // redirect and keep the sign-in page as that link's content. On a 401 it keeps nothing, and the
    // click loads the page itself, which can refresh the session.
    if (req.prefetch) {
      return new Response(null, { status: 401, headers: { "cache-control": "private, no-store" } });
    }
    if ((req.method ?? "GET") === "GET" || req.method === "HEAD") return signInRedirect(req);
    return new Response(signInPage(req.pathname, req.search), {
      status: 401,
      headers: { "content-type": "text/html; charset=utf-8" },
    });
  }
  if (await limiter.allow(req.prefetch ? "prefetch" : "user", req.sessionUserId)) return null;
  return tooMany(req);
}

function tooMany(req: GateRequest): Response {
  const headers = { "retry-after": "60" };
  return req.wantsJson
    ? Response.json({ error: "too many requests" }, { status: 429, headers })
    : new Response("Too many requests. Try again in a minute.", { status: 429, headers });
}
