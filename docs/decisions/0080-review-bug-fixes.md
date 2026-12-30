# 0080 Bug fixes from the Neon re-review

## Context

The Neon re-review of current main (K-74) confirmed several bugs. Three of the fixes needed a choice that the spec does not state outright.

## Decision

- **Paired votes in party rows.** The Grouped by party rows now count only Aye and Nay as cast votes, and a paired vote counts as not voting. This matches the result box's party table and the official tally (`lib/votes.ts` `partyTable`, `tally`). A paired seat's square still leans to the side it was paired on. The member vote record (decision 0039) still counts a paired vote on its side, because there it answers a different question: how the member stood.
- **Client guests and the settings pages.** The workspace nav no longer shows Members to a client guest, and it already hid Your alerts. A guest who opens either page by its address sees the existing guest note, with no admin notice and no "0" count. The pages do not return 404, because they sit under `settings/loading.tsx`, and a streamed page answers 200 even when it calls `notFound()` (decision 0034).
- **Seat clicks.** A plain click or Enter on a seat opens the member in the side panel, as design spec section 5 says. Where no panel host is mounted, the click falls back to a page load. A Cmd-click or Ctrl-click still opens a new tab.

The review also reported that the public vote page lost its source line in K-42. That was wrong: `VotePanel` prints the source line in bare mode too, and nothing changed.

## Consequence

The party rows and the result box now always agree. A guest can no longer reach a dead end from the nav. Seat charts behave like every other member link on the site.
