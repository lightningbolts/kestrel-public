// K-1041 (decision 0911): a checkbox lines up with the first line of its words wherever the shared
// `label.check` row is used. "Committee sign-ins Arizona and Texas" wrapped at 1440 and 320 px and
// its box then sat between the two lines. Read in headless Chrome with the site's own stylesheet:
// the box's center against the first line's, one-line rows as tall as they were, and a tick that
// moves nothing.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";

vi.mock("@/lib/actions/alerts", () => ({ saveBillAlertAction: async () => ({ ok: true, message: "" }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/w/olive-energy/settings/alerts",
  useSearchParams: () => new URLSearchParams(),
}));

import { BillAlertSection } from "@/app/w/[ws]/settings/alerts/SectionAlerts";
import { BillAlertForm } from "@/components/BillAlertForm";
import { CheckField } from "@/components/Form";
import { OnDeviceView } from "@/components/ai/account/OnDeviceSettings";
import { BILL_EVENT_TYPES } from "@/lib/billAlertKinds";

const LONG = "the Northwest Association of Independent Community Pharmacies and Rural Hospital Districts watch list";
const events = BILL_EVENT_TYPES.map((e) => ({ value: e.value, label: e.label, help: e.note }));
const billForm = <BillAlertForm slug="w" kind="bill" id="1" name="HB 1000" setting={{ on: true, types: [], channels: [] } as never} freePlan />;

/** Every place the row is drawn, in the wrappers its pages use. */
const PLACES: Record<string, React.ReactElement> = {
  "the bill page's alert": <details className="bill-alert" open id="alert"><summary>Your alert</summary>{billForm}</details>,
  "the alert settings": (
    <div className="box alert-rows">
      <div className="follow-alert-row">{billForm}</div>
    </div>
  ),
  "the section's one form": (
    <BillAlertSection
      rows={[{ id: "l1", heading: "List", name: LONG, setting: { on: true, types: [], channels: [] } as never }]}
      freePlan
      save={async () => ({ ok: true, message: "" })}
    />
  ),
  "a form's own field": <div className="field"><CheckField name="x" help="A line of help under the words.">Also search the full text of {LONG}</CheckField></div>,
  "a grid of choices": <div className="topic-fields"><div className="check-list">{events.map((e) => <label key={e.value} className="check"><input type="checkbox" /> {e.label}{e.help ? <span className="note"> {e.help}</span> : null}</label>)}</div></div>,
  "a confirm line": <span className="confirm"><label className="check confirm-line"><input type="checkbox" /> Yes, remove {LONG}</label></span>,
  "the on-device switch": <OnDeviceView state="available" on={false} progress={null} />,
  "the assistant's card": <div className="ask-card-item"><label className="check ask-card-check"><input type="checkbox" /><span>Track {LONG}</span></label></div>,
};

const css = [siteCss(), readFileSync(join(__dirname, "../app/account/ai/ai.css"), "utf8")].join("\n");
let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

type Row = { words: string; off: number; lines: number; height: number; line: number; min: number; pad: number };
/** Each checkbox row: how far the box's center is from its first line's, and the row's height. */
const MEASURE = `[...document.querySelectorAll("label.check")].map((label) => {
  const box = label.querySelector("input").getBoundingClientRect();
  const walk = document.createTreeWalker(label, NodeFilter.SHOW_TEXT, (n) => n.textContent.trim() ? 1 : 2);
  const text = walk.nextNode(), range = document.createRange();
  range.setStart(text, text.textContent.search(/\\S/)); range.setEnd(text, text.textContent.length);
  const rects = [...range.getClientRects()].filter((r) => r.width > 0);
  const all = document.createRange(); all.selectNodeContents(label);
  const tops = new Set([...all.getClientRects()].filter((r) => r.width > 0 && r.height < 40).map((r) => Math.round(r.bottom / 8)));
  const style = getComputedStyle(label), parent = getComputedStyle(text.parentElement);
  return { words: label.textContent.trim().slice(0, 40), off: (box.top + box.bottom) / 2 - (rects[0].top + rects[0].bottom) / 2,
    lines: Math.max(rects.length, label.querySelector(".check-help, .check-copy .note") ? 2 : 1, tops.size > 2 ? 2 : 1), height: label.getBoundingClientRect().height,
    line: parseFloat(parent.lineHeight) || 0, min: parseFloat(style.minHeight) || 0, pad: parseFloat(style.paddingTop) + parseFloat(style.paddingBottom) };
})`;

async function show(el: React.ReactElement, width: number): Promise<void> {
  const file = join(mkdtempSync(join(runDir(), "k1041-")), "page.html");
  writeFileSync(
    file,
    `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body><main class="page">${renderToStaticMarkup(el)}</main></body></html>`,
  );
  await browser.open(pathToFileURL(file).href, { width, reduceMotion: true });
}

describe("a checkbox row", () => {
  it.each(Object.keys(PLACES).flatMap((place) => [320, 768, 1440].map((width) => [place, width] as const)))(
    "lines its box up with the first line of its words: %s at %i px",
    async (place, width) => {
      await show(PLACES[place]!, width);
      const rows = await browser.evaluate<Row[]>(MEASURE);
      expect(rows.length).toBeGreaterThan(0);
      if (process.env.K1041_PRINT) console.log(place, width, JSON.stringify(rows));
      for (const r of rows) expect(Math.abs(r.off), `${r.words}: ${r.off}`).toBeLessThanOrEqual(1);
    },
  );

  it("wraps the sign-ins choice at 320 px, so the test above sees a second line", async () => {
    await show(<div style={{ width: 190 }}>{PLACES["the bill page's alert"]}</div>, 320);
    const row = (await browser.evaluate<Row[]>(MEASURE)).find((r) => r.words.startsWith("Committee sign-ins"))!;
    expect(row.height).toBeGreaterThan(row.line * 1.8);
    expect(Math.abs(row.off)).toBeLessThanOrEqual(1);
    // The rule as it was, centered on both lines, is what these tests catch.
    await browser.evaluate(`(() => { const old = document.createElement("style"); old.textContent = "label.check { align-items: center !important; } label.check > input { align-self: center !important; margin: 3px 3px 3px 4px !important; }"; document.head.append(old); return true; })()`);
    const was = (await browser.evaluate<Row[]>(MEASURE)).find((r) => r.words.startsWith("Committee sign-ins"))!;
    expect(was.off).toBeGreaterThan(5);
  });

  it.each([320, 1440])("keeps a one-line row as tall as it was, and centered in a touch row, at %i px", async (width) => {
    await show(PLACES["the alert settings"]!, width);
    // The rule as it was, on a copy of each row beside it: a row of one line has its height.
    const pairs = await browser.evaluate<{ words: string; now: number; was: number }[]>(`(() => {
      const rows = [...document.querySelectorAll("label.check:not(.check-stack)")];
      const read = () => rows.map((r) => r.getBoundingClientRect().height);
      const now = read();
      const old = document.createElement("style");
      old.textContent = "label.check { display: flex !important; align-items: center !important; } label.check input { margin: 3px 3px 3px 4px !important; }";
      document.head.append(old);
      const was = read(); old.remove();
      return rows.map((r, i) => ({ words: r.textContent.trim().slice(0, 40), now: now[i], was: was[i] }));
    })()`);
    if (process.env.K1041_PRINT) console.log(width, JSON.stringify(pairs));
    const single = pairs.filter((p) => p.was <= (width <= 900 ? 44 : 30));
    expect(single.length).toBeGreaterThan(3);
    for (const p of single) expect(p.now, p.words).toBeCloseTo(p.was, 0);
  });

  it.each([320, 1440])("moves nothing when it is ticked at %i px", async (width) => {
    for (const place of ["the alert settings", "a legislator's page", "the bill page's alert"]) {
      await show(PLACES[place]!, width);
      const [before, after] = await browser.evaluate<[number[], number[]]>(`(() => {
        const read = () => [...document.querySelectorAll("label.check, label.check *, button")].flatMap((e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; });
        const a = read();
        for (const i of document.querySelectorAll("label.check input:not(:disabled)")) i.click();
        return [a, read()];
      })()`);
      expect(after, place).toEqual(before);
    }
  });
});
