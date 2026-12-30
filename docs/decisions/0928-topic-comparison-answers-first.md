# 0928: Topic comparison answers first

## Context

The owner (2026-12-24) found the topic comparison confusing, on the public site and in the workspace. After a search neither page said how many bills matched. Seventeen filter buttons came next, on a band of their own, then a map with no numbers, then a table sorted by a total it did not show. A search was a full page load, so nothing on the page carried over. The page was 5,300 px tall for "short-term rentals".

## Decision

Both pages draw one body (decision 0851, point 11), so these hold for both.

- **The answer leads.** "235 bills in 46 legislatures", a bar of the outcomes' shares, then All, Enacted, Still open, and Ended with their counts, then the three legislatures with the most. The outcomes are the status filter: a count and the way to see only those bills are one control, and all four stay on screen while one is chosen. No position is stated (0851, point 5).
- **Two filters remain,** years and chamber, in the fold decision 0927 gave them. The table's heads set the order, so the separate Sort control is gone, and the table has the Bills column its default order uses.
- **The map shows its numbers** on the tiles from 641 px up. On a phone a tile has room for its letters only; its name and the table carry the number.
- **The table shows twelve legislatures,** then "Show N more". Legislatures with no bills keep their own fold. How the counts are made is a fold under the table.
- **A search loads in place** where scripts run. A new topic shows the loading blocks at once; a filter keeps what is on screen until the new counts arrive. Without scripts the box is still a plain GET form.
- **Motion** follows design spec section 10: hover and shade changes only, nothing on load.

## Consequences

- Every address still works, `sort=` included.
- The page's introduction shows only before a search.
