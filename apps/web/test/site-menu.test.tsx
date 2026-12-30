// K-87 F-42 (decision 0120): at phone widths the public header's section links sit behind a Menu
// button, so the header never scrolls sideways. The menu is a <details> disclosure, so it opens and
// closes without scripts; with scripts it also closes on Esc, its Close button, a followed link, or a
// click outside, and focus goes back to the Menu button. K-888 (decision 0789) groups the same
// pages under small headings and restores the Close button, aria-modal, and panel focus trap of
// decision 0491.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { PUBLIC_NAV, menuSections, type PublicNavGroup } from "@/components/PublicNav";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/bills/wa/2025-2026/1000" }));
const { SiteMenu } = await import("@/components/SiteMenu");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
const layout = read("app/(public)/layout.tsx");
const GROUPS = menuSections();
// Every page link in the desktop row and its popovers, so the Menu is tested with exactly what the layout passes it.
const DESKTOP_HREFS = PUBLIC_NAV.flatMap((entry) =>
  entry.kind === "link" ? [entry.href] : [...(entry.href ? [entry.href] : []), ...entry.items.map((item) => item.href)],
);

describe("public site menu", () => {
  const html = renderToStaticMarkup(<SiteMenu groups={GROUPS} />);

  it("lists the design spec's grouped sections in order", () => {
    expect(GROUPS.map((section) => [section.heading ?? null, section.items.map(([, label]) => label)])).toEqual([
      [null, ["Home"]],
      ["Legislators", ["Your legislators", "People"]],
      ["Law", ["Law overview", "Bills", "Floor votes", "Hearings", "Executive orders", "Statutes", "Rules", "Lobbying"]],
      ["Explore", ["Dashboards", "Connections", "Civic tools"]],
      [null, ["For organizations"]],
    ]);
    const groups = PUBLIC_NAV.filter((entry): entry is PublicNavGroup => entry.kind === "group");
    expect(groups.map((group) => group.label)).toEqual(["Legislators", "Law", "Explore"]);
  });

  it("is a closed <details> disclosure with a Menu button, so it works without scripts", () => {
    expect(html).toMatch(/^<details class="pub-menu"[^>]*>/);
    expect(html).not.toMatch(/<details[^>]*\sopen/);
    expect(html).toMatch(/<summary class="btn pub-menu-btn"[^>]*>Menu<\/summary>/);
  });

  it("opens a named modal dialog that holds every section link and a Close button", () => {
    expect(html).toMatch(/<div[^>]*role="dialog"[^>]*aria-modal="true"[^>]*aria-label="Site menu"/);
    for (const href of DESKTOP_HREFS) expect(html).toContain(`href="${href}"`);
    expect(html.match(/<a /g)).toHaveLength(DESKTOP_HREFS.length);
    expect(html).toMatch(/<button type="button" class="btn pub-menu-close">Close<\/button>/);
    expect(html).toContain('aria-controls="pub-menu-panel"');
    const merged = PUBLIC_NAV.flatMap((entry) =>
      entry.kind === "link" ? [entry.href] : [...(entry.href ? [entry.href] : []), ...entry.items.map((item) => item.href)],
    );
    expect(new Set(merged).size).toBe(merged.length);
  });

  it("marks the reader's own section", () => {
    expect(html).toMatch(/<a [^>]*href="\/bills"[^>]*aria-current="page"|<a [^>]*aria-current="page"[^>]*href="\/bills"/);
    expect(html.match(/aria-current="page"/g)).toHaveLength(1);
  });

  it("closes on Esc and the Close button and puts focus back on the Menu button", () => {
    const src = read("components/SiteMenu.tsx");
    expect(src).toContain('e.key === "Escape"');
    expect(src).toMatch(/summary[\s\S]*\.focus\(/);
    expect(src).toContain("usePathname");
    // Esc works after Tab has moved focus out of the panel (it is not modal).
    expect(src).toContain('document.addEventListener("keydown", onKey)');
    // A followed link closes the menu even when the path does not change (Bills from filtered Bills).
    expect(src).toMatch(/<NavLink href=\{href\} onClick=\{\(\) => close\(false\)\}>/);
    expect(read("components/NavLink.tsx")).toContain("onClick={onClick}");
  });

  it("keeps Tab inside the panel, wrapping between the first link and Close", () => {
    const src = read("components/SiteMenu.tsx");
    expect(src).toContain('querySelectorAll<HTMLElement>(`#${PANEL_ID} a, #${PANEL_ID} button`)');
    expect(src).toMatch(/e\.shiftKey && \(at === first \|\| !d\.contains\(at\)/);
    expect(src).toMatch(/!e\.shiftKey && \(at === last \|\| !d\.contains\(at\)\)/);
  });

  it("scrolls the panel itself on a short screen so every link and Close stay reachable", () => {
    const panel = css.match(/\n\.pub-menu-panel \{[^}]*\}/)?.[0] ?? "";
    expect(panel).toMatch(/max-height: calc\(100dvh - 4rem\)/);
    expect(panel).toMatch(/overflow-y: auto/);
  });

  it("is used by the public layout beside the full row of links", () => {
    // The Menu takes the same pages as the row, grouped under small headings. K-888 moved the row
    // itself into NavGroups (components/NavGroup.tsx), which renders the shared <ul>.
    expect(layout).toContain("const MENU = menuSections();");
    expect(layout).toContain("<SiteMenu groups={MENU} />");
    expect(layout).toContain("<NavGroups entries={PUBLIC_NAV} />");
    expect(read("components/NavGroup.tsx")).toContain('<ul className="pub-links">');
  });

  it("keeps For organizations in the signed-in row too, since the grouped row fits, and in the menu (decision 0789)", () => {
    expect(css).not.toContain(".pub-nav:has(.avatar-menu) .pub-links li:has(> a[href=\"/for-organizations\"])");
    expect(html).toContain('href="/for-organizations"');
  });

  it("swaps the row for the menu below 1240 px instead of scrolling the row sideways", () => {
    // Decision 0598 moved the breakpoint to 1240; at 1240 the grouped row fits on one line (K-888).
    const phone = css.match(/@media \(max-width: 1239px\) \{\s*\.pub-nav[\s\S]*?\n\}/)?.[0] ?? "";
    expect(phone).toMatch(/\.pub-links \{[^}]*display: none/);
    expect(phone).toMatch(/\.pub-menu \{[^}]*display: block/);
    expect(css).toMatch(/\n\.pub-menu \{[^}]*display: none/);
    expect(css).not.toMatch(/\.pub-nav ul \{[^}]*overflow-x: auto/);
    // Without scripts the Menu button closes the menu itself; the Close button needs scripts.
    expect(css).toMatch(/\.pub-menu-close \{[^}]*display: none/);
    expect(css).toMatch(/@media \(scripting: enabled\) \{\s*\.pub-menu-close \{[^}]*display: inline-flex/);
  });
});

describe("public site menu highlight", () => {
  // The owner asked (2026-12-04) for the phone Menu to slide its highlight between links as the
  // dropdown menus do (lib/glide.ts, decision 0516).
  it("slides one highlight between the links, as the dropdown menus do", () => {
    expect(read("components/SiteMenu.tsx")).toMatch(/useHoverGlide\(ref, "a", "\.pub-menu-panel ul"\)/);
    const rule = (sel: string) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1]!.split(",").map((s) => s.trim()).includes(sel)).map((m) => m[2]!).join("");
    expect(rule(".pub-menu-panel ul::before")).toMatch(/transform: translate\(var\(--glide-x, 0\), var\(--glide-y, 0\)\)/);
    expect(rule(".pub-menu-panel ul::before")).toMatch(/transition: transform 200ms/);
    expect(rule('.pub-menu-panel ul[data-glide="on"]::before')).toMatch(/opacity: 1/);
    expect(rule(".pub-menu-panel ul")).toMatch(/position: relative/);
    // Under reduced motion the highlight jumps instead of sliding.
    expect(css).toMatch(/prefers-reduced-motion: reduce\) \{[^}]*\.pub-menu-panel ul::before[^}]*transition: none/);
  });
});
