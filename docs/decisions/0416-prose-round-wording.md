# 0416 Apply the prose writer's wording for the 2026-12-01 review round

## Context

The 2026-12-01 Neon data and speed reviews of the website (K-340 to K-344) left labels and
sentences that only the prose writer may change (decision 0390, "No new website prose"). Neon
wrote the text for each (items P1 to P18). K-344 applies it verbatim where it is true for what the
code does and keeps AGENTS.md section 8.

## Decision

1. **Applied verbatim:** P1 (the comparison's first line, shown before the server answers, like
   the text fetch's `asking` line, decision 0392), P2 and P15 (govinfo's name for Congress's text,
   and a `bill-summary-us` source a Congress bill's plain summary cites, picked by abbreviation like
   `billTextAdapter`), P4 (a "Public page for ..." link in the workspace bill page's aside), P5a
   ("Committee view" on a committee vote), P6c and P6d ("Final passage", and the one chamber's name
   in the chart caption), P7, P8a, P8b, P18, P9a to P9c, P10, P14a, P14b, P16, P17. The "(keep)"
   items (P3, P5b, P6a, P6b, P11, P12) change nothing.
2. **Checked before applying.** P16's "across all sessions" is true: the summary job counts actions
   in the last 28 days over every session of the legislature (`panels.py`). P17's "across all stored
   sessions" is true only with no session chosen (`billListWhere` adds no session clause then), so
   the clause is added only then. P9b is true: the account switch and the footer switch are the same
   component, both call `saveBillOpenAction`, and `storeBillOpen` fires the change event both
   follow; `BillOpenSync` copies the saved choice into another browser's cookie on the account and
   workspace pages.
3. **P13** replaces the hearings table's column header (screen-reader only), not the row's button:
   the button is the "Sign up to testify" link the technical spec names (section 17, civic actions)
   and the privacy policy quotes.
4. **Where the code needed data.** The workspace bill page builds the public address with
   `billPath()` from three fields `billDetail` now returns (session identifier, bill type, base
   number). The bill list's filter menus now carry `sole`, the one chamber's name (`soleChamber`
   over every non-joint chamber, so Nebraska's `unicameral` chamber counts), and `filterSentence`
   takes it as `names.sole`. A one-chamber legislature reads "that passed the Legislature"; D.C.
   reads "sent to the Mayor", as `stageLabel` does (decision 0406). The national table's Rising
   topic cell reads "No rising topic" for a loaded row without the figure (it renders only for a
   loaded row); the dashboard summary sentence leaves the clause out, as before, and the state map
   card's "none" text is unchanged.
5. **State reasons.** `COPY.stateBlank.reasons` gains `no_major_parties`, which the dashboard job
   already writes through the bipartisan panel's reason (`metrics.summary_reasons`), so Puerto
   Rico now appears under "Why some states are unshaded" with P8b. The K-182 test now checks that
   variable path.

## Consequence

Two tests asserted the old words and were changed in their own commits: the filter sentence's
total (P17) and Congress's text source name (P2, which no longer says "Congress"). Old cached
filter menus without `sole` read as two-chamber until the cache entry expires.
