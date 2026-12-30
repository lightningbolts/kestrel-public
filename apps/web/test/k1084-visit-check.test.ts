// K-1084 (decision 0942): a scraper that keeps no cookie is stopped before the app runs, and a reader is not.
import { describe, expect, it, vi } from "vitest";
import { openNext } from "./open-next-stub";
import { checkVisit, markVisit, VISIT_COOKIE } from "@/lib/visitCheck";

const LAW = "https://kestrel.test/law/wa/RCW-18.43.130?as=2025&x=a%2Fb";
const req = (url: string, headers: Record<string, string> = {}, cf?: object) => Object.assign(new Request(url, { headers }), cf ? { cf } : {});

/** A browser: follows redirects and keeps cookies. */
function visit(url: string, keeps: boolean) {
  let cookie = "";
  for (let hops = 0; hops < 5; hops++) {
    const res = checkVisit(req(url, cookie ? { cookie } : {}));
    if (!res || res.status !== 302) return { url, hops, res };
    const set = res.headers.get("set-cookie");
    if (set && keeps) cookie = set.split(";")[0]!;
    url = new URL(res.headers.get("location")!, url).href;
  }
  throw new Error("a redirect loop");
}

describe("a signed-out visit to one law, rule, or bill", () => {
  it.each([LAW, "https://kestrel.test/rules/wa/WAC-308-101-190", "https://kestrel.test/bills/il/104th/hb-45/text"])("reaches the address it asked for with a cookie, and is refused without: %s", (url) => {
    const reader = visit(url, true);
    expect(reader.res).toBeNull();
    expect(reader.url).toBe(url);
    expect(reader.hops).toBe(2);
    const scraper = visit(url, false);
    expect(scraper.res!.status).toBe(403);
    expect(scraper.hops).toBe(1);
    expect(scraper.res!.headers.get("cache-control")).toBe("private, no-store");
  });

  it("goes straight through once any Kestrel page has been opened, or when signed in", () => {
    const home = markVisit(req("https://kestrel.test/"), new Response("x", { headers: { "content-type": "text/html" } }));
    const cookie = home.headers.get("set-cookie")!;
    expect(cookie).toMatch(/HttpOnly; SameSite=Lax; Secure$/);
    expect(checkVisit(req(LAW, { cookie: cookie.split(";")[0]! }))).toBeNull();
    expect(checkVisit(req(LAW, { cookie: "sb-ref-auth-token.0=x" }))).toBeNull();
    const back = new Response("x", { headers: { "content-type": "text/html" } });
    expect(markVisit(req("https://kestrel.test/", { cookie: `${VISIT_COOKIE}=1` }), back)).toBe(back);
  });

  it("never sends the reader to another site", () => {
    const res = checkVisit(req("https://kestrel.test//evil.test/law/x"));
    expect(res).toBeNull();
    expect(checkVisit(req("https://kestrel.test/law//evil.test/x"))!.headers.get("location")).toMatch(/^\/law\/\//);
  });
});

describe("a visit that says it came from a Kestrel page and has no cookie (K-1085)", () => {
  it.each([{ referer: "https://kestrel.test/law/wa" }, { "sec-fetch-site": "same-origin" }] as Record<string, string>[])("is refused at once, with one press for a person: %j", async (claim) => {
    const res = checkVisit(req(`${LAW}&q="><script>`, claim))!;
    expect(res.status).toBe(403);
    const html = await res.text();
    expect(html).not.toContain('q="'); // the address cannot end the link early
    expect(html).toMatch(/<a href="\/law\/wa\/RCW-18\.43\.130\?as=2025&amp;x=a%2Fb/);
    const cookie = res.headers.get("set-cookie")!.split(";")[0]!;
    expect(checkVisit(req(LAW, { ...claim, cookie }))).toBeNull();
  });

  it("leaves a visit from a search engine or another site to the round trip", () => {
    for (const referer of ["https://www.google.com/", "https://kestrel.test.evil.example/law"]) {
      expect(checkVisit(req(LAW, { referer, "sec-fetch-site": "cross-site" }))!.status).toBe(302);
    }
  });
});

describe("who is not checked", () => {
  it.each([
    ["a search engine Cloudflare verified", LAW, {}, { verifiedBotCategory: "Search Engine Crawler" }],
    ["a calendar", "https://kestrel.test/rules/filings/1/ics", {}, undefined],
    ["a move inside the app", LAW, { rsc: "1" }, undefined],
    ["Kestrel's own warmer", LAW, { "user-agent": "Kestrel/1.0 (+https://kestrel.test/bot)" }, undefined],
    ["the list of bills", "https://kestrel.test/bills?q=water", {}, undefined],
    ["the home page", "https://kestrel.test/", {}, undefined],
  ] as const)("%s", (_who, url, headers, cf) => {
    expect(checkVisit(req(url, headers, cf))).toBeNull();
  });

  it("checks one that only says it is a search engine", () => {
    expect(checkVisit(req(LAW, { "user-agent": "Googlebot/2.1" }, { verifiedBotCategory: "" }))!.status).toBe(302);
  });
});

it("stops a scraper before the app, at the Worker's own door", async () => {
  const app = vi.spyOn(openNext, "fetch").mockImplementation(async () => new Response("<p>law</p>", { headers: { "content-type": "text/html; charset=utf-8" } }));
  const { default: worker } = await import("../worker");
  const ctx = { waitUntil: () => undefined, passThroughOnException: () => undefined };
  const asked = await worker.fetch(req(LAW), {}, ctx);
  expect(asked.status).toBe(302);
  expect((await worker.fetch(req(new URL(asked.headers.get("location")!, LAW).href), {}, ctx)).status).toBe(403);
  expect(app).not.toHaveBeenCalled();
  const page = await worker.fetch(req(LAW, { cookie: `${VISIT_COOKIE}=1` }), {}, ctx);
  expect(await page.text()).toBe("<p>law</p>");
  expect(app).toHaveBeenCalledOnce();
});
