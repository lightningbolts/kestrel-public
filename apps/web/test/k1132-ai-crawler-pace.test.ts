// K-1132 (decision 0951): AI crawlers are held to one pace across all their addresses; readers and search
// engines are not.
import { describe, expect, it } from "vitest";
import { aiCrawler, CRAWL_DELAY_S, slowCrawler } from "@/lib/crawlers";
import robots from "@/app/robots";

const LAW = "https://kestrel.test/law/ny/PEN-125.25";
const EXA = "Mozilla/5.0 (compatible; ExaSearchBot/1.0; +https://crawler.test)";
const req = (ua: string, headers: Record<string, string> = {}, category?: string, url = LAW) =>
  Object.assign(new Request(url, { headers: { "user-agent": ua, ...headers } }), category ? { cf: { verifiedBotCategory: category } } : {});

/** Cloudflare's cache, as one data center shares it. */
function sharedCache(full = false): Cache {
  const kept = new Map<string, Response>();
  return {
    match: async (r: Request) => (full ? new Response("1") : kept.get(r.url)?.clone()),
    put: async (r: Request, res: Response) => void kept.set(r.url, res),
  } as unknown as Cache;
}

describe("an AI crawler", () => {
  it("draws one page, then is asked to wait its turn, whatever its address", async () => {
    const cache = sharedCache();
    expect(await slowCrawler(req(EXA, { "cf-connecting-ip": "10.0.0.1" }), cache, 0)).toBeNull();
    const res = (await slowCrawler(req(EXA, { "cf-connecting-ip": "10.0.1.1" }), cache, 1000))!;
    expect(res.status).toBe(429);
    expect(res.headers.get("retry-after")).toBe("6");
    expect(res.headers.get("cache-control")).toBe("private, no-store");
    // Another crawler has its own turn, and the first one's comes back.
    expect(await slowCrawler(req("Mozilla/5.0 (compatible; Claude-SearchBot/1.0)"), cache, 1000)).toBeNull();
    expect(await slowCrawler(req(EXA), cache, CRAWL_DELAY_S * 1000)).toBeNull();
  });

  it("gets ten pages in a minute of asking every second", async () => {
    const cache = sharedCache();
    let drawn = 0;
    for (let s = 0; s < 60; s++) if (!(await slowCrawler(req(EXA), cache, s * 1000))) drawn++;
    expect(drawn).toBe(10);
  });

  it("is not slowed when the cache is down or missing", async () => {
    const down = { match: async () => Promise.reject(new Error("down")) } as unknown as Cache;
    expect(await slowCrawler(req(EXA), down)).toBeNull();
    expect(await slowCrawler(req(EXA), null)).toBeNull();
  });

  it("is known by Cloudflare's category when its name is new", () => {
    expect(aiCrawler(req("Mozilla/5.0 (compatible; NewBot/2.0)", {}, "AI Crawler"))).toBe("newbot");
    expect(aiCrawler(req("Mozilla/5.0 (compatible; NewBot/2.0)", {}, "AI Search"))).toBe("newbot");
  });

  it("gets nothing for a prefetch, and can always read robots.txt", async () => {
    const never = sharedCache(true);
    expect((await slowCrawler(req(EXA, { "next-router-prefetch": "1", rsc: "1" }), never))!.status).toBe(204);
    expect(await slowCrawler(req(EXA, {}, undefined, "https://kestrel.test/robots.txt"), never)).toBeNull();
  });
});

describe("everyone else", () => {
  it.each([
    ["Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/159.0.0.0 Safari/537.36", undefined],
    ["Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "Search Engine Crawler"],
    ["Slackbot-LinkExpanding 1.0", "Page Preview"],
    ["Mozilla/5.0 (compatible; ChatGPT-User/1.0)", "AI Assistant"],
    ["Kestrel/0.0.0 (+https://kestrel.test/bot)", undefined],
  ])("is never slowed: %s", async (ua, category) => {
    expect(await slowCrawler(req(ua, {}, category), sharedCache(true))).toBeNull();
  });
});

it("robots.txt states the same pace and keeps the private paths closed to them", () => {
  const rules = robots().rules as { userAgent: string | string[]; crawlDelay?: number; disallow: string[] }[];
  const ai = rules.find((r) => r.userAgent.includes("ExaSearchBot"))!;
  expect(ai.crawlDelay).toBe(CRAWL_DELAY_S);
  expect(ai.disallow).toEqual(rules.find((r) => r.userAgent === "*")!.disallow);
});

it("robots.txt never names a training crawler that Cloudflare's rules above ours shut out (K-1160)", () => {
  const named = (robots().rules as { userAgent: string | string[] }[]).flatMap((r) => r.userAgent);
  for (const shut of ["Amazonbot", "Bytespider", "CCBot", "ClaudeBot", "GPTBot", "meta-externalagent"]) {
    expect(named).not.toContain(shut);
    expect(aiCrawler(req(`Mozilla/5.0 (compatible; ${shut}/1.0)`))).toBe(shut); // still slowed if it comes
  }
});
