# 0020 Washington fast adapter live runner

- Date: 2026-11-20
- Task: K-05b

## Context

K-05 built the Washington adapter, its fixtures, and a replay harness, but nothing polled the live service. The spec's source table says Legislative Web Services runs "every 2 min in session", and the acceptance tests need a Washington status change to reach a test inbox within 5 minutes. K-13 seeded `ingest.freshness_targets` with `wa-wslws` at 5 minutes, in session only.

Decision 0003 measured a busy-day full run at about 30 minutes: six requests per bill at one request per second. A full re-pull every 2 minutes is not possible. The runner needs incremental change discovery. These points were open:

1. Which service calls tell what changed, and how finely.
2. How the cursor remembers what was committed, and how a failed bill is retried.
3. How hearings, roll calls, and committee reports are kept fresh when no history line announces them.
4. What the first run does.
5. Whether 2 minutes is reachable on a busy day.

## Decision

1. **Command.** `python -m kestrel_ingest.adapters.wa_wslws.live` (`adapters/wa_wslws/live.py`). Cron runs it every 2 minutes under `flock -n /tmp/kestrel-wa-wslws.lock`, through `infra/worker/run.sh`. It uses the shared `PoliteClient`: one request per second, the rule 13 User-Agent from `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` (it refuses to start without them), and the existing robots.txt exception for `wslwebservices.leg.wa.gov` from decision 0003. It adds no new exception.

2. **Change discovery.** Each live run reads three calls, stores them raw first (rule 3), and only then parses them:

   | Call | Use |
   | --- | --- |
   | `LegislationService/GetLegislativeStatusChangesByDateRange(biennium, cursor day, today)` | History lines entered in the window. The source filters on the day a line was entered, so a line entered late with an older action date still appears. |
   | `LegislationService/GetLegislationIntroducedSince(cursor day)` | New bills and new substitute versions. |
   | `CommitteeMeetingService/GetCommitteeMeetings(today, today + 21 days)` | New and revised hearings. |

   The feeds are only day-granular, so the cursor keeps, per bill, a digest of each feed line it has committed: bill id, line text, action date, and the occurrence of an identical line. A bill is fetched only when the feed shows a digest the cursor lacks. Through the K-05 adapter it gets the six calls of decision 0003 (legislation, sponsors, roll calls, hearings, documents, history), and it goes through `pipeline.runner.run_refs` and the shared committer as a `live` run. Events therefore go through `core.record_event()`, and the committer queues their `match_event` jobs (K-08). The window's first day moves to today after every run. On the next day, the window covers yesterday once more, so a line entered just before midnight is not lost.

   Other service calls were checked against the official service list and set aside:
   - `GetRevisedCommitteeMeetings(changedSinceDate)` misses new meetings: a meeting never revised has the RevisedDate `0001-01-01`.
   - `AmendmentService/GetAmendments(year)` and `GetAmendmentsForBiennium`: the snapshot stores no amendments. A floor amendment adopted on the floor appears as a history line ("Floor amendment(s) adopted."), which the status feed already carries.
   - The `CommitteeActionService` calls: committee actions are history lines too.

3. **Hearings.** A meeting in the 3-week window is remembered by a digest of its date, room, building, cancellation, committees, and RevisedDate. When a meeting is new or its digest changed, the run reads its agenda (`GetCommitteeMeetingItems(agendaId)`) and fetches every bill on the old and new agenda, so a cancelled, moved, or dropped hearing reaches each bill. The first live run after the backfill records the meetings without reading their agendas, because the backfill just read every bill's hearings.
   - Limit: an agenda change that does not change the meeting's RevisedDate is not seen until the bill is fetched for another reason.

4. **Roll calls.** No call lists new roll calls. A floor vote writes a history line ("Third reading, passed; yeas, 57; nays, 39; ..."), and that line triggers a fetch that includes `GetRollCalls`. If the roll call is not posted yet, the bill goes on a waiting list. A line from the last 3 days counts as waiting when no roll call on its day has the same number of ayes. While the bill waits, the run reads its `GetRollCalls` again at most every 10 minutes and fetches the whole bill once that payload changes. After 3 days the bill leaves the list, and the run counts it as `votes_not_posted`.

5. **Daily refresh.** Once a day (`daily_on` in the cursor), a run reloads the members and committees with the K-15 roster loader (38 requests). It also queues the committee reports of every bill with a committee-passage or committee-failure action in the last 3 days. In session, a run reads queued reports only while it is under 100 seconds, so they never delay a status change. Out of session there is no budget.
   - A report that fails 3 times is dropped and logged.
   - Both loaders write under the live run's own `ingest.runs` row. No second cron entry is needed, and no second process ever doubles the request rate to the host.
   - The loaders' `run_roster` and `run_reports` stay for manual runs.

6. **Failures.** A failed feed call fails the run, and the cursor is not saved. A bill that fails keeps its old line digests and goes to `retry`, so the cursor never passes it:
   - The next run fetches it again, with no limit on the number of runs.
   - While it fails, every run is `partial`, so K-13 reports the adapter as stale. This is deliberate: a bill that can never be committed needs a person.
   - A failed agenda keeps its old meeting digest and is read again on the next run.
   - A bill that failed during the backfill is retried as a backfill commit (no events), as in K-07.

7. **First run.** With no cursor, the run is a backfill run (rule 5: no events, no text jobs):
   - It lists the biennium's bills from `GetLegislationByYear` for both years. The listing is stored raw, and 3,755 bill numbers come out of it for 2025-26.
   - It fetches each bill.
   - It saves its progress every 25 bills, so a stopped backfill resumes on the next start.
   - At six requests per bill, it takes about 6.3 hours (22,530 requests). Its window starts on the backfill's first day. The first live run then reads every bill with a line since then and writes events only for real differences.
   - A bill that changed during the backfill, after it was written, does not alert. This follows rule 5.

8. **In session.** The run uses the K-06 and K-13 rule: it polls at every start when a `core.sessions` row of Washington has `start_date` on or before today (Pacific) and `end_date` null or not past. The fast adapter's own undated biennium row never counts.
   - Out of session, a start runs only when the last run finished at least 23.5 hours earlier (`checked_at` in the cursor). Other starts print "not due" and write no `ingest.runs` row.
   - The time comes from the cursor, not from `ingest.runs`, because the roster loader also writes `wa-wslws` live runs.

9. **Biennium.** The runner follows `current_biennium(today)`. From December 1 of an even year this is the next biennium, because prefiling starts in December. On the change, the new biennium starts live from the last day read, with no backfill, so prefiled bills alert.

10. **Cursor size.** The cursor holds line digests only for bills in the current window, plus the meetings of the next 3 weeks. On a busy day that is about 300 bills and 140 meetings, about 60 kB of JSON.

## Can 2 minutes be met?

The numbers come from the recorded 2026 feeds. On 2026-02-11, 126 bills had lines entered. By 2026-02-12, 187 bills had new lines, and 286 bills were in the two-day window. In the 3 weeks from 2026-02-11 there were 142 committee meetings.

| Work | Requests | Time at 1 per second |
| --- | --- | --- |
| Discovery, every run | 3 | 3 s |
| Each changed bill | 6 | 6 s |
| Each changed meeting | 1, plus 6 per bill on it | about 1 min for a 10-bill agenda |
| Roll call recheck, per waiting bill, every 10 min | 1 | 1 s |
| Daily roster | 38 | 38 s, once a day |
| Committee reports, per queued bill | 3 to 6 | in leftover budget only |

- **Steady load.** 187 bills over an 8-hour floor day is about 0.8 bills per 2-minute run. A typical run is 3 + 6 × 1 = 9 requests, or about 10 seconds.
- **2-minute ceiling.** A run fits in 2 minutes when at most 19 bills (3 + 6 × 19 = 117 requests) changed since the last run.
- **5-minute ceiling.** A run fits in 5 minutes when at most 49 bills changed (297 requests).
- **Bursts.** The Legislature enters lines in batches: after a floor session, after an executive session, and at cutoffs. A batch of 100 bills takes about 10 minutes, and the whole of 2026-02-12 at once (187 bills) about 19 minutes. In such a burst, the 5-minute freshness target is missed. The run ends late but it ends: `flock -n` skips the starts in between, and the next start catches up.
- **Freshness meaning.** K-13 measures freshness as the time since the last successful run, not as data delay. A long burst run shows up as stale, which is accurate.

**So 2 minutes is reachable on an ordinary in-session poll. It is not reachable at one request per second during a burst of more than about 19 bills, and the 5-minute target is missed above about 49.** The freshness target stays at 5 minutes, as seeded by K-13. The owner can:
- accept the misses during bursts;
- raise the target;
- ask the Legislature whether a higher request rate is acceptable for this documented API;
- or approve fetching fewer calls per bill on a status-only change. For example, history and legislation first, and the other four calls only when those changed. This would change the snapshot model, so it is not done here.

## Consequence

- **A dated session is needed.** The runner polls every 2 minutes only when a dated Washington `core.sessions` row covers today. For the 2027 session (from January 11), such a row must exist, from the Open States backfill or a migration. Otherwise the runner checks only daily, and the acceptance test fails.
- **First run.** Run the backfill on the worker server before the session. It takes about 6.3 hours and holds the lock.
- **Events.** The live runner's events come only from the shared committer. They get `match_event` jobs like every other event.
- **Health.** The roster load writes its rows under the live run, so it does not count as an extra success. `run_roster` and `run_reports` still write their own `wa-wslws` live runs when run by hand.
- **Not covered.** Amendments are not tracked, and neither are agenda changes that do not move RevisedDate (point 3). Committee reports are read daily, not live.
- K-05b stays open in `docs/TASKS.md` until a live run in session meets the 5-minute freshness target.
