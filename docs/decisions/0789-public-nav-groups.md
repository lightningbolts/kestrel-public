# 0789 Grouped public navigation

## Context

The public header row had grown to twelve links: Home, Your legislators, People, Bills, Law, Hearings,
Floor votes, Orders, Dashboards, Connections, Civic tools, and For organizations. `Connections`
appeared twice (the top-level link and a card in the Law popover), the 1240 px breakpoint still hid
the row at exactly 1240 px, and K-881 removed the phone Menu's Close button and `aria-modal` against
decision 0491. The owner asked for a shorter row that still reaches every page once, and for the
phone Menu to list the same pages grouped under small headings.

## Decision

1. **Top-level row.** Above 1240 px the public row is Home · Legislators ▾ · Law ▾ · Explore ▾ ·
   For organizations. Legislators opens Your legislators (`/reps`) and People (`/people`); the
   Committees link waits until `/committees` has an index page, since today only
   `/committees/[id]` exists. Law (`/law`) opens Bills, Floor votes, Hearings, Orders, and Statutes,
   with Connections removed. Explore opens Dashboards, Connections, and Civic tools. Laws's old
   "Explore all law overview" card is removed because the Law trigger is already `/law`.
2. **One shared popover.** `components/LawNavItem.tsx` becomes `components/NavGroup.tsx`, used by all
   three groups. It keeps the drop-in and fade-out motion, 140 ms pointer-leave grace, Escape and
   outside-click close, hover glide between cards, and active-route mark across its trigger and
   items. A group with an overview page (Law) renders a link trigger that navigates there; its hub
   page links to every section, so Law stays reachable with scripts off. Legislators and Explore
   open from a `<details>`/`<summary>` disclosure (styled as the link trigger, with a `<noscript>`
   list of their sections), so their sections also open with scripts off (design spec section 9).
   `NavGroups` owns which group is open, so opening one closes the rest, and Escape restores focus
   to the trigger without reopening it. Each card keeps a one-line description. Edge popovers align
   to the trigger so they stay inside the viewport.
3. **Phone Menu.** `SiteMenu` takes grouped sections generated from the same `PUBLIC_NAV` list, so
   the row, its popovers, and the Menu cannot drift apart. It lists the same hrefs in the same order
   under small headings for Legislators, Law, and Explore (Home and For organizations stand alone),
   keeping the fuller "Executive orders" and "Law overview" labels where the phone has room. The
   Close button, `aria-modal="true"`, and Tab wrap inside the panel of decision 0491 are restored.
4. **Breakpoint and signed-in row.** The links move behind the Menu below 1240 px
   (`max-width: 1239px`), so the five grouped links fit on one line at 1240 px and above. The shorter
   row also fits For organizations beside Workspace, Search, Ask Kestrel, and the avatar, so the
   signed-in hide rule from decision 0598 is removed; the footer link list is unchanged.

## Consequence

Every public page appears once in the desktop row and its popovers, and once in the phone Menu.
Readers keep the same popover behavior for all three groups. The nav config lives in
`components/PublicNav.ts`; adding a page means adding it there once. The signed-in header still needs
a visual check at 320 to 1440 px because local runs cannot sign in.
