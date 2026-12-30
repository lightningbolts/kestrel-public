# 1004: An index holds the bill ids of each person's sponsorships

- **Date:** 2026-12-29
- **Task:** K-1237
- **Builds on:** decision 1003 (how the Followed legislators dot is read), decision 0063 (migration waits).

## Context

After decision 1003, a workspace page loaded in 0.7 to 1.3 s on a repeat visit but took 2.7 to 6.0 s on the first one after 2 to 20 minutes without a visit. The server was already running each time. Most of the wait was the dot's older read, which every workspace page waits for.

That read starts from every bill the followed people sponsor. `bill_sponsors_person_bills` is on `(person_id, kind)` and holds no bill id, so the database opened a table page for nearly every sponsorship. For 11 followed legislators with 8,335 live sponsorships, a run on production with its data out of memory read 5,278 pages in that step and spent 2.08 of its 2.14 s there. The database is far larger than its memory, so the pages are gone again within minutes.

## Decision

Add `bill_sponsors_person_bill_ids` on `core.bill_sponsors (person_id, bill_id)` where the sponsorship is live and linked to a person. The query does not change, and neither does what the dot shows.

`bill_sponsors_person_bills` stays: it is small (31 MB), and the bill list's sponsor filter reads it. Withdrawn sponsorships keep their own index, because there are few.

The migration is a plain `create index` in Alembic's transaction. Page reads go on during the build, and the normalizer's writes to this table wait for it.

## Consequence

- On a scratch table of production's size (2.6 million rows), the same step for 11 people with 8,451 sponsorships read 70 pages from outside the database's memory instead of 8,397. The build took under a second there. Production's disk is slower.
- The index takes about 124 MB, and each write of a live sponsorship adds an entry to it.
- An index-only read still opens the table for pages changed since the last vacuum. `core.bill_sponsors` is vacuumed after a twentieth of it changes (decision 0880).
