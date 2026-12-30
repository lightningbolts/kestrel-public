// K-896: every public nav popover (Legislators, Law, Explore) centers under its trigger, and slides
// only as far as it must to keep 16 px from a viewport edge (decision 0799). The browser checks use
// the K-433 harness and the shared production build (k433-next.ts).
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { NAV_EDGE_PX, navShift } from "@/components/NavGroup";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

describe("navShift", () => {
  it("is 0 when the centered card fits", () => {
    expect(navShift(300, 740, 1440)).toBe(0);
    expect(navShift(NAV_EDGE_PX, 1440 - NAV_EDGE_PX, 1440)).toBe(0);
  });
  it("slides right just enough past the left edge, and left past the right edge", () => {
    expect(navShift(-30, 410, 1240)).toBe(46);
    expect(navShift(900, 1300, 1240)).toBe(-76);
  });
});

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const BILLING = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${DASHBOARD_DB}`;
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
type Box = { trigger: number; left: number; right: number; center: number; vw: number };

/** Hover the group trigger and measure its popover against the trigger and the viewport. */
async function measure(label: string): Promise<Box> {
  const id = label.toLowerCase();
  const sel = `[...document.querySelectorAll('.pub-links .law-nav-trigger')].find((t) => t.textContent.trim().startsWith(${JSON.stringify(label)}))`;
  const { x, y } = await b().evaluate<{ x: number; y: number }>(
    `(() => { const r = ${sel}.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`,
  );
  await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await b().until(`!!document.querySelector('#${id}-nav-popover')`);
  await wait(200);
  return b().evaluate<Box>(`(() => {
    const t = ${sel}.getBoundingClientRect();
    const p = document.querySelector('#${id}-nav-popover').getBoundingClientRect();
    return { trigger: t.left + t.width / 2, left: p.left, right: p.right, center: p.left + p.width / 2, vw: document.documentElement.clientWidth };
  })()`);
}

describe("the public nav popovers", () => {
  it("all center under their triggers at 1440 px", async () => {
    await b().open(`${base}/bills`, { width: 1440 });
    for (const label of ["Legislators", "Law", "Explore"]) {
      const box = await measure(label);
      expect(Math.abs(box.center - box.trigger), label).toBeLessThanOrEqual(1);
    }
  });

  it("stay inside the viewport at 1240 px, sliding no further than needed", async () => {
    await b().open(`${base}/bills`, { width: 1240 });
    for (const label of ["Legislators", "Law", "Explore"]) {
      const box = await measure(label);
      expect(box.left, label).toBeGreaterThanOrEqual(NAV_EDGE_PX - 1);
      expect(box.right, label).toBeLessThanOrEqual(box.vw - NAV_EDGE_PX + 1);
      // Either centered, or pressed against the edge it would otherwise cross.
      const centered = Math.abs(box.center - box.trigger) <= 1;
      const atEdge = Math.abs(box.left - NAV_EDGE_PX) <= 1 || Math.abs(box.right - (box.vw - NAV_EDGE_PX)) <= 1;
      expect(centered || atEdge, label).toBe(true);
    }
  });
});
