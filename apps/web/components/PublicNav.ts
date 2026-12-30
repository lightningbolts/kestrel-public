// The public site's navigation (design spec section 9; decisions 0789, 0598, 0055, 0047).
// The header row above 1240 px and the phone Menu below it are built from this one list, so the two
// cannot drift apart. A group opens a NavGroup popover on the desktop; in the Menu its pages sit
// under a small heading in the same order.
export type PublicNavItem = {
  readonly href: string;
  readonly label: string;
  /** One line under the card title in the desktop popover. */
  readonly desc: string;
  /** A fuller label where the phone Menu has room for it (K-605). */
  readonly menuLabel?: string;
};

export type PublicNavGroup = {
  readonly kind: "group";
  readonly label: string;
  /** The group's own page, when one exists (Law). Groups without an overview open from a button. */
  readonly href?: string;
  readonly ariaLabel: string;
  readonly items: readonly PublicNavItem[];
};

export type PublicNavLink = {
  readonly kind: "link";
  readonly href: string;
  readonly label: string;
};

export type PublicNavEntry = PublicNavLink | PublicNavGroup;

export type MenuSection = {
  /** A small heading over a group of links. */
  readonly heading?: string;
  readonly items: readonly (readonly [href: string, label: string])[];
};

// /committees has no index page, only /committees/[id], so it is left out until one exists.
export const PUBLIC_NAV: readonly PublicNavEntry[] = [
  { kind: "link", href: "/", label: "Home" },
  {
    kind: "group",
    label: "Legislators",
    ariaLabel: "Legislators sections",
    items: [
      {
        href: "/reps",
        label: "Your legislators",
        desc: "Your legislative and congressional districts, and who represents you",
      },
      {
        href: "/people",
        label: "People",
        desc: "Every state legislator and member of Congress, filtered by state, chamber, and party",
      },
    ],
  },
  {
    kind: "group",
    label: "Law",
    href: "/law",
    ariaLabel: "Law sections",
    items: [
      {
        href: "/bills",
        label: "Bills",
        desc: "Legislation across all 50 states, D.C., Puerto Rico, and Congress",
      },
      {
        href: "/votes",
        label: "Floor votes",
        desc: "Every floor roll call, with the result and the Aye and Nay count",
      },
      {
        href: "/hearings",
        label: "Hearings",
        desc: "Upcoming and past committee schedules, agendas, and sign-ins",
      },
      {
        href: "/executive-orders",
        label: "Orders",
        menuLabel: "Executive orders",
        desc: "Presidential and gubernatorial executive orders with full text",
      },
      {
        href: "/statutes",
        label: "Statutes",
        desc: "Current state codes and the U.S. Code linked to active bills",
      },
      {
        href: "/rules",
        label: "Rules",
        desc: "Agency rulemaking, the Washington Administrative Code, and open comment periods",
      },
      {
        href: "/lobbying",
        label: "Lobbying",
        desc: "Who lobbies Congress and states, with spending and bills where reported",
      },
    ],
  },
  {
    kind: "group",
    label: "Explore",
    ariaLabel: "Explore sections",
    items: [
      {
        href: "/dashboards",
        label: "Dashboards",
        desc: "Bills, party makeup, committees, and roll calls for each legislature and Congress",
      },
      {
        href: "/connections",
        label: "Connections",
        desc: "See how bills, legislators, votes, lobbying, rules, and laws connect",
      },
      {
        href: "/civic",
        label: "Civic tools",
        desc: "Contact your legislators, testify on a bill, and follow how a bill becomes law",
      },
    ],
  },
  { kind: "link", href: "/for-organizations", label: "For organizations" },
];

/** The phone Menu's sections: the same pages, grouped under small headings in row order. */
export function menuSections(nav: readonly PublicNavEntry[] = PUBLIC_NAV): MenuSection[] {
  const out: MenuSection[] = [];
  for (const entry of nav) {
    if (entry.kind === "link") {
      out.push({ items: [[entry.href, entry.label]] });
      continue;
    }
    const items: [string, string][] = [];
    if (entry.href) items.push([entry.href, entry.label === "Law" ? "Law overview" : entry.label]);
    for (const item of entry.items) items.push([item.href, item.menuLabel ?? item.label]);
    out.push({ heading: entry.label, items });
  }
  return out;
}
