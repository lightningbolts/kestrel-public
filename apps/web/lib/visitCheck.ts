// A check on signed-out visits to the pages there are millions of: one law, rule, or bill (K-1084,
// decision 0942). A scraper that sends each request from a new address passes the per-address rate
// limit, and it took every database connection the site has. It never keeps a cookie; a browser does.
// So the first such visit is sent back to the same address once, with a cookie. A browser returns with
// it and gets the page, with scripts off too. A visitor that returns without it is refused, before any
// app code runs or a database connection opens.
import { cookieNames, hasAuthCookie } from "./edgeCache";
import { plainPage } from "./route";

export const VISIT_COOKIE = "kestrel_visit";
/** On the address for the one round trip only; it is taken off again before the page is drawn. */
export const VISIT_PARAM = "kestrel_visit";

const CHECKED = /^\/(?:law|rules|bills)\/./;

/** A search engine or link preview that Cloudflare itself has verified by address, never by name. */
function verifiedBot(req: Request): boolean {
  const category = (req as Request & { cf?: { verifiedBotCategory?: unknown } }).cf?.verifiedBotCategory;
  return typeof category === "string" && category !== "";
}

function skipped(req: Request, url: URL): boolean {
  if (req.method !== "GET" && req.method !== "HEAD") return true;
  if (!CHECKED.test(url.pathname)) return true;
  // Calendar apps read a subscribed calendar with no cookies.
  if (url.pathname.endsWith("/ics")) return true;
  // The app's own move from one page to another: the page it moves from has set the cookie.
  if (req.headers.has("rsc")) return true;
  // Kestrel's own page warmers (AGENTS.md rule 13).
  if ((req.headers.get("user-agent") ?? "").startsWith("Kestrel")) return true;
  return verifiedBot(req);
}

const cookie = (url: URL) =>
  `${VISIT_COOKIE}=1; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax${url.protocol === "https:" ? "; Secure" : ""}`;

function again(url: URL, setCookie: boolean): Response {
  const headers = new Headers({ location: url.pathname + url.search, "cache-control": "private, no-store" });
  if (setCookie) headers.set("set-cookie", cookie(url));
  return new Response(null, { status: 302, headers });
}

/** The browser says the reader came from another Kestrel page. Every such page has set the cookie. */
function saysFromHere(req: Request, url: URL): boolean {
  return req.headers.get("sec-fetch-site") === "same-origin" || (req.headers.get("referer") ?? "").startsWith(`${url.origin}/`);
}

const refusal = (title: string, line: string, setCookie: string | null) => {
  const headers = new Headers({ "content-type": "text/html; charset=utf-8", "cache-control": "private, no-store" });
  if (setCookie) headers.set("set-cookie", setCookie);
  return new Response(plainPage(title, line), { status: 403, headers });
};

/** The answer that stops this request, or null when the page may be served. */
export function checkVisit(req: Request): Response | null {
  const url = new URL(req.url);
  if (skipped(req, url)) return null;
  const names = cookieNames(req.headers.get("cookie"));
  const known = names.includes(VISIT_COOKIE) || hasAuthCookie(names);
  const returned = url.searchParams.has(VISIT_PARAM);
  if (known) {
    if (!returned) return null;
    url.searchParams.delete(VISIT_PARAM);
    return again(url, false);
  }
  // A false claim: from a Kestrel page, yet with no cookie. The scraper of 2026-12-25 made it on 293 of
  // 295 visits (K-1085). A person can make it once, from a tab older than the cookie, so this page sets
  // the cookie and its link opens the page they asked for.
  if (!returned && saysFromHere(req, url)) {
    const to = (url.pathname + url.search).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
    return refusal("One more step", `Kestrel could not tell this visit from a scraper. <a href="${to}">Continue to the page</a>`, cookie(url));
  }
  if (!returned) {
    url.searchParams.append(VISIT_PARAM, "1");
    return again(url, true);
  }
  return refusal(
    "Turn on cookies to read this page",
    'Kestrel sets one cookie to tell readers from scrapers. It holds no information about you. <a href="/privacy">How Kestrel uses cookies</a>',
    null,
  );
}

/** Any page a browser opens sets the cookie, so a reader who starts elsewhere is never sent back. */
export function markVisit(req: Request, res: Response): Response {
  if (req.method !== "GET" || res.status !== 200) return res;
  if (!(res.headers.get("content-type") ?? "").startsWith("text/html")) return res;
  if (cookieNames(req.headers.get("cookie")).includes(VISIT_COOKIE)) return res;
  const out = new Response(res.body, res);
  out.headers.append("set-cookie", cookie(new URL(req.url)));
  return out;
}
