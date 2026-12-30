// K-415 (decision 0473): a link in a long table or list does not prefetch its page as it scrolls
// into view; primary navigation keeps the Next.js default. Rendered with next/link stubbed so the
// prop is visible, and the other long lists checked in their source.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, prefetch, children, ...rest }: { href: string; prefetch?: boolean | null; children: ReactNode }) => (
    <a href={href} data-prefetch={String(prefetch)} {...rest}>
      {children}
    </a>
  ),
}));

const { DraftTable } = await import("@/components/DraftTable");
const { BillNo } = await import("@/components/BillNo");
const { NavLink } = await import("@/components/NavLink").catch(() => ({ NavLink: null }));

const anchors = (html: string) => [...html.matchAll(/<a [^>]*>/g)].map((m) => m[0]);

describe("long lists", () => {
  it("renders every draft row's links with prefetch off", () => {
    const drafts = Array.from({ length: 30 }, (_, i) => ({
      id: `d${i}`,
      title: `Draft ${i}`,
      status: "draft",
      billId: `b${i}`,
      identifier: `HB ${1000 + i}`,
      versionLabel: "Original",
      clientName: null,
      updatedAt: new Date("2026-12-01T12:00:00Z"),
      edited: 1,
    }));
    const html = renderToStaticMarkup(<DraftTable slug="acme" drafts={drafts as never} showBill />);
    const links = anchors(html);
    expect(links.length).toBe(60);
    for (const a of links) expect(a).toContain('data-prefetch="false"');
  });

  it("lets a bill number turn prefetch off", () => {
    expect(renderToStaticMarkup(<BillNo href="/w/a/bills/1" identifier="HB 1" isNew={false} prefetch={false} />)).toContain('data-prefetch="false"');
    expect(renderToStaticMarkup(<BillNo href="/w/a/bills/1" identifier="HB 1" isNew={false} />)).toContain('data-prefetch="undefined"');
  });

  const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");
  /** Each JSX opening tag of these components in a file, up to its end. */
  const tags = (src: string, names: string[]) =>
    [...src.matchAll(new RegExp(`<(${names.join("|")})\\b[\\s\\S]*?(?:\\/>|>(?=\\s*\\n|\\{|[A-Za-z]))`, "g"))].map((m) => m[0]);

  it.each([
    ["components/BillTable.tsx", ["BillNo", "Link"]],
    ["components/MyRecordTable.tsx", ["Link", "PersonName"]],
    ["components/DistrictTable.tsx", ["PersonName"]],
    ["components/ActivityFeed.tsx", ["BillNo"]],
    ["components/Board.tsx", ["BillNo"]],
    ["components/FolderTimeline.tsx", ["BillNo"]],
    ["components/ViewHistory.tsx", ["BillNo", "Link"]],
    ["app/(public)/votes/page.tsx", ["Link className=\"bill-no\"", "Link href={`/votes"]],
    ["app/(public)/hearings/page.tsx", ["Link className"]],
    ["app/(public)/executive-orders/page.tsx", ["Link href={orderPath"]],
  ])("%s turns prefetch off on its row links", (file, names) => {
    const found = tags(read(file), names as string[]);
    expect(found.length).toBeGreaterThan(0);
    for (const t of found) expect(t, t).toContain("prefetch={false}");
  });

  it("keeps prefetch on the public site's primary navigation", () => {
    // K-888 moved the row into NavGroups (components/NavGroup.tsx), which renders each top-level
    // link with the shared NavLink; neither sets `prefetch={false}`.
    const layout = read("app/(public)/layout.tsx");
    const nav = read("components/NavGroup.tsx");
    expect(layout).toContain("<NavGroups entries={PUBLIC_NAV}");
    expect(nav).toContain("<NavLink href={entry.href}>");
    expect(nav).not.toMatch(/NavLink[^>]*prefetch=\{false\}/);
    expect(NavLink).toBeTruthy();
  });
});
