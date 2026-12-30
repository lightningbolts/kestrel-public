// K-931: the "Show all" button of a long list, driven by keyboard in headless Chrome with the real
// component hydrated by React (as k927-bill-fold does, with no bundler).
import { readFileSync, realpathSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import ts from "typescript";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { PhoneRows } from "@/components/PhoneRows";
import { later } from "@/lib/phoneRows";
import { launch, type Browser } from "./k433-chrome";

const web = join(__dirname, "..");
const read = (path: string) => readFileSync(join(web, path), "utf8");
const css = [...read("app/layout.tsx").matchAll(/^import "\.\/(.+\.css)";$/gm)].map((m) => read(`app/${m[1]}`)).join("\n");

const require_ = createRequire(import.meta.url);
const reactDir = dirname(realpathSync(require_.resolve("react/package.json")));
const domDir = dirname(realpathSync(require_.resolve("react-dom/package.json")));
const schedulerDir = dirname(realpathSync(createRequire(join(domDir, "package.json")).resolve("scheduler/package.json")));

const compile = (path: string) =>
  ts.transpileModule(read(path), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;

/** 25 rows; `links` gives each a link, as a list of bills has. Runs here and, as text, in the page. */
function rows(h: typeof createElement, Rows: typeof PhoneRows, mark: typeof later, links: boolean) {
  const body = Array.from({ length: 25 }, (_, i) =>
    h(
      "tr",
      { key: i, id: "row-" + (i + 1), ...mark(i) },
      h("td", null, links ? h("a", { href: "/vote/" + (i + 1) }, "Vote " + (i + 1)) : "Vote " + (i + 1)),
    ),
  );
  return h(Rows, { total: 25, noun: "votes", children: h("table", { className: "t" }, h("tbody", null, body)) });
}

function script(links: boolean): string {
  const mods: [string, string][] = [
    ["scheduler", readFileSync(join(schedulerDir, "cjs/scheduler.production.js"), "utf8")],
    ["react", readFileSync(join(reactDir, "cjs/react.production.js"), "utf8")],
    ["react/jsx-runtime", readFileSync(join(reactDir, "cjs/react-jsx-runtime.production.js"), "utf8")],
    ["react-dom", readFileSync(join(domDir, "cjs/react-dom.production.js"), "utf8")],
    ["react-dom/client", readFileSync(join(domDir, "cjs/react-dom-client.production.js"), "utf8")],
    // ShowAllLink's import; its real navigation is k931-week-focus's.
    ["next/link", "exports.default=function(){return null}"],
    ["@/lib/format", "exports.formatCount=String"],
    ["@/lib/phoneRows", compile("lib/phoneRows.ts")],
    ["rows", compile("components/PhoneRows.tsx")],
  ];
  return [
    "var process={env:{NODE_ENV:'production'}};var __d={},__m={};",
    "function require(n){if(__m[n])return __m[n].exports;var m={exports:{}};__m[n]=m;__d[n](m,m.exports,require);return m.exports}",
    ...mods.map(([n, code]) => `__d[${JSON.stringify(n)}]=function(module,exports,require){${code}\n};`),
    `var h=require("react").createElement,Rows=require("rows").PhoneRows,later=require("@/lib/phoneRows").later;
     var rows=${rows.toString()};
     require("react-dom/client").hydrateRoot(document.getElementById("root"),rows(h,Rows,later,${links}));
     setTimeout(function(){document.body.dataset.ready="1"},100);`,
  ].join("\n");
}

let server: Server;
let browser: Browser;
let base = "";

beforeAll(async () => {
  server = createServer((req, res) => {
    if (req.url!.endsWith(".js")) {
      res.writeHead(200, { "content-type": "text/javascript" });
      return res.end(script(req.url !== "/plain.js"));
    }
    const links = !req.url!.startsWith("/plain");
    res.writeHead(200, { "content-type": "text/html" });
    res.end(
      `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style><div id="root">${renderToString(rows(createElement, PhoneRows, later, links))}</div><script src="${links ? "/app.js" : "/plain.js"}"></script>`,
    );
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

async function open(path: string) {
  await browser.open(`${base}${path}`, { width: 375 });
  await browser.until(`document.body.dataset.ready === "1"`);
}

const shown = () => browser.evaluate<number>("[...document.querySelectorAll('tbody tr')].filter((r) => r.getClientRects().length > 0).length");
const focused = () => browser.evaluate<string>("document.activeElement.tagName + ' ' + document.activeElement.textContent");
/** Whether the element lies inside the window. */
const inView = (expression: string) =>
  browser.evaluate<boolean>(`(() => { const r = (${expression}).getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight })()`);
const button = "document.querySelector('.phone-rows-more')";
async function enter() {
  const key = { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 };
  await browser.send("Input.dispatchKeyEvent", { type: "keyDown", text: "\r", ...key });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", ...key });
  await new Promise((r) => setTimeout(r, 200));
}

describe("the Show all button at 375 px", () => {
  it("opens from the keyboard onto the first new row, and closes with the button in view", async () => {
    await open("/");
    expect(await shown()).toBe(10);
    expect(await browser.evaluate<boolean>(`document.getElementById(${button}.getAttribute('aria-controls')).contains(document.querySelector('tbody'))`)).toBe(true);

    await browser.evaluate(`${button}.focus()`);
    await enter();
    expect(await shown()).toBe(25);
    expect(await browser.evaluate<string>(`${button}.getAttribute('aria-expanded')`)).toBe("true");
    expect(await focused()).toBe("A Vote 11");
    expect(await inView("document.activeElement")).toBe(true);

    await browser.evaluate(`${button}.focus()`);
    await enter();
    expect(await shown()).toBe(10);
    expect(await focused()).toBe("BUTTON Show all 25 votes");
    expect(await inView(button)).toBe(true);
  }, 60_000);

  it("focuses the row itself when it has no link", async () => {
    await open("/plain");
    await browser.evaluate(`${button}.focus()`);
    await enter();
    expect(await focused()).toBe("TR Vote 11");
    expect(await browser.evaluate<number>("document.activeElement.tabIndex")).toBe(-1);
  }, 60_000);

  it("opens for an address that names a hidden row, on load", async () => {
    await open("/?a=1#row-20");
    await browser.until("document.querySelectorAll('tbody tr')[24].getClientRects().length > 0");
    expect(await inView("document.getElementById('row-20')")).toBe(true);
  }, 60_000);

  it("opens when the address changes to a hidden row", async () => {
    await open("/?a=2");
    expect(await shown()).toBe(10);
    await browser.evaluate("location.hash = 'row-22'");
    await browser.until("document.getElementById('row-22').getClientRects().length > 0");
    expect(await shown()).toBe(25);
    expect(await inView("document.getElementById('row-22')")).toBe(true);
  }, 60_000);

  it("stays closed for an address that names a row already shown", async () => {
    await open("/?a=3#row-2");
    expect(await shown()).toBe(10);
  }, 60_000);
});
