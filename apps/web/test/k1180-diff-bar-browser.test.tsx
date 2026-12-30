// K-1180: the comparison's stuck toolbar in headless Chrome, on the white band it lies on: no line of
// bill text between it and the header, no gray slab, and its parts on the comparison's own edges.
// Set K1180_SHOTS to a folder to keep a picture of each width.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { VersionDiff } from "@/components/VersionDiff";
import type { Version, VersionDiff as Diff } from "@/lib/data/versions";
import { runDir } from "./tmp-setup";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined, replace: () => undefined, refresh: () => undefined }), usePathname: () => "/t", useSearchParams: () => new URLSearchParams() }));

let browser: Browser;
beforeAll(async () => { browser = await launch(); }, 30_000);
afterAll(() => browser?.close());

const v = (id: string, label: string): Version => ({ id, label, note: null, date: new Date("2026-01-01"), url: "https://x.test", pages: 1, hasText: true, fromScan: false }) as unknown as Version;
const versions = [v("a", "Introduced in Senate"), v("b", "Engrossed in Senate"), v("c", "Enrolled Bill")];
const text = "the term covered entity has the meaning given in section 2 of the Whistleblower Act of 2010 for these purposes ";
const diff: Diff = {
  fromId: "a", toId: "b", wordsAdded: 275, wordsRemoved: 47, createdAt: new Date("2026-11-01"),
  hunks: Array.from({ length: 15 }, (_, i) => ({ segments: [["=", text.repeat(4)], ["-", "old words "], ["+", "new words "], ["=", text]], old_at: [i + 1, 3], new_at: [i + 1, 5] })),
} as unknown as Diff;

it.each([
  [1440, "light", 3, "public"], [1440, "dark", 2, "public"], [768, "light", 3, "public"], [375, "light", 3, "public"], [320, "dark", 3, "public"],
  [1440, "light", 3, "workspace"], [768, "dark", 3, "workspace"], [375, "light", 3, "workspace"], [320, "light", 3, "workspace"],
] as const)("sits flush and lined up at %i px, %s, %i versions, on a %s page", async (width, theme, n, where) => {
  const steps = [{ fromId: "a", toId: "b", wordsAdded: 275, wordsRemoved: 47 }, { fromId: "b", toId: "c", wordsAdded: 1, wordsRemoved: 1 }].slice(0, n - 1);
  const html = renderToStaticMarkup(<VersionDiff href="/t" versions={versions.slice(0, n)} pair={[versions[0]!, versions[1]!]} diff={diff} summaries={[]} queued={false} stored={steps} />);
  const file = join(mkdtempSync(join(runDir(), "k1180-")), "page.html");
  const panel = `<section id="diff"><h2>What changed</h2><div class="aside-layout path-layout"><div>${html}</div><aside class="path-aside diff-aside">Versions</aside></div></section>`;
  const page = where === "public"
    ? `<header class="pub-nav bar-under-test"><nav><a class="brand" href="/">Kestrel</a></nav></header>
      <main class="page"><div class="bill-area text-page bands"><section><h2>Text</h2></section>${panel}</div></main>`
    : `<div class="wsbody"><nav class="ws-bar bar-under-test"><a class="ws-bar-brand" href="/">Kestrel</a></nav>
      <div class="ws"><nav class="tree"><a class="item" href="/">Dashboard</a></nav><main>${panel}</main></div></div>`;
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>${page}</body></html>`);
  await browser.open(pathToFileURL(file).href, { width, theme });
  const m = await browser.evaluate<Record<string, number | string | boolean>>(`(async () => {
    const q = (s) => document.querySelector(s), box = (s) => q(s).getBoundingClientRect();
    window.scrollTo(0, scrollY + box("#change-2").top + 60);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const nav = box(".bar-under-test"), bar = box(".diff-bar"), hunk = box("#change-3"), tools = box(".diff-tools"), last = box(".diff-nav");
    return { overlap: nav.bottom - bar.top, navFill: getComputedStyle(q(".bar-under-test")).backgroundColor, barFill: getComputedStyle(q(".diff-bar")).backgroundColor,
      band: [q("#diff"), ...function* (e) { while ((e = e.parentElement)) yield e; }(q("#diff"))].map((e) => getComputedStyle(e).backgroundColor).find((c) => c !== "rgba(0, 0, 0, 0)"), left: bar.left - hunk.left, right: bar.right - hunk.right, height: bar.height,
      sumCut: q(".diff-sum").scrollWidth > q(".diff-sum").clientWidth + 1, stepCut: q(".diff-step").scrollWidth > q(".diff-step").clientWidth + 1, overflow: document.documentElement.scrollWidth > innerWidth, toolsWide: q(".diff-tools").scrollWidth > tools.width + 1, navInside: last.right <= bar.right + 0.5 };
  })()`);
  if (process.env.K1180_SHOTS) {
    mkdirSync(process.env.K1180_SHOTS, { recursive: true });
    const shot: unknown = await browser.screenshot();
    writeFileSync(join(process.env.K1180_SHOTS, `${where}-${width}-${theme}.png`), typeof shot === "string" ? Buffer.from(shot, "base64") : (shot as Buffer));
  }
  expect(m.overlap).toBeCloseTo(1, 1);
  expect(m.navFill).toMatch(/^rgb\(/);
  expect(m.barFill).toBe(m.band);
  expect(m.left).toBe(0);
  expect(m.right).toBe(0);
  expect(m.overflow).toBe(false);
  expect(m.toolsWide).toBe(false);
  // Its words are whole, and most of a phone's screen is left to the changes.
  expect([m.sumCut, m.stepCut]).toEqual([false, false]);
  expect(m.navInside).toBe(true);
  expect(m.height).toBeLessThan(width > 640 ? 170 : 225);
}, 60_000);
