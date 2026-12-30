# 0930: Followed legislators takes votes from recent roll calls

## Context

Decision 0929 stopped the error page on a cold read and left the read slow. On the sample (5.2 million casts, ten followed legislators with 1,500 to 6,000 casts each) the exact count read 172,843 pages, mostly to find which casts were new. Each person has only 86 to 469 sponsorships.

## Decision

- Sponsorships are still read from the people. Votes come from the newest roll calls: 5,000 for the count, 1,000 for the feed's fallback.
- When older roll calls could change the answer, the read of every cast runs as before, so the count stays exact and the feed complete. The feed's page is whole when no roll call was left out, or when it ends after the oldest one read.

## Measured on the sample, in 8 KB pages touched

| Read | Before | After |
| --- | --- | --- |
| Exact count | 172,843 | 64,946 |
| Feed when recent events do not fill it | 157,684 | 84,985 |

Warm times are about the same (0.13 to 0.2 s). A read by event for sponsorships too was tried and dropped: it touched up to 679,392 pages.

## Consequences

- A reader with more than 5,000 new roll calls since they last looked pays for both reads.
- One legislator's feed is unchanged.
