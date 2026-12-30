# 0795 Connections explorer: clear controls, a line legend, and cross-state scope

- Date: 2026-12-19
- Task: K-892. Builds on K-891 / decision 0794 (the shared `lib/graph/` controls and the
  connections edge labels), K-889 / decision 0790 (the connections explorer on the shared engine),
  and K-884 / decision 0787 (the universal connections explorer), and AGENTS.md section 8 (party
  colors, say it once, stable layout, plain words).

## Context

The connections explorer's controls read as a pile of buttons: the five edge-type filters are solid
navy primary pills (five calls to action, with on/off unclear), "Collapse all" floats alone, and the
side panel mixes outlined and primary buttons that wrap onto two rows in a different order per node
kind. Nothing says what a dot's color, a line's style, or a number means, so a first-time reader
cannot tell what the web is showing. Connections also stay within one state, even though
`core.related_bills` and `core.statute_references` already store cross-state pairs.

## Decision

1. **One toolbar that wraps cleanly.** Row one: the View segmented control (Web, Tree, Table), the
   Scope segmented control (This state, All states), and Expand all / Collapse all as a pair of
   secondary (ghost) buttons. Row two: the connection-type filters as toggle chips, not primary
   buttons. Each chip draws a 20×8 inline SVG swatch of its edge kind's stroke and dash from the
   same constants the canvas uses, then its label and a count of that kind's edges in the loaded
   graph; pressed is filled `--raised` with ink text and a check, unpressed is paper with the second
   ink, `aria-pressed` marks the state, and the check slot is reserved so a chip never changes width.
   The chips are the line legend (say it once): there is no separate edge legend.
2. **Node legend, one quiet line.** Under the chips: small dots for Bill (`--s2`), Legislator with
   the party dots (`--dem`, `--rep`, `--ind`; "blue Democrat, red Republican, gray other"),
   Committee (`--muted`), and Statute (`--s3`), exactly the canvas colors from the theme readers,
   plus "Number on a line: similarity or bills in common." One line; it wraps on phones. The help
   line under the canvas stays the only how-to.
3. **Side panel actions, one fixed order.** Open page (primary), then Center here, Expand/Collapse,
   and Pin/Unpin as the same small secondary buttons, on one row that wraps only at narrow widths.
   A button that does not apply is omitted, never shown disabled, and the order never changes; a
   toggled label reserves the wider label's width so the row never shifts.
4. **Cross-state scope, in the URL as `scope=all` (default `state`).** `GET /api/connections?scope=`
   passes the scope to the loader, and the path finder honors it. Under `all`, each kind adds its
   own quota of cross-state records so they are not crowded out: bills add other-state similar bills
   (up to 8, similarity ≥ 0.5, "Other state, 71%"), legislators add other-state legislators who
   sponsor similar bills (top 8, "N similar bills"), committees add other-state committees that heard
   similar bills (top 6, "N similar bills"), and statutes add references to other jurisdictions'
   statutes. Each query runs under the existing 3-second statement timeout and `safeQuery`, over the
   existing indexes (`related_bills` primary key and `related_bills_related`, `bill_sponsors` by bill
   and person, `statute_references` by `(jurisdiction_id, from_cite)`). The API returns
   `scopeAvailable`; when it is false the Scope control is hidden, not disabled. Empty states are
   plain words drawn in the canvas area without collapsing its height.

## Consequence

- The five filter chips replace the primary pills and double as the line legend, so a reader can see
  what each edge kind means and how many of each the current graph holds.
- `scope=all` reveals cross-state similarity for bills, legislators, committees, and statutes on the
  existing indexed core reads, with no new tables or migrations.
- The side panel action row is identical for every node kind, and the toolbar keeps its two rows at
  every width.
