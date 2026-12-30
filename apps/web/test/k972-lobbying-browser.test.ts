// K-972 review, defect 1: the search and the menus on /lobbying send what was typed. Read from a
// real browser on the production build (K-433 harness): type a name and click Search, type and
// change Period and Issue, press Enter, then go Back. The data is the scratch database of
// k972-lobby-setup.ts (Washington 2026 has Evergreen Growers and Harbor Freight Council).
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${LOBBY_DB}`;
const BILLING = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${LOBBY_DB}`;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";

beforeAll(async () => {
  server = await startNext(WEB, BILLING);
  base = server.base;
  browser = await launch();
}, 900_000);
afterAll(() => {
  browser?.close();
  server?.stop();
});
const b = () => browser!;

/** Opens Washington's /lobbying (with no legislature the page lists them all) and waits for the page to hydrate (the menus become buttons). */
async function openPage(path = "/lobbying?j=wa") {
  await b().open(`${base}${path}`, { width: 1440 });
  await b().until(`!!document.querySelector('.bill-fold .sel:not(.sel-static) > button')`, 20_000);
}
async function type(text: string) {
  await b().evaluate(`(() => { const i = document.querySelector('#lobby-q'); i.focus(); i.select(); return true; })()`);
  await b().send("Input.insertText", { text });
}
const search = () => b().evaluate<string>(`location.search`);
const names = () =>
  b().evaluate<string[]>(`[...document.querySelectorAll('#spenders tbody tr td:first-child a')].map((a) => a.textContent)`);
async function chooseMenu(label: string, option: string) {
  await b().evaluate(`(() => {
    const field = [...document.querySelectorAll('.filter-fields .field')].find((f) => f.querySelector('.label')?.textContent === ${JSON.stringify(label)});
    field.querySelector('.sel > button').click();
    return true;
  })()`);
  await b().until(`!!document.querySelector('.filter-fields [role=option]')`, 5000);
  await b().evaluate(`(() => {
    const o = [...document.querySelectorAll('.filter-fields [role=option]')].find((x) => x.textContent.trim().startsWith(${JSON.stringify(option)}));
    o.click();
    return true;
  })()`);
}
const click = (sel: string) => b().evaluate(`document.querySelector(${JSON.stringify(sel)}).click()`);

describe("the lobbying search sends what was typed", () => {
  it("follows a name typed and Search clicked, in the address and the list", async () => {
    await openPage();
    await type("Harbor");
    await click(".bill-search button");
    await b().until(`location.search.includes('q=Harbor')`, 15_000);
    await b().until(`document.querySelector('.list-summary')?.textContent.includes('named like')`, 15_000);
    expect(await search()).toContain("q=Harbor");
    expect(await names()).toEqual(["Harbor Freight Council"]);
    expect(await b().evaluate<string>(`document.querySelector('.list-summary').textContent`)).toContain("named like “Harbor”");
  });

  it("follows a name typed and Enter pressed", async () => {
    await openPage();
    await type("Evergreen");
    for (const type of ["keyDown", "keyUp"]) {
      await b().send("Input.dispatchKeyEvent", { type, key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: type === "keyDown" ? "\r" : undefined });
    }
    await b().until(`location.search.includes('q=Evergreen')`, 15_000);
    await b().until(`document.querySelectorAll('#spenders tbody tr').length === 1`, 15_000);
    expect(await names()).toEqual(["Evergreen Growers"]);
  });

  it("keeps the typed name when Issue and Period are changed without pressing Search", async () => {
    await openPage();
    await type("Harbor");
    await chooseMenu("Issue", "Health");
    await b().until(`location.search.includes('issue=Health')`, 15_000);
    expect(await search()).toContain("q=Harbor");
    await b().until(`document.querySelector('#lobby-q')?.value === 'Harbor'`, 15_000);
    // Typing again, then Period.
    await type("Evergreen");
    await chooseMenu("Period", "2025");
    await b().until(`location.search.includes('period=2025')`, 15_000);
    const s = await search();
    expect(s).toContain("q=Evergreen");
    expect(s).not.toContain("q=Harbor");
    expect(s).not.toContain("issue=");
  });

  it("goes Back to the list as it was, with its box", async () => {
    await openPage();
    await type("Harbor");
    await click(".bill-search button");
    await b().until(`location.search.includes('q=Harbor')`, 15_000);
    await b().until(`document.querySelectorAll('#spenders tbody tr').length === 1`, 15_000);
    await b().evaluate("history.back()");
    await b().until(`location.search === '?j=wa'`, 15_000);
    await b().until(`document.querySelectorAll('#spenders tbody tr').length > 1`, 15_000);
    await wait(300);
    expect(await b().evaluate<string>(`document.querySelector('#lobby-q').value`)).toBe("");
  });
});
