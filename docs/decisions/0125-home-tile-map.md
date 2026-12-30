# 0125 Home tile map, short lists that say what they leave out, and the hearings switcher

## Context

The 2026-11-25 live-site user test (F-16, F-17, N-04, N-10, N-17) found that:

- the home page's "Other legislatures" list included Washington, the home state, and "United
  States". It missed Georgia, Mississippi, and Oklahoma, and it did not match the `/dashboards`
  table;
- the list had no source line;
- the home hearings stop at 8 rows and the floor votes at 6 without saying so;
- the `/hearings` legislature switcher was a link list, and its title did not name the legislature.

Design spec section 9 puts "other states on the tile map" on the home page. Decision 0061 defined
that tile layout (`apps/web/lib/stateTiles.ts`, a 12 by 8 grid). Decision 0082 then moved the
`/dashboards` map to MapLibre and dropped the file. The spec does not say which legislatures the
home map shows, what each tile links to, or how the floor votes list says what it leaves out when
no page lists every floor vote.

## Decision

- **The home page shows a tile map.** `lib/stateTiles.ts` is back with decision 0061's layout. The
  home page draws it as a CSS grid of squares, not as SVG and not with MapLibre. It needs no
  script, no tiles, and no WebGL.
- **The map uses the same data as the `/dashboards` table.** It calls `legislatures()` under the same
  cache key (`["legislatures"]`), so the two pages always agree. A legislature is listed when the
  table shows figures for it rather than "Not loaded yet" (`figures.introduced` is set). The home
  state is left out, because the page above it covers that state. Congress comes first as a link
  named "Congress". Each loaded state's square shows its two-letter abbreviation, is named by
  the state's full name, and links to that state's bills (`/bills?state=xx`), as the old list
  did. The home state's square and the squares of states with nothing loaded stay empty and
  unlinked, and screen readers skip them, so the map keeps the country's shape.
- **Source line.** The panel cites the summary panels' sources for the legislatures it shows,
  newest first. With none loaded, it says "No source is recorded yet."
- **Short lists say what they leave out.** Under the home hearings table, a line gives the number
  shown and the total, and links to `/hearings`. Under the floor votes table, a line gives the
  number shown and the count of every recorded floor roll call that the list could show (all loaded
  sessions). No public page lists every floor vote, so this line has no link. A floor votes list
  page is a new public route, and that is the owner's call.
- **`/hearings` names its legislature.** The h1 and the title say "Hearings in {Washington |
  Congress}", and the eyebrow line is gone, so the name appears once. The switcher is a
  `MenuSelect` in the head's actions, in a GET form that submits on a choice, with a `<noscript>`
  "Show" button (decision 0067). For Congress, which sits in no single state, the time note names
  only the zone.

Neon wrote the new words: the hearings titles, "No hearings are scheduled.", the two "Showing …"
lines, "See all hearings", "Other states with bills loaded", "No other legislature has bills
loaded yet.", and the sentence-case empty cells.

## Consequence

The home page makes one more cached read, the one `/dashboards` already makes. A state appears on
the home map once its dashboard summary is counted. Decision 0016's Makeup note about trifecta
status stays, because removing it is the owner's call.
