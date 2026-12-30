// K-441 (decision 0499): the workspace defects the owner found on 2026-12-03 that K-434 left, checked
// on the components and the site stylesheet. The settings page, the workspace 404 and the sticky
// tree in a real browser are in k441-pages.test.ts and k441-browser.test.ts.
import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Workspace } from "@/lib/db";
import type { ViewedBill } from "@/lib/data/views";
import { declsFor } from "./k434-css";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/w/x", useSearchParams: () => null }));
vi.mock("@/lib/actions/workspace", () => ({ createWorkspaceAction: async () => ({}) }));
const { FolderShare } = await import("@/components/FolderToolbar");
const { RecentStrip } = await import("@/components/RecentStrip");
const { CreateWorkspaceForm } = await import("@/app/w/CreateWorkspaceForm");

const WEB = join(__dirname, "..");

describe("1. the folder tree stays in view on a desktop", () => {
  it("is sticky under the bar above the sheet width, and scrolls on its own", () => {
    const tree = declsFor(".ws > .tree", { width: 1280 });
    expect(tree.get("position")).toBe("sticky");
    // --sticky-top is the bar's height on workspace pages (decision 0492).
    expect(tree.get("top")).toBe("var(--sticky-top)");
    expect(tree.get("height")).toBe("calc(100vh - var(--sticky-top))");
    expect(tree.get("overflow-y")).toBe("auto");
    // A scroll box clips what passes its edge, so the workspace menu opens within the tree.
    expect(declsFor(".ws > .tree .menu .drop", { width: 1280 }).get("right")).toBe("0");
  });

  it("leaves the sheet at 900 px and below as it was", () => {
    expect(declsFor(".ws > .tree", { width: 900 }).get("position")).toBeUndefined();
    expect(declsFor(".ws .tree", { width: 375 }).get("position")).toBe("fixed");
  });
});

describe("2. the new workspace form's fields share one shape", () => {
  it("draws the web address as the same pill as the name field", () => {
    const html = renderToStaticMarkup(<CreateWorkspaceForm />);
    expect(html).toMatch(/<input id="ws-name" type="text"/);
    expect(html).toMatch(/<div class="input-group"><span class="input-prefix" aria-hidden="true">\/w\/<\/span><input id="ws-slug" type="text"/);
    for (const width of [375, 1280]) {
      const pill = declsFor('input[type="text"]', { width }).get("border-radius");
      expect(pill).toBe("22px");
      // The prefix is the pill's left end and the field its right end: one field, no square corners.
      expect(declsFor(".input-group .input-prefix", { width }).get("border-radius")).toBe(`${pill} 0 0 ${pill}`);
      expect(declsFor(".input-group input", { width }).get("border-radius")).toBe(`0 ${pill} ${pill} 0`);
    }
  });
});

describe("5. an unknown path under a workspace", () => {
  it("has a catch-all page under the workspace layout that answers not found", () => {
    const src = readFileSync(join(WEB, "app/w/[ws]/[...missing]/page.tsx"), "utf8");
    expect(src).toMatch(/notFound\(\)/);
    expect(statSync(join(WEB, "app/w/[ws]/not-found.tsx")).isFile()).toBe(true);
  });
});

describe("6. the share row's member circles", () => {
  const ws = { slug: "x", role: "owner", canEdit: true } as Workspace;

  it("tells two members with the same initials apart by tone, name and tooltip", () => {
    const html = renderToStaticMarkup(
      <FolderShare
        ws={ws}
        sharers={[
          { userId: "u-1", name: "Kai Chen", email: "kai@example.com" },
          { userId: "u-2", name: "Kim Cole", email: "kim@example.com" },
        ]}
      />,
    );
    const spans = [...html.matchAll(/<span aria-hidden="true" title="([^"]+)" data-tone="(\d)">([^<]+)<\/span>/g)];
    expect(spans.map((m) => [m[1], m[3]])).toEqual([
      ["Kai Chen", "KC"],
      ["Kim Cole", "KC"],
    ]);
    expect(spans[0]![2]).not.toBe(spans[1]![2]);
    expect(html).toContain('aria-label="Shared with Kai Chen, Kim Cole"');
  });

  it("never shows one person twice, and gives every shown circle its own tone", () => {
    const circles = (sharers: { userId?: string; name: string | null; email: string }[]) =>
      [...renderToStaticMarkup(<FolderShare ws={ws} sharers={sharers} />).matchAll(/<span aria-hidden="true"[^>]*?(?: title="([^"]+)")?[^>]*?(?: data-tone="(\d)")?>/g)].map(
        (m) => ({ label: m[1], tone: m[2] }),
      );
    const shown = circles([
      { userId: "u-1", name: "Kai Chen", email: "kai@example.com" },
      { userId: "u-1", name: "Kai Chen", email: "kai@example.com" },
      { userId: "u-2", name: "Kim Cole", email: "kim@example.com" },
      { userId: "u-3", name: "Kit Cruz", email: "kit@example.com" },
      { userId: "u-4", name: "Ken Cho", email: "ken@example.com" },
    ]);
    expect(shown.map((c) => c.label)).toEqual(["Kai Chen", "Kim Cole", "Kit Cruz"]);
    expect(new Set(shown.map((c) => c.tone)).size).toBe(3);
    // Without an id, the email names the person.
    expect(circles([{ name: null, email: "a@x.test" }, { name: null, email: "A@x.test" }])).toHaveLength(1);
  });

  it("gives the tones neutral colors, never party red or blue", () => {
    for (const tone of ["1", "2"]) {
      const bg = declsFor(`.initials span[data-tone="${tone}"]`, { width: 1280 }).get("background") ?? "";
      expect(bg).toMatch(/^var\(--(line-strong|ink)\)$/);
    }
  });
});

describe("7. Pick up where you left off", () => {
  const row = (lastViewedAt: Date): ViewedBill =>
    ({
      billId: "b-1",
      identifier: "HB 1001",
      title: "Concerning tenancies",
      jurisdictionId: "ocd-jurisdiction/country:us/state:wa/government",
      abbr: "wa",
      timeZone: "America/Los_Angeles",
      stage: "in_committee",
      lastViewedAt,
      newSince: 0,
    }) as ViewedBill;

  it("shows the date with the time for a bill last opened before today", () => {
    const html = renderToStaticMarkup(<RecentStrip slug="x" rows={[row(new Date("2026-11-30T21:20:00Z"))]} />);
    expect(html).toContain("Nov 30, 2026, 1:20 PM PST");
  });

  it("shows the time alone for a bill opened today", () => {
    const now = new Date();
    const html = renderToStaticMarkup(<RecentStrip slug="x" rows={[row(now)]} />);
    const time = now.toLocaleTimeString("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
    expect(html).toContain(`<span>${time}</span>`);
  });
});
