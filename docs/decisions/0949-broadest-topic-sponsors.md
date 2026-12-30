# 0949 The broadest topic's sponsors get 25 seconds

- Date: 2026-12-26
- Task: K-1100. Changes point 5 of decision 0947.

## Context

Decision 0947 gave each "Who is behind these bills" read 12 seconds and keeps only a finished answer. On the live site (2026-12-26) every read of Education (37,359 bills) finished and was kept, but the sponsors of "health" (45,695 bills) did not. So each visit to health waited 21 to 25 seconds, showed no sponsors, and made the database start again.

## Decision

The sponsors read may take 25 seconds. The search for the topic's bills may take 18, as the counts' own search may (K-1101): on the live site it ran out at 12 on a cold database, and the sponsors were never asked for. The other reads stay at 12. The warmer waits up to 60 seconds between two parts of a page, not 30, so it does not hang up before the answer is kept.

## Consequence

One long read, normally the warmer's, replaces a failed 12 second read on every visit. A topic whose sponsors take over 25 seconds still says it is too broad; none known does.
