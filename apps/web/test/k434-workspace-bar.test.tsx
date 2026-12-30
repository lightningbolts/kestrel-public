// K-434 (decision 0492): the workspace keeps its top bar. On every workspace page, at 375 and
// 1,280 px, in both themes, the account bar is present, sticky at the top, on an opaque background
// with no blur, and its height is the --sticky-top every sticky block under it clears. At 900 px
// and below its Workspace button opens the folder tree as a sheet.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import Link from "next/link";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { declsFor, tokenAt } from "./k434-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/x", useRouter: () => ({ push: () => undefined }) }));
vi.mock("@/lib/inboxClient", () => ({
  fetchInbox: async () => ({ items: [], unread: 0 }),
  postMarkRead: async () => 0,
  postMarkAllRead: async () => 0,
}));
const { WorkspaceFrame, FoldersButton, DRAWER_MEDIA } = await import("@/components/WorkspaceFrame");
const { AccountBar } = await import("@/components/AccountBar");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function files(dir: string, name: string): string[] {
  const out: string[] = [];
  for (const f of readdirSync(join(WEB, dir))) {
    const p = join(dir, f);
    if (statSync(join(WEB, p)).isDirectory()) out.push(...files(p, name));
    else if (f === name) out.push(p);
  }
  return out;
}

/** The routes the owner listed (2026-12-03), each a page file under app/w. */
const ROUTES: Record<string, string> = {
  "/w": "app/w/page.tsx",
  "workspace home": "app/w/[ws]/(home)/page.tsx",
  "a bill": "app/w/[ws]/bills/[id]/page.tsx",
  "a list": "app/w/[ws]/lists/[id]/page.tsx",
  people: "app/w/[ws]/people/page.tsx",
  chambers: "app/w/[ws]/chambers/[id]/page.tsx",
  votes: "app/w/[ws]/votes/[id]/page.tsx",
  "a client": "app/w/[ws]/clients/[id]/page.tsx",
  conflicts: "app/w/[ws]/conflicts/page.tsx",
  drafts: "app/w/[ws]/drafts/(index)/page.tsx",
  "a draft": "app/w/[ws]/drafts/[id]/page.tsx",
  history: "app/w/[ws]/history/page.tsx",
  insights: "app/w/[ws]/insights/page.tsx",
  lobbying: "app/w/[ws]/lobbying/page.tsx",
  reports: "app/w/[ws]/reports/(index)/page.tsx",
  "settings and members": "app/w/[ws]/settings/page.tsx",
  "alerts settings": "app/w/[ws]/settings/alerts/page.tsx",
  "Slack settings": "app/w/[ws]/settings/slack/page.tsx",
};

const WIDTHS = [375, 1280];
const OPAQUE = /^#[0-9a-f]{6}$|^rgb\(\s*\d+\s+\d+\s+\d+\s*\)$/i;

describe("the bar is on every workspace route", () => {
  it("every listed route is a page, and every workspace page sits under the one layout that renders the bar", () => {
    for (const [name, file] of Object.entries(ROUTES)) expect(statSync(join(WEB, file)).isFile(), name).toBe(true);
    // One layout for every page under /w/[ws], and it passes the bar to the frame. The settings
    // layout inside it draws only the settings head and tabs (K-627, decision 0651), never a bar.
    expect(files("app/w/[ws]", "layout.tsx").map((f) => relative("app/w/[ws]", f))).toEqual(["layout.tsx", "settings/layout.tsx"]);
    expect(read("app/w/[ws]/settings/layout.tsx")).not.toMatch(/AccountBar|ws-bar|WorkspaceFrame/);
    const layout = read("app/w/[ws]/layout.tsx");
    expect(layout).toMatch(/<WorkspaceFrame\s+bar=\{\s*<AccountBar unread=\{unread\} user=\{userId\} profile=\{profile\}/);
    expect(layout).toContain('<FoldersButton label="Workspace" />');
    expect(layout).toContain('className="ws-bar-brand"');
    // The picker has its own bar with the brand.
    const picker = read("app/w/page.tsx");
    expect(picker).toContain("<AccountBar unread={unread} user={userId} profile={profile}>");
    expect(picker).toContain('className="ws-bar-brand"');
    // No workspace page draws a second bar or hides the first.
    for (const f of files("app/w/[ws]", "page.tsx")) {
      const src = read(f);
      expect(src, f).not.toContain("<AccountBar");
      expect(src, f).not.toMatch(/ws-bar/);
    }
  });

  it("renders the bar above the tree and the view, with the brand, Search, Public site, the bell, Account and Sign out", () => {
    const html = renderToStaticMarkup(
      <WorkspaceFrame
        bar={
          <AccountBar unread={2} user="u1">
            <FoldersButton label="Workspace" />
            <Link className="ws-bar-brand" href="/">
              Kestrel
            </Link>
          </AccountBar>
        }
        tree={<Link href="/w/x">All tracked bills</Link>}
      >
        <main className="page">x</main>
      </WorkspaceFrame>,
    );
    const bar = html.indexOf('class="ws-bar"');
    expect(bar).toBeGreaterThan(-1);
    expect(bar).toBeLessThan(html.indexOf('class="ws"'));
    const barHtml = html.slice(bar, html.indexOf('class="ws"'));
    for (const part of ["tree-open", "ws-bar-brand", "search-btn", 'href="/"', "bell-button", 'href="/account"', "Sign out"]) {
      expect(barHtml, part).toContain(part);
    }
    expect(barHtml.indexOf("tree-open")).toBeLessThan(barHtml.indexOf("ws-bar-brand"));
  });
});

describe("sticky on an opaque band at every width (owner, 2026-12-03)", () => {
  for (const width of WIDTHS) {
    for (const dark of [false, true]) {
      it(`${width} px, ${dark ? "dark" : "light"}`, () => {
        const bar = declsFor(".ws-bar", { width, dark });
        expect(bar.get("position")).toBe("sticky");
        expect(bar.get("top")).toBe("0");
        expect(Number(bar.get("z-index"))).toBeGreaterThanOrEqual(30);
        // The background is the page color, a solid token in both themes; no blur lets content show through.
        expect(bar.get("background")).toBe("var(--bg)");
        expect(tokenAt("--bg", { width, dark })).toMatch(OPAQUE);
        expect(bar.has("backdrop-filter")).toBe(false);
        expect(bar.has("-webkit-backdrop-filter")).toBe(false);
        // Its height is fixed, and every sticky block and anchor clears exactly that.
        expect(bar.get("height")).toBe("var(--ws-bar-h)");
        expect(tokenAt("--ws-bar-h", { width })).toMatch(/^\d+px$/);
        expect(tokenAt("--sticky-top", { width })).toBe("var(--ws-bar-h)");
      });
    }
  }

  it("never puts the bar's sticky rule behind a width, as the old phone rule did", () => {
    const css = read("app/styles/workspace.css");
    expect(css).not.toMatch(/@media \(min-width: 641px\) \{\s*\.ws-bar \{ position: sticky/);
    expect(css).not.toMatch(/\.ws-bar[^{]*\{[^}]*backdrop-filter/);
    expect(css).not.toMatch(/\.ws-bar[^{]*\{[^}]*--header-bg/);
  });
});

describe("the tree is a sheet at 900 px and below", () => {
  it("shows the Workspace button and slides the tree in from the left at 375 and 768 px, inline at 1,280 px", () => {
    expect(DRAWER_MEDIA).toBe("(max-width: 900px)");
    for (const width of [375, 768]) {
      expect(declsFor(".tree-open", { width }).get("display"), String(width)).toBe("inline-flex");
      expect(declsFor(".ws .tree", { width }).get("position"), String(width)).toBe("fixed");
    }
    expect(declsFor(".tree-open", { width: 1280 }).get("display")).toBe("none");
    expect(declsFor(".ws .tree", { width: 1280 }).get("position")).toBeUndefined();
    // The sheet covers the bar while open (z-index 40 over 30) and has its own Close button.
    expect(Number(declsFor(".ws .tree", { width: 375 }).get("z-index"))).toBeGreaterThan(30);
  });

  it("keeps the phone bar to two fixed rows: the button, brand, Search and bell, then the three links", () => {
    const at = (sel: string) => declsFor(sel, { width: 375 });
    expect(at(".ws-bar").get("flex-wrap")).toBe("wrap");
    expect(at(".ws-bar::after").get("flex-basis")).toBe("100%");
    const order = (sel: string) => Number(at(sel).get("order"));
    expect(order(".ws-bar > .tree-open")).toBeLessThan(order(".ws-bar::after"));
    expect(order(".ws-bar > .bell")).toBeLessThan(order(".ws-bar::after"));
    expect(order(".ws-bar > :is(a:not(.ws-bar-brand), form)")).toBeGreaterThan(order(".ws-bar::after"));
  });
});
