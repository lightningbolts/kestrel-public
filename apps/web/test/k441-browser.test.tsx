// K-441 (decision 0499), defect 1: on a desktop the folder tree stays in view while a long page
// scrolls. Headless Chrome (k433-chrome.ts) opens the workspace frame (the real WorkspaceFrame with
// a bar, a tree taller than the window, and a 6,000 px view) styled by the site's whole stylesheet,
// at 1,280 px, and scrolls the page 1,500 px. The tree's top must sit right under the bar, its first
// item must still be in view, and a tree taller than the window scrolls on its own.
import { createServer, type Server } from "node:http";
import Link from "next/link";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/x" }));
const { WorkspaceFrame } = await import("@/components/WorkspaceFrame");

function page(): string {
  const items = Array.from({ length: 40 }, (_, i) => (
    <Link key={i} className="item" href={`/w/x/lists/${i}`}>
      <span>List {i + 1}</span>
      <span className="count">{i}</span>
    </Link>
  ));
  const body = renderToStaticMarkup(
    <WorkspaceFrame
      bar={
        <nav className="ws-bar" aria-label="Account">
          <Link className="ws-bar-brand" href="/">
            Kestrel
          </Link>
        </nav>
      }
      tree={
        <>
          <details className="menu">
            <summary>
              <div className="ws-name">Click Platforms</div>
            </summary>
          </details>
          <div className="group">Lists</div>
          {items}
          <Link className="item" href="/w/x/settings">
            <span>Members and settings</span>
          </Link>
        </>
      }
    >
      <div className="view">
        <main className="page" style={{ height: 6000 }}>
          <h1>All tracked bills</h1>
        </main>
      </div>
    </WorkspaceFrame>,
  );
  return `<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width"><style>${siteCss()}</style></head><body>${body}</body></html>`;
}

let http: Server | null = null;
let browser: Browser | null = null;
let url = "";

beforeAll(async () => {
  const html = page();
  http = createServer((_req, res) => {
    res.setHeader("content-type", "text/html; charset=utf-8");
    res.end(html);
  });
  await new Promise<void>((r) => http!.listen(0, "127.0.0.1", r));
  url = `http://127.0.0.1:${(http.address() as { port: number }).port}/`;
  browser = await launch();
}, 60_000);

afterAll(() => {
  browser?.close();
  http?.close();
});

type Measure = { scrollY: number; bar: number; treeTop: number; treeBottom: number; firstTop: number; scrollable: boolean; overflowY: string; H: number };

const measure = `(() => {
  const bar = document.querySelector(".ws-bar").getBoundingClientRect();
  const tree = document.querySelector(".tree");
  const t = tree.getBoundingClientRect();
  const first = tree.querySelector(".ws-name").getBoundingClientRect();
  return { scrollY: window.scrollY, bar: bar.bottom, treeTop: t.top, treeBottom: t.bottom, firstTop: first.top,
    scrollable: tree.scrollHeight > tree.clientHeight, overflowY: getComputedStyle(tree).overflowY, H: innerHeight };
})()`;

describe("the folder tree at 1,280 px on a long page", () => {
  it("stays under the bar after a 1,500 px scroll, with its first item in view", async () => {
    await browser!.open(url, { width: 1280 });
    await browser!.evaluate("window.scrollTo(0, 1500), true");
    await browser!.until("window.scrollY === 1500");
    const m = await browser!.evaluate<Measure>(measure);
    expect(m.scrollY).toBe(1500);
    expect(Math.round(m.treeTop)).toBe(Math.round(m.bar));
    expect(m.firstTop).toBeGreaterThanOrEqual(m.bar);
    expect(m.firstTop).toBeLessThan(m.H);
    // The tree ends at the window's foot, never past it, so its last folders are reachable.
    expect(Math.round(m.treeBottom)).toBe(m.H);
  });

  it("scrolls on its own when taller than the window, leaving the page where it was", async () => {
    const m = await browser!.evaluate<Measure>(measure);
    expect(m.overflowY).toBe("auto");
    expect(m.scrollable).toBe(true);
    await browser!.evaluate(`document.querySelector(".tree").scrollTop = 10000, true`);
    const after = await browser!.evaluate<{ tree: number; page: number; last: number }>(`(() => {
      const tree = document.querySelector(".tree");
      return { tree: tree.scrollTop, page: window.scrollY, last: [...tree.querySelectorAll(".item")].pop().getBoundingClientRect().bottom };
    })()`);
    expect(after.tree).toBeGreaterThan(0);
    expect(after.page).toBe(1500);
    expect(after.last).toBeLessThanOrEqual(m.H);
  });
});
