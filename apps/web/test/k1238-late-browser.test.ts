// K-1238 (decision 1005), the real sidebar link in headless Chrome with the site's stylesheet: a count
// and a dot that are read late arrive with motion and without moving any row, and a refresh keeps
// what is on screen until the next answer is read, also when that read fails.
import { mkdtempSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { bundle } from "./k1048-frames";
import { REVEAL_SCRIPT } from "@/lib/reveal";
import { runDir } from "./tmp-setup";

const ENTRY = `
import { createRoot } from "react-dom/client";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { TreeLink } from "@/components/TreeLink";
const router = { push() {}, replace() {}, prefetch() {}, refresh() {}, back() {}, forward() {} };
const root = createRoot(document.getElementById("root"));
window.draw = () => {
  let count, isNew;
  const counts = new Promise((r) => (count = r)), news = new Promise((r) => (isNew = r));
  window.answer = (c, n) => { count(c); isNew(n); };
  root.render(<AppRouterContext.Provider value={router}><div className="tree">
    <TreeLink href="/w/a/history" label="Recently viewed" count={counts} isNew={news} />
    <TreeLink href="/w/a/drafts" label="Amendment drafts" count={3} />
  </div></AppRouterContext.Provider>);
};
window.draw();
`;

let browser: Browser;
beforeAll(async () => {
  const js = await bundle(ENTRY, { stubs: readdirSync(join(__dirname, "../lib/actions")).map((f) => `@/lib/actions/${f.replace(/\.tsx?$/, "")}`) });
  const file = join(mkdtempSync(join(runDir(), "k1238-")), "page.html");
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><style>${siteCss()}</style></head><body><div id="root" style="width:240px"></div><script>window.moved = []; document.addEventListener("animationstart", (e) => window.moved.push(e.animationName), true);</script><script>${js.replaceAll("</script", "<\\/script")}</script></body></html>`);
  browser = await launch();
  await browser.open(pathToFileURL(file).href, { width: 400 });
}, 60_000);
afterAll(() => browser?.close());

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const state = () =>
  browser.evaluate<{ text: string; dots: number; rows: string }>(`(() => { const rows = [...document.querySelectorAll(".tree .item")];
    return { text: rows[0].innerText.replace(/\\s+/g, " ").trim(), dots: document.querySelectorAll(".tree .dot").length, rows: rows.map((r) => { const b = r.getBoundingClientRect(); return [b.top, b.height].join("/"); }).join(" ") }; })()`);

describe("a sidebar link whose count and dot are read late", () => {
  it("shows its name at once, then eases both in and moves no row", async () => {
    await pause(100);
    const before = await state();
    expect(before.text).toBe("Recently viewed");
    expect(before.dots).toBe(0);
    await browser.evaluate("window.answer(4321, true)");
    await pause(400);
    const after = await state();
    expect(after.text).toContain("4,321");
    expect(after.dots).toBe(1);
    expect(after.rows).toBe(before.rows);
    expect(await browser.evaluate<string[]>("window.moved")).toEqual(expect.arrayContaining(["dot-late"]));
  });

  it("keeps them through a refresh, and through one that fails", async () => {
    await browser.evaluate("window.draw()");
    await pause(100);
    expect(await state()).toMatchObject({ dots: 1, text: expect.stringContaining("4,321") });
    await browser.evaluate("window.answer(null, null)");
    await pause(100);
    expect(await state()).toMatchObject({ dots: 1, text: expect.stringContaining("4,321") });
    await browser.evaluate("window.draw(), window.answer(4322, false)");
    await pause(100);
    expect(await state()).toMatchObject({ dots: 0, text: expect.stringContaining("4,322") });
  });
});

describe("a page ready before its skeleton is painted", () => {
  const load = async (reduceMotion: boolean) => {
    const file = join(mkdtempSync(join(runDir(), "k1238-")), "first.html");
    // As React streams it: the skeleton, then the page in its place, in one piece of the document.
    writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><style>${siteCss()}</style><script>window.faded = []; document.addEventListener("animationstart", (e) => window.faded.push(e.animationName + " " + e.target.id), true);</script><script>${REVEAL_SCRIPT}</script></head><body><div id="host"><main id="skeleton" data-skeleton="">wait</main></div><script>Promise.resolve().then(() => { const m = document.createElement("main"); m.id = "page"; m.textContent = "Needs attention"; document.getElementById("host").replaceChildren(m); });</script></body></html>`);
    await browser.open(pathToFileURL(file).href, { width: 400, reduceMotion });
    await pause(400);
    return browser.evaluate<{ faded: string[]; text: string }>(`({ faded: window.faded, text: document.getElementById("host").innerText })`);
  };

  it("fades in, and leaves no skeleton behind", async () => {
    expect(await load(false)).toEqual({ faded: ["k-reveal-in page"], text: "Needs attention" });
  });

  it("appears at once under reduced motion", async () => {
    expect(await load(true)).toEqual({ faded: [], text: "Needs attention" });
  });
});
