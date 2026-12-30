// K-673 (decision 0672): a view switch clicked before the page hydrates never reloads or scrolls,
// on a real page in headless Chrome (k433-chrome.ts) hydrated by the real React 19.
//
// The page is built like a Next.js page: its shell hydrates first and its content sits in a
// Suspense boundary whose code arrives later (a big page plus the map's bundle), so the root
// layout's effect runs while the content is still the server's plain HTML. The test server holds
// back the app script and the content's chunk until the test lets them through, as a slow network
// would, clicks with the real mouse at each stage, and checks that the server never served the page
// a second time (no document load), the window never moved, and the click reached the router.
// K-675 (decision 0673): a second page load has next/link take the replayed click without
// navigating, as it did in production while Next's router was starting; the guard must push.
// K-676 (decision 0674): a third has next/link take the replay and fetch the page's RSC payload, but
// the navigation is discarded and never commits (Next's action queue, seen in production); the
// guard must push again once the response has sat there, and never reload.
// The page carries the <head> scripts exactly as the root layout sends them.
import { createServer, type Server } from "node:http";
import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { KEEP_SCROLL_SCRIPT } from "@/lib/keepScroll";
import { TOGGLE_GUARD_SCRIPT, TOGGLE_HOLD_MS } from "@/lib/toggleGuard";
import { launch, type Browser } from "./k433-chrome";

const require_ = createRequire(import.meta.url);
const reactDir = dirname(realpathSync(require_.resolve("react/package.json")));
const domDir = dirname(realpathSync(require_.resolve("react-dom/package.json")));
const schedulerDir = dirname(realpathSync(createRequire(join(domDir, "package.json")).resolve("scheduler/package.json")));

/** React's CommonJS builds behind a tiny require, so the browser runs them without a bundler. */
function reactBundle(): string {
  const mods: [string, string][] = [
    ["scheduler", join(schedulerDir, "cjs/scheduler.production.js")],
    ["react", join(reactDir, "cjs/react.production.js")],
    ["react-dom", join(domDir, "cjs/react-dom.production.js")],
    ["react-dom/client", join(domDir, "cjs/react-dom-client.production.js")],
  ];
  return [
    "var process={env:{NODE_ENV:'production'}};var __d={},__m={};",
    "function require(n){if(__m[n])return __m[n].exports;var m={exports:{}};__m[n]=m;__d[n](m,m.exports,require);return m.exports}",
    ...mods.map(([n, f]) => `__d[${JSON.stringify(n)}]=function(module,exports,require){${readFileSync(f, "utf8")}\n};`),
  ].join("\n");
}

/**
 * The page's components, written against the React passed in, so the server renders and the
 * browser hydrates the same code (the browser gets this function's source). `content` is the
 * component inside the Suspense boundary: the real one on the server, a lazy one in the browser.
 */
function makeApp(React: typeof import("react"), content: unknown) {
  const h = React.createElement;
  const w = (typeof window === "undefined" ? {} : window) as unknown as {
    __routed: string[];
    __kToggle?: { hydrated: (push?: (href: string) => void) => void };
    /** How many clicks next/link takes without navigating (the router still starting, K-675). */
    __swallow?: number;
    /** How many clicks next/link takes, fetching the RSC payload, without committing (K-676). */
    __drop?: number;
    /** Whether the router's push moves the window to the top after it navigates (K-675). */
    __jump?: boolean;
  };
  const go = (href: string) => {
    w.__routed.push(href);
    history.pushState(null, "", href);
  };
  // A Segmented or PagerLink once hydrated: a plain click goes to the router, which keeps the place.
  function Seg({ id, cls, items }: { id: string; cls: string; items: string[] }) {
    return h(
      "nav",
      { className: cls, id },
      items.map((v) =>
        h(
          "a",
          {
            key: v,
            id: `${id}-${v}`,
            href: `/page?${id}=${v}`,
            // As Segmented marks its links; the pager here relies on nav.pager alone.
            "data-toggle": cls === "seg" ? "" : undefined,
            onClick: (e: MouseEvent) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
              e.preventDefault();
              if (w.__drop) {
                w.__drop--;
                w.__routed.push(`dropped:/page?${id}=${v}`);
                void fetch(`/page?${id}=${v}&_rsc=k676`, { headers: { RSC: "1" } });
                return;
              }
              if (w.__swallow) {
                w.__swallow--;
                w.__routed.push(`swallowed:/page?${id}=${v}`);
                return;
              }
              go(`/page?${id}=${v}`);
            },
            style: { display: "inline-block", padding: "8px 16px" },
          },
          v,
        ),
      ),
    );
  }
  function Content() {
    return h(
      "div",
      null,
      h("div", { style: { height: 3000 } }, "content"),
      h(Seg, { id: "inner", cls: "seg", items: ["all", "support", "oppose"] }),
      h(Seg, { id: "pages", cls: "pager", items: ["1", "2"] }),
      h("div", { style: { height: 3000 } }),
    );
  }
  // ToggleGuard: the root layout's last child.
  function Guard() {
    React.useEffect(() => {
      // The router's push, marked so the test can tell it from a component's own handler.
      w.__kToggle?.hydrated((href) => {
        w.__routed.push(`push:${href}`);
        history.pushState(null, "", href);
        if (w.__jump) window.scrollTo(0, 0);
      });
    }, []);
    return null;
  }
  function App() {
    return h(
      "div",
      null,
      h(Seg, { id: "shell", cls: "seg", items: ["a", "b"] }),
      h(React.Suspense, { fallback: h("p", null, "Loading") }, h((content ?? Content) as never)),
      h(Guard),
    );
  }
  return { App, Content };
}

const CLIENT = `
var __name=function(f){return f};
var React=require("react"),ReactDOM=require("react-dom/client");
window.__routed=[];
var makeApp=${makeApp.toString()};
var lazy=React.lazy(function(){return new Promise(function(res){
  var s=document.createElement("script");s.src="/chunk.js";s.onload=function(){res({default:makeApp(React,null).Content})};document.head.appendChild(s);
})});
ReactDOM.hydrateRoot(document.getElementById("root"),React.createElement(makeApp(React,lazy).App));
`;

type Gate = { open: boolean; waiting: (() => void)[] };
const gates: Record<string, Gate> = {};
const gate = (name: string): Gate => (gates[name] ??= { open: false, waiting: [] });
const release = (name: string) => {
  const g = gate(name);
  g.open = true;
  g.waiting.splice(0).forEach((f) => f());
};
let pageLoads = 0;
/** RSC requests the server answered (a payload, not a document). */
let rscLoads = 0;
let server: Server;
let base = "";
let browser: Browser;

function html(): string {
  // The server renders the real content; a function component around it keeps its markup.
  const { App } = makeApp(require_("react"), null);
  const body = renderToString(createElement(App));
  return `<!doctype html><html><head><meta name="viewport" content="width=device-width">
<script>${KEEP_SCROLL_SCRIPT}</script><script>${TOGGLE_GUARD_SCRIPT}</script></head>
<body style="margin:0"><div id="root">${body}</div>
<script src="/react.js"></script><script src="/app.js" async></script></body></html>`;
}

beforeAll(async () => {
  const bundle = reactBundle();
  server = createServer((req, res) => {
    const path = (req.url ?? "/").split("?")[0];
    const send = (type: string, text: string) => {
      res.writeHead(200, { "content-type": type, "cache-control": "no-store" });
      res.end(text);
    };
    if (path === "/page" && /[?&]_rsc=/.test(req.url ?? "")) {
      rscLoads++;
      return send("text/x-component", "");
    }
    if (path === "/page") {
      pageLoads++;
      return send("text/html", html());
    }
    if (path === "/react.js") return send("text/javascript", bundle);
    const name = path === "/app.js" ? "app" : path === "/chunk.js" ? "chunk" : null;
    if (!name) return send("text/plain", "");
    const g = gate(name);
    const go = () => send("text/javascript", name === "app" ? CLIENT : "");
    if (g.open) go();
    else g.waiting.push(go);
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  const addr = server.address();
  base = `http://127.0.0.1:${typeof addr === "object" && addr ? addr.port : 0}`;
  browser = await launch();
}, 30_000);

afterAll(() => {
  Object.keys(gates).forEach(release);
  browser?.close();
  server?.close();
});

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Clicks the middle of an element with the real mouse, after scrolling it into view. */
async function click(id: string): Promise<void> {
  const box = await browser.evaluate<{ x: number; y: number }>(
    `(() => { const r = document.getElementById(${JSON.stringify(id)}).getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`,
  );
  await browser.tap(box.x, box.y);
}

const state = () =>
  browser.evaluate<{ y: number; marker: boolean; routed: string[]; path: string }>(
    "({ y: window.scrollY, marker: window.__marker === 1, routed: window.__routed || [], path: location.pathname + location.search })",
  );
const reactReady = (id: string) =>
  `Object.keys(document.getElementById(${JSON.stringify(id)})).some(k => k.startsWith("__reactProps"))`;

describe("a view switch clicked before hydration", () => {
  it("never loads the document or moves the window, at any stage of hydration", async () => {
    gates.app = { open: false, waiting: [] };
    gates.chunk = { open: false, waiting: [] };
    await browser.send("Emulation.setDeviceMetricsOverride", { width: 800, height: 600, deviceScaleFactor: 1, mobile: false });
    await browser.send("Page.navigate", { url: `${base}/page` });
    await browser.until("document.getElementById('pages-2') && document.readyState !== 'loading'");
    await browser.evaluate("window.__marker = 1");
    const loadsAtStart = pageLoads;

    // 1. Nothing has hydrated (the app script is still on its way): a segment in the shell.
    await browser.evaluate("document.getElementById('shell').scrollIntoView(); window.scrollBy(0, -10)");
    const y0 = (await state()).y;
    await click("shell-b");
    await wait(300);
    expect(await state()).toMatchObject({ marker: true, y: y0, routed: [] });

    // 2. The shell hydrates; its held click goes through the router.
    release("app");
    await browser.until(reactReady("shell-b"));
    await browser.until("window.__routed.length === 1");
    expect(await state()).toMatchObject({ marker: true, y: y0, routed: ["/page?shell=b"] });
    // The guard holds the place for a moment after the address arrives (K-675) against any scroll
    // the reader did not make; this test scrolls by script, so it waits that out.
    await wait(TOGGLE_HOLD_MS + 200);

    // 3. The root layout's effect has run, but the content's code has not arrived: its segments and
    //    its pager are still the server's plain links. This is where the guard used to let go.
    expect(await browser.evaluate<boolean>(reactReady("inner-support"))).toBe(false);
    await browser.evaluate("document.getElementById('inner').scrollIntoView({ block: 'center' })");
    const y1 = (await state()).y;
    expect(y1).toBeGreaterThan(2000);
    await click("inner-support");
    await wait(300);
    expect(await state()).toMatchObject({ marker: true, y: y1 });
    // Only the latest click is kept: a pager click after it replaces it.
    await click("pages-2");
    await wait(300);
    expect(await state()).toMatchObject({ marker: true, y: y1, routed: ["/page?shell=b"] });

    // 4. The content hydrates: the held click goes through its own handler, in place.
    release("chunk");
    await browser.until(reactReady("pages-2"));
    await browser.until("window.__routed.length === 2");
    expect(await state()).toMatchObject({ marker: true, y: y1, routed: ["/page?shell=b", "/page?pages=2"], path: "/page?pages=2" });

    // 5. Hydrated: a click is the component's, untouched by the guard.
    await click("inner-oppose");
    await browser.until("window.__routed.length === 3");
    expect(await state()).toMatchObject({ marker: true, y: y1, path: "/page?inner=oppose" });
    expect(pageLoads).toBe(loadsAtStart);
  }, 60_000);

  it("pushes through the router when the replayed click is taken but goes nowhere, and keeps the place (K-675)", async () => {
    gates.app = { open: false, waiting: [] };
    gates.chunk = { open: false, waiting: [] };
    await browser.send("Page.navigate", { url: `${base}/page` });
    await browser.until("document.getElementById('pages-2') && document.readyState !== 'loading' && location.search === ''");
    await browser.evaluate("window.__marker = 1");
    const loadsAtStart = pageLoads;
    release("app");
    await browser.until(reactReady("shell-b"));
    expect(await browser.evaluate<boolean>(reactReady("inner-support"))).toBe(false);

    await browser.evaluate("document.getElementById('inner').scrollIntoView({ block: 'center' })");
    const y = (await state()).y;
    expect(y).toBeGreaterThan(2000);
    await click("inner-support");
    await wait(200);
    // The router is not ready for the replay: next/link takes it and nothing navigates. The push
    // that follows then jumps to the top, as the owner saw once in production.
    await browser.evaluate("window.__swallow = 1; window.__jump = true");
    release("chunk");
    await browser.until(reactReady("inner-support"));
    await browser.until("window.__routed.length === 2");
    const s = await state();
    expect(s.routed).toEqual(["swallowed:/page?inner=support", "push:/page?inner=support"]);
    expect(s.path).toBe("/page?inner=support");
    await wait(300);
    expect(await state()).toMatchObject({ marker: true, y, routed: s.routed });
    expect(pageLoads).toBe(loadsAtStart);
  }, 60_000);

  it("pushes again when the replay fetched the page but the navigation was dropped, and keeps the place (K-676)", async () => {
    gates.app = { open: false, waiting: [] };
    gates.chunk = { open: false, waiting: [] };
    await browser.send("Page.navigate", { url: `${base}/page` });
    await browser.until("document.getElementById('pages-2') && document.readyState !== 'loading' && location.search === ''");
    await browser.evaluate("window.__marker = 1");
    const loadsAtStart = pageLoads;
    const rscAtStart = rscLoads;
    release("app");
    await browser.until(reactReady("shell-b"));
    expect(await browser.evaluate<boolean>(reactReady("inner-support"))).toBe(false);

    await browser.evaluate("document.getElementById('inner').scrollIntoView({ block: 'center' })");
    const y = (await state()).y;
    expect(y).toBeGreaterThan(2000);
    await click("inner-support");
    await wait(200);
    // next/link takes the replay and the router fetches the page (200), but the navigation is
    // discarded: no pushState. The guard's push then jumps to the top, as it once did in production.
    await browser.evaluate("window.__drop = 1; window.__jump = true");
    release("chunk");
    await browser.until(reactReady("inner-support"));
    await browser.until("window.__routed.length === 1");
    expect(await state()).toMatchObject({ routed: ["dropped:/page?inner=support"], path: "/page" });
    await browser.until("window.__routed.length === 2", 8000);
    const s = await state();
    expect(s.routed).toEqual(["dropped:/page?inner=support", "push:/page?inner=support"]);
    expect(s.path).toBe("/page?inner=support");
    expect(rscLoads).toBe(rscAtStart + 1);
    await wait(300);
    expect(await state()).toMatchObject({ marker: true, y, routed: s.routed });
    expect(pageLoads).toBe(loadsAtStart);
  }, 60_000);
});
