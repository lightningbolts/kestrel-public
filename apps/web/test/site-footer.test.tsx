// K-162 (decision 0205): one site footer on every page, public and workspace. Its links go only to
// pages that exist, it carries the data statement, the crawler and data health links, the color
// scheme switch, and the owner line, and the pages outside the shared layouts end with it too.
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { FOOTER_COLUMNS, SiteFooter } from "@/components/SiteFooter";

const APP = join(__dirname, "..", "app");
const read = (path: string) => readFileSync(join(APP, path), "utf8");

/** The page file a footer path renders, in the public group, the workspace, or the app root. */
function pageExists(href: string): boolean {
  const path = href.split("#")[0]!.replace(/^\//, "");
  const candidates = path === "" ? ["(public)/(home)/page.tsx"] : [`(public)/${path}/page.tsx`, `(public)/${path}/(index)/page.tsx`, `${path}/page.tsx`];
  return candidates.some((c) => existsSync(join(APP, c)));
}

describe("site footer", () => {
  const html = renderToStaticMarkup(<SiteFooter />);

  it("links only to pages that exist", () => {
    const hrefs = FOOTER_COLUMNS.flatMap((c) => c.links.map(([href]) => href));
    expect(hrefs.length).toBeGreaterThan(8);
    for (const href of hrefs) expect(pageExists(href), href).toBe(true);
  });

  it("names the main sections, the data pages, and the owner", () => {
    for (const label of ["Bills", "Hearings", "Recent floor votes", "Dashboards", "Executive orders", "Your legislators", "Civic tools", "Kestrel for organizations", "About our crawler", "Data health"]) {
      expect(html).toContain(`>${label}</a>`);
    }
    expect(html).toContain("Kestrel shows only data published by legislatures, Congress, government agencies, and the Census Bureau.");
    expect(html).toContain("Click Platforms LLC");
    expect(html).toContain("Device");
  });

  it("ends every layout and every page outside them", () => {
    for (const layout of ["(public)/layout.tsx", "w/[ws]/layout.tsx", "w/page.tsx"]) expect(read(layout)).toContain("<SiteFooter />");
    // Sign-in, sign-up, invitation, and unsubscribe sit in the public frame with the site header
    // and footer (K-601, finding #21; K-605, finding F41).
    for (const dir of ["sign-in", "sign-up", "invite", "unsubscribe"]) {
      expect(read(`${dir}/layout.tsx`)).toContain('export { default } from "../(public)/layout"');
    }
    // /health uses the public layout, footer included (K-321); /account wraps its page in FooterLayout.
    expect(read("health/layout.tsx")).toContain('export { default } from "../(public)/layout"');
    expect(read("account/layout.tsx")).toContain("<FooterLayout>");
  });
});

describe("civic and for organizations pages", () => {
  // Both pages left their boxes in the redesign: the civic page in K-380 (decision 0451) and For
  // organizations in K-384 (decision 0455). Each keeps its sections under their own heads.
  it("draws each civic part as a section with a head, every other one on a band, with no box", () => {
    const src = read("(public)/civic/page.tsx");
    expect(src.match(/<Part\b/g)?.length).toBe(5);
    expect(src.match(/<Part [^>]*\bband\b/g)?.length).toBe(3);
    expect(src).toContain('<section id={id} className={band ? "pp-sec pp-band" : "pp-sec"} aria-labelledby={`${id}-h`}>');
    expect(src).not.toContain("box pad");
  });

  it("draws For organizations as full-width sections with heads, and no boxes (decision 0857)", () => {
    const src = read("(public)/for-organizations/page.tsx");
    expect(src).toContain("dark-band");
    for (const id of ["law-firms", "connections", "plans", "faq"]) expect(src).toContain(`id="${id}"`);
    expect(src).not.toContain("box pad");
  });
});
