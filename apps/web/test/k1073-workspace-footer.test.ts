// K-1073, in headless Chrome with the site's own stylesheet: at desktop widths the workspace footer's
// band runs to the window's right edge, and the page still does not scroll sideways. The band is
// paint, not layout, so the test reads the pixels.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";

vi.setConfig({ testTimeout: 30_000 });
let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 60_000);
afterAll(() => browser?.close());

it.each([
  [1024, "light"],
  [1440, "dark"],
  [1920, "light"],
] as const)("the footer's band reaches the right edge at %i px, %s", async (width, theme) => {
  const file = join(mkdtempSync(join(runDir(), "k1073-")), "page.html");
  writeFileSync(
    file,
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>
      <header class="ws-bar"><a class="ws-bar-brand" href="#home">Kestrel</a></header>
      <div class="ws"><nav class="tree"></nav><div class="view"><main class="page"><h1>Bills</h1></main>
      <footer class="site-foot"><div style="height: 120px"></div></footer></div></div></body></html>`,
  );
  await browser.open(pathToFileURL(file).href, { width, theme });
  const at = await browser.evaluate<{ y: number; left: number; edge: number; foot: number; wide: number; tall: number }>(`(() => {
    const foot = document.querySelector(".site-foot"); foot.scrollIntoView({ block: "end" }); const r = foot.getBoundingClientRect();
    return { y: r.top + r.height / 2, left: r.left, edge: document.documentElement.getBoundingClientRect().right, foot: r.right, wide: document.documentElement.scrollWidth, tall: innerHeight }; })()`);
  expect(at.wide).toBeLessThanOrEqual(width);
  // The edge is the page's own: Chrome on Linux keeps the scrollbar's room (scrollbar-gutter)
  // beyond the html box, even with the bar hidden, and clientWidth does not leave it out.
  const shot = await browser.screenshot();
  const [inside, edge, menu] = await browser.evaluate<string[]>(`(async () => {
    const img = new Image(); img.src = "data:image/png;base64,${shot}"; await img.decode();
    const c = document.createElement("canvas"); c.width = img.width; c.height = img.height;
    const g = c.getContext("2d"); g.drawImage(img, 0, 0); const s = img.width / ${width};
    return [${at.left + 40}, ${at.edge - 3}, 10].map((x) => g.getImageData(Math.round(x * s), Math.round(${at.y} * s), 1, 1).data.join()); })()`);
  expect(edge, `the page ends at ${at.edge} of ${width}, the footer's box at ${at.foot}`).toBe(inside);
  expect(menu).not.toBe(inside);
});
