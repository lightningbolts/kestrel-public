# 0812. Read past House roll calls the Clerk has yet to post

## Context

On 2026-12-17 at 03:38 UTC the House voted on H.R. 11244 (NDAA) as roll 366.
The floor summary named it within 80 seconds. The Clerk returned HTTP 200 with
the unposted XML response for roll 365 until 05:05 UTC. Each run stopped there,
so rolls 366 through 369 were all first read at 05:05.

## Decision

When a fresh floor summary names a higher roll, save a 404 or unposted roll
and its first-seen date in the House cursor and continue up to the named limit.
Blind probes and the named limit still stop at the first missing roll. Other
HTTP failures stop the walk.

Check saved gaps oldest first on each run. Process a posted vote normally.
Report and remove a still-missing roll after two days or on the last check
of its year, before starting the new year. A gap the Clerk fails to answer
(a 5xx or other source error, not a 404 or the unposted reply) is kept, and
the cursor stays in the old year until every gap there is settled, because
gap keys are roll numbers within the cursor's year.

## Consequence

A slow posting no longer delays later votes. Only a floor runner that is still
checking can cause new gaps. Each saved gap costs at most one extra GET per
run until resolved or dropped, even if the floor summary later goes stale.
On the first run of a new year, a roll from the old year that the Clerk still
answers as unposted is dropped and reported at once, so a House vote late on
December 31 that the Clerk posts slowly is lost, as it was before this change.
Over a 2026 sample, 2 of 53 House roll calls held later ones back (rolls 358
and 365), adding up to 87 minutes to the votes behind them.
