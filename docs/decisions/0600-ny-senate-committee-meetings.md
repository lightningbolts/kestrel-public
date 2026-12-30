# 0600 New York Senate committee meetings from Open Legislation

- Date: 2026-12-05
- Task: K-546
- Builds on: 0045 (legislature-issued keys), 0149 (the fast-adapter checklist), 0253 (the
  federal schedule adapter and `pipeline.commit.commit_meeting`), 0560 (New York Assembly
  hearings), 0369 (free sources and keys pre-approved)

## Context

The NY adapter's hearing reader (K-510, decision 0560) stored only Assembly public hearings,
because it assumed the Senate's Open Legislation key was unavailable. The key is in fact
available as the free, legislature-issued `NEW_YORK_API_KEY` that the same adapter already uses
for bills (decision 0045), and production held only 44 New York hearings as a result.

Open Legislation v3 publishes the Senate's standing committee agendas. The meeting list
(`/agendas/meetings/{from}/{to}`) names each committee, agenda number and addendum with its
meeting time, room and notes. One committee agenda
(`/agendas/{year}/{number}/{committee}`) holds every addendum's meeting and its bills. Both
responses need the key in the `key` query parameter.

## Decision

1. **One standalone meeting per committee, agenda and addendum.** A meeting is written through
   `pipeline.commit.commit_meeting` with the Senate chamber (`ny-upper`), the committee name
   resolved against the stored roster (never written here), the New York start time, room,
   `held` or `scheduled` status, the public agenda URL and one agenda item per bill. A bill is
   linked by New York's base print number and the two-year session identifier the bill adapter
   already uses (rule 6). The chair is not stored.
2. **Keys never land in data.** Every request goes through `KeyedClient`, so the stored raw
   object URL, the run log and an error carry the key-free URL; `redact` removes the key from a
   transport error. A missing or refused key skips only the Senate part, and the Assembly
   hearings keep working (decision 0045).
3. **Raw first, then parse.** Each changed meeting list and agenda is stored as a raw object
   before parsing (rule 3); an unchanged response is not stored again (rule 4). An agenda whose
   meeting is more than 14 days past is not re-read on a live run, because its week has ended.
4. **Live.** The existing NY hearings step reads the window from seven days before today to 21
   days after it. No new cron line is added. A dropped future meeting becomes `cancelled`
   through `cancel_missing_meetings` only after the complete window is read, and only rows with
   the source's own `ny-nysenate:senate-meeting:` prefix are touched. The first load is silent,
   so a first read of history raises no alerts (rule 5).
5. **Backfill.** `python -m kestrel_ingest.adapters.ny_nysenate.hearings_backfill` also walks
   Senate meetings one month at a time from 2025-01-01 to today as a backfill run: no events
   and no deliveries. It saves its month cursor after each month and resumes there; a repeated
   or interrupted run writes nothing new.

## Consequence

- New York now has every Senate standing committee meeting its agenda week publishes, past and
  upcoming, with the bills on each agenda, next to the Assembly public hearings.
- One live step covers both houses, so the existing cron schedule and its request budget still
  apply. A missing key leaves the stored meetings in place and lets the Assembly part finish.
- The Senate meetings keep their own cursor and source-key prefix, so the Assembly's hearing
  cancellation never touches them and a backfill never announces history.
