# 0237 Massachusetts bill actions

Date: 2026-11-27

Task: K-121.

## Context

Decision 0149 ranks Massachusetts third (row 16, K-121): `malegislature.gov/api` is keyless, robots.txt allows it, and `DocumentHistoryActions` posts actions the same day, but there is no change list. Decision 0151 sets 5 minutes for the bills on the day's calendars and hearing agendas, and 30 to 60 minutes for other active bills. Decision 0095 already reads Massachusetts roll calls from this API (`ma_malegislature/live.py`), and that runner owns the state's roll calls (`precedence.ROLL_CALL_SOURCE`).

**Owner's approval.** On 2026-11-26 the owner approved the decision 0149 order and chose to build every adapter in the list in parallel instead of one after another. K-121 is built under that approval. K-114 (Ohio), which decision 0151 names as the first user of the shared calendar helper, has not landed.

What the API gives (checked on 2026-11-27):

- `/api/GeneralCourts/{court}/Documents`: every bill and docket of the court (12,129 entries, 12.6 MB, about 11 seconds). Each entry has the number, title, sponsors and joint sponsor, but no actions. No `ETag` or `Last-Modified`.
- `/api/GeneralCourts/{court}/Documents/{n}/DocumentHistoryActions`: the bill's history, with date, branch (House, Senate, Joint, Executive), action text with HTML markup, and a stricken flag.
- `/api/Hearings` (ids only, newest first) and `/api/Hearings/{id}` (date, status, agenda documents).
- `/api/GeneralCourts/{court}/Sessions`: the days each branch sits.
- `/ClerksOffice/{House|Senate}/Calendar`: HTML calendars. The last formal ones (July 29 and 30, 2026) name 324 and 134 bills.

## Decision

1. **A second runner beside the roll call runner.** `ma_malegislature/bills_live.py` (cron every 2 minutes under `flock -n`) writes bills and actions under the raw source `ma-malegislature-bills`; `bills.py` holds its parsers. `live.py` and its roll calls are unchanged. The two runners need distinct sources: the committer treats the votes on a bill as "its own" by raw source, so a bill commit under `ma-malegislature` would remove the roll call runner's votes. The registry names `ma-malegislature-bills` as the state's primary for bills (decision 0014), so Open States only fills what this runner lacks. Its `ingest.freshness_targets` row is 5 minutes, in session only.
2. **Tiers, since there is no change list.** Each run reads bill histories in this order (`fast/agenda.py`):
   - Hot, every run, up to 150: bills on a branch's calendar when that branch sits today (from the Sessions list, or the calendar's own date), on the agendas of today's hearings and of hearings first seen this run, and with a roll call from today or yesterday in `core.votes`.
   - Queued, up to 40: bills new on the daily Documents list or whose title or sponsors changed there, and bills that failed before (up to 12 tries).
   - Active, in rotation while the run is under 90 seconds, up to 150: bills not enacted, vetoed or dead that are past committee or acted on in the last 45 days.
   - Backstop, in rotation, 20 per run: every other bill of the court.

   One read is one request (the history). Only a history whose rule 8 action keys differ from the ones this source stored, or a bill this source has not written yet, costs a second request (the document page) and a commit. Once a local day the run also reads the Documents list, the sittings, and the agendas of upcoming hearings again.
3. **What the targets hold.** The 90 second budget keeps a run inside its 2 minute cron slot, so `flock` does not skip the next start. When the day has up to about 90 hot bills, each is read every 2 minutes. From about 90 to 150 hot bills a run outlasts its slot and the next one starts 2 minutes later, so each is read about every 4 minutes. Both meet the 5 minute target. A longer hot list rotates at 150 per run: a 324-bill House calendar like July 29's is read about every 12 minutes, which misses the target. One request a second (rule 12) is the limit, so no setting fixes this; the run counts (`hot_calendar_house`, `hot_agenda`) show how large the hot set was on each day. On a day with no hot bills the active tier reads about 90 bills a run, about 2,700 an hour, so the 1 hour target holds for up to that many active bills (decision 0149 counts about 1,500).
4. **Backfill.** With no cursor, or when a new General Court appears in core, the run reads the list and every history (about 12,000 requests, about 4 hours) as a backfill run, with no events (rule 5). It saves its place every 25 bills and resumes after a stop.
5. **Silent takeover.** A bill Open States wrote first is written as a backfill the first time this source reads it. Open States has already sent its events, and the takeover re-keys the same rows (decision 0014). A bill new to core is live and alerts. The cost: an action that Open States did not have yet when this source first reads the bill sends no alert. The backfill adopts nearly every bill, and after it only bills Open States sees between two daily list reads are adopted this way.
6. **A version with the same URL is taken over.** `pipeline/commit.py` now lets the primary take over another source's version when the URL is the same, as it already did for actions with the same hash. Without this, each bill would have two text versions: Open States' and ours, both `https://malegislature.gov/Bills/194/H4585.pdf`.
7. **Action text and classes.** The action text is the API's text with the markup removed and spaces collapsed. That is the text of the bill page's history table, which is what Open States stores, so the rule 8 hashes match and the takeover adds no duplicate (checked on H4585 and H4248). The action classes come from our own table of Massachusetts phrases. No Open States code was copied or imported (rule 22). Joint lines (for example a hearing) are in the `ma-joint` chamber with no class. The runner creates that chamber if a database lacks it, as the Open States backfill does. Executive lines have no chamber.
8. **The shared helper.** `fast/agenda.py` holds the parts that do not depend on the source: hot bills by reason, a rotation that resumes from a saved offset, and tiers under a time budget. K-114 and later calendar adapters should use it or extend it, not write a second copy.
9. **Fixtures.** Recorded once on 2026-11-27 with `record_bills.py` (robots.txt, 1 request a second, the rule 13 User-Agent). The Documents list is cut to the nine recorded bills, since the full list is over the 1 MB limit (rule 21). The "before" histories in the change test are the recorded ones with their last lines taken out.
10. **The cron line is off.** It is in `infra/cron/crontab`, commented out, until the owner says to deploy it (decision 0149, section 1).

## Consequence

- Massachusetts actions arrive within 5 minutes for the day's calendar and agenda bills, and within the hour for other active bills, during formal sessions, instead of on Open States' schedule.
- Every 2 minutes, one request a second to `malegislature.gov` for about 90 seconds, longer on a heavy calendar day. Most reads are a single small history.
- Needs a live run: the first backfill (about 4 hours); checking the targets during a formal session (the 194th General Court's formal sessions ended on July 31, 2026, and the 195th starts in January 2027); whether `core.sessions` dates the court, since the run is daily outside a dated session (`fast.in_session`); the size of the hot set on heavy days; and Open States text parity across the whole court.
