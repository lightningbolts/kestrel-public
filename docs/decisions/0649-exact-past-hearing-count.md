# 0649 The Past hearings list says an exact count

## Context

The Past view of `/hearings` reads 50 hearings a page by keyset (K-450, decision 0506). Its line over the list said "50 or more past hearings" whenever a next page existed. On 2026-12-07 the owner called that useless unless it is exact.

## Decision

- The page counts every past hearing that matches the filters, all pages together (`pastHearingCount`), in the same read as the list, with the list's joins and conditions (`pastHearingWhere`).
- The count's "has a bill" filter is a semi-join (`exists`), which Postgres runs as one hash over agenda items: 0.15 s nationally in production against 1.4 s for the list's per-row probe. The list keeps the probe, which is right for a 50-row page.
- The count runs behind a savepoint. If it fails (a broad search over every legislature past the 2 s statement ceiling), the line names the list with no number ("Past hearings, held."). It never prints a guess or "or more".
- The cache key for a filtered or past list gains a marker, so an entry cached before the change is never read without its count.

## Consequence

The Past list says, for example, "37,832 past hearings, with a bill on the agenda." Measured in production: 45 ms for every past hearing, 150 ms with a bill, 1.3 s cold for a national search with a chamber.
