// K-1095, in headless Chrome with the site's own stylesheet: the public header's links are drawn at the
// same places whichever section is current. A current link that turns bold (Home, Law) always held that room.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";

const at = vi.hoisted(() => ({ path: "/account" }));
vi.mock("@/lib/data/account", () => ({ headerIdentity: async () => null }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => at.path,
  useSearchParams: () => new URLSearchParams(),
}));
vi.setConfig({ testTimeout: 60_000 });

let browser: Browser;
beforeAll(async () => { browser = await launch(); }, 60_000);
afterAll(() => browser?.close());

type Link = { name: string; left: number; right: number; height: number; current: boolean };
async function links(path: string): Promise<Link[]> {
  at.path = path;
  const { default: PublicLayout } = await import("@/app/(public)/layout");
  const body = renderToStaticMarkup(await PublicLayout({ children: <main className="page"><h1>Bills</h1></main> }));
  const file = join(mkdtempSync(join(runDir(), "k1095-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>${body}</body></html>`);
  await browser.open(pathToFileURL(file).href, { width: 1384, theme: "light" });
  return browser.evaluate<Link[]>(`[...document.querySelectorAll(".pub-links > li")].filter((e) => e.getClientRects().length).map((li) => {
    const e = li.querySelector(".law-nav-trigger, a"), r = e.getBoundingClientRect(), label = e.querySelector("span") || e;
    return { name: label.textContent, left: r.left, right: r.right, height: r.height, current: e.hasAttribute("aria-current") };
  })`);
}

it("holds every link still, whichever section is current", async () => {
  const rest = await links("/account");
  expect(rest.length).toBeGreaterThanOrEqual(5);
  expect(rest.filter((l) => l.current)).toEqual([]);
  const seen = new Set<string>();
  for (const path of ["/", "/people", "/bills", "/dashboards/topics"]) {
    const now = await links(path);
    const current = now.filter((l) => l.current);
    expect(current, path).toHaveLength(1);
    seen.add(current[0]!.name);
    now.forEach((l, i) => {
      for (const side of ["left", "right", "height"] as const) expect(Math.abs(l[side] - rest[i]![side]), `${path} ${l.name} ${side}`).toBeLessThan(0.05);
    });
  }
  expect(seen.size).toBe(4);
});
