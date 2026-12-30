# 0402 Senators' states on roll calls, and vote and list table widths

- Date: 2026-12-01
- Task: K-330

## Context

The second website review (2026-12-01) found that a U.S. Senate roll call printed "Sen. R. Scott R" with an empty District column, and a search for "FL" found nobody, though `loadVotePage` already reads each senator's state (decision 0292). In District map and Grouped by party, the chosen committee name floated with no button, because `.sel-sizer > .sel-current { visibility: visible }` overrode the hidden seat control, and clicks reached the hidden button. At 641 to 1024 px the floor vote list's set columns left Motion about 39 px, and at 641 to 800 px the bill list left Title and Last action about 60 px.

## Decision

- **A senator's place is the state.** A roll call seat with no district shows its state code, in the party suffix ("R-FL") and in the place column. The column is headed "District" when any seat has a district, "State" when seats have states and none has a district (the U.S. Senate), and is left out when no seat has either.
- **A state code search is exact.** A two-letter search that equals a district-less seat's state keeps only that state's seats, so "FL" never also finds a name containing "fl" (Flores, Fletcher). Any other search matches names and districts as before.
- **Hidden seat controls hide every descendant and are `inert`**, the pattern of `components/map/map.css` (`.kmap-group[hidden] *`), so no part shows and no click falls through.
- **The committee Show button is a no-script fallback** where the menu redraws in place (`onCommittee`), as decision 0067's filter forms do.
- **Filter phrases.** The roll call's empty and count lines name each filter's members: "members who voted aye", "members who voted nay", "members who did not vote", "members who broke with their party". "Show all members" is left out when the filter is already All.
- **A committee vote's panel** keeps "shows who broke with their party and the full roll call" and drops "every seat", which a committee vote does not have.
- **Tablet widths.** `.t.floor-votes` has `min-width: 48rem` at 641 to 1024 px and scrolls in its `.scroll-x` box, like `.t.order-list`. The bill list's stacked layout now runs up to 820 px instead of 640 px, and its narrowed columns apply from 821 to 1024 px. Raising the breakpoint was chosen over a min-width because the bill list sits in a plain box so the Track menu is not clipped (decision 0390); a min-width would have scrolled the whole page. The Track menu is right-anchored in the stacked row, as on phones. The K-317 test that read the stacked rules from the 640 px block now reads the 820 px block.
- **The committee menu at 375 px.** The seat controls' menu form has `min-width: 0; max-width: 100%`, and its button is `min(20rem, 100%)` wide.
- **Titles.** `/votes` is "Washington floor votes" when the address names a covered legislature (the `legislatureLabel` helper, as `/bills` and `/hearings`), else "Floor votes". The workspace vote page is titled "HB 1000, Final passage" as the public vote page is; the title and the page share one read per request (`react` `cache`), which keeps the client guest check.

## Consequence

A U.S. Senate roll call reads by state and can be searched by state. Between 641 and 820 px the bill list shows the phone layout. The committee vote panel's link line could use better words for a committee; that is listed for the prose writer in the pull request.
