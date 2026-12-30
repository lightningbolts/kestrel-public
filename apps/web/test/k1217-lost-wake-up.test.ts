// K-1217 (decision 0984): data that arrives while React is drawing must still reach the page.
// A form's answer comes with the page drawn again, inside a transition. The React that Next.js
// 15.5.31 bundles drops a wake-up that lands in the middle of that drawing, so the invite form
// stayed on "Sending..." with the invitation already saved. patches/next@15.5.31.patch carries
// React's own fix (react/react#36134). This drives the bundled React in headless Chrome
// (k433-chrome.ts), not the one in package.json, because the app router always uses the bundled one.
import { readFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { createRequire } from "node:module";
import type { AddressInfo } from "node:net";
import { dirname, join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";

const compiled = join(dirname(createRequire(import.meta.url).resolve("next/package.json")), "dist/compiled");

const PAGE = `
  var React = require("next/dist/compiled/react"), h = React.createElement;
  // Data that is late the way a server action's answer is: it calls its listeners at once when it lands.
  var listeners = [], answer = {
    status: "pending",
    then: function (go) { answer.status === "fulfilled" ? go(answer.value) : listeners.push(go); }
  };
  function land(value) {
    if (answer.status === "fulfilled") return;
    answer.status = "fulfilled"; answer.value = value;
    listeners.splice(0).forEach(function (go) { go(value); });
  }
  function Answer(p) { return h("p", null, p.sent ? React.use(answer) : "No open invitations."); }
  // Drawn after Answer has suspended: the data lands in the middle of this drawing.
  function Rest(p) { if (p.sent) land("pat@firm.com"); return null; }
  function Page() {
    var s = React.useState(false);
    window.send = function () { React.startTransition(function () { s[1](true); }); };
    return h(React.Suspense, { fallback: "Loading" }, h(Answer, { sent: s[0] }), h(Rest, { sent: s[0] }));
  }
  require("next/dist/compiled/react-dom/client").createRoot(document.getElementById("root")).render(h(Page));
`;

/** The bundled React's CommonJS files behind a tiny require, as k927 does, with no bundler. */
function script(mode: string): string {
  const mods: [string, string][] = [
    ["next/dist/compiled/scheduler", `scheduler/cjs/scheduler.${mode}.js`],
    ["next/dist/compiled/react", `react/cjs/react.${mode}.js`],
    ["next/dist/compiled/react-dom", `react-dom/cjs/react-dom.${mode}.js`],
    ["next/dist/compiled/react-dom/client", `react-dom/cjs/react-dom-client.${mode}.js`],
  ];
  return [
    `var process={env:{NODE_ENV:${JSON.stringify(mode)}}};var __d={},__m={};`,
    `function require(n){if(n==="scheduler")n="next/dist/compiled/scheduler";if(__m[n])return __m[n].exports;var m={exports:{}};__m[n]=m;__d[n](m,m.exports,require);return m.exports}`,
    ...mods.map(([n, file]) => `__d[${JSON.stringify(n)}]=function(module,exports,require){${readFileSync(join(compiled, file), "utf8")}\n};`),
    PAGE,
  ].join("\n");
}

let server: Server;
let browser: Browser;
let base = "";

beforeAll(async () => {
  server = createServer((req, res) => {
    const js = /^\/(\w+)\.js$/.exec(req.url ?? "");
    if (js) {
      res.writeHead(200, { "content-type": "text/javascript" });
      return res.end(script(js[1]!));
    }
    res.writeHead(200, { "content-type": "text/html" });
    res.end(`<!doctype html><div id="root"></div><script src="${req.url}.js"></script>`);
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  browser = await launch();
}, 30_000);

afterAll(() => {
  browser?.close();
  server?.close();
});

describe("the React that Next.js bundles (K-1217)", () => {
  it.each(["production", "development"])("shows data that arrives while the page is being drawn: %s", async (mode) => {
    await browser.open(`${base}/${mode}`);
    await browser.until(`document.querySelector("p")?.textContent === "No open invitations."`);
    await browser.evaluate("send()");
    // Not caught in time means stuck for good: let the check below say what the page still shows.
    await browser.until(`document.querySelector("p")?.textContent === "pat@firm.com"`, 8_000).catch(() => undefined);
    expect(await browser.evaluate<string>(`document.getElementById("root").textContent`)).toBe("pat@firm.com");
  }, 30_000);
});
