// K-1173, in headless Chrome with the site's own stylesheet: at 360 px and below the header's Menu
// button is a three-line icon, drawn on the summary's ::before. The site's fold arrow is drawn there
// too (K-1046), and its quarter turn and right margin once left the icon sideways and off-center. The
// hidden word still took the button's 6 px gap (K-1174), which left the icon 3 px off.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { siteCss } from "./k377-css";
import { launch, type Browser } from "./k433-chrome";
import { runDir } from "./tmp-setup";

vi.setConfig({ testTimeout: 60_000 });
let browser: Browser;
beforeAll(async () => { browser = await launch(); }, 60_000);
afterAll(() => browser?.close());

const page = (open: boolean) => {
  const file = join(mkdtempSync(join(runDir(), "k1173-")), "menu.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body><header class="pub-nav"><nav><details class="pub-menu"${open ? " open" : ""}><summary class="btn pub-menu-btn">Menu</summary></details></nav></header></body></html>`);
  return pathToFileURL(file).href;
};

describe("the Menu icon on a small phone", () => {
  it.each([[320, false], [320, true], [360, false], [360, true]])("is upright and centered at %i px, open: %s", async (width, open) => {
    await browser.open(page(open), { width, theme: "light" });
    const icon = await browser.evaluate<Record<string, string | number>>(`(() => {
      const s = document.querySelector(".pub-menu-btn"), b = getComputedStyle(s), i = getComputedStyle(s, "::before");
      // A pseudo-element has no box to read, so find it from the hidden word: the icon ends one gap before it.
      const word = document.createRange(); word.selectNodeContents(s);
      const box = s.getBoundingClientRect(), end = word.getBoundingClientRect().left - (parseFloat(b.columnGap) || 0) - parseFloat(i.marginRight);
      return { button: b.width, align: b.alignItems, width: i.width, height: i.height, turn: i.transform, offCenter: Math.round((end - parseFloat(i.width) / 2 - box.left - box.width / 2) * 10) / 10 };
    })()`);
    expect(icon).toEqual({ button: "40px", align: "center", width: "18px", height: "18px", turn: "none", offCenter: 0 });
  });
});
