# 0897. Scroll edge fade, the search row, and what the site search reaches

- Date: 2026-12-23
- Task: K-1026. Builds on decisions 0041 (global search), 0842 (rules pages), 0840 (public lobbying
  pages) and K-946's scroll cue.

## Context

K-946's scroll cue hid its edge shadows with covers painted in the band's colour. On a white band or
box they showed as cream strips even when nothing scrolled. In the search dialog the highlighted
bill row's shade stopped where Track began. "Microsoft" and "Boeing" took 4 s and silently lost the
statutes group: with no state, the statute heading probe walked the jurisdiction index over 1.8 M rows
until the 3 s limit. The search did not read rule citations or register numbers as such, required the
whole phrase in a filing, crowded code sections out with filings, and knew nothing of lobbying issues
or Kestrel's own pages.

## Decision

- **Edge fade.** `.scroll-x` sets no background. A `mask-image` gradient fades each edge by two
  registered lengths (`--scroll-fade-l`, `--scroll-fade-r`, 0 by default) that a `scroll(self x)`
  timeline animates inside `@supports`: right only at the start, left only at the end, both between.
  A scroller that does not overflow has an inactive timeline, so no fade. With reduced motion (the
  site rule stops every animation), in print and in forced colours the mask is off; the scrollbar
  stays. A scroller holding a menu (`.pick-menu`, or an expanded control) drops the mask. The bill
  page's and workspace's copies of the old covers are gone.
- **Home table.** The hearings table's date, time and legislature may wrap, so it fits its column at
  1440 px with the same text size.
- **Search row.** `.search-row` is positioned; the option spans the row with right padding for
  Track; Track sits absolutely 12 px from the right, centred, with its own fill and a visible hover
  on the shaded row, 44 px tall below 768 px. The listbox and the glide are unchanged.
- **Statutes.** With no state, the heading branch writes `(jurisdiction_id || '') = any($1)`, so
  the planner uses `statute_search_heading` (14 ms for "boeing", 69 ms for "tax" on production).
  With a state the plain form stays.
- **Savepoints.** `groupRunner` sends a group's savepoint with its first query only, the previous
  release in the same statement (`release savepoint a; savepoint b`). A group costs one trip more than
  its reads, a group that reads nothing costs nothing, and a failed group rolls back to its own
  savepoint and logs its name and SQLSTATE with `console.error`, never the query.
- **Rule citations.** A bare WAC number, `WAC 296-128-010`, `40 CFR 60`, `40 CFR part 60` and
  `29 CFR 13.5` become prefix probes on `rule_nodes_cite`, OR'd so each is an index scan; the exact
  cite ranks first. `CFR 13.5` with no title is not read: no index serves a cite by its end.
- **Register numbers.** `WSR 26-24-076`, `WSR 26-24`, `26-24-076` and `2026-25505` become a text
  query on the number's own tokens (`'26':A & '-24':A & '-076':*A`), so `search @@` on
  `rule_filings_search` decides; the old whole-phrase condition is gone. An exact number, then a
  title holding the whole phrase, ranks first. When filings and code sections both match, both show:
  sections keep at least half the rows they can fill.
- **Lobbying issues.** The lobbying statement also reads the newest period's stored issue labels per
  place (`core.lobby_sources`, then one primary-key probe of `lobby_jurisdiction_periods` each) and
  offers up to two issues whose label has a word starting with the text, linked with `lobbyHref` to
  `/lobbying?j=..&issue=..`. Still one statement (K-978).
- **Pages.** A "Pages" group, matched in code: Connections, Lobbying, Agency rules, Statutes and
  codes, Topic comparison, Hearings, Executive orders, Dashboards, Compare, each by name or a few
  plain words at a word start, three letters or more. It follows Bills, or leads when the text is a
  page's exact name. Inside a workspace the topic comparison opens the workspace's own page.
- **Order and links.** An organization whose name starts with the text puts Lobbying straight after
  Bills; otherwise it stays last. The see-all links, now with "Search lobbying", share one wrapping row.
- **Copy.** The placeholder and hint are the K-1026 copy brief's, word for word; the field's label
  names what the search covers.

## Consequence

- No index, migration or limit changed. Every new read is an index probe or a bounded scan (filing
  candidates are capped at 400 before ordering).
- A browser without scroll timelines shows no fade, only the scrollbar.
- A lost group now shows in the logs by name.

## Review follow-up (2026-12-23)

An independent review found the rule and lobbying reads unbounded or unstable at production size.
Each fix was measured with EXPLAIN (ANALYZE, BUFFERS) on a scratch database seeded at production
size (240,550 `rule_nodes`, 300,000 `rule_filings`, 150,000 lobbying organizations and 150,000
lobbyists, skewed vocabulary); the plans are in the K-1026 pull request.

- **Bounded, ranked rule probes.** Code nodes come from separate probes, each stopping at 60 rows:
  the exact cite (equality on `rule_nodes_cite`), its own children, and the typed prefix (each a
  walk of `rule_nodes_cite` in its own order, `order by lower(n.cite) using ~<~`), and headings
  (`rule_nodes_heading`). Only those candidates are ranked: exact, children, prefix, heading. The
  heading probe is ordered (`sort_key`): with a bare `LIMIT` the planner chose a sequential scan that
  expected to stop early, and for "WAC" it read all 240,550 rows (388 ms). Ordered, it takes 0.2 ms.
- **Citation ranks.** "40 CFR 6" reads part 6 exactly, then its children ("40 cfr part 6 " and the
  sections "40 cfr 6."), then the plain prefix, so parts 60 and 61 never lead. A WAC chapter's
  children are "wac 296-128-…", and "40 CFR" alone reads the title and its parts.
- **Newest filings, never physical order.** Word matches come from each jurisdiction's newest 2,000
  filings, read through `rule_filings_published` in its own order. The whole-table probes
  (`rule_filings_title_trgm`, `rule_filings_search`) run only when that window holds too few, which
  means the word is rare and the index gives few rows. "tax", which matches about 43,000 filings,
  dropped from 110 ms and 71,000 buffers to 10 ms. Exact register numbers still probe
  `rule_filings_search`.
- **Short words.** In the rule search, a word of one or two letters is a whole
  word, never a prefix (`searchTsQuery`), so "wa" cannot expand across the index.
- **Three letters for lobbying.** The lobbying names have only trigram indexes, which a two-letter
  pattern cannot use, so the lobbying search reads nothing under three letters (issues already
  needed three). Two-letter agency searches use `agencies_name_prefix`, as decision 0844 item 15
  says. Legislator and committee names keep their two-letter substring match: those tables hold
  tens of thousands of rows, not millions.
- **Links that reproduce the match.** An issue link names the period its label was read from. The
  dialog's "Search lobbying" opens the list only where it shows the match again: an issue in its
  period, or an organization whose name holds the text, in the place and period it last reported
  (one primary-key probe of `lobby_org_periods`). It shows no link for lobbyists alone. "Search rule
  filings" opens the rules list in the first filing's jurisdiction, and no link for a register
  number or a code section, which that list cannot find.
