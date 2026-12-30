// The pace of AI crawlers (decision 0951). On 2026-12-26 nearly every law, rule, bill, and vote page was
// drawn for a few of them, each from hundreds of addresses, so the limit per address never applied, and
// the database sent more for them than the plan includes. Each may still read every page, slowly. Search
// engines (Google, Bing) and link previews are not slowed.
import { isPrefetch } from "./route";

/** Held to the pace. Any other crawler Cloudflare lists as AI is held to it too. */
export const AI_CRAWLERS = [
  "ExaSearchBot",
  "ElevenlabsCrawler",
  "Claude-SearchBot",
  "ClaudeBot",
  "GPTBot",
  "OAI-SearchBot",
  "PerplexityBot",
  "meta-webindexer",
  "meta-externalagent",
  "Amazonbot",
  "Bytespider",
  "CCBot",
  "KeenableBot",
] as const;

/** Named in robots.txt with the pace. Cloudflare puts its own rules above ours there and shuts out the
 * crawlers that gather training data (GPTBot, ClaudeBot and others). A group of ours that names one of
 * them would let it back in, because a crawler joins every group with its name (K-1160). */
export const PACED_IN_ROBOTS: readonly (typeof AI_CRAWLERS)[number][] = [
  "ExaSearchBot",
  "ElevenlabsCrawler",
  "Claude-SearchBot",
  "OAI-SearchBot",
  "PerplexityBot",
  "meta-webindexer",
  "KeenableBot",
];

/** One drawn page in each stretch of this many seconds: ten a minute. */
export const CRAWL_DELAY_S = 6;

/** The crawler this request says it is, or null for a reader, a search engine, or a link preview.
 * A visitor gains nothing by lying: the name only ever slows it. A page an assistant opens because a
 * person asked (Cloudflare's "AI Assistant") is a reader's visit. */
export function aiCrawler(req: Request): string | null {
  const ua = (req.headers.get("user-agent") ?? "").toLowerCase();
  const named = AI_CRAWLERS.find((name) => ua.includes(name.toLowerCase()));
  if (named) return named;
  const category = (req as Request & { cf?: { verifiedBotCategory?: unknown } }).cf?.verifiedBotCategory;
  if (typeof category !== "string" || !/^AI (Crawler|Search)/.test(category)) return null;
  // One budget for each: the first word of its name, or of what it calls itself.
  return /compatible; ([\w.-]+)/.exec(ua)?.[1] ?? /^[\w.-]+/.exec(ua)?.[0] ?? "ai";
}

/** True for the first page a crawler asks for in each stretch of CRAWL_DELAY_S seconds, in one data
 * center. The turn is noted in Cloudflare's cache, which is free and shared by the machines there. The
 * rate limit bindings are not: each machine counts for itself, so on 2026-12-26 a limit of 10 a minute
 * let one crawler have 56 (K-1160). */
async function takeTurn(req: Request, name: string, cache: Cache, now: number): Promise<boolean> {
  const turn = new Request(new URL(`/_crawl-turn/${encodeURIComponent(name)}/${Math.floor(now / (CRAWL_DELAY_S * 1000))}`, req.url));
  try {
    if (await cache.match(turn)) return false;
    await cache.put(turn, new Response("1", { headers: { "cache-control": "public, max-age=60" } }));
  } catch {
    // A cache that is down slows nobody.
  }
  return true;
}

/** The answer in place of a page that would have to be drawn, or null to draw it. */
export async function slowCrawler(req: Request, cache: Cache | null, now = Date.now()): Promise<Response | null> {
  if (!cache) return null;
  const path = new URL(req.url).pathname;
  if (path === "/robots.txt" || path === "/sitemap.xml" || path.startsWith("/sitemaps/") || path.startsWith("/_next/")) return null;
  const name = aiCrawler(req);
  if (!name) return null;
  const headers = { "cache-control": "private, no-store" };
  // A crawler that runs the page's scripts also asks for every page linked from it.
  if (isPrefetch(req.headers)) return new Response(null, { status: 204, headers });
  if (await takeTurn(req, name, cache, now)) return null;
  return new Response("Too many pages at once. Please slow down; robots.txt states the pace.\n", {
    status: 429,
    headers: { ...headers, "content-type": "text/plain; charset=utf-8", "retry-after": String(CRAWL_DELAY_S) },
  });
}
