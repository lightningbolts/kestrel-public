// K-888: public navigation groups its pages behind three popovers (Legislators, Law, Explore)
// above 1240 px and groups the same pages under small headings in the phone Menu, with the Close
// button, aria-modal, and panel focus trap of decision 0491 restored.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { PUBLIC_NAV, menuSections, type PublicNavGroup } from "@/components/PublicNav";

vi.mock("next/navigation", () => ({ usePathname: () => "/bills" }));
const { SiteMenu } = await import("@/components/SiteMenu");
const { NavGroup } = await import("@/components/NavGroup");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const layout = read("app/(public)/layout.tsx");
const menuSource = read("components/SiteMenu.tsx");
const groupSource = read("components/NavGroup.tsx");
const css = read("app/globals.css").replace(/\/\*[\s\S]*?\*\//g, "");

const groups = PUBLIC_NAV.filter((e): e is PublicNavGroup => e.kind === "group");
const desktopHrefs = PUBLIC_NAV.flatMap((entry) =>
  entry.kind === "link" ? [entry.href] : [...(entry.href ? [entry.href] : []), ...entry.items.map((item) => item.href)],
);
const menu = menuSections();
const menuHrefs = menu.flatMap((section) => section.items.map(([href]) => href));

describe("the grouped public navigation", () => {
  it("has the new top-level row: Home, Legislators, Law, Explore, For organizations", () => {
    expect(PUBLIC_NAV.map((entry) => entry.label)).toEqual([
      "Home",
      "Legislators",
      "Law",
      "Explore",
      "For organizations",
    ]);
    expect(PUBLIC_NAV).toMatchObject([
      { kind: "link", href: "/" },
      { kind: "group", label: "Legislators" },
      { kind: "group", label: "Law", href: "/law" },
      { kind: "group", label: "Explore" },
      { kind: "link", href: "/for-organizations", label: "For organizations" },
    ]);
  });

  it("lists each group's pages in order, leaving out the unbuilt committees index and moving Connections to Explore", () => {
    const byLabel = Object.fromEntries(groups.map((group) => [group.label, group.items.map((item) => [item.href, item.label])]));
    expect(byLabel.Legislators).toEqual([
      ["/reps", "Your legislators"],
      ["/people", "People"],
    ]);
    expect(byLabel.Law).toEqual([
      ["/bills", "Bills"],
      ["/votes", "Floor votes"],
      ["/hearings", "Hearings"],
      ["/executive-orders", "Orders"],
      ["/statutes", "Statutes"],
      ["/rules", "Rules"],
      ["/lobbying", "Lobbying"],
    ]);
    expect(byLabel.Explore).toEqual([
      ["/dashboards", "Dashboards"],
      ["/connections", "Connections"],
      ["/civic", "Civic tools"],
    ]);
    expect(desktopHrefs.some((href) => href.startsWith("/committees"))).toBe(false);
  });

  it("puts every href in the row and its popovers once, with /connections once", () => {
    expect(new Set(desktopHrefs).size).toBe(desktopHrefs.length);
    expect(desktopHrefs.filter((href) => href === "/connections")).toHaveLength(1);
    // The Law trigger is the only /law link: Statutes has its own page (K-1232).
    expect(desktopHrefs.filter((href) => href.split(/[?#]/)[0] === "/law")).toHaveLength(1);
    expect(desktopHrefs.filter((href) => href === "/law")).toHaveLength(1);
  });

  it("keeps one-line descriptions on every popover item", () => {
    for (const group of groups) {
      for (const item of group.items) {
        expect(item.desc.length, item.label).toBeGreaterThan(10);
        expect(item.desc, item.label).not.toContain("\n");
      }
    }
  });

  it("uses two-column grouped popovers for Law, Legislators and Explore, and no duplicate Law overview card", () => {
    expect(layout).toContain('from "@/components/PublicNav"');
    expect(layout).toContain("<NavGroups entries={PUBLIC_NAV}");
    expect(layout).toContain("<SiteMenu groups={MENU}");
    expect(groupSource).toContain('className="pub-links"');
    expect(groupSource).toContain("entries.map");
    expect(menuSource).not.toContain("law-nav-all");
    expect(groupSource).not.toContain("law-nav-all");
    expect(groupSource).toContain("law-nav-popover");
    expect(groupSource).toContain("law-nav-grid");
  });
});

describe("the shared NavGroup popover", () => {
  it("renders a link trigger when the group has a page and a disclosure trigger otherwise", () => {
    const law = groups.find((g) => g.label === "Law")!;
    const legislators = groups.find((g) => g.label === "Legislators")!;
    const lawHtml = renderToStaticMarkup(
      <NavGroup id="law" label={law.label} href={law.href} ariaLabel={law.ariaLabel} items={law.items} />,
    );
    expect(lawHtml).toMatch(/^<li class="law-nav-item"><a class="law-nav-trigger" aria-expanded="false" aria-current="page" href="\/law"><span class="law-nav-label" data-label="Law">Law<\/span><span class="law-nav-caret" aria-hidden="true"><\/span><\/a><\/li>$/);
    const legHtml = renderToStaticMarkup(
      <NavGroup id="legislators" label={legislators.label} ariaLabel={legislators.ariaLabel} items={legislators.items} />,
    );
    // Without an overview page the trigger is a <details>/<summary> disclosure, so the sections
    // open with scripts off; the script-free list carries every destination.
    expect(legHtml).toMatch(/<details class="law-nav"[^>]*><summary class="law-nav-trigger" aria-expanded="false">/);
    expect(legHtml).toContain("<noscript>");
    expect(legHtml).toContain('href="/reps"');
    expect(legHtml).toContain('href="/people"');
  });

  it("uses the same motion, hover grace, escape, outside click, glide, and active path handling for every group", () => {
    expect(groupSource).toContain("useExitRef(pop)");
    expect(groupSource).toContain('useHoverGlide(item, ".law-nav-card", ".law-nav-grid")');
    expect(groupSource).toContain("const LEAVE_MS = 140");
    expect(groupSource).toMatch(/e\.key !== "Escape"/);
    expect(groupSource).toContain('document.addEventListener("pointerdown", onPointer)');
    expect(groupSource).toContain("usePathname");
    expect(groupSource).toMatch(/onClick=\{\(\) => hide\(true\)\}/);
    expect(groupSource).toContain("onPointerEnter");
    expect(groupSource).toContain("onPointerLeave");
    expect(groupSource).toContain('"aria-expanded": open');
    expect(groupSource).toContain('"aria-current": active ? ("page" as const) : undefined');
    // Active state comes from the trigger route and every item route, with fragments stripped.
    expect(groupSource).toContain('split(/[?#]/)');
  });

  it("opens on hover and keyboard focus, and closes on pointer leave after a grace period", () => {
    expect(groupSource).toContain('e.pointerType !== "touch" && show()');
    expect(groupSource).toContain('if (e.target.matches(":focus-visible")) show();');
    expect(groupSource).toMatch(/setTimeout\(\(\) => closeGroup\(id\), LEAVE_MS\)/);
    expect(groupSource).toMatch(/useEffect\(\(\) => hide\(true\), \[pathname, hide\]\)/);
  });

  it("coordinates one open group across the row and suppresses reopen after Escape restores focus", () => {
    // One open group: NavGroups owns `openId`, and a group is open only when it is that id.
    expect(groupSource).toContain("const [openId, setOpenId] = useState");
    expect(groupSource).toContain("const open = openId === id;");
    // Escape closes and restores focus to the trigger without letting that focus reopen it.
    expect(groupSource).toContain("restoringFocus.current = true;");
    expect(groupSource).toContain("queueMicrotask");
    expect(groupSource).toContain("if (restoringFocus.current) return;");
  });

  it("keeps the reduced-motion, drop-in and fade-out rules for all three popovers", () => {
    expect(css).toMatch(/\.law-nav-popover \{[^}]*animation: drop 120ms var\(--ease\)/);
    expect(css).toMatch(/\.law-nav-popover\[data-closing\] \{ animation: drop-out 120ms var\(--ease\) forwards; pointer-events: none; \}/);
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.law-nav-popover, \.law-nav-popover\[data-closing\] \{ animation: none; \}/);
    expect(css).toMatch(/\.law-nav-grid::before \{[^}]*transition: transform 200ms var\(--ease\)/);
  });
});

describe("the mobile Menu groups the same pages under small headings", () => {
  const html = renderToStaticMarkup(<SiteMenu groups={menu} />);

  it("holds exactly the desktop row and popover hrefs, in the same order", () => {
    expect(menuHrefs).toEqual(desktopHrefs);
    const renderedHrefs = [...html.matchAll(/<a [^>]*href="([^"]+)"/g)].map((m) => m[1]);
    expect(renderedHrefs).toEqual(desktopHrefs);
    expect(renderedHrefs.filter((href) => href === "/connections")).toHaveLength(1);
  });

  it("groups the links under small headings, in order, with Home and For organizations standing alone", () => {
    const headings = [...html.matchAll(/<li class="pub-menu-head">([^<]+)<\/li>/g)].map((m) => m[1]);
    expect(headings).toEqual(["Legislators", "Law", "Explore"]);
    const labels = [...html.matchAll(/<a [^>]*>([^<]+)<\/a>/g)].map((m) => m[1]);
    expect(labels).toEqual(menu.flatMap((section) => section.items.map(([, label]) => label)));
    expect(labels[0]).toBe("Home");
    expect(labels.at(-1)).toBe("For organizations");
    expect(labels).toContain("Executive orders");
    expect(labels).not.toContain("Orders");
    expect(css).toMatch(/\.pub-menu-head \{[^}]*font-size: var\(--text-small\)/);
  });

  it("restores the Close button, aria-modal, and the focus trap inside the panel", () => {
    expect(html).toMatch(/<div id="pub-menu-panel" class="pub-menu-panel" role="dialog" aria-modal="true" aria-label="Site menu">/);
    expect(html).toMatch(/<button type="button" class="btn pub-menu-close">Close<\/button>/);
    expect(menuSource).toContain('role="dialog" aria-modal="true"');
    expect(menuSource).toContain('querySelectorAll<HTMLElement>(`#${PANEL_ID} a, #${PANEL_ID} button`)');
    expect(menuSource).toMatch(/e\.shiftKey && \(at === first \|\| !d\.contains\(at\)/);
    expect(menuSource).toMatch(/!e\.shiftKey && \(at === last \|\| !d\.contains\(at\)\)/);
    expect(menuSource).toContain('button type="button" className="btn pub-menu-close"');
    expect(menuSource).toContain("onClick={() => close(true)}");
    expect(css).toMatch(/\.pub-menu-close \{ display: none; margin: 0 4px 4px; \}/);
    expect(css).toMatch(/@media \(scripting: enabled\) \{\s*\.pub-menu-close \{ display: inline-flex; \}/);
  });

  it("still slides one highlight across the grouped links and closes on followed links and Escape", () => {
    expect(menuSource).toMatch(/useHoverGlide\(ref, "a", "\.pub-menu-panel ul"\)/);
    expect(menuSource).toContain('e.key === "Escape"');
    expect(menuSource).toMatch(/<NavLink href=\{href\} onClick=\{\(\) => close\(false\)\}>/);
  });
});

describe("the 1240 px row and CSS", () => {
  it("moves the links behind the Menu below 1240 px, so the row shows at 1240 and above", () => {
    expect(css).toMatch(/@media \(max-width: 1239px\) \{\s*\.pub-nav nav \{ gap: 12px; \}/);
    expect(css).not.toMatch(/@media \(max-width: 1240px\)/);
    expect(css).toMatch(/\.pub-links \{[^}]*display: flex;[^}]*font-size: var\(--text-control\)/);
    expect(css).not.toMatch(/\.pub-links \{[^}]*flex-wrap: wrap/);
    expect(css).toMatch(/\.pub-links > li > a, \.pub-links \.law-nav-trigger \{ white-space: nowrap; \}/);
  });

  it("styles the disclosure triggers and keeps every popover centered and inside the viewport", () => {
    expect(css).toMatch(/\.pub-links summary\.law-nav-trigger \{[^}]*border: 0;[^}]*background: none;/);
    expect(css).toMatch(/\.pub-links summary\.law-nav-trigger \{[^}]*font-weight: 400;[^}]*list-style: none;/);
    // K-896 replaced K-888's start and end alignment: every popover centers, and slides only to fit.
    expect(css).toMatch(/\.law-nav-popover \{[^}]*left: 50%;[^}]*translate: calc\(-50% \+ var\(--nav-shift, 0px\)\) 0;/);
    expect(css).not.toContain("data-align");
  });

  it("shows For organizations in the signed-in row too, since the new row fits", () => {
    expect(css).not.toContain('.pub-nav:has(.avatar-menu) .pub-links li:has(> a[href="/for-organizations"])');
    expect(layout).not.toContain("MENU_LABELS");
  });
});
