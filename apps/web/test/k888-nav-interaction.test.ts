// K-888 review: real interaction tests for the grouped public navigation, read from a real
// browser (the K-433 harness). Above 1240 px the three popovers share one open group, Escape closes
// without reopening, and the phone Menu moves focus into its panel on open and back to its button
// on close. The production build is shared with the other browser tests (k433-next.ts).
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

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

/** The group trigger with `label` as its text, found among the three `.law-nav-trigger`s. */
const trigger = (label: string) =>
  `[...document.querySelectorAll('.pub-links .law-nav-trigger')].find((t) => t.textContent.trim().startsWith(${JSON.stringify(label)}))`;

/** Move the pointer to the centre of the trigger for `label`, as a mouse entering it. */
async function hover(label: string): Promise<void> {
  const { x, y } = await b().evaluate<{ x: number; y: number }>(`(() => {
    const el = ${trigger(label)};
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  })()`);
  await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await wait(120);
}

const popoverOpen = (id: string) => b().evaluate<boolean>(`!!document.querySelector('#${id}-nav-popover')`);

describe("the grouped popovers at 1440 px", () => {
  it("opens one group at a time as the pointer moves between them", async () => {
    await b().open(`${base}/bills`, { width: 1440 });
    await hover("Legislators");
    expect(await popoverOpen("legislators")).toBe(true);
    expect(await popoverOpen("law")).toBe(false);
    expect(await popoverOpen("explore")).toBe(false);
    // Move straight to Law: Law opens and Legislators closes, so exactly one is open.
    await hover("Law");
    expect(await popoverOpen("law")).toBe(true);
    expect(await popoverOpen("legislators")).toBe(false);
    expect(await popoverOpen("explore")).toBe(false);
  });

  it("closes on Escape and does not reopen when focus returns to the trigger", async () => {
    await b().open(`${base}/bills`, { width: 1440 });
    await hover("Explore");
    await b().until(`!!document.querySelector('#explore-nav-popover')`);
    // A keyboard reader Tabbed into the popover: focus sits on a card.
    await b().evaluate(`document.querySelector('#explore-nav-popover .law-nav-card').focus()`);
    await b().key("Escape");
    // The popover is closed and stays closed: restoring focus to the trigger must not reopen it.
    expect(await popoverOpen("explore")).toBe(false);
    await wait(150);
    expect(await popoverOpen("explore")).toBe(false);
    expect(await b().evaluate<string>(`(document.activeElement?.textContent ?? '').trim()`)).toBe("Explore");
  });
});

describe("the phone Menu focus", () => {
  it("moves focus into the panel on open and back to the Menu button on close", async () => {
    await b().open(`${base}/bills`, { width: 375 });
    await b().evaluate(`document.querySelector('.pub-menu > summary').click()`);
    await b().until(`document.querySelector('.pub-menu').open && document.activeElement?.closest('#pub-menu-panel')`);
    expect(await b().evaluate<boolean>(`!!document.activeElement?.closest('#pub-menu-panel')`)).toBe(true);
    await b().key("Escape");
    expect(await b().evaluate<string>(`document.activeElement?.className ?? ''`)).toContain("pub-menu-btn");
    expect(await b().evaluate<boolean>(`document.querySelector('.pub-menu').open`)).toBe(false);
  });
});
