// K-1098 in a real browser: the bill's Connections panel and the explorer (map, table, side panel)
// show a capital name as the Lobbying section does (lib/nameCase.ts), and leave a mixed-case one as
// filed. Screenshots go to ~/kestrel-runs/shots/k1098/.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { nameCase } from "../lib/nameCase";
import { DASHBOARD_DB } from "./dashboards-setup";
import { tag } from "./fixtures";
import { CAPITAL_FIRM, CAPITAL_ORGS, MIXED_ORG, seedNames, seedPath, type PathSeed } from "./k1098-seed";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (role: string) => `postgres://${role}:${role}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1098");
const WHEN = process.env.KESTREL_SHOTS ?? "after";
const SHOWN = CAPITAL_ORGS.map(nameCase);

let server: NextServer | null = null;
let browser: Browser | null = null;
let ids: PathSeed;
let billPath = "";

beforeAll(async () => {
  mkdirSync(SHOT_DIR, { recursive: true });
  const c = new Client({ connectionString: url("kestrel") });
  await c.connect();
  try {
    const t = tag();
    ids = await seedPath(c, t);
    await seedNames(c, ids, t);
    // A bill page is a state's or Congress's, at two letters; the path box's legislature is a city's.
    await c.query("update core.jurisdictions set kind = 'city' where abbr = 'zq'");
    await c.query("update core.jurisdictions set kind = 'state', abbr = 'zq' where id = $1", [ids.jurisdiction]);
    billPath = "/bills/zq/2025-2026/hf-1031";
  } finally {
    await c.end();
  }
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
  // The map is drawn on a canvas: keep what is written on it.
  await browser.send("Page.addScriptToEvaluateOnNewDocument", {
    source: `window.__drawn = new Set(); const write = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (words, ...at) { window.__drawn.add(String(words)); return write.call(this, words, ...at); };`,
  });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

async function open(path: string, width: number, ready: string) {
  await browser!.open(`${server!.base}${path}`, { width, theme: "light", reduceMotion: true });
  await browser!.until(ready, 60_000);
}

async function shoot(name: string) {
  const size = await browser!.evaluate<{ w: number; h: number }>("({ w: document.documentElement.clientWidth, h: Math.min(6000, document.documentElement.scrollHeight) })");
  const r = await browser!.send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: size.w, height: size.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `names-${WHEN}-${name}.png`), Buffer.from(r.data, "base64"));
}

const text = (selector: string) => browser!.evaluate<string>(`[...document.querySelectorAll(${JSON.stringify(selector)})].map((e) => e.textContent).join(" | ")`);
const spills = () => browser!.evaluate<boolean>("document.documentElement.scrollWidth > document.documentElement.clientWidth");

/** Every name in the helper's form, none in capitals, the mixed one as filed. */
function expectShown(seen: string, where: string) {
  for (const name of [...SHOWN, MIXED_ORG]) expect(seen, `${where}: ${name}`).toContain(name);
  for (const name of [...CAPITAL_ORGS, CAPITAL_FIRM]) expect(seen, `${where}: ${name} in capitals`).not.toContain(name);
}

it("seeds names the helper does change", () => {
  SHOWN.forEach((name, i) => expect(name).not.toBe(CAPITAL_ORGS[i]));
  expect(nameCase(MIXED_ORG)).toBe(MIXED_ORG);
});

describe.each([320, 375, 768, 1440])("lobbying names at %i px", (width) => {
  it("in the bill's Connections panel", async () => {
    await open(billPath, width, "document.querySelector('[data-blr=lobbied] tbody tr') && !document.querySelector('.blr-sk')");
    await browser!.evaluate("document.querySelector('[data-blr=lobbied]').scrollIntoView()");
    await shoot(`panel-${width}`);
    expect(await spills()).toBe(false);
    expectShown(await text("[data-blr=lobbied]"), "panel");
    expect(await text("[data-blr=lobbied]")).toContain(nameCase(CAPITAL_FIRM));
  }, 180_000);

  it("on the explorer's map, table and side panel", async () => {
    const at = `/connections?kind=bill&id=${ids.bill}`;
    await open(`${at}&view=web`, width, "document.querySelector('.conn-inspector') && window.__drawn.size > 3");
    await shoot(`map-${width}`);
    const mapSpills = await spills();
    // A long label is cut with an ellipsis, so the start of each name is what is looked for.
    const map = await browser!.evaluate<string>("[...window.__drawn].join(' | ')");
    const side = await text(".conn-inspector");
    await open(`${at}&view=table`, width, "document.querySelector('.conn-explorer table tbody tr')");
    await shoot(`table-${width}`);
    expect([mapSpills, await spills()]).toEqual([false, false]);
    for (const name of [...SHOWN, MIXED_ORG, nameCase(CAPITAL_FIRM)]) expect(map, `map: ${name}`).toContain(name.slice(0, 9));
    for (const name of [...CAPITAL_ORGS, CAPITAL_FIRM]) expect(map, `map: ${name} in capitals`).not.toContain(name.slice(0, 9));
    expectShown(side, "side panel");
    expectShown(await text(".conn-explorer table"), "table");
  }, 180_000);
});
