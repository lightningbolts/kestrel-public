// K-931: the remaining page clean-ups. Layout is measured in headless Chrome (k433-chrome.ts) with
// the site's own stylesheets; markup is read from the components themselves.
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/bills", useSearchParams: () => new URLSearchParams() }));

import { ActivityFeed } from "@/components/ActivityFeed";
import { PhoneRows } from "@/components/PhoneRows";
import { later } from "@/lib/phoneRows";
import { Segmented } from "@/components/Segmented";
import type { Activity } from "@/lib/data/activity";
import { condenseActivity } from "@/lib/eventText";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";

const web = join(__dirname, "..");
// The root layout's stylesheets, then the workspace layout's (K-940: workspace.css left the root layout).
const css = siteCss();

let browser: Browser;
beforeAll(async () => {
  browser = await launch();
}, 30_000);
afterAll(() => browser?.close());

async function show(body: ReactNode, width: number) {
  const file = join(mkdtempSync(join(runDir(), "k931-")), "page.html");
  writeFileSync(
    file,
    `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style>${renderToStaticMarkup(<main style={{ padding: "0 16px" }}>{body}</main>)}`,
  );
  await browser.open(pathToFileURL(file).href, { width });
}

/** How many text lines each element under `selector` takes. */
const lines = (selector: string) =>
  browser.evaluate<number[]>(`[...document.querySelectorAll(${JSON.stringify(selector)})].map((e) => {
    const range = document.createRange();
    range.selectNodeContents(e);
    return new Set([...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top))).size;
  })`);

describe("the phone Bills filters", () => {
  it.each([320, 375, 768])("keep House / Assembly on one line at %i px", async (width) => {
    await show(
      <details className="bill-fold" open>
        <summary>Filters</summary>
        <div className="filter-fields">
          <div className="field">
            <span className="label">Chamber</span>
            <Segmented
              label="Chamber"
              current=""
              options={[
                { value: "", label: "Both chambers", href: "/bills" },
                { value: "lower", label: "House / Assembly", href: "/bills?chamber=lower" },
                { value: "upper", label: "Senate", href: "/bills?chamber=upper" },
              ]}
            />
          </div>
        </div>
      </details>,
      width,
    );
    expect(await lines(".seg > a")).toEqual([1, 1, 1]);
    expect(await browser.evaluate<number>("document.documentElement.scrollWidth")).toBeLessThanOrEqual(width);
  }, 60_000);
});

const event = (n: number, clientName: string | null): Activity =>
  ({
    eventId: String(n),
    type: "action.new",
    payload: { description: `Action ${n}` },
    detectedAt: "2026-12-20T18:00:00Z",
    occurredOn: "2026-12-20",
    voteId: null,
    billId: String(n),
    identifier: `HB ${n}`,
    title: "Concerning tenant protections",
    position: null,
    clientId: null,
    clientName,
    abbr: "wa",
    alerted: false,
  }) as never;

describe("the Activity table's Client column", () => {
  const feed = (events: Activity[]) =>
    renderToStaticMarkup(<ActivityFeed events={events} slug="acme" paged={false} news={new Map()} />);

  it("is left out when no shown row has a client", () => {
    const html = feed([event(1, null), event(2, null)]);
    expect(html).not.toContain("col-client");
    expect(html).not.toContain(">Client<");
    expect(html).toContain('colSpan="4"');
  });

  it("shows when one row has a client", () => {
    const html = feed([event(1, null), event(2, "Acme Nurses")]);
    expect(html).toContain('<th scope="col" class="col-client">Client</th>');
    expect(html).toContain('<td class="col-client">Acme Nurses</td>');
    expect(html).toContain('colSpan="5"');
  });
});

describe("an action from an unofficial feed", () => {
  it("shows the action without the note, and the source on its own line", () => {
    const hint = {
      ...event(1, null),
      type: "action.added",
      payload: { description: "Passed Senate.", official: false, source_label: "Senate floor activity file" },
    };
    const html = renderToStaticMarkup(<ActivityFeed events={[hint]} slug="acme" paged={false} news={new Map()} />);
    expect(html).not.toContain("(from the");
    expect(html).toContain('<div class="note">Source: Senate floor activity file; not yet the official record</div>');
  });
});

describe("a long list on a phone", () => {
  const list = (
    <PhoneRows total={25} noun="votes">
      <table className="t stack">
        <tbody>
          {Array.from({ length: 25 }, (_, i) => (
            <tr key={i} {...later(i)}>
              <td data-label="">Vote {i + 1}</td>
              <td data-label="Aye">{i}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </PhoneRows>
  );
  const shown = () =>
    browser.evaluate<number>("[...document.querySelectorAll('tbody tr')].filter((r) => r.getBoundingClientRect().height > 0).length");
  const button = () =>
    browser.evaluate<string>("(() => { const b = document.querySelector('.phone-rows-more'); return b && b.getBoundingClientRect().height > 0 ? b.textContent : ''; })()");

  it("shows the first 10 rows and offers the rest at 375 px", async () => {
    await show(list, 375);
    expect(await shown()).toBe(10);
    expect(await button()).toBe("Show all 25 votes");
    // What the button does once the page is live (the static page here has no script of its own).
    await browser.evaluate("document.querySelector('.phone-rows').setAttribute('data-open', '')");
    expect(await shown()).toBe(25);
  }, 60_000);

  it("folds the same way at 768 px", async () => {
    await show(list, 768);
    expect(await shown()).toBe(10);
  }, 60_000);

  it("shows every row and no button on a desktop", async () => {
    await show(list, 1280);
    expect(await shown()).toBe(25);
    expect(await button()).toBe("");
  }, 60_000);

  it("folds only where the button can work: a narrow screen with scripts on", () => {
    const controls = readFileSync(join(web, "app/styles/controls.css"), "utf8");
    const at = controls.indexOf("@media screen and (max-width: 900px) and (scripting: enabled)");
    expect(at).toBeGreaterThan(-1);
    expect(controls.indexOf("[data-later]")).toBeGreaterThan(at);
  });

  it("offers nothing when every row already shows", () => {
    expect(renderToStaticMarkup(<PhoneRows total={10} noun="votes">x</PhoneRows>)).not.toContain("<button");
  });
});

describe("one action reported by two feeds", () => {
  const report = (n: number, source_label: string) => ({
    ...event(n, null),
    billId: "1",
    type: "action.added",
    dedupeKey: "k",
    payload: { description: "Passed Senate.", official: false, source_label },
  });

  it("keeps one row per source, so each is named", () => {
    expect(condenseActivity([report(1, "Press Gallery"), report(2, "Senate floor activity file")]).map((r) => r.count)).toEqual([1, 1]);
  });

  it("still merges a repeat from the same source", () => {
    expect(condenseActivity([report(1, "Press Gallery"), report(2, "Press Gallery")]).map((r) => r.count)).toEqual([2]);
  });
});

describe("alert history", () => {
  const table = (
    <div className="ws-area">
      <div className="box scroll-x">
        <table className="t ah-table">
          <tbody>
            <tr>
              <td className="col-bill">HB 1000</td>
              <td className="ah-what">Passed the House</td>
              <td className="ah-when">
                <time>Dec 20, 2026, 11:30 PM PST</time>
                <div className="note">Action Dec 20, 2026</div>
              </td>
              <td className="ah-channels">Email sent</td>
              <td className="ah-rules">Bill: HB 1000</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );

  it.each([320, 375, 768])("keeps each date on one line at %i px", async (width) => {
    await show(table, width);
    expect(await lines(".ah-when time, .ah-when .note")).toEqual([1, 1]);
    expect(await browser.evaluate<number>("document.documentElement.scrollWidth")).toBeLessThanOrEqual(width);
  }, 60_000);

  it("filters by alert setting from the menu only, not from every row", () => {
    const source = readFileSync(join(web, "app/w/[ws]/alerts/page.tsx"), "utf8");
    expect(source).not.toContain("Only these");
    expect(source).toContain('label="Alert setting"');
  });
});
