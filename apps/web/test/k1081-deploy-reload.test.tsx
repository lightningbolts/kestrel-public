// K-1081 (decision 0939): a page whose own script goes missing during a deploy loads again by itself.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import GlobalError from "@/app/global-error";
import { ASSET_RELOAD_KEY, ASSET_RELOAD_MS, ASSET_RELOAD_SCRIPT, ASSET_RELOAD_WAITS } from "@/lib/assetReload";

const ORIGIN = "https://kestrel.example";
const CHUNK = `${ORIGIN}/_next/static/chunks/app/layout-1.js`;

/** One page load of `path`, with the script run in it. `store` lives across loads, as a tab's does. */
function load(store: Map<string, string>, over: { path?: string; hydrated?: boolean; online?: boolean } = {}) {
  const on: Record<string, (e: unknown) => void> = {};
  const reload = vi.fn();
  const url = new URL(over.path ?? "/w/x/lists/1?sort=a", ORIGIN);
  const win = {
    sessionStorage: { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) },
    location: { origin: ORIGIN, pathname: url.pathname, search: url.search, reload },
    navigator: { onLine: over.online ?? true },
    addEventListener: (type: string, fn: (e: unknown) => void) => void (on[type] = fn),
    setTimeout: (fn: () => void, ms: number) => setTimeout(fn, ms),
    clearTimeout: (t: ReturnType<typeof setTimeout>) => clearTimeout(t),
  };
  const doc = { documentElement: { hasAttribute: () => over.hydrated ?? false } };
  new Function("window", "document", ASSET_RELOAD_SCRIPT)(win, doc);
  return { reload, fail: (src = CHUNK, tagName = "SCRIPT") => on.error!({ target: { tagName, src, href: src, rel: "stylesheet" } }), leave: () => on.pagehide!({}) };
}

describe("a page's own file that does not load", () => {
  const timed = (name: string, run: () => void) => it(name, () => { vi.useFakeTimers(); try { run(); } finally { vi.useRealTimers(); } });
  timed("loads the page again, three times at most, each after a longer wait", () => {
    const store = new Map<string, string>();
    for (const wait of ASSET_RELOAD_WAITS) {
      const page = load(store);
      page.fail();
      page.fail();
      vi.advanceTimersByTime(wait - 1);
      expect(page.reload).not.toHaveBeenCalled();
      vi.advanceTimersByTime(1);
      expect(page.reload).toHaveBeenCalledTimes(1);
    }
    const last = load(store);
    last.fail();
    vi.advanceTimersByTime(60_000 - 1);
    expect(last.reload).not.toHaveBeenCalled();
  });
  timed("counts afresh for another page and for a later deploy", () => {
    const store = new Map([[ASSET_RELOAD_KEY, JSON.stringify({ at: "/w/x/lists/1?sort=a", n: 3, t: Date.now() })]]);
    const other = load(store, { path: "/bills" });
    other.fail();
    vi.advanceTimersByTime(ASSET_RELOAD_WAITS[0]!);
    expect(other.reload).toHaveBeenCalledTimes(1);
    store.set(ASSET_RELOAD_KEY, JSON.stringify({ at: "/w/x/lists/1?sort=a", n: 3, t: Date.now() - ASSET_RELOAD_MS }));
    const later = load(store);
    later.fail();
    vi.advanceTimersByTime(ASSET_RELOAD_WAITS[0]!);
    expect(later.reload).toHaveBeenCalledTimes(1);
  });
  timed("does so for a missing stylesheet too", () => {
    const page = load(new Map());
    page.fail(`${ORIGIN}/_next/static/css/a.css`, "LINK");
    vi.advanceTimersByTime(10_000);
    expect(page.reload).toHaveBeenCalledTimes(1);
  });
  timed("never reloads a page in use, one being left, one offline, or for another site's script", () => {
    const quiet = [load(new Map(), { hydrated: true }), load(new Map(), { online: false }), load(new Map()), load(new Map()), load(new Map())];
    quiet[0]!.fail();
    quiet[1]!.fail();
    quiet[2]!.fail("https://static.cloudflareinsights.com/beacon.min.js");
    quiet[3]!.fail(`${ORIGIN}/logo.png`, "IMG");
    quiet[4]!.fail();
    quiet[4]!.leave();
    vi.advanceTimersByTime(60_000);
    for (const page of quiet) expect(page.reload).not.toHaveBeenCalled();
  });
  it("runs in <head>, before any script it watches", () => {
    const layout = readFileSync(resolve(__dirname, "../app/layout.tsx"), "utf8");
    expect(layout.indexOf("ASSET_RELOAD_SCRIPT }}")).toBeGreaterThan(layout.indexOf("<head>"));
    expect(layout.indexOf("ASSET_RELOAD_SCRIPT }}")).toBeLessThan(layout.indexOf("</head>"));
  });
});

it("says plainly that the page did not load when the site's own frame fails", () => {
  const html = renderToStaticMarkup(<GlobalError error={new Error("secret detail")} />);
  expect(html).toContain("This page did not load");
  expect(html).toContain("Load the page again");
  expect(html).toContain('href="/"');
  expect(html).not.toContain("secret detail");
});
