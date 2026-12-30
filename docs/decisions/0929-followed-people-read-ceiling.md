# 0929: Followed legislators has 10 seconds for a cold read

## Context

After decision 0927 went live (2026-12-24), `/people` finished in about 2.4 s on repeat loads. One load in the workspace of ten legislators took 6.4 s and returned the error page: a followed member of Congress has thousands of casts, and with none of them in memory the feed passed the 5 s ceiling of decision 0773. The sample database used for decision 0927 was always in memory, so it did not show this.

## Decision

- The feed and the exact count set a local ceiling of 10 s, as the national district layer does (decision 0655), then restore the default.
- A count stopped at that ceiling leaves "At least N new actions", or no bar when none is known. The feed stays.

## Consequences

- A cold first load is slow, not broken. Making it fast needs the feed's query measured on production-sized data that is not in memory; that is still to do.
- The folder dot's exact read, used only when the newest 1,000 events do not answer, has the same ceiling.
