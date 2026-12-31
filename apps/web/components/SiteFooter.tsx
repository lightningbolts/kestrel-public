// The site footer on every page, public and workspace (decision 0205, design spec section 4):
// columns of links to the main public sections, the data statement with the crawler and data
// health pages, the "Open bills in" switch (K-164, decision 0222) and the color scheme switch, and
// the owner line. Every link is a route that exists.
// At 640 px and below the columns fold into one group of <details> accordions (decision 0791);
// above it they stay a plain four-column grid. The bottom row stacks.
import type { ReactNode } from "react";
import { WORKSPACE_ENABLED } from "@/lib/workspace-slots/server";
import { BillOpenSwitch } from "./BillOpenSwitch";
import { FooterGroup } from "./FooterGroup";
import { ThemeToggle } from "./ThemeToggle";
import { PickUpLink } from "./PickUpLink";

export const FOOTER_COLUMNS: { heading: string; links: [string, string][] }[] = [
  {
    heading: "Legislatures",
    links: [
      ["/bills", "Bills"],
      ["/hearings", "Hearings"],
      ["/votes", "Recent floor votes"],
      ["/dashboards", "Dashboards"],
      ["/executive-orders", "Executive orders"],
      ["/law", "Law"],
      ["/statutes", "Statutes"],
      ["/rules", "Rules"],
      ["/lobbying", "Lobbying"],
      ["/connections", "Connections"],
    ],
  },
  {
    heading: "People",
    links: [
      ["/reps", "Your legislators"],
      ["/reps#how-it-works", "Find by address"],
      ["/people", "All legislators"],
    ],
  },
  {
    heading: "Take part",
    links: [
      ["/civic", "Civic tools"],
      ...(WORKSPACE_ENABLED
        ? ([
            ["/for-organizations", "Kestrel for organizations"],
            ["/w", "Your workspaces"],
          ] as [string, string][])
        : []),
    ],
  },
  {
    heading: "About",
    links: [
      ["/bot", "About our crawler"],
      ["/health", "Data health"],
      ["/privacy", "Privacy policy"],
      ["/terms", "Terms of service"],
    ],
  },
];

export function SiteFooter() {
  return (
    <footer className="site-foot">
      <div className="page site-foot-in">
        <nav className="foot-cols" aria-label="Site sections">
          {FOOTER_COLUMNS.map((col) => (
            <FooterGroup key={col.heading} heading={col.heading} links={col.links} />
          ))}
        </nav>
        <div className="foot-row">
          <div className="foot-text">
            <p className="source m-0">
              Kestrel shows only data published by legislatures, Congress, government agencies, and the Census Bureau. Each panel names its
              source and when we last read it.
            </p>
            <p className="source m-0">Kestrel is owned and run by Click Platforms LLC.</p>
            <PickUpLink />
          </div>
          <div className="foot-prefs">
            <BillOpenSwitch />
            <ThemeToggle />
          </div>
        </div>
      </div>
    </footer>
  );
}

/** The layout for pages outside the public and workspace layouts (health, sign-in, invitations): the page, then the footer. */
export function FooterLayout({ children }: { children: ReactNode }) {
  return (
    <>
      {children}
      <SiteFooter />
    </>
  );
}
