import { tilesUrl } from "@/lib/map/tiles";
import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { DM_Sans, JetBrains_Mono, Source_Serif_4 } from "next/font/google";
import "./globals.css";
import "./styles/people.css";
import "./styles/votes.css";
import "./styles/bills.css";
import "./styles/bill-page.css";
// The workspace stylesheets load from the workspace and account layouts, not here (K-940, decision 0841).
import "./styles/controls.css";
import "./styles/home.css";
import "./styles/dashboards.css";
import "./styles/reveal.css";
// K-964: the site's own check boxes, radios, sliders, progress bars, file buttons, tooltip and field errors.
import "./styles/themed.css";
import "./styles/utilities.css";
import { siteUrl } from "@/lib/site";
import { THEME_SCRIPT } from "@/lib/theme";
import { REVEAL_SCRIPT } from "@/lib/reveal";
import { ASSET_RELOAD_SCRIPT } from "@/lib/assetReload";
import { KEEP_SCROLL_SCRIPT } from "@/lib/keepScroll";
import { HELD_SCRIPT } from "@/lib/heldHeights";
import { TOGGLE_GUARD_SCRIPT } from "@/lib/toggleGuard";
import { SidePanelHost } from "@/components/SidePanel";
import { ToggleGuard } from "@/components/ToggleGuard";
import { NavWatch } from "@/components/BackLink";
import { AssistantShell } from "@/lib/workspace-slots/client";
import { ToastHost } from "@/components/Toast";
import { OwnControls } from "@/components/OwnControls";

export const metadata: Metadata = {
  metadataBase: new URL(siteUrl()),
  title: { default: "Kestrel", template: "%s, Kestrel" },
  description:
    "Kestrel tracks all 50 state legislatures, D.C., Puerto Rico, and Congress: bills, hearings, roll call votes, and who represents you.",
  applicationName: "Kestrel",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f4f2ee" },
    { media: "(prefers-color-scheme: dark)", color: "#14181e" },
  ],
};

// The same three families the Google Fonts stylesheet loaded, now fetched at build time and served
// from the site itself (K-325, decision 0398): no stylesheet from another host blocks the first
// paint, and each face has a metric-matched fallback so text does not jump when it arrives. The
// Latin files are preloaded; the other subsets load only for a page that uses their letters.
const sans = DM_Sans({ subsets: ["latin"], axes: ["opsz"], display: "swap", variable: "--font-sans" });
const serif = Source_Serif_4({ subsets: ["latin"], axes: ["opsz"], display: "swap", variable: "--font-serif" });
const mono = JetBrains_Mono({ subsets: ["latin"], weight: "600", display: "swap", variable: "--font-mono" });

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The theme script sets data-theme before first paint, so the attribute differs from the server's.
    <html lang="en" className={`${sans.variable} ${serif.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
        {/* A page whose script went missing during a deploy loads again (K-1081). */}
        <script dangerouslySetInnerHTML={{ __html: ASSET_RELOAD_SCRIPT }} />
        {/* Arms every skeleton, streamed or not, so content cross-fades in over it (K-476). */}
        <script dangerouslySetInnerHTML={{ __html: REVEAL_SCRIPT }} />
        {/* A view switch that ends in a full page load keeps the reader's place (K-644). */}
        <script dangerouslySetInnerHTML={{ __html: KEEP_SCROLL_SCRIPT }} />
        {/* A Back that reloads a page holds the height of what it loads after mount (K-1029). */}
        <script dangerouslySetInnerHTML={{ __html: HELD_SCRIPT }} />
        {/* A toggle used before the page hydrates waits for the router instead of reloading (K-645). */}
        <script dangerouslySetInnerHTML={{ __html: TOGGLE_GUARD_SCRIPT }} />
      </head>
      <body>
        <a className="skip" href="#main">
          Skip to content
        </a>
        <NavWatch />
        {/* One side panel for every page (decision 0042). */}
        <AssistantShell tilesUrl={tilesUrl()}><SidePanelHost>{children}</SidePanelHost></AssistantShell>
        {/* The toast of an in-place form action (decision 0493). */}
        <ToastHost />
        {/* One tooltip for every title, and the site's line under a refused field (K-964). */}
        <OwnControls />
        {/* Last, so it marks the page hydrated after the rest of the first render (K-645). */}
        <ToggleGuard />
      </body>
    </html>
  );
}
