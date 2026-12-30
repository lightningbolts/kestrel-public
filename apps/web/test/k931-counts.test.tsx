// K-931: each folded dashboard list has one "show all" control, and every count it prints matches
// the rows on screen: folded or open, on a phone or a desktop. The real panels, in headless Chrome.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/w/acme/insights" }));

import { AlliesPanel } from "@/components/InsightAllies";
import { WeekPanel } from "@/components/InsightAttention";
import { VotesPanel } from "@/components/InsightVotes";
import type { Insights } from "@/lib/data/insights";
import { launch, type Browser } from "./k433-chrome";
import { runDir } from "./tmp-setup";

const web = join(__dirname, "..");
const css = [...readFileSync(join(web, "app/layout.tsx"), "utf8").matchAll(/^import "\.\/(.+\.css)";$/gm)]
  .map((m) => readFileSync(join(web, "app", m[1]!), "utf8"))
  .join("\n");

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

async function show(body: ReactNode, width: number) {
  const file = join(mkdtempSync(join(runDir(), "k931-")), "page.html");
  writeFileSync(file, `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style>${renderToStaticMarkup(body)}`);
  await browser.open(pathToFileURL(file).href, { width });
}

const meta = { sources: [], computedAt: null };
const ctx = { slug: "acme", client: null, j: null };
const view = (over: object) =>
  ({ legislatures: [{ abbr: "wa", name: "Washington" }], meta: { votes: meta, allies: meta, this_week: meta }, ...over }) as unknown as Insights;

/** Rows of the list's table on screen. */
const rows = (table: string) =>
  browser.evaluate<number>(`[...document.querySelectorAll('${table} tbody tr')].filter((r) => r.getClientRects().length > 0).length`);
/** The words on screen that offer more or count rows. */
const words = () =>
  browser.evaluate<string[]>(`[...document.querySelectorAll('.phone-rows .note, .phone-rows-more, [data-week-more]')]
    .filter((e) => e.getClientRects().length > 0 && /Show|organizations/.test(e.innerText))
    .map((e) => e.innerText.replace(/\\s+/g, ' ').trim())`);
const openAll = () => browser.evaluate("document.querySelector('.phone-rows').setAttribute('data-open', '')");

describe("recorded votes past the 25 listed", () => {
  const votes = Array.from({ length: 40 }, (_, i) => ({
    vote_id: `v${i}`, bill_id: "b1", identifier: "HB 1", title: "A bill", position: "support", abbr: "wa", chamber: "House",
    committee: null, voted_on: "2027-02-19", motion: "Final passage", result: "pass", ayes: 50, nays: 47, margin: 3,
    close: false, our_way: true, split_count: 0, splits: [],
  }));
  const panel = <VotesPanel view={view({ votes })} ctx={ctx} />;

  it("counts 3 while folded and 25 once open, with one button", async () => {
    await show(panel, 375);
    expect(await rows("[data-votes]")).toBe(3);
    expect(await words()).toEqual(["Showing 3 of 40 votes. 1 bill in all.", "Show 22 more votes"]);
    await openAll();
    expect(await rows("[data-votes]")).toBe(25);
    expect((await words())[0]).toBe("Showing 25 of 40 votes. 1 bill in all.");
  }, 60_000);

  it("counts 25 on a desktop", async () => {
    await show(panel, 1280);
    expect(await rows("[data-votes]")).toBe(25);
    expect(await words()).toEqual(["Showing 25 of 40 votes. 1 bill in all."]);
  }, 60_000);
});

describe("allies past the ones listed", () => {
  const allies = Array.from({ length: 80 }, (_, i) => ({ org_id: `o${i}`, name: `Org ${i}`, same_bill_ids: [], other_bill_ids: [], bills: [] }));
  const panel = <AlliesPanel view={view({ allies })} ctx={ctx} />;

  it("counts what is on screen", async () => {
    await show(panel, 1280);
    const listed = await rows("[data-allies]");
    expect(listed).toBeLessThan(80);
    expect(await words()).toEqual([`The ${listed} organizations with the most bills in common, of 80.`]);
    await show(panel, 375);
    expect(await rows("[data-allies]")).toBe(3);
    expect(await words()).toEqual(["The 3 organizations with the most bills in common, of 80.", `Show ${listed - 3} more organizations`]);
  }, 60_000);
});

describe("this week", () => {
  const hearings = (n: number) =>
    Array.from({ length: n }, (_, i) => ({
      kind: "hearing", bill_id: `b${i}`, identifier: `HB ${i}`, title: "A bill", position: null, abbr: "wa", committee: "Rules",
      day: "2027-02-19", at: "2027-02-19T18:00:00Z", tz: "America/Los_Angeles",
    }));
  const panel = (n: number, all: boolean) => <WeekPanel view={view({ thisWeek: hearings(n) })} ctx={ctx} all={all} allHref="?week=all" />;

  it("past 60 rows offers only the link to them all", async () => {
    await show(panel(90, false), 375);
    expect(await rows("[data-day]")).toBe(3);
    expect(await words()).toEqual(["Show all 90 rows"]);
    await show(panel(90, false), 1280);
    expect(await rows("[data-day]")).toBe(60);
    expect(await words()).toEqual(["Show all 90 rows"]);
  }, 60_000);

  it("shows every row to a reader who followed that link", async () => {
    await show(panel(90, true), 375);
    expect(await rows("[data-day]")).toBe(90);
    expect(await words()).toEqual(["Show fewer items"]);
  }, 60_000);

  it("keeps the button for a shorter week", async () => {
    await show(panel(10, false), 375);
    expect(await words()).toEqual(["Show all 10 items"]);
  }, 60_000);
});
