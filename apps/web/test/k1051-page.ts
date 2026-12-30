// K-1051: opens one scene (k1051-scenes.tsx) as a page in headless Chrome: rendered on the server with
// the site's stylesheet, then hydrated, over a marker heading and a tall page.
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { createElement } from "react";
import { renderToString } from "react-dom/server";
import type { Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";
import { bundle } from "./k1048-frames";
import { Scene } from "./k1051-scenes";

export const STUBS = ["@/lib/actions/workspace", "@/lib/actions/savedViews", "@/lib/actions/billing", "@/lib/actions/annotations"];
const ENTRY = `
import { createElement as h } from "react";
import { hydrateRoot } from "react-dom/client";
import { Scene } from "@/test/k1051-scenes";
const root = document.getElementById("root");
window.k1051root = hydrateRoot(root, h(Scene, { name: root.dataset.scene }));
document.body.dataset.ready = "1";
`;
export const pageScript = () => bundle(ENTRY, { stubs: STUBS });

const dir = mkdtempSync(join(runDir(), "k1051-"));
export const cleanUp = () => rmSync(dir, { recursive: true, force: true });
let n = 0;

export type PageOpts = { width?: number; theme?: "light" | "dark"; reduceMotion?: boolean; before?: string; hash?: string; css?: string };
/** `script` empty leaves the page with no scripts at all, as a reader without them gets it. */
export async function openScene(browser: Browser, script: string, name: string, opts: PageOpts = {}): Promise<void> {
  await openHtml(browser, script, renderToString(createElement(Scene, { name })), name, opts);
}

/** The same page around any markup. */
export async function openHtml(browser: Browser, script: string, app: string, name: string, opts: PageOpts = {}): Promise<void> {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${siteCss()}${opts.css ?? ""}</style></head><body>
    <main class="page"><div class="ws-area"><section class="section"><h2>Before</h2><div id="root" data-scene="${name}">${app}</div></section>
    <section><h2 id="below">Below</h2>${"<p>What comes after it on the page.</p>".repeat(40)}</section></div></main>
    ${script ? `<script>${opts.before ?? ""}</script><script>${script.replace(/<\/script/g, "<\\/script")}</script>` : ""}</body></html>`;
  const file = join(dir, `${++n}.html`);
  writeFileSync(file, html);
  await browser.open(pathToFileURL(file).href + (opts.hash ?? ""), { width: opts.width ?? 1440, theme: opts.theme ?? "light", reduceMotion: opts.reduceMotion });
  if (script) await browser.until(`document.body.dataset.ready === "1"`);
  // Each page holds the whole bundle, and /tmp is small: gone once it is open.
  rmSync(file, { force: true });
}
