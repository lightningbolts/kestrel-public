# 0914 Every legislature's floor votes from one index

- **Date:** 2026-12-24
- **Task:** K-1047
- **Changes:** decision 0912, item 5 (how "All legislatures" reads and searches floor roll calls)

## Context

On the live site, `/votes?state=all` with a common search word took 5 to 7 s, and "passage",
"amendment" and "tax" each failed at the site's 5 s limit with an error page. "budget" took 2.8 s and
the failed roll calls 3.5 s. Decision 0912 read a page from each chamber's floor index and merged
them: 154 chambers in production, each walked until it had a page of matches, after reading up to
50,000 matching roll calls to learn which chambers to walk. The seeded test data put matches in
every chamber, so its 40 ms did not show this.

## Decision

1. **One index in the list's order.** `votes_floor_newest` holds every chamber's floor roll calls
   newest first (`k1047_votes_floor_newest`; about 500,000 roll calls in production, 80 MB at 1.5
   million). The list, its filters and its keyset pages read it from the page's place until the page
   is full.
2. **Search.** The trigram index on motions and the bill indexes still answer which roll calls match,
   and up to 2,000 of each are read directly. More are found by walking `votes_floor_newest`, testing
   each roll call's motion and its own bill by key. The step that learned the chambers is gone.
   Counted in production, a page fills after 78 roll calls for "amendment", 215 for "passage", 1,160
   for "tax", 1,523 for "housing" and 2,505 for "third reading".
3. **Out of time.** A search that still passes the site's limit says "This search took too long.
   Choose one legislature or a shorter range of dates.", with the filters in place, not an error page.

At 1.5 million roll calls locally, warm, each list and search takes 2 to 7 ms.

## Consequence

A write of a floor roll call updates one more index. A search whose more than 2,000 matches are all
old walks past every newer roll call first; that is the case the message is for.
