// K-1235 (decision 1003), the real search dialog in headless Chrome with the site's stylesheet: what
// a key does is instant (opening, the shade under the arrow keys, typing, Escape), and what the mouse
// does still moves.
import { mkdtempSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { bundle } from "./k1048-frames";
import { runDir } from "./tmp-setup";

const ENTRY = `
import { createRoot } from "react-dom/client";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { KeyboardShortcuts, SearchButton } from "@/components/Keyboard";
const item = (n) => ({ kind: "bill", id: "b" + n, label: "HB " + n, title: "Concerning housing " + n, context: "Washington", href: "/bills/wa/2027/hb-" + n });
window.fetch = async () => new Response(JSON.stringify({ q: "housing", groups: [{ kind: "bill", items: [1, 2, 3, 4].map(item), total: 4 }] }), { headers: { "content-type": "application/json" } });
const router = { push() {}, replace() {}, prefetch() {}, refresh() {}, back() {}, forward() {} };
createRoot(document.getElementById("root")).render(
  <AppRouterContext.Provider value={router}><SearchButton /><KeyboardShortcuts /></AppRouterContext.Provider>);
`;

let browser: Browser;
let url: string;
beforeAll(async () => {
  const js = await bundle(ENTRY, { stubs: readdirSync(join(__dirname, "../lib/actions")).map((f) => `@/lib/actions/${f.replace(/\.tsx?$/, "")}`) });
  const file = join(mkdtempSync(join(runDir(), "k1235-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><style>${siteCss()}</style></head><body><div id="root"></div><script>${js.replaceAll("</script", "<\\/script")}</script></body></html>`);
  url = pathToFileURL(file).href;
  browser = await launch();
}, 60_000);
afterAll(() => browser?.close());

// Every animation and transition that starts, by name or property. A spinner is not an action.
const WATCH = `window.moved = [];
  for (const type of ["animationstart", "transitionrun"]) document.addEventListener(type, (e) => {
    const name = e.animationName ?? e.propertyName;
    if (e.target.closest?.(".modal.search") && !/spin|shimmer/.test(name)) window.moved.push(name + (e.pseudoElement || ""));
  }, true);`;
const moved = () => browser.evaluate<string[]>("window.moved.splice(0)");
const middle = (selector: string) =>
  browser.evaluate<{ x: number; y: number }>(`(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return { x: r.x + r.width / 3, y: r.y + r.height / 2 }; })()`);
const mouse = (x: number, y: number) => browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" });
const pause = (ms = 250) => new Promise((resolve) => setTimeout(resolve, ms));
const type = async (text: string) => {
  for (const ch of text) await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: ch, text: ch });
  await browser.until(`document.querySelectorAll(".search-option").length >= 4`);
  await pause();
};
const chosen = () => browser.evaluate<number>(`[...document.querySelectorAll('[role="option"]')].findIndex((o) => o.getAttribute("aria-selected") === "true")`);

beforeEach(async () => {
  await browser.open(url, { width: 1024 });
  await browser.until(`document.querySelector(".search-btn")`);
  await mouse(5, 700);
  await browser.evaluate(WATCH);
});

describe("the search dialog", () => {
  it("does everything a key asks with no motion", async () => {
    await browser.key("/");
    await browser.until(`document.querySelector(".modal.search[open]")`);
    await pause();
    await type("housing");
    const first = await chosen();
    await browser.key("ArrowDown");
    await browser.key("ArrowDown");
    await pause();
    expect(await chosen()).toBe(first + 2);
    expect(await moved()).toEqual([]);
    // Gone when the key is handled, with no exit to wait for.
    await browser.evaluate(`window.closing = false; new MutationObserver(() => { if (document.querySelector("[data-closing]")) window.closing = true; }).observe(document.body, { subtree: true, attributes: true, childList: true })`);
    await browser.key("Escape");
    await browser.until(`!document.querySelector(".modal.search")`);
    expect(await browser.evaluate("window.closing")).toBe(false);
  });

  it("moves for the mouse: opening, the shade, and closing", async () => {
    const button = await middle(".search-btn");
    await browser.tap(button.x, button.y);
    await browser.until(`document.querySelector(".modal.search[open]")`);
    await pause();
    expect(await moved()).toContain("drop");
    await type("housing");
    await moved();
    const row = await middle('.search-group [role="option"]:not([aria-selected="true"])');
    await mouse(row.x, row.y);
    await mouse(row.x + 3, row.y + 1);
    await pause();
    expect((await moved()).length).toBeGreaterThan(0);
    await browser.evaluate(`window.left = []; document.addEventListener("animationstart", (e) => window.left.push(e.animationName), true)`);
    const close = await middle(".modal.search .search-close");
    const at = await browser.evaluate<boolean>(`document.querySelector(".search-close").getClientRects().length > 0`);
    if (at) await browser.tap(close.x, close.y);
    else await browser.tap(8, 700);
    await browser.until(`!document.querySelector(".modal.search")`);
    expect(await browser.evaluate("window.left")).toContain("drop-out");
  });

  it("never replays the opening when the mouse takes over from the keys", async () => {
    await browser.key("/");
    await browser.until(`document.querySelector(".modal.search[open]")`);
    await type("housing");
    await mouse(500, 300);
    await mouse(505, 305);
    await pause();
    expect(await browser.evaluate(`document.querySelector(".modal.search").dataset.by`)).toBe("pointer");
    expect(await moved()).not.toContain("drop");
  });
});
