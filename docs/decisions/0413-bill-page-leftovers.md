# 0413 Bill page leftovers: one-chamber lanes, text-diff sources, old version links, summary sources

## Context

The Neon data review of the website (2026-12-01) found four bill page and dashboard details that
decisions 0403 and 0406 had settled elsewhere but not here: the bill history and timeline said
"Governor" for D.C. and drew a "Second chamber" lane for D.C. and Nebraska; the text page's version
diff cited the state `bill-text` source with a null read time, so an unread diff said "last read
time not recorded" and a Congress diff cited the Legislature's website; the bill page sent an old
`?version=` address on to the text page before checking that the address was a bill, and built the
target from the raw parts; and the summary panel and figure pages cited the Census estimates, which
only the residents-per-seat figures use.

## Decision

1. **One chamber.** `executiveName(abbr)` in `components/Timeline.tsx` names the President, D.C.'s
   Mayor, or a state's Governor, for the history's Where column and the timeline's executive lane.
   With one chamber (`soleChamber`, decision 0406) the timeline has two lanes, the chamber and the
   executive; an action in a joint committee sits on the chamber's lane. Stage markers use the
   one-chamber stage label ("Passed the Council").
2. **Text diff sources.** `VersionDiff` takes the legislature's `abbr` and cites
   `billTextAdapter(abbr)`. With no stored comparison the line names the source with no read time,
   as the text box does (decision 0403 section 2). The text page and the workspace bill page pass
   `abbr`.
3. **Old version links.** `?version=`, `?from=` and `?to=` on the bill page redirect only when
   `isBillRoute` accepts the address, else the page is a 404. Each part of the target is escaped
   with `encodeURIComponent`, the session after `sessionParam` undoes an escape it arrived with.
4. **Summary sources.** `PanelSource` takes the figures shown (`shown`) and leaves out
   `census-population` unless one is `residents_per_seat`. Dashboard panels show no such figure,
   so their lines never cite the Census; a figure page passes its figure, so a residents-per-seat
   figure page still does. services/ml still stores the Census as a summary source.

## Consequence

No bill page names a Governor for D.C. or draws an empty second chamber, no text diff cites a state
website for Congress, an old address cannot send a reader to a made-up path, and the Census is cited
only where its numbers show. Still open (no prose written here): `lib/bill-filters.ts` needs a short
lower-case one-chamber stage phrase, and the plain summary needs a `bill-summary-us` source name.
