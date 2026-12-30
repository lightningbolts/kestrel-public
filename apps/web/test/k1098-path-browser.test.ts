// K-1098 in a real browser: the explorer's path box. "Record:" and its link are the size of the
// sentence before them, and each record starts its own numbered line, with what links it to the
// next one under it. Screenshots go to ~/kestrel-runs/shots/k1098/.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { tag } from "./fixtures";
import { seedPath, type PathSeed } from "./k1098-seed";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (role: string) => `postgres://${role}:${role}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k1098");
const WHEN = process.env.KESTREL_SHOTS ?? "after";

let server: NextServer | null = null;
let browser: Browser | null = null;
let ids: PathSeed;

beforeAll(async () => {
  mkdirSync(SHOT_DIR, { recursive: true });
  const c = new Client({ connectionString: url("kestrel") });
  await c.connect();
  try {
    ids = await seedPath(c, tag());
  } finally {
    await c.end();
  }
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

async function open(from: "stored" | "castOnly", width: number) {
  await browser!.open(`${server!.base}/connections?fromKind=person&fromId=${ids[from]}&toKind=bill&toId=${ids.bill}`, { width, theme: "light", reduceMotion: true });
  await browser!.until("document.querySelector('.conn-path-steps .conn-proof')", 60_000);
}

async function shoot(name: string) {
  const size = await browser!.evaluate<{ w: number; h: number }>("({ w: document.documentElement.clientWidth, h: Math.min(3000, document.documentElement.scrollHeight) })");
  const r = await browser!.send<{ data: string }>("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: 0, width: size.w, height: size.h, scale: 1 } });
  writeFileSync(join(SHOT_DIR, `path-${WHEN}-${name}-light.png`), Buffer.from(r.data, "base64"));
}

describe.each([375, 1440])("the path box at %i px", (width) => {
  it("sizes a record like its sentence and gives each record its own line", async () => {
    await open("stored", width);
    await shoot(`stored-${width}`);
    await open("castOnly", width);
    await shoot(`cast-only-${width}`);
    await open("stored", width);
    const seen = await browser!.evaluate<{ sizes: string[][]; stops: number; firsts: string[]; clear: boolean }>(`(() => {
      const size = (e) => getComputedStyle(e).fontSize;
      const list = document.querySelector(".conn-path-steps");
      const items = [...list.children];
      const stops = items.map((li) => li.querySelector(":scope > a[href^='/people/'], :scope > a[href^='/bills/']"));
      const proofs = [...list.querySelectorAll(".conn-proof")];
      const sizes = proofs.map((p) => {
        const sentence = p.closest(".note:not(.conn-proof)") ?? p.parentElement.querySelector(".conn-via");
        return [size(p), size(p.querySelector("a")), sentence ? size(sentence) : "no sentence"];
      });
      const clear = proofs.every((p) => stops.slice(1).every((a) => [...p.getClientRects()].every((r) => r.bottom <= a.getBoundingClientRect().top + 1 || r.top >= a.getBoundingClientRect().bottom - 1)));
      return { sizes, stops: items.length, firsts: items.map((li) => li.firstElementChild.getAttribute("href") ?? li.firstElementChild.tagName), clear };
    })()`);
    expect(seen.sizes.length).toBeGreaterThan(0);
    for (const [record, link, sentence] of seen.sizes) expect([record, link]).toEqual([sentence, sentence]);
    expect(seen.stops).toBe(2);
    expect(seen.firsts[0]).toBe(`/people/${ids.stored}`);
    expect(seen.firsts[1]).toContain("/bills/");
    expect(seen.clear, "a record shares a line with the next stop's name").toBe(true);
  }, 120_000);
});
