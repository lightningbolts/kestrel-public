# 0164 The Wisconsin fast adapter

- Task: K-129
- Date: 2026-11-26
- Builds on: decisions 0149 (section 1, the WI row), 0150 (the fast adapter framework), 0151
  (the day's calendared bills on every start), 0092 (free vote sources approved in advance),
  0014 (source precedence), and K-114's shared day helper (`fast.agenda.DayBills`)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in parallel, one session per task.

## Context

Wisconsin comes from the Open States scrapers, hours behind in session. The Legislative
Technology Services Bureau (LTSB) publishes everything on `docs.legis.wisconsin.gov` with no
key, and the committee schedule on `committeeschedule.legis.wisconsin.gov`. Decision 0149 rated
WI 2 because the one change list, `/feed/`, is disallowed by robots.txt.

The sources were checked again on 2026-11-26 and 2026-11-27 (UTC) while recording fixtures:

- `docs.legis.wisconsin.gov/robots.txt` disallows `/frame$`, `/frame/`, `/scroll/`, `/feed/`,
  `/doc/feed/`, `/breadcrumbs/`, `/preferences`, `/search`, and one LRB PDF. It sets no
  Crawl-delay. Every path used here is allowed. `committeeschedule.legis.wisconsin.gov` has no
  robots.txt (404). `insession.legis.wisconsin.gov` refused connections out of session.
- Pages are the same bytes from one fetch to the next. Every response's Last-Modified is the
  time of the request and none sends an ETag, so a conditional GET is not possible.
- Each chamber's vote list (`/<year>/related/votes/<assembly|senate>`) lists every roll call of
  the biennium in number order, with its session (regular, or a special session such as `MY6`)
  and the proposal it was on. A roll call page (`/<year>/related/votes/<house>/av0285`) gives the
  counts and every member's position.
- Each chamber's calendar list (`/<year>/related/calendars/<house>`) links the daily calendars by
  name, and the name carries the date in one of three forms (`assembly_calendar_26_02_19_2`,
  `senate_calendar_2026_03_17`, `assembly_calendar_lrb_cc_2_19_26`). The task names
  `/document/sessioncalendar/...`; the calendar list is used instead because it is one request a
  chamber and names every calendar, and the calendar page names its bills in the same words.
- The committee schedule's print view lists a week's meetings with the proposals each takes up
  (`SB628; SB929`), and marks cancelled meetings.
- The six regular-session proposal lists (`/<year>/proposals/reg/<asm|sen>/<bill|joint_resolution|resolution>`)
  give every proposal and its status line. On 2026-11-27 they held 2,749 proposals.
- A proposal page (`/<year>/proposals/ab604`) gives the relating clause, the status, every
  history row with its date, house, and linked roll calls, the text versions, the act number,
  and the authors and coauthors with their member ids.
- The 9:30 PM special order calendar of February 19, 2026 ran past midnight. Its roll calls are
  dated 2/19 in each bill's history and "Friday, February 20, 2026 12:23 PM" on their own pages:
  the date is the calendar date and the hour is printed as PM.

## Decision

1. **The adapter is `kestrel_ingest.adapters.wi_legis`** (source `wi-legis`), on the K-105
   framework. It is Wisconsin's primary source in `fast.registry`. Open States keeps running as
   the backstop and keeps the special and extraordinary sessions, which this adapter does not
   read (roll calls not in the regular session are skipped).
2. **The change list.** Wisconsin has no allowed feed, so each start builds one:
   - both vote lists (2 requests). A row past the last roll call number seen in that chamber
     names a bill to read now;
   - both calendar lists, each of today's daily calendars, and the committee schedule for the
     week (3 requests, plus 1 per calendar). Every bill they name is read on every start
     (decision 0151), through `fast.agenda.DayBills`. A schedule failure keeps the bills it named
     earlier that day and is reported as an error; the rest of the run goes on;
   - the six proposal lists, once an hour in session (6 requests). A new proposal, or one whose
     status line changed, is read now;
   - the rotation: with the rest of the start's budget of 270 requests (under 5 minutes at 1
     request a second), the next listed bills in number order, wrapping at the end. The cursor
     keeps the last bill read.
3. **Per bill:** its proposal page, and each roll call page it links that was not read before.
   A roll call does not change once posted, so one already stored comes back from the raw store
   and is not fetched again. A page with the same bytes as the last one committed is not stored
   or parsed again (rule 4, and the K-106 runner's rule for an unchanged file). A changed page is
   stored raw before it is parsed (rule 3). Lists and calendars are stored raw only when their
   bytes changed.
4. **Identity.** The session key is the biennium's first year (`2025`), as in Open States. The
   bill key is the site's own code (`ab604`: house, type, number). AR and SR are simple
   resolutions. `ensure_wi` writes the jurisdiction, chambers and session only where no row
   exists. The 2025 session is dated from January 6, 2025, the day the Legislature convened (and
   Open States' date). Its end is left open. A new biennium starts live, with a fresh cursor.
5. **Actions.** Classes come from an ordered table of the history's own words; the first match
   wins. "Executive action taken", fiscal estimates, and reports on amendments have no class and
   move no stage. "Notwithstanding the objections of the Governor" is a veto override.
   "Published" is became-law.
6. **Votes.** A history row with a roll call link is the vote. The motion is the row's words
   without the counts. The vote's date is the roll call page's date. Its time is kept only when
   that date is the history row's date, because a vote past midnight prints its hour wrongly
   (above). Paired members are counted with Not voting in the casts, and a paired count is kept in
   the reported counts only when it is not zero, so a real pair fails the vote-sum check and is
   seen.
7. **Shape changes.** A page that is missing the part the parser reads (the vote list's
   infoLinks, the calendar document, the roll call's votes document, a proposal page whose heading
   names another bill) raises `ShapeChanged`. The bill fails and is retried by up to 6 runs, then
   reported.
8. **Backfill.** With no cursor the run reads both vote lists (so the roll calls already posted
   are not new), the proposal lists, and every regular-session proposal, with no events and no
   deliveries (rule 5). Progress is saved every 20 bills.
9. **Out of session** the runner starts once a day, and that start reads every listed bill.
10. **Target.** `ingest.freshness_targets` carries 5 minutes in session (`wi-legis`). Spec
    section 5 carries 5 minutes for new roll calls and for actions on bills on that day's floor
    calendars and committee meetings, and 1 hour for other actions.
11. **Cron** runs it every 5 minutes under `flock -n`. The line is in `infra/cron/crontab`,
    commented out until the owner turns it on (decision 0149, section 1).
12. If LTSB ever allows `/feed/` (decision 0149, section 3), the feeds replace the rotation.

## Consequence

- A new floor roll call is read within one start of its row on the vote list, and an action on a
  bill on that day's floor calendar or committee schedule within one start of its posting on
  the bill's page.
- The 1-hour target for other actions rests on the rotation. About 3,100 bill reads an hour fit
  the budget on a day with no calendars, so 2,749 proposals take about 53 minutes. On a floor day
  with about 60 bills on the day's calendars, each start spends about 60 requests on them and
  the rotation takes about 70 minutes. The bills that move on such a day are mostly on the
  calendar, and a status change shows within the hour through the proposal lists.
- Still to measure in the first live session (January 2027), before the cron line is turned on:
  how soon a roll call appears on the vote list and on the bill's page after the vote; how soon
  the day's calendars and the committee schedule are posted and updated; whether
  `insession.legis.wisconsin.gov` offers a faster allowed source; and the rotation's real
  period under the floor calendars of a busy day.
