# 0603 Four ways to read a code, with a workspace overlay

- Date: 2026-12-06
- Task: K-562. Builds on K-168 and decision 0599 (the RCW pages), K-561 and decision 0602 (the
  deeper levels, `section_count`, `core.statute_references`, and `core.statute_activity`), decision
  0447 (the design tokens and bands), and AGENTS.md rules 15, 16, and 25.

## Context

Kestrel has the law's shape (title, chapter, and section rows; the sections under each node), the
text, the bills that change each section, the cites one section names, and a per-session activity
rollup. The owner wants a reader to see the shape of a code, not only a table: a tree map, an
icicle, an outline, and a web-like expanded tree, with pending bills overlaid. No incumbent renders
a whole code this way, so these views are the differentiator. The data must stay cheap: a page may
not aggregate the bill links when it opens (rule 25), so the views read `section_count` and
`core.statute_activity`, and the workspace overlay reads only the bill ids that workspace tracks.

## Decision

1. **Addresses.** Every structural page carries `?view=treemap|icicle|outline|web` (the tree map is
   the default) and, in a workspace, `?mine=1`. The segmented control writes both into the address,
   so a view is linkable, the browser's Back works, and the server draws it with scripts off. A
   drill-in block and the "Read this as an outline instead" link keep the chosen view.
2. **Tree map.** The server computes a squarified layout (`lib/statutes/views.ts`) for the current
   node's direct children, area being `section_count` (one for a section), and renders plain SVG.
   Shade comes from `core.statute_activity` for the current session (`--s1` to `--s4`, never party
   colours), with a stepped legend that names each bin's range. Nothing aggregates
   `core.statute_bill_links` on a request. Blocks link to the child's page in the same view.
3. **Icicle.** The same two-level subtree (children and their children) is laid out as horizontal
   bands by the server, with the same shade and legend. The read is bounded by a node limit
   (700); a partial branch says so instead of pretending to be complete.
4. **Outline.** `<details>` nested lists, each row with the heading, its section count, and its
   bill count linked to the bills behind it. It needs no script and is the fallback the web view
   renders before its layout runs (so a reader with scripts off sees the outline).
5. **Web.** The only browser-laid view. Nodes are the current node's children; a node with fetched
   children expands in place (Enter or a click), a leaf links to its page. "Tree" is a radial
   layout; "References" runs a small deterministic force layout (repulsion, tree springs, and
   `core.statute_references` edges). "Bills" adds neutral bill nodes that link to the bill page.
   Nodes on screen are capped at 300 and the view says when the cap is hit. A reader who prefers
   reduced motion gets the settled layout at once, with no animation.
6. **Section page.** It adds "Bills amending this section this session" (from the links, filtered
   to the current session), then "Cites" and "Cited by" from `core.statute_references`, each with a
   count and a source line. Earlier all-session bills stay in their own disclosure-like section.
7. **Workspace overlay.** A signed-in reader's current workspace (the `kestrel_ws` cookie when it
   names a workspace they belong to, else their first by name) shades the maps by the bills that
   workspace tracks in the current session, with the workspace's own position (a client's position
   is not the workspace's): navy support, amber oppose, pale blue no position. The read runs through
   `inWorkspace` in `lib/db` (rules 15 and 16) and never through the shared cache. The overlay's
   legend counts the tracked bills behind the view and links to them.
8. **U.S. Code.** `/law/us` joins the code registry with the same pages and views; a U.S. cite keeps
   its spaces in the address (`/law/us/42%20U.S.C.%201983`), so one validator can name the exact
   stored cite. Until the first `us-code` read lands, `/law/us` says the code is not loaded rather
   than showing mock rows.
9. **Under 20 bills.** A chart with fewer than 20 bills behind its shading is a table instead
   (AGENTS.md section 8). The page states why. This applies to the tree map, the icicle, and the
   workspace overlay alike.
10. **No new dependency.** The squarify and icicle layouts are small pure functions (the task named
    `d3-hierarchy` and `d3-force` as acceptable, not required), and the web's force layout is a
    short deterministic loop. Keeping them in the repo avoids a build-time dependency and makes
    the layout testable without a browser.

## Consequences

- The law pages now pass the current session into `statuteChildren` and read
  `core.statute_activity`; the old all-session link count remains only for a caller that asks for
  it, so the existing K-168 read test keeps its meaning.
- The U.S. Code shows the same views when its first read lands; no ingestion or schema change is
  needed here.
- The web view's cap and two-level fetch are the only place a reader can reach a node whose
  children are not in the page; the node links to its own page, where the views start again.
- A workspace with no positions still gets the tracked-bill shading, in pale blue, and the legend
  says "No position".
