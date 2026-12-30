# 0947 What was read of a broad topic is kept for a day

- Date: 2026-12-26
- Task: K-1093. Adds to decisions 0851, 0920, 0936 and 0946.

## Context

The first reader of a broad topic waited 10 to 25 seconds, and the counts gave up at 8 seconds, so for "health" and "taxes" that reader got no counts at all. The search finds up to 37,000 bills, each on a table page of its own. A second visit took under half a second. The page cache starts empty with each deploy, and drops an entry after an hour, so many readers were first readers. (Live, 2026-12-26: Education 24.3 s, Housing 15.8 s, transportation 14.2 s, agriculture 10.3 s, health 25.5 s, taxes 25.6 s.)

## Decision

1. The counts and the three "Who is behind these bills" reads of a topic on 2,000 bills or more are kept in R2 (`lib/kept.ts`), outside the build. A narrower topic is quick and is not kept.
2. A kept answer older than six hours is served and read again after the page has gone out. One older than a day is read first, and shown anyway only if the database cannot answer.
3. No source line under a kept answer gives a time later than the answer's own.
4. The cache warmer (decision 0276) opens two comparison pages at the end of each run, so 24 common words come round every six hours.
5. The counts may take 18 seconds and each other read 12, where all had 8.

## Consequence

R2 writes: four for a broad topic, at most about four times a day. The 24 common words make fewer than 400 a day; a thousand broad words searched every day would make 16,000, inside the free million a month. The first reader of a broad word nobody has searched for in a day still waits, and now gets the counts.
