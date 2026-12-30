// The people route (K-45, decision 0055): the directory lives at /people, and /legislators and
// anything under it answer a permanent redirect there with the query string kept.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { GET } from "@/app/legislators/[[...rest]]/route";
import { peoplePath } from "@/lib/redirects";
import { memoryLimiter } from "@/lib/ratelimit";
import { gate, isPublic, isPublicPath } from "@/lib/route";
import { SITEMAP_PATHS } from "@/lib/site";
import { menuSections } from "@/components/PublicNav";

const APP = join(__dirname, "..", "app");

async function follow(url: string): Promise<Response> {
  return GET(new Request(url));
}

describe("/legislators redirect", () => {
  it.each([
    ["https://kestrel.test/legislators", "/people"],
    ["https://kestrel.test/legislators/", "/people"],
    ["https://kestrel.test/legislators?leg=wa&chamber=upper&page=2", "/people?leg=wa&chamber=upper&page=2"],
    [
      "https://kestrel.test/legislators?makeup=upper&color=committee&committee=c1#makeup",
      "/people?makeup=upper&color=committee&committee=c1",
    ],
    ["https://kestrel.test/legislators?q=Mor%C3%A9no", "/people?q=Mor%C3%A9no"],
    [
      "https://kestrel.test/legislators/0b6f3f2e-1f8a-4c55-9a51-6d9f2f6e2a10?session=2025",
      "/people/0b6f3f2e-1f8a-4c55-9a51-6d9f2f6e2a10?session=2025",
    ],
  ])("%s answers 308 to %s", async (from, to) => {
    const res = await follow(from);
    expect(res.status).toBe(308);
    expect(res.headers.get("location")).toBe(to);
    expect(await res.text()).toBe("");
  });

  it("keeps a deeper path and drops a trailing slash", () => {
    expect(peoplePath(new URL("https://kestrel.test/legislators/a/b/?x=1"))).toBe("/people/a/b?x=1");
  });

  it("is public and opens without a session", async () => {
    expect(isPublic(GET)).toBe(true);
    for (const url of ["/legislators", "/legislators/abc", "/people"]) {
      expect(isPublicPath(url), url).toBe(true);
      const res = await gate({ pathname: url, sessionUserId: null, ip: "198.51.100.9", wantsJson: false }, memoryLimiter());
      expect(res, url).toBeNull();
    }
  });
});

describe("/people directory", () => {
  it("is the list page, beside the member page", () => {
    const page = readFileSync(join(APP, "(public)", "people", "(index)", "page.tsx"), "utf8");
    expect(page).toContain('const PATH = "/people";');
    expect(page).toContain("route.public(");
    expect(page).toContain("Makeup of the legislature");
    expect(readFileSync(join(APP, "(public)", "people", "[id]", "page.tsx"), "utf8")).toContain('href="/people"');
  });

  it("is in the sitemap and the public navigation, and /legislators is not", () => {
    expect(SITEMAP_PATHS).toContain("/people");
    expect(SITEMAP_PATHS).not.toContain("/legislators");
    // K-888 moved the links into components/PublicNav.ts; every page is in the Menu's sections.
    const links = menuSections().flatMap((s) => s.items);
    expect(links).toContainEqual(["/people", "People"]);
    expect(links.some(([href]) => href.startsWith("/legislators"))).toBe(false);
    expect(readFileSync(join(APP, "(public)", "layout.tsx"), "utf8")).not.toContain('"/legislators"');
  });
});
