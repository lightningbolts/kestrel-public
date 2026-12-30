// K-1083 (decision 0941), in headless Chrome with the site's own stylesheet: what the public header and
// the workspace header share (the wordmark, Search, the bell, Ask Kestrel, the avatar) is drawn at the
// same place in both, at every width, so nothing in the top bar moves from one site to the other.
import { mkdtempSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { siteCss } from "./k377-css";
import { runDir } from "./tmp-setup";
import { AccountBar } from "@/components/AccountBar";
import { FoldersButton, WorkspaceFrame } from "@/components/WorkspaceFrame";
import { BrandMark } from "@/components/BrandMark";

const reader = { id: "u1", email: "olive@k1083.test", name: "Olive Kestrel", avatarUrl: null, unread: 7 };
vi.mock("@/lib/data/account", () => ({ headerIdentity: async () => reader }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));
vi.setConfig({ testTimeout: 60_000 });

const WIDTHS = [320, 335, 360, 375, 400, 480, 500, 501, 640, 641, 660, 700, 701, 768, 800, 801, 900, 901, 1023, 1024, 1100, 1239, 1240, 1241, 1280, 1384, 1440, 1512, 1536, 1600, 1680, 1695, 1696, 1728, 1920];
const css = siteCss();
let browser: Browser;
const pages: Record<string, string> = {};

function save(name: string, body: ReactNode) {
  const file = join(mkdtempSync(join(runDir(), "k1083-")), `${name}.html`);
  writeFileSync(file, `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>${css}</style></head><body>${renderToStaticMarkup(body)}</body></html>`);
  pages[name] = pathToFileURL(file).href;
}

beforeAll(async () => {
  browser = await launch();
  const { default: PublicLayout } = await import("@/app/(public)/layout");
  save("public", await PublicLayout({ children: <main className="page"><h1>Bills</h1></main> }));
  const brand = <a href="#home" className="ws-bar-brand"><BrandMark />Kestrel</a>;
  save("workspace", (
    <WorkspaceFrame
      bar={<AccountBar unread={reader.unread} user={reader.id} profile={reader} workspaceName="Olive Energy Partners of Washington" menu={<FoldersButton label="Workspace" />}>{brand}</AccountBar>}
      tree={<a href="#all">All tracked bills</a>}
    >
      <div className="view"><main className="page"><h1>Bills</h1></main></div>
    </WorkspaceFrame>
  ));
  save("picker", <><AccountBar unread={reader.unread} user={reader.id} profile={reader}>{brand}</AccountBar><main className="page"><h1>Your workspaces</h1></main></>);
}, 60_000);
afterAll(() => browser?.close());

type Spots = { shared: Record<string, number[]>; overlap: string[]; wide: number; links: number | null; title: number };
const measure = async (name: string, width: number) => {
  await browser.open(pages[name]!, { width, theme: "light" });
  return browser.evaluate<Spots>(`(() => {
    const bar = document.querySelector(".pub-nav, .ws-bar");
    const box = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map((n) => Math.round(n * 10) / 10); };
    const shared = {};
    for (const [name, s] of Object.entries({ wordmark: ".brand, .ws-bar-brand", search: ".search-btn", bell: ".bell-button", ask: ".ask-button", avatar: ".avatar-trigger" })) shared[name] = box(bar.querySelector(s));
    // The word itself: the box of a wordmark that grows on a phone says nothing about where it is read.
    const g = document.createRange(); g.selectNodeContents(bar.querySelector(".brand, .ws-bar-brand")); const w = g.getBoundingClientRect();
    shared.wordmark = [w.left, w.top, w.width, w.height].map((n) => Math.round(n * 10) / 10);
    const parts = [...bar.querySelectorAll(".brand, .ws-bar-brand, .pub-links > li, .btn.link[href='/w'], .pub-menu > summary, .tree-open, .ws-bar-links > *, .search-btn, .ask-capsule, .avatar-trigger")]
      .filter((e) => e.getClientRects().length && getComputedStyle(e).visibility !== "hidden").map((e) => ({ n: e.className || e.textContent, r: e.getBoundingClientRect() })).sort((a, b) => a.r.left - b.r.left);
    const overlap = [];
    for (let i = 1; i < parts.length; i++) if (parts[i].r.left < parts[i - 1].r.right - 0.5) overlap.push(parts[i - 1].n + " / " + parts[i].n);
    const links = bar.querySelector(".ws-bar-links");
    return { shared, overlap, wide: document.documentElement.scrollWidth, links: links && links.getClientRects().length ? links.getBoundingClientRect().left : null, title: document.querySelector("main h1").getBoundingClientRect().left };
  })()`);
};

describe("the top bar holds still between the public site and a workspace", () => {
  it.each(WIDTHS)("at %i px", async (width) => {
    const site = await measure("public", width);
    for (const name of ["workspace", "picker"]) {
      const at = await measure(name, width);
      for (const [part, spot] of Object.entries(site.shared)) {
        spot.forEach((v, i) => expect(Math.abs(at.shared[part]![i]! - v), `${name} ${part} ${at.shared[part]} against ${spot}`).toBeLessThanOrEqual(0.5));
      }
      // From 901 px a page starts on one of the bar's own left edges: the wordmark's, or its first link's.
      if (width > 900) {
        const edge = name === "workspace" && at.shared.wordmark![0]! < 256 ? at.links! : at.shared.wordmark![0]!;
        expect(Math.abs(at.title - edge), `${name} starts at ${at.title}, the bar's edge is ${edge}`).toBeLessThanOrEqual(1);
      }
      expect(at.overlap, name).toEqual([]);
      expect(at.wide, name).toBeLessThanOrEqual(width);
    }
    expect(site.overlap, "public").toEqual([]);
    expect(site.wide, "public").toBeLessThanOrEqual(width);
  });
});
