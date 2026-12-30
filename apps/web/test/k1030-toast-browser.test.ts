// K-1030 (decision 0901): the toast's motion in headless Chrome (k433-chrome.ts) with the site's own
// stylesheet and the real components/Toast.tsx, bundled for the browser by the esbuild that vitest
// already ships (no new dependency). Each case samples every animation frame and checks that the
// toast never jumps, never blinks, and never changes the page's height: in, out, a replacement, a
// replacement during the exit, and reduced motion, at 375 and 1440 px. It also covers the page
// toast from ?done= (it rises after the page paints, leaves the address, and stays away on Back)
// and the button labels that swap in one slot.
import { mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { runDir } from "./tmp-setup";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { Toast, ToastHost, TOAST_ACTION_MS, TOAST_MS } from "@/components/Toast";

const WEB = join(__dirname, "..");
const req = createRequire(realpathSync(createRequire(import.meta.url).resolve("vitest/package.json")));
/** The slice of esbuild's API this test uses (esbuild comes with vite, so apps/web has no types for it). */
type Esbuild = {
  build(options: Record<string, unknown>): Promise<{ outputFiles: { text: string }[] }>;
};
const esbuild = createRequire(realpathSync(req.resolve("vite/package.json")))("esbuild") as Esbuild;

const ENTRY = `
import { createElement as h, useState } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { Toast, ToastHost, showToast, toastNow } from "@/components/Toast";
import { SwapLabel } from "@/components/SwapLabel";
let setLater;
function Later() {
  const [m, set] = useState(null);
  setLater = set;
  return m ? h(Toast, { key: m.n, message: m.text }) : null;
}
function App({ page }) {
  return h("div", null, h(ToastHost), page ? h(Toast, { message: page }) : null, h(Later));
}
window.kt = { show: showToast, now: toastNow, later: (text) => setLater((p) => ({ n: (p?.n ?? 0) + 1, text })) };
const root = document.getElementById("app");
const page = root.dataset.page || undefined;
if (page) hydrateRoot(root, h(App, { page }));
else createRoot(root).render(h(App, {}));
const swap = document.getElementById("swap");
if (swap) {
  const r = createRoot(swap);
  window.kt.swap = (shown) => r.render(h("button", { type: "button", className: "btn", id: "copy" }, h(SwapLabel, { words: ["Copy", "Copied"], shown })));
  window.kt.swap("Copy");
}
`;

let bundle = "";
let browser: Browser;
beforeAll(async () => {
  const out = await esbuild.build({
    stdin: { contents: ENTRY, resolveDir: WEB, loader: "tsx" },
    bundle: true,
    write: false,
    format: "iife",
    platform: "browser",
    jsx: "automatic",
    logLevel: "silent",
    define: { "process.env.NODE_ENV": '"production"' },
  });
  bundle = out.outputFiles[0]!.text;
  browser = await launch();
}, 60_000);
afterAll(() => browser?.close());

const css = siteCss();
const CONTENT = `<main id="content" style="padding:40px 16px"><h1>Revised Code of Washington 42.56.070</h1>${"<p>Each agency shall make available for public inspection and copying all public records.</p>".repeat(12)}</main>`;

async function open(width: number, { reduceMotion = false, page = "", query = "" } = {}): Promise<void> {
  // The server renders what the browser hydrates: the host (its live region) and the page's toast.
  const app = page ? renderToString(createElement("div", null, createElement(ToastHost), createElement(Toast, { message: page }))) : "";
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${CONTENT}<div id="app" data-page="${page}">${app}</div><div id="swap"></div><script>${bundle.replace(/<\/script/g, "<\\/script")}</script></body></html>`;
  const file = join(mkdtempSync(join(runDir(), "k1030-")), "page.html");
  writeFileSync(file, html);
  await browser.open(pathToFileURL(file).href + query, { width, reduceMotion });
}

type Frame = { t: number; on: boolean; id: number; op: number; io: number; n: number; l: number; r: number; b: number; w: number; ht: number; h: number; c: number; text: string };

// Samples every frame for `ms`, after running `act` (a page expression). One frame before the act.
// The time counts what was drawn, as k1048-frames.ts does: a stall counts as two frames, so a busy
// machine never uses up the record before the toast's timers have run (K-1220).
const SAMPLER = `window.sample = (ms, act) => new Promise((done) => {
  const frames = []; let t0 = performance.now(); let n = 0, spent = 0, last = 0;
  const grab = () => {
    const el = document.querySelector(".toast"); const r = el ? el.getBoundingClientRect() : null;
    if (el && !el.__id) el.__id = ++n + Math.random();
    const item = el ? el.querySelector(".toast-item:not([data-old])") : null;
    frames.push({ t: performance.now() - t0, on: !!el, id: el ? el.__id : 0, op: el ? +getComputedStyle(el).opacity : 0,
      io: item ? +getComputedStyle(item).opacity : 0, n: document.querySelectorAll(".toast").length,
      l: r ? r.left : 0, r: r ? r.right : 0, b: r ? r.bottom : 0, w: r ? r.width : 0, ht: r ? r.height : 0,
      h: document.documentElement.scrollHeight, c: document.getElementById("content").getBoundingClientRect().top,
      text: el ? [...el.querySelectorAll(".toast-item:not([data-old]) > span")].map((s) => s.textContent).join("") : "" });
  };
  grab(); act && act(); t0 = performance.now();
  const tick = () => { grab(); const t = frames.at(-1).t; spent += Math.min(t - last, 34); last = t; if (spent < ms) requestAnimationFrame(tick); else done(frames); };
  requestAnimationFrame(tick);
})`;

async function sample(ms: number, act = ""): Promise<Frame[]> {
  await browser.evaluate(SAMPLER);
  return browser.evaluate<Frame[]>(`window.sample(${ms}, () => { ${act} })`);
}

/** Nothing else on the page moved, and the page kept its height, in every frame. */
function pageStill(frames: Frame[]): void {
  const h = new Set(frames.map((f) => f.h));
  const c = new Set(frames.map((f) => Math.round(f.c)));
  expect([...h], "page height").toHaveLength(1);
  expect([...c], "content position").toHaveLength(1);
}

/** The toast's horizontal centre never moves: the centring and the motion do not fight. */
function centred(frames: Frame[]): void {
  const on = frames.filter((f) => f.on);
  const mids = on.map((f) => (f.l + f.r) / 2);
  expect(Math.max(...mids) - Math.min(...mids), "centre drift").toBeLessThan(1.5);
}

/** No frame-to-frame step of the bottom edge over a few px. */
function noJump(frames: Frame[]): void {
  const on = frames.filter((f) => f.on);
  for (let i = 1; i < on.length; i++) expect(Math.abs(on[i]!.b - on[i - 1]!.b), `bottom step at ${on[i]!.t | 0} ms`).toBeLessThanOrEqual(5);
}

describe.each([375, 1440])("the toast at %i px", (width) => {
  it("rises 8 px and fades in, then reads, then fades and drops out and unmounts only after the exit", async () => {
    await open(width);
    const frames = await sample(TOAST_MS + 700, `kt.show("Citation copied")`);
    pageStill(frames);
    centred(frames);
    noJump(frames);
    const on = frames.filter((f) => f.on);
    expect(new Set(on.map((f) => f.id)).size, "one surface").toBe(1);
    // In: opacity climbs and the bottom edge rises 8 px.
    const rest = on.find((f) => f.op === 1)!;
    const first = on[0]!;
    expect(first.op).toBeLessThan(0.8);
    expect(first.b - rest.b).toBeGreaterThan(1);
    expect(first.b - rest.b).toBeLessThanOrEqual(8.5);
    const rising = on.slice(0, on.indexOf(rest) + 1);
    for (let i = 1; i < rising.length; i++) expect(rising[i]!.op).toBeGreaterThanOrEqual(rising[i - 1]!.op);
    // Out: it fades from fully shown to nearly nothing before it unmounts (no blink).
    const lastOn = on.at(-1)!;
    expect(frames.at(-1)!.on, "unmounted after the exit").toBe(false);
    expect(lastOn.op, "faded before unmounting").toBeLessThan(0.25);
    const leaving = on.slice(on.findLastIndex((f) => f.op === 1));
    for (let i = 1; i < leaving.length; i++) {
      expect(leaving[i]!.op).toBeLessThanOrEqual(leaving[i - 1]!.op);
      expect(leaving[i]!.b).toBeGreaterThanOrEqual(leaving[i - 1]!.b - 0.01);
    }
    // The reading time is whole: fully shown for at least 2.2 s.
    const shown = on.filter((f) => f.op === 1);
    expect(shown.at(-1)!.t - shown[0]!.t).toBeGreaterThan(TOAST_MS - 50);
  }, 30_000);

  it("replaces a shown toast on one surface: the words cross-fade and the width eases, with no blink", async () => {
    await open(width);
    await browser.evaluate(`kt.show("Saved")`);
    await browser.until(`getComputedStyle(document.querySelector(".toast")).opacity === "1"`, 3000);
    const frames = await sample(500, `kt.show("Citation copied to the clipboard")`);
    pageStill(frames);
    centred(frames);
    noJump(frames);
    expect(frames.every((f) => f.on), "never gone").toBe(true);
    expect(new Set(frames.map((f) => f.id)).size, "one surface").toBe(1);
    expect(Math.min(...frames.map((f) => f.op)), "no blink").toBeGreaterThan(0.99);
    const w0 = frames[0]!.w;
    const w1 = frames.at(-1)!.w;
    if (Math.abs(w1 - w0) > 4) {
      // The width eases: it moves one way, in steps, never in one jump.
      const ws = frames.map((f) => f.w);
      for (let i = 1; i < ws.length; i++) {
        expect(Math.sign(ws[i]! - ws[i - 1]!) * Math.sign(w1 - w0)).toBeGreaterThanOrEqual(0);
        expect(Math.abs(ws[i]! - ws[i - 1]!), "width step").toBeLessThan(0.6 * Math.abs(w1 - w0));
      }
      expect(new Set(ws.map(Math.round)).size).toBeGreaterThan(3);
    } else {
      expect(width).toBe(375); // the phone's toast is the frame's width, so it has none to ease
    }
    expect(frames.at(-1)!.text).toBe("Citation copied to the clipboard");
    // After the swap the content holds the width again, at the same size.
    const settled = await browser.evaluate<{ inline: string; w: number }>(`(() => { const el = document.querySelector(".toast"); return { inline: el.style.width, w: el.getBoundingClientRect().width }; })()`);
    expect(settled.inline).toBe("");
    expect(Math.abs(settled.w - w1)).toBeLessThan(1);
  }, 30_000);

  it("eases the height when a plain line replaces Undo's taller row, so the old words fade unclipped", async () => {
    await open(width);
    await browser.evaluate(`kt.show("Removed 2 bills from the list.", { action: { label: "Undo", onAction: () => undefined } })`);
    await browser.until(`getComputedStyle(document.querySelector(".toast")).opacity === "1"`, 3000);
    const frames = await sample(500, `kt.show("Restored 2 bills.")`);
    pageStill(frames);
    const h0 = frames[0]!.ht;
    const h1 = frames.at(-1)!.ht;
    if (Math.abs(h1 - h0) > 4) {
      const hs = frames.map((f) => f.ht);
      for (let i = 1; i < hs.length; i++) {
        expect(Math.sign(hs[i]! - hs[i - 1]!) * Math.sign(h1 - h0)).toBeGreaterThanOrEqual(0);
        expect(Math.abs(hs[i]! - hs[i - 1]!), "height step").toBeLessThan(0.6 * Math.abs(h1 - h0));
      }
      expect(new Set(hs.map(Math.round)).size).toBeGreaterThan(3);
    }
    expect(frames.every((f) => f.on && f.op > 0.99)).toBe(true);
    expect(await browser.evaluate<string>(`document.querySelector(".toast").style.height`)).toBe("");
  }, 30_000);

  it("turns an exiting toast round from where it is when another arrives", async () => {
    await open(width);
    await browser.evaluate(`kt.show("Saved")`);
    await browser.until(`document.querySelector(".toast[data-phase=out]") && +getComputedStyle(document.querySelector(".toast")).opacity < 0.7`, TOAST_MS + 3000);
    const frames = await sample(500, `kt.show("Removed from the list")`);
    pageStill(frames);
    centred(frames);
    noJump(frames);
    expect(frames.every((f) => f.on), "never unmounted").toBe(true);
    expect(new Set(frames.map((f) => f.id)).size, "one surface").toBe(1);
    // From where it was: the first frames after the new toast are near the exit's opacity, then climb.
    expect(Math.abs(frames[1]!.op - frames[0]!.op)).toBeLessThan(0.3);
    const ops = frames.slice(1).map((f) => f.op);
    for (let i = 1; i < ops.length; i++) expect(ops[i]!).toBeGreaterThanOrEqual(ops[i - 1]! - 0.02);
    expect(ops.at(-1)).toBe(1);
  }, 30_000);

  it("says the same words twice as a 4 px nudge of the whole toast, words and box together", async () => {
    await open(width);
    await browser.evaluate(`kt.show("Citation copied")`);
    await browser.until(`getComputedStyle(document.querySelector(".toast")).opacity === "1"`, 3000);
    const frames = await sample(400, `kt.show("Citation copied")`);
    pageStill(frames);
    noJump(frames);
    centred(frames);
    expect(frames.every((f) => f.on && f.op > 0.99), "the box stays solid").toBe(true);
    expect(frames.every((f) => f.io > 0.999), "the words never dim").toBe(true);
    const drop = Math.max(...frames.map((f) => f.b)) - frames[0]!.b;
    expect(drop, "noticed").toBeGreaterThan(1.5);
    expect(drop, "calm").toBeLessThanOrEqual(4.5);
    expect(Math.abs(frames.at(-1)!.b - frames[0]!.b), "back in place").toBeLessThan(0.5);
    // A third copy nudges again.
    const third = await sample(300, `kt.show("Citation copied")`);
    expect(Math.max(...third.map((f) => f.b)) - third[0]!.b).toBeGreaterThan(1.5);
  }, 30_000);

  // K-1030 review: a second copy while the toast was still rising dimmed its words as the box
  // turned solid. Words now fade on their own only over a box that is fully shown.
  it.each([
    ["the same words", "Citation copied"],
    ["new words", "Citation copied to the clipboard"],
  ])("keeps the words as solid as the box when %s arrive during the rise", async (_name, next) => {
    await open(width);
    const frames = await sample(500, `kt.show("Citation copied"); setTimeout(() => kt.show(${JSON.stringify(next)}), 60)`);
    pageStill(frames);
    noJump(frames);
    expect(frames.filter((f) => f.on).every((f) => f.io > 0.999), "words never fade apart from the box").toBe(true);
    const on = frames.filter((f) => f.on);
    for (let i = 1; i < on.length; i++) expect(on[i]!.op, `box opacity at ${on[i]!.t | 0} ms`).toBeGreaterThanOrEqual(on[i - 1]!.op - 0.01);
    expect(on.at(-1)!.text).toBe(next);
  }, 30_000);

  it("keeps an empty polite live region mounted and says each toast in it, the same words twice too", async () => {
    await open(width);
    const before = await browser.evaluate<{ n: number; text: string; role: string | null }>(`(() => { const r = document.querySelectorAll('[role="status"][aria-live="polite"].sr-only'); return { n: r.length, text: r[0] ? r[0].textContent : "x", role: null }; })()`);
    expect(before).toMatchObject({ n: 1, text: "" });
    await browser.evaluate(`window.__adds = 0; new MutationObserver((m) => { for (const x of m) window.__adds += x.addedNodes.length; }).observe(document.querySelector('.sr-only[role="status"]'), { childList: true })`);
    await browser.evaluate(`kt.show("Citation copied")`);
    await browser.evaluate(`new Promise((r) => setTimeout(r, 300))`);
    await browser.evaluate(`kt.show("Citation copied")`);
    await browser.evaluate(`new Promise((r) => setTimeout(r, 50))`);
    const after = await browser.evaluate<{ text: string; adds: number; surfaceRole: string | null }>(`({ text: document.querySelector('.sr-only[role="status"]').textContent, adds: window.__adds, surfaceRole: document.querySelector(".toast").getAttribute("role") })`);
    expect(after).toEqual({ text: "Citation copied", adds: 2, surfaceRole: null });
    // It stays mounted after the toast has gone.
    await browser.until(`!document.querySelector(".toast")`, TOAST_MS + 3000);
    expect(await browser.evaluate<number>(`document.querySelectorAll('.sr-only[role="status"]').length`)).toBe(1);
  }, 30_000);

  it("does not move under reduced motion", async () => {
    await open(width, { reduceMotion: true });
    const frames = await sample(400, `kt.show("Saved")`);
    const on = frames.filter((f) => f.on);
    expect(on.every((f) => f.op === 1)).toBe(true);
    expect(new Set(on.map((f) => Math.round(f.b))).size).toBe(1);
    const swap = await sample(300, `kt.show("Citation copied to the clipboard")`);
    // From the frame that shows the new words: a busy machine can paint the old toast once more first.
    const said = swap.slice(swap.findIndex((f) => f.text === "Citation copied to the clipboard"));
    expect(said.length, "the new words show").toBeGreaterThan(3);
    expect(said.every((f) => f.text === "Citation copied to the clipboard"), "and stay").toBe(true);
    expect(new Set(said.map((f) => Math.round(f.w))).size, "the width snaps").toBe(1);
    pageStill([...frames, ...swap]);
  }, 30_000);
});

describe("a page toast from ?done=", () => {
  it("rises after the page paints, leaves the address, and stays away after Back", async () => {
    await open(1440, { page: "Removed from history", query: "?done=Removed%20from%20history&tab=2" });
    // Hydrated: the address no longer carries the message, and the entry is marked.
    expect(await browser.evaluate<string>("location.search")).toBe("?tab=2");
    expect(await browser.evaluate<string>("history.state && history.state.kToast")).toBe("Removed from history");
    // Back into that entry, the router's cached page mounts the same Toast: it stays quiet.
    await browser.evaluate(`history.pushState(null, "", "?tab=3")`);
    await browser.evaluate(`new Promise((r) => { addEventListener("popstate", () => r(true), { once: true }); history.back(); })`);
    await browser.evaluate(`kt.later("Removed from history")`);
    await new Promise((r) => setTimeout(r, 200));
    expect(await browser.evaluate("kt.now()")).toBeNull();
    // However slowly the cached page arrives (here 2.5 s later), until the reader acts it stays quiet.
    await new Promise((r) => setTimeout(r, 2500));
    await browser.evaluate(`kt.later("Removed from history")`);
    await new Promise((r) => setTimeout(r, 200));
    expect(await browser.evaluate("kt.now()")).toBeNull();
    // Once the reader acts, a confirmation with the very same words shows as usual.
    await browser.tap(5, 5);
    await browser.evaluate(`kt.later("Removed from history")`);
    await browser.until(`kt.now() !== null`, 5000);
    expect(await browser.evaluate<{ text: string } | null>("kt.now()")).toMatchObject({ text: "Removed from history" });
  }, 30_000);

  it("keeps one surface when an in-place toast arrives while the server's page toast shows", async () => {
    await open(1440, { page: "Removed from history", query: "?done=Removed%20from%20history" });
    const frames = await sample(600, `kt.show("Removed", { action: { label: "Undo", onAction: () => undefined } })`);
    expect(frames.every((f) => f.n === 1), "never two toasts").toBe(true);
    expect(new Set(frames.map((f) => f.id)).size, "the page's own box").toBe(1);
    expect(frames.at(-1)!.text).toBe("Removed");
    expect(await browser.evaluate<number>(`document.querySelectorAll(".toast .toast-action").length`)).toBe(1);
    // When it has gone, the host shows the next toast.
    await browser.until(`!document.querySelector(".toast")`, TOAST_ACTION_MS + 3000);
    await browser.evaluate(`kt.show("Saved")`);
    await browser.until(`document.querySelector(".toast") && document.querySelector(".toast").textContent === "Saved"`, 3000);
  }, 30_000);

  it("is the server's render, so the first painted frames rise in", async () => {
    await open(1440, { page: "Removed from history", query: "?done=Removed%20from%20history" });
    const op = await browser.evaluate<number>(`+getComputedStyle(document.querySelector(".toast")).opacity`);
    expect(op).toBe(1);
    const anim = await browser.evaluate<string>(`getComputedStyle(document.querySelector(".toast")).animationName`);
    expect(anim).toBe("toast-in");
  }, 30_000);

  it("shows without motion and stays readable with scripts off", async () => {
    await browser.send("Emulation.setScriptExecutionDisabled", { value: true });
    try {
      await open(375, { page: "Removed from history" });
      await new Promise((r) => setTimeout(r, TOAST_ACTION_MS));
      const r = await browser.evaluate<{ anim: string; op: string; text: string }>(`(() => { const el = document.querySelector(".toast"); const s = getComputedStyle(el); return { anim: s.animationName, op: s.opacity, text: el.textContent }; })()`);
      expect(r).toEqual({ anim: "none", op: "1", text: "Removed from history" });
    } finally {
      await browser.send("Emulation.setScriptExecutionDisabled", { value: false });
    }
  }, 30_000);
});

describe("a label that swaps inside a button", () => {
  it.each([375, 1440])("cross-fades Copy to Copied in one slot, so the button keeps its size, at %i px", async (width) => {
    await open(width);
    const before = await browser.evaluate<{ w: number; h: number }>(`(() => { const r = document.getElementById("copy").getBoundingClientRect(); return { w: r.width, h: r.height }; })()`);
    const frames = await browser.evaluate<{ w: number; h: number; a: number; b: number }[]>(`(async () => { kt.swap("Copied"); const out = []; const t = performance.now();
      while (performance.now() - t < 300) { await new Promise((r) => requestAnimationFrame(r)); const el = document.getElementById("copy"); const r = el.getBoundingClientRect(); const [a, b] = el.querySelectorAll(".swap > span");
        out.push({ w: r.width, h: r.height, a: +getComputedStyle(a).opacity, b: +getComputedStyle(b).opacity }); } return out; })()`);
    for (const f of frames) expect(f).toMatchObject({ w: before.w, h: before.h });
    expect(frames.some((f) => f.a > 0.05 && f.a < 0.95), "Copy fades").toBe(true);
    expect(frames.at(-1)).toMatchObject({ a: 0, b: 1 });
    expect(await browser.evaluate<string>(`document.getElementById("copy").innerText.trim()`)).not.toContain("CopyCopied");
  }, 30_000);
});
