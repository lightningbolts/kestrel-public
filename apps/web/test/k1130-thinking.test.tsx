// K-1130 (decision 0950): long work says what it is doing and moves nothing. Read in headless Chrome over
// the site's own styles. The comparison's calls are answered in the page; no key or model is real.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { bundle } from "./k1048-frames";
import { cleanUp, openHtml, STUBS } from "./k1051-page";
import { HELD, Scene } from "./k1130-scene";

let browser: Browser;
let script: string;
beforeAll(async () => {
  script = await bundle(`
    import { createElement as h } from "react";
    import { hydrateRoot } from "react-dom/client";
    import { Scene } from "@/test/k1130-scene";
    const root = document.getElementById("root");
    hydrateRoot(root, h(Scene, { name: root.dataset.scene }));
    document.body.dataset.ready = "1";`, { stubs: STUBS });
  browser = await launch();
}, 60_000);
afterAll(() => { browser?.close(); cleanUp(); });

/** A server that answers each state after \`wait\` ms, a saved key that is not one, and a phone that taps. */
const PAGE = `
  const store = { "kestrel.ai.key.v1": JSON.stringify({ provider: "anthropic", model: "m-1", key: "not-a-key" }) };
  Object.defineProperty(window, "localStorage", { value: { getItem: (k) => store[k] ?? null, setItem() {}, removeItem() {} } });
  window.k1130 = { read: [], draws: 0, aborted: 0, taps: [], hold: false, slow: 2500 };
  navigator.vibrate = (p) => { k1130.taps.push(p); return true; };
  window.fetch = (url, init) => new Promise((done, no) => {
    // What the reader has left (K-1193), told when a test says so.
    if (!init.body) { k1130.tell = (a) => done(Response.json(a)); return; }
    const { step, state } = JSON.parse(init.body);
    init.signal.addEventListener("abort", () => { k1130.aborted += 1; no(new Error("aborted")); });
    const answer = () => {
      if (k1130.hold) return setTimeout(answer, 20);
      if (state && (state !== "ak" || k1130.all)) k1130.read.push(state);
      done(Response.json(state === "ak" && !k1130.all ? { status: "failed", kind: "unreadable" } : { status: "done" }));
    };
    setTimeout(answer, step === "plan" ? 150 : 60);
  });`;
/** The topic page's own sheet, which its components import. */
const CSS = readFileSync(join(__dirname, "../components/topics/topics.css"), "utf8");
const open = (name: string, o: { width?: number; reduceMotion?: boolean; script?: string } = {}) =>
  openHtml(browser, o.script ?? script, renderToString(createElement(Scene, { name })), name, { before: PAGE, css: CSS, width: 1384, ...o });
const words = (sel: string) => browser.evaluate<string>(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const box = (sel: string) => browser.evaluate<number[]>(`(() => { const r = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map((n) => Math.round(n * 10) / 10); })()`);
const press = () => browser.evaluate(`document.querySelector(".topic-compare > .btn").click()`);
const cells = (state: string) => browser.evaluate<number>(`document.querySelectorAll('.topic-compare-bar > [data-state="${state}"]').length`);
const shot = async (name: string) => {
  const dir = process.env.K1130_SHOTS;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, `${name}.png`), Buffer.from(await browser.screenshot(), "base64"));
};

describe("comparing the law", () => {
  for (const width of [1384, 390, 320]) {
    it(`names the states being read, a cell each, and moves neither button nor page at ${width} px`, async () => {
      await open("law", { width });
      const still = async () => [await box(".topic-compare > .btn"), await box("#below")];
      const before = await still();
      await browser.evaluate(`k1130.hold = true`);
      await press();
      await browser.until(`document.querySelectorAll('.topic-compare-bar > [data-state="plan"]').length === ${HELD.length}`);
      expect(await words(".topic-compare-line > .note")).toContain("Choosing the questions");
      expect(await still()).toEqual(before);
      await shot(`plan-${width}`);
      await browser.evaluate(`k1130.hold = false`);
      await browser.until(`document.querySelector('.topic-compare-bar > [data-state="reading"]')`);
      await browser.evaluate(`k1130.hold = true`);
      await browser.until(`document.querySelectorAll('.topic-compare-bar > [data-state="reading"]').length === 4`);
      expect(await words(".topic-compare-line > .note")).toMatch(/^Reading \w[\w ]*, \w[\w ]*, \w[\w ]* and \w[\w ]*\n\d+ of 20 states read/);
      expect(await still()).toEqual(before);
      // The words end above the bar.
      expect(await browser.evaluate<number>(`document.querySelector(".topic-compare-bar").getBoundingClientRect().top - document.querySelector(".topic-compare-line > .note").getBoundingClientRect().bottom`)).toBeGreaterThanOrEqual(0);
      await shot(`reading-${width}`);
    });
  }

  it("goes on when the first states turn the section into the map, and keeps the button in place", async () => {
    await open("law");
    await browser.evaluate(`scrollTo(0, 150)`);
    const [, top] = await box(".topic-compare > .btn");
    await press();
    await browser.until(`document.querySelector("#map .topic-compare-bar[data-on]")`);
    expect(Math.abs((await box(".topic-compare > .btn"))[1]! - top!)).toBeLessThanOrEqual(1);
    await browser.until(`/could not be read/.test(document.querySelector(".topic-compare-line > .note").innerText)`);
    expect(await browser.evaluate(`[k1130.read.length, k1130.aborted, k1130.draws]`)).toEqual([HELD.length - 1, 0, 2]);
    expect(await words(".topic-compare > .btn")).toBe("Read the other 1 state");
  });

  for (const width of [320, 390, 768, 1440]) {
    it(`moves nothing when the reader asks for fewer requests at ${width} px (K-1186)`, async () => {
      await open("law", { width });
      const still = async () => [await box(".topic-compare-how"), await box(".topic-compare > .btn"), await box("#below")];
      const before = await still();
      const cost = await words(".topic-compare-line > .note");
      await shot(`how-one-${width}`);
      await browser.evaluate(`document.querySelector(".topic-compare-how .seg > button:last-of-type").click()`);
      await browser.until(`document.querySelector(".topic-compare-how .seg > button:last-of-type").getAttribute("aria-pressed") === "true"`);
      expect(await still()).toEqual(before);
      expect(await words(".topic-compare-line > .note")).not.toBe(cost);
      expect(await browser.evaluate<number>(`document.documentElement.scrollWidth - innerWidth`)).toBeLessThanOrEqual(0);
      await shot(`how-fewer-${width}`);
    });
  }

  for (const width of [320, 375, 768, 1440]) {
    it(`moves nothing when the comparisons left are told at ${width} px (K-1193)`, async () => {
      const line = () => words(".topic-compare-left");
      for (const [name, a] of Object.entries({
        left: { limit: 300, used: 12, begun: false, next: null },
        none: { limit: 300, used: 300, begun: false, next: "2026-12-30T20:45:00Z" },
        begun: { limit: 20, used: 1, begun: true, next: null },
      })) {
        await open("law", { width });
        await browser.until(`typeof k1130.tell === "function"`);
        const still = async () => [await box(".topic-compare-how"), await box(".topic-compare > .btn"), await box(".topic-compare-left"), await box("#below")];
        const [before, said] = [await still(), await line()];
        await browser.evaluate(`k1130.tell(${JSON.stringify(a)})`);
        await browser.until(`document.querySelector(".topic-compare-left").innerText !== ${JSON.stringify(said)}`);
        expect(await still()).toEqual(before);
        expect(await browser.evaluate<number>(`document.documentElement.scrollWidth - innerWidth`)).toBeLessThanOrEqual(0);
        await shot(`limit-${name}-${width}`);
      }
    });
  }

  for (const width of [320, 375, 768, 1440]) {
    it(`has nothing left to start once every state is read, at ${width} px (K-1195)`, async () => {
      await open("law", { width });
      await browser.evaluate(`k1130.all = true`);
      await press();
      await browser.until(`/Every state Kestrel holds has been read/.test(document.querySelector(".topic-compare-line > .note").innerText)`);
      expect(await words(".topic-compare > .btn")).toBe("All states read");
      expect(await browser.evaluate(`document.querySelector(".topic-compare > .btn").disabled`)).toBe(true);
      expect(await browser.evaluate<number>(`document.documentElement.scrollWidth - innerWidth`)).toBeLessThanOrEqual(0);
      await browser.evaluate(`document.querySelector(".topic-compare").scrollIntoView({ block: "center" })`);
      await shot(`over-${width}`);
    });
  }

  it("stops when it is told to, and keeps what was read", async () => {
    await open("law");
    await press();
    await browser.until(`document.querySelectorAll('.topic-compare-bar > [data-state="read"]').length > 1`);
    await press();
    await browser.until(`/Stopped/.test(document.querySelector(".topic-compare-line > .note").innerText)`);
    expect(await browser.evaluate<number>(`k1130.read.length`)).toBeLessThan(HELD.length);
    expect(await cells("reading")).toBe(0);
  });

  it("taps a phone the reader has pressed: at the start, once the questions are chosen, and at the end", async () => {
    await open("law", { width: 390 });
    const [x, y, w, h] = await box(".topic-compare > .btn");
    await browser.tap(x! + w! / 2, y! + h! / 2);
    await browser.until(`k1130.taps.length === 3`);
    expect(await browser.evaluate(`k1130.taps`)).toEqual([10, 10, [12, 60, 12]]);
  });

  it("does not tap under reduced motion", async () => {
    await open("law", { reduceMotion: true });
    const [x, y, w, h] = await box(".topic-compare > .btn");
    await browser.tap(x! + w! / 2, y! + h! / 2);
    await browser.until(`/could not be read/.test(document.querySelector(".topic-compare-line > .note").innerText)`);
    expect(await browser.evaluate(`k1130.taps`)).toEqual([]);
  });
});

describe("a broad topic", () => {
  it("keeps the old results and says what is being counted, over the page, until the new ones come", async () => {
    await open("search");
    const before = await box("#below");
    await browser.evaluate(`document.querySelector("#go").click()`);
    await browser.until(`document.querySelector(".think-pill")`);
    expect(await words(".think-pill strong")).toBe("Counting bills on health");
    expect(await words(".think-pill span:not(.search-spinner)")).toMatch(/^A broad topic can take/);
    expect(await words("#results")).toBe("old results");
    expect(await box("#below")).toEqual(before);
    await shot("search");
    await browser.until(`/q=health/.test(document.querySelector("#results").innerText)`);
    expect(await browser.evaluate(`document.querySelector(".think-pill")`)).toBeNull();
  });

  it("says nothing for a quick answer", async () => {
    await open("search");
    await browser.evaluate(`k1130.slow = 500; window.seen = false; new MutationObserver(() => { seen ||= !!document.querySelector(".think-pill"); }).observe(document.body, { childList: true, subtree: true }); document.querySelector("#go").click()`);
    await browser.until(`/q=health/.test(document.querySelector("#results").innerText)`);
    await new Promise((r) => setTimeout(r, 1_000));
    expect(await browser.evaluate(`seen`)).toBe(false);
  });

  for (const width of [1384, 320]) {
    it(`names itself on a first load with no script running, and why it is slow after four seconds, at ${width} px`, async () => {
      await open("loading", { script: "", width });
      const seen = (sel: string) => browser.evaluate<number>(`Number(getComputedStyle(document.querySelector("${sel}")).opacity)`);
      expect(await seen(".think-later")).toBe(0);
      const before = await box("#below");
      await browser.until(`getComputedStyle(document.querySelector(".think-words")).opacity === "1"`);
      expect(await words(".think-words")).toBe("Counting bills on health");
      // The whole of it shows, on a phone too.
      expect(await browser.evaluate<boolean>(`(() => { const e = document.querySelector(".think-words > span:last-child"); return e.scrollWidth <= e.clientWidth; })()`)).toBe(true);
      await browser.until(`getComputedStyle(document.querySelector(".think-later")).opacity === "1"`, 6_000);
      expect(await box("#below")).toEqual(before);
      expect(await browser.evaluate<boolean>(`document.documentElement.scrollWidth <= innerWidth`)).toBe(true);
      await shot(`first-${width}`);
    });
  }

  it("shows the words at once when motion is reduced", async () => {
    await open("loading", { script: "", reduceMotion: true });
    expect(await browser.evaluate(`[".think-words", ".think-later", ".think-bar"].map((s) => getComputedStyle(document.querySelector(s)).opacity)`)).toEqual(["1", "1", "0"]);
  });
});
