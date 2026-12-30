# 0042 Side panel and tabs

## Context

K-35 adds a side panel that opens a person, committee, or bill over the current page, and a tabs component with counts. The design spec (sections 4, 5, 7, and 10) describes how they look. It does not say how the panel gets its content on OpenNext and Workers, how it uses the address bar, or which pages get tabs.

## Decision

- **Content comes from a server function.** `lib/actions/panel.tsx` is a `"use server"` function, `loadPanel(path)`, that returns rendered JSX. It reads through the same cached loaders as the full page (`lib/data/pageLoads.ts`), so the panel and the page share one `sharedRead` entry and no extra query runs. We did not use intercepting or parallel routes. They need a parallel slot in every layout that can open a panel, they render twice on a hard load, and their soft-navigation behaviour on OpenNext has known gaps. One function is simpler and works the same in dev and on Workers.
- **Public panels hold no user data.** The person, committee, and bill panels call only the shared public loaders, under the rules in decision 0035. The workspace bill panel calls `currentUserId()` and `inWorkspace(..., { readOnly: true })`, which applies the session check, the workspace filter, and row-level security. An unknown workspace or bill returns "not available".
- **The address.** An open panel adds `?panel=<path>` to the current URL with `history.pushState`, and marks the entry `{ kestrelPanel: true }`. Back closes the panel. Esc, the close button, and a click on the scrim go back when the entry is ours, and replace the entry otherwise (a panel opened from a pasted link). A link followed inside the panel replaces the entry, so one Back always closes the panel. Loading a URL with `?panel=` opens the panel on top of the page.
- **Which clicks open it.** A capture-phase click listener on the document opens the panel for a plain left click on a same-origin link to `/people/<id>`, `/committees/<id>`, `/bills/<state>/<session>/<id>`, or `/w/<ws>/bills/<id>`. The link stays a real `<a href>`. Cmd, Ctrl, Shift, Alt, middle, and right clicks are not touched, so they open the full page as the browser normally would. A link inside `[data-no-panel]`, or with `target` or `download`, is not intercepted. A table row marked `data-panel-row` opens its first link when the click lands outside a control. Cmd-click or middle-click on a row opens that link in a new tab. Only `BillTable` rows carry the marker for now.
- **Hook for keys.** `useSidePanel()` returns `{ current, open, close }`, so a later J/K/Enter feature can open the panel without a click.
- **Look.** The panel is 480 px wide on `--surface`, with a 2 px ink rule under the head and a 22 px serif heading. It slides in over 200 ms, and nothing moves under `prefers-reduced-motion`. At 640 px and below it is a full-width sheet. Design spec section 3 lists `--surface` for the side panel, and the scrim separates it from the page. A new `--scrim` token dims the page.
- **Tabs.** `components/Tabs.tsx` renders every panel on the server and hides all but one, so switching a tab redraws nothing else and keeps the scroll position. The chosen tab is in a query parameter (`tab` by default), and each tab is a real link. A click adds a history entry, so Back returns to the previous tab. Arrow keys, Home, and End follow the WAI-ARIA pattern with automatic activation, and replace the entry so walking the tabs does not fill the history.
- **Where tabs appear.** Only the workspace bill page uses tabs: History, Text, Votes, and Amendment drafts. The timeline chart stays above them. When the address has a `from` or `to` comparison, Text is the default tab. Section 7 names no other tabs. The view switch on list pages is a segmented control, so it stays as it is.

## Consequence

- Next.js server functions from one client run one at a time. A second panel opened while the first is loading waits for it. The panel keeps a small in-memory cache, so going back and forth costs nothing.
- A new kind of panel needs a pattern in `lib/panel.ts`, a branch in `loadPanel`, and a view in `components/PanelViews.tsx`.
- Other workspace tables and Board cards can opt in by adding `data-panel-row` to a row.
- Links to `/votes/<id>` still open the full page. A vote panel can be added later.
