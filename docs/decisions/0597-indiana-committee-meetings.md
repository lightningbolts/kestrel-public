# 0597 Indiana committee meetings from the IGA API

- Date: 2026-12-05
- Task: K-547
- Builds on: decisions 0045, 0076, 0149, 0150, 0163, 0461, 0506, 0522, 0563

## Context

K-513 (decision 0563) left Indiana out of the hearings group because the IGA API needs a
legislature-issued key, and the station that built the group did not hold one. The coordinator
has since recorded real fixtures with the production key, scrubbed, into
`services/ingest/tests/fixtures/in_iga_hearings/`: the 2025 and 2026 session meeting lists and
two details (an interim task force with no bill agenda, and Senate Judiciary on 2025-01-08 with
a custom start).

`core.hearings` still had zero Indiana rows. The bill adapter already owns Indiana and reads the
same API through `endpoints.IgaHttp`, which puts the key in the `x-api-key` header only, never
in a URL, and honors robots.txt and the host's crawl delay (decisions 0045, 0076). The meetings
are free, official and public, so they are pre-approved like every other free source (decision
0369).

## Decision

1. **The source is the IGA API.** The session list is `GET /{session}/meetings`; each row's
   `link` is the meeting detail. Both are read through `endpoints.IgaHttp`, so a missing key
   skips Indiana quietly, as the bill runner does, and the key is never printed or stored.
2. **One standalone meeting per row** goes through `pipeline.commit.commit_meeting`; nothing
   here writes `core.hearings`, `core.hearing_items` or `core.committees` directly. The committee
   is linked by name through the resolver actions use; a name no roster row fits is kept once
   under the source's key. The source-key prefix is `in-iga:meeting:{uuid}`.
3. **The list decides the discovery, the detail the clock and agenda.** For each row the list
   gives the committee, chamber, room, `cancelled` flag and the date used to pick the live
   window; the detail gives the meeting date when it prints one, `starttime`, `customstart` and
   the agenda. The chamber is `in-lower` for "House", `in-upper` for "Senate", and `in-joint`
   (the joint chamber `core.chambers` seeds) for a blank one; a blank-chamber meeting has
   `kind = 'joint_committee'`, the others `'committee'`. When `starttime` is null or not a clock,
   the meeting starts at 00:00 Indianapolis on its date and the `customstart` text is kept in
   `location` ("Upon Adjournment of Session"). Every list is a session list, so
   `session_identifier` is that session's identifier ("2025", "2026").
4. **Status and alerts.** A listing marked `cancelled: "True"` is `cancelled`; otherwise a
   meeting that has started is `held`, and one still ahead is `scheduled`. A meeting first seen
   after it started is written silently, so a live run never alerts on history (decision 0563,
   point 2). A future meeting leaves the current session's list while still ahead →
   `cancel_missing_meetings` marks it cancelled and tells its bills once. Another session's
   still-upcoming meeting is kept out of that comparison, so the current list never cancels it.
5. **Agenda bills** are linked by Indiana's identity (rule 6): `bill.billName` through the
   existing `split_name` helper (so `SB0011` → type SB, number 11, session = the list's session)
   and `commit_meeting` resolves the stored bill. A bill the database does not hold yet stays a
   loose agenda line and is linked when the bill is stored; the meeting row still lands.
6. **Live is an extra step, not a cron line.** `live.py` runs the bill run, then
   `hearings.run_hearings_live` with the same keyed client, as Georgia and New York do. The step
   uses `fast.is_due` with `idle_every('in-iga')`; the first start with no hearings cursor is a
   silent backfill of the current session. Each start reads the current session's list, then the
   detail of every meeting from today-7 through today+30 and any link not stored yet. A list
   payload that has not changed is not stored again (rule 4); a detail whose bytes are unchanged
   is not stored or committed again.
7. **Backfill.** `python -m kestrel_ingest.adapters.in_iga.hearings_backfill` reads every meeting
   of the 2025 and 2026 sessions and any later stored session, one session list at a time. It is
   a `backfill` run: no events and no deliveries (rule 5). Its cursor holds the session, that
   session's parsed rows and the position, saved after each detail, so a stopped run resumes; a
   meeting already stored is skipped, so the same payloads twice write nothing. `IgaHttp` paces
   requests at one per second.

## Consequence

- Indiana gets `core.hearings` and `core.hearing_items` rows from its own official API, with the
  committee linked, the local start time and the agenda bills linked by identity.
- The backfill cannot alert anyone and can be run once after merge; the live step alerts only
  meetings still ahead when first seen.
- No schema, cron, registry, web or `pipeline/commit.py` change was needed.
