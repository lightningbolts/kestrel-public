// K-927: on phones the bill, hearing, and floor vote filters start closed, and no frame shows them
// open before the script runs. The real hook is hydrated by React in headless Chrome (k433-chrome.ts).
import { readFileSync, realpathSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup, renderToString } from "react-dom/server";
import ts from "typescript";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }) }));

import { BillFilterPanel } from "@/components/BillFilters";
import { FloorVoteFilterPanel } from "@/components/FloorVoteFilters";
import { HearingFilterPanel } from "@/components/HearingFilters";
import { PageSkeleton } from "@/components/PageSkeleton";
import { useFoldOnPhone } from "@/components/useFoldOnPhone";
import { NO_FILTERS } from "@/lib/bill-filters";
import { NO_HEARING_FILTERS } from "@/lib/hearing-filters";
import { NO_FLOOR_VOTE_FILTERS } from "@/lib/vote-filters";
import { launch, type Browser } from "./k433-chrome";

const read = (path: string) => readFileSync(join(__dirname, "..", path), "utf8");

const require_ = createRequire(import.meta.url);
const reactDir = dirname(realpathSync(require_.resolve("react/package.json")));
const domDir = dirname(realpathSync(require_.resolve("react-dom/package.json")));
const schedulerDir = dirname(realpathSync(createRequire(join(domDir, "package.json")).resolve("scheduler/package.json")));

/** React's CommonJS builds and the real hook behind a tiny require, as k673 does, with no bundler. */
function script(): string {
  const hook = ts.transpileModule(read("components/useFoldOnPhone.ts"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mods: [string, string][] = [
    ["scheduler", readFileSync(join(schedulerDir, "cjs/scheduler.production.js"), "utf8")],
    ["react", readFileSync(join(reactDir, "cjs/react.production.js"), "utf8")],
    ["react-dom", readFileSync(join(domDir, "cjs/react-dom.production.js"), "utf8")],
    ["react-dom/client", readFileSync(join(domDir, "cjs/react-dom-client.production.js"), "utf8")],
    ["hook", hook],
  ];
  return [
    "var process={env:{NODE_ENV:'production'}};var __d={},__m={};",
    "function require(n){if(__m[n])return __m[n].exports;var m={exports:{}};__m[n]=m;__d[n](m,m.exports,require);return m.exports}",
    ...mods.map(([n, code]) => `__d[${JSON.stringify(n)}]=function(module,exports,require){${code}\n};`),
    `var h=require("react").createElement,useFold=require("hook").useFoldOnPhone;
     function Fold(){return h("details",Object.assign({className:"bill-fold"},useFold()),h("summary",null,"Filters"),h("div",{className:"filter-fields"},"fields"))}
     require("react-dom/client").hydrateRoot(document.getElementById("root"),h(Fold));`,
  ].join("\n");
}

function Fold() {
  return (
    <details className="bill-fold" {...useFoldOnPhone()}>
      <summary>Filters</summary>
      <div className="filter-fields">fields</div>
    </details>
  );
}

let server: Server;
let browser: Browser;
let base = "";

beforeAll(async () => {
  const js = script();
  server = createServer((req, res) => {
    if (req.url === "/app.js") {
      res.writeHead(200, { "content-type": "text/javascript" });
      return res.end(js);
    }
    res.writeHead(200, { "content-type": "text/html" });
    // /before is the page as it stands until the script arrives.
    res.end(`<!doctype html><meta name="viewport" content="width=device-width"><style>${read("app/styles/bills.css")}</style><div id="root">${renderToString(createElement(Fold))}</div>${
      req.url === "/before" ? "" : '<script src="/app.js"></script>'
    }`);
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const addr = server.address();
  base = `http://127.0.0.1:${typeof addr === "object" && addr ? addr.port : 0}`;
  browser = await launch();
}, 30_000);

afterAll(() => {
  browser?.close();
  server?.close();
});

const open = () => browser.evaluate<boolean>(`document.querySelector("details").open`);
const fieldsShown = () => browser.evaluate<boolean>(`document.querySelector(".filter-fields").getClientRects().length > 0`);
const hydrated = `document.querySelector("details").dataset.foldOnPhone === "set"`;

describe("the list filters on a phone (K-927)", () => {
  it("start closed at phone width and open on a desktop", async () => {
    await browser.open(`${base}/page`, { width: 375 });
    await browser.until(hydrated);
    expect(await open()).toBe(false);
    await browser.open(`${base}/page`, { width: 900 });
    await browser.until(hydrated);
    expect(await open()).toBe(false);
    await browser.open(`${base}/page`, { width: 901 });
    await browser.until(hydrated);
    expect(await open()).toBe(true);
    await browser.open(`${base}/page`, { width: 1280 });
    await browser.until(hydrated);
    expect(await open()).toBe(true);
    expect(await fieldsShown()).toBe(true);
  }, 60_000);

  it("show no fields on a phone before the script has run", async () => {
    await browser.open(`${base}/before`, { width: 375 });
    expect(await fieldsShown()).toBe(false);
    await browser.open(`${base}/before`, { width: 900 });
    expect(await fieldsShown()).toBe(false);
    await browser.open(`${base}/before`, { width: 901 });
    expect(await fieldsShown()).toBe(true);
    await browser.open(`${base}/before`, { width: 1280 });
    expect(await fieldsShown()).toBe(true);
  }, 60_000);

  it("hide the fields only where a script will open them again", () => {
    const css = readFileSync(join(__dirname, "..", "app/styles/bills.css"), "utf8");
    expect(css).toMatch(/@media \(max-width: 900px\) and \(scripting: enabled\) \{\s*\.bill-fold\[data-fold-on-phone=""\]/);
  });

  it("are marked to fold on all three lists, open in the markup so they work without scripts", () => {
    const common = { errors: [], typed: { from: "", to: "" }, sentence: "Rows.", clearHref: null, state: undefined };
    const panels = [
      <BillFilterPanel
        key="bills"
        {...common}
        filters={NO_FILTERS}
        menus={{ legislatures: [], chambers: [], sessions: [], billTypes: [], subjects: [], sponsors: [] }}
      >
        <p>list</p>
      </BillFilterPanel>,
      <HearingFilterPanel key="hearings" {...common} filters={NO_HEARING_FILTERS} menus={{ chambers: [], committees: [] }}>
        <p>list</p>
      </HearingFilterPanel>,
      <FloorVoteFilterPanel key="votes" {...common} filters={NO_FLOOR_VOTE_FILTERS} legislatures={[]} currentState="" chambers={[]}>
        <p>list</p>
      </FloorVoteFilterPanel>,
    ];
    for (const panel of panels) {
      expect(renderToStaticMarkup(panel)).toMatch(/<details class="bill-fold[^"]*" open="" data-fold-on-phone="">/);
    }
  });

  it("keeps the loading frame folded the same way, so the list does not jump", () => {
    for (const shape of ["bills", "hearings", "floor-votes"] as const) {
      expect(renderToStaticMarkup(<PageSkeleton shape={shape} />)).toContain('<div class="bill-fold" data-fold-on-phone="">');
    }
  });
});
