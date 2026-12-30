// K-1091 (decision 0945): the bar for ticked bills does not slide over the next box while the reader is
// still ticking with a mouse. Read in headless Chrome with real mouse events, over the site's own styles.
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { bundle } from "./k1048-frames";
import { cleanUp, openHtml, STUBS } from "./k1051-page";
import { Rows } from "./k1091-scene";

let browser: Browser;
let script: string;
beforeAll(async () => {
  script = await bundle(`
    import { createElement as h } from "react";
    import { hydrateRoot } from "react-dom/client";
    import { Rows } from "@/test/k1091-scene";
    hydrateRoot(document.getElementById("root"), h(Rows));
    document.body.dataset.ready = "1";`, { stubs: STUBS });
  browser = await launch();
}, 60_000);
afterAll(() => { browser?.close(); cleanUp(); });

const at = (n: number) => browser.evaluate<{ x: number; y: number }>(`(() => { const r = document.querySelectorAll("[data-bulk-row]")[${n}].getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
const move = async (x: number, y: number) => void (await browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" }));
const hidden = () => browser.evaluate<boolean>(`document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
const ticked = () => browser.evaluate<number>(`document.querySelectorAll("[data-bulk-row]:checked").length`);
const click = async (n: number) => {
  const p = await at(n);
  await move(p.x, p.y);
  await browser.tap(p.x, p.y);
};
/** The last row whose box is a whole row above the window's foot: where the raised bar would sit over the next. */
const lastRow = () => browser.evaluate<number>(`[...document.querySelectorAll("[data-bulk-row]")].filter((b) => b.getBoundingClientRect().bottom < innerHeight - 70).length - 1`);

describe("the bulk bar while bills are ticked", () => {
  beforeEach(async () => {
    await openHtml(browser, script, renderToString(createElement(Rows)), "rows", { width: 1384 });
    await browser.until(`document.querySelector(".bulk-bar[data-floating][data-motion]")`);
  });

  it("stays away until the pointer leaves the column of boxes, so the next row can be ticked", async () => {
    const n = await lastRow();
    await click(n);
    expect(await ticked()).toBe(1);
    expect(await hidden()).toBe(true);
    await click(n + 1);
    expect(await ticked()).toBe(2);
    expect(await hidden()).toBe(true);
    const p = await at(n);
    await move(p.x + 300, p.y);
    await browser.until(`!document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
    expect(await browser.evaluate<string>(`document.querySelector(".bulk-count").textContent`)).toBe("2 bills selected");
  });

  it("stays once it is up, whatever is ticked next", async () => {
    await click(0);
    const p = await at(0);
    await move(p.x + 300, p.y);
    await browser.until(`!document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
    await click(1);
    expect(await ticked()).toBe(2);
    expect(await hidden()).toBe(false);
  });

  it("comes at once for a tick with no pointer to wait for, and for a key", async () => {
    await browser.evaluate(`document.querySelectorAll("[data-bulk-row]")[0].click()`);
    await browser.until(`!document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
    await browser.evaluate(`document.querySelectorAll("[data-bulk-row]")[0].click()`);
    await browser.until(`document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
    await click(2);
    expect(await hidden()).toBe(true);
    await browser.key("Tab");
    await browser.until(`!document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
  });

  it("moves nothing on the page", async () => {
    const before = await at(5);
    await click(0);
    await move(before.x + 300, before.y);
    await browser.until(`!document.querySelector(".bulk-bar").hasAttribute("data-empty")`);
    expect(await at(5)).toEqual(before);
  });
});
