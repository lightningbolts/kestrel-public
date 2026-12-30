# 0975: Skip noise-only hearing pages and unchanged Kansas meetings

- **Date:** 2026-12-27
- **Task:** K-1200. Replaces the larger K-1197 branch, which review stopped: identical raw copies
  already share one stored object, so skipping them saved only a row.

## Context

Some hearing pages answer with a new value on every fetch (a form token, a cache-busting number, a
server name), so a cursor that compares SHA-256 stored them again on every run. Kansas compared every
meeting of its list row by row on every run and changed none (325,523 rows a week). New Mexico rewrote
a meeting on every run: a live run reads the newest four schedules, a House schedule lists a week of
meetings, and the meeting was committed from each schedule under its own URL, older first.

## Decision

1. **Noise, storage only** (`pipeline/volatile.py`). Each of six hearing sources declares the exact
   patterns of its noise: Idaho (`?ver=<unix time>` on theme assets, fonts
   and the driver.js import, and the page's own clock), Colorado (`csrf-token`),
   Arkansas (`expires` meta and the form token), Wisconsin (`<meta name="server">` and the printed
   "As of" time), New York Assembly
   (`?v=` on stylesheets and scripts), Florida (`__VIEWSTATE` and related fields, `__RequestVerificationToken`,
   and Cloudflare's request id and time). Each was checked on live pages fetched twice on 2026-12-27; a
   pair of each is a test fixture (`tests/fixtures/k1200_pairs`).
   A page whose noise-free digest equals the last stored copy's is not stored again. Each pattern cuts
   one value; a change anywhere else, even beside it, changes the digest. Nothing else changes: every
   page is fetched, parsed and committed as before. A Florida notice is still parsed and committed
   whenever its SHA-256 differs from the last one read; one not stored again is committed against the
   last stored copy's raw id, kept in its cursor entry. An old cursor's plain SHA-256 still matches.
2. **New Mexico.** Each meeting is committed once a run, from the newest schedule that lists it: the
   row it ended with before, without the rewrite. Within one day the later
   chamber's schedule, and within one schedule the last printing, stands, as before. An unreadable
   schedule leaves the older one's version
   for that run and, as before, cancels nothing. The session is ensured once a run.
3. **Kansas.** A meeting whose digest (every field the commit reads) is the one committed before is
   skipped. The memo is the cursor `ks-kslegislature-hearings`. Only meetings whose commit found their
   session, committee and every bill are remembered (`commit_meeting_resolved`), so a bill loaded later
   is linked; only meetings seen in the run are kept, so a meeting that left the list returns in full;
   it is cleared on each new Central day. Crash safety: before the run's first real commit or
   cancel an empty memo is written in that commit's own transaction, and the full memo is saved only at the end of a
   clean step (no error, complete list; an empty complete list saves an empty memo). The backfill
   empties it at its start and after each page. The session is ensured once a run.

## Left alone

Raw storage of every other source, the run sinks, `store_raw`, New Jersey, the latency probe, and
every pace, cron line and Open States schedule. New Jersey's meeting key collision and the summer
`-05:00` offset, and the Kansas backfill committing a meeting split across two pages twice, remain
for their own tasks.

## Consequence

On a noise-only run these six adapters store no page; their commits are unchanged. Kansas reads and
writes nothing per unchanged meeting, with one full pass a day. New Mexico writes nothing on an
unchanged rerun (38 rewrites in the fixture before).
