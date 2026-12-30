# 0368 The remaining live adapters fetch only what changed

- Date: 2026-11-29
- Task: K-290
- Builds on: decisions 0349 to 0363 (K-271 to K-285, fifteen adapters made incremental), 0364
  (K-286, the cheaper shared write path), 0340 (the transaction pooler), 0149 and 0150 (fast
  adapters).

## Context

Neon (Gemini) reviewed the ingest service on 2026-11-29 for wasted fetches and writes. Its
reports named the same waste in the adapters K-271 to K-285 did not cover: whole re-reads of
unchanged bills, unchanged poll responses stored again, roll calls fetched again though they are
in R2, and vote runners that walk past sessions on every run. Each claim was checked against the
code and the production run logs on the archbox (`~/logs/kestrel-cron/<source>.log`) before a
change was made. Each adapter below has a fixture test that counts the requests and stored raw
objects of the same runs before and after; "before" is the same test run on origin/main.

No shared module changed. K-287 owns `http.py` and the raw store. Fetching two hosts in parallel
needs per-host locks in `http.py` (`_Paced._wait` holds one lock across its sleep, so two threads
on two hosts still wait on each other), so no adapter here fetches in threads.

## Decision

### Missouri (`mo-legislature`)

The production runs of 2026-11-29 (about 150 in the log, 14 or 15 requests each, every one a
House bill counted as changed, no events) are the House half of the first backfill: about 2,100
bills at the House's 20 second `Crawl-delay`. That is a first load and its time is set by rule
12; it ends by itself. The claim about the live run holds, and it would cost the most once the
backfill ends:

1. **Every House bill is a conditional GET.** The cursor keeps each bill's ETag and
   Last-Modified from its last committed 200 (`house_tags`). A 304 is the bill as committed:
   nothing is stored and nothing is committed (rules 3 and 4). The new validators are kept only
   after the commit succeeds, so a bill whose commit failed is read whole on its retry.
2. **An old calendar's bills are not re-read.** Every 30 minutes the runner queued every bill on
   the House calendar, for as long as the calendar stood. In November that is the September 16
   veto session's 12 bills, 4 minutes of House time each half hour, all day. Now the calendar's
   bills are queued only within a day (`WATCH_FOR`) of the calendar's bytes last changing. In
   session the House posts a new calendar each session day, so its bills are still read every
   half hour on the day they are up.
3. **Hearing bills only on the hearing day.** The hearing list's bills were parsed for the day
   of its last 200 and then queued on every later read that answered 304, even on later days.
   The first read of each day is now whole (one more request a day), and its bills are queued
   only that day.

| Start (fixture test, in session, House unchanged since the backfill) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| First read of the House lists | 17, 17 | 17, 5 |
| Half an hour later | 17, 12 | 17, 0 |
| Two days later, the calendar unchanged | 17, 14 | 5, 3 |

Every bill read that is now a 304 also skips its commit (about 5 round trips each, decision
0364). At the 20 second `Crawl-delay`, an old calendar of 12 bills cost about 4 minutes of
House time each half hour, 576 requests and stored objects a day; now none.

### Nevada (`nv-nelis`)

The production runs of 2026-11-29 hold: about 78 a day, each 192 requests, 190 bills read
unchanged and nothing changed. Since November 15 the runner follows the 2027 session, whose
190 prefiled bills make `fast.prefiling` true, so it runs every 5 minutes at the in-session
pace. In session a run reads up to 300 bills, so every run read every prefiled bill. The
Overview's SHA-256 already skipped the write; the waste was the requests.

1. **Prefiling walks an hourly pass.** While the next session has not convened, a run reads a
   twelfth of the bills (`PREFILING_PASS`), at least 25 (`PREFILING_MIN`). A bill the tree
   lists for the first time is read by the first run that sees it, whatever the limit, so a
   new bill alerts at once. In session (300 a run) and out of session (a whole pass once a day)
   nothing changed.
2. **Roll calls are read back from the raw store.** A changed Overview fetched the Text and
   Votes tabs, each vote panel and every roll call's member list again. A member list does not
   change once the vote is taken. It is now read back from the raw store when this source
   stored it in the last 30 days (`REUSE_DAYS`) and its bytes match their SHA-256; it is not
   stored again. A copy that is missing or does not match is fetched. The Text and Votes tabs
   and the vote panels, which can change, are still fetched.
3. **A placeholder roll call is not read.** NELIS lists a "No Vote Recorded" roll call with
   every member absent for a bill that never reached the floor. The parser stores nothing for
   it, so its member list is no longer fetched.

| Run (fixture test) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| First read of the 14 recorded bills | 70, 70 | 69, 69 |
| Every Overview changed, nothing else (16 roll calls, 1 placeholder) | 70, 68 | 53, 51 |
| Prefiling, quiet, 14 bills, minimum 1 a run | 16, 0 | 4, 0 |
| Production, prefiling, quiet, 190 bills (estimate from the code) | 192, 0 | 27, 0 |

A pass through the prefiled bills now takes about an hour instead of 5 minutes. A prefiled
bill rarely moves before the session convenes, and a new one is still read at once.

### Louisiana (`la-legis`)

Louisiana is out of session, so the runner runs once a day (`fast.is_due`): the archbox log
has a run a day, 270 requests each, 267 pages unchanged and nothing stored for them. The
review's "270 requests in and out of session" is 270 a day out of session, about 4.5 minutes,
and in session it is the design (decision 0149's freshness target, with no change feed): an
unchanged page already stores and parses nothing. Neither is changed.

What holds is the review's other claim: a changed page fetched and stored every floor vote PDF
it links again, though a roll call does not change once taken. A PDF this source stored in
the last 30 days (`REUSE_DAYS`) whose bytes match their SHA-256 is now read back from the raw
store and not stored again; one the store cannot give back is fetched.

| Run (fixture test) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| Every page of May 13 read and committed again (8 floor vote PDFs) | 22, 19 | 14, 11 |

In session a bill that passes its second chamber links four or more vote PDFs, and it is read
again on every later action: each of those reads now saves that many requests.

### Indiana (`in-iga`)

Indiana is out of session and its 2027 listing holds one bill, so the archbox log has one
3-request run a day. The claim holds for the session: the API has no change list, so each
5-minute start reads a twelfth of the session's bills (every bill within the hour), and every
read stored the bill's JSON and each actions page again and committed the bill. At about 1,500
bills that is about 125 bills, 250 stored objects and 125 commits a start, to find nearly all of
them unchanged.

A bill is now read by the runner before the committer. When its payloads (the JSON and every
actions page, in order) match, byte for byte, the digest of its last committed read (the
cursor's `prints`), it is marked read and nothing is stored or committed: those bytes are
stored already (rule 3) and the committer would write nothing (rule 4), the argument of
decisions 0343 and 0362. The digest also holds whether the session has ended, the one input
`parse_bill` takes from the clock, so the first read after the year turns is committed. A bill
that fails loses its print and is read whole next time. The requests are unchanged; the IGA
API's validators could not be checked without the key, so no conditional GET is added.

| Run (fixture test) | Before: requests, stored, commits | After: requests, stored, commits |
| --- | --- | --- |
| A day's quiet run over 5 bills (one a vehicle bill) | 11, 11, 4 | 11, 2, 0 |

### Florida (`fl-flhouse`)

Florida's runner is off in production until the owner turns it on (decision 0168), so there
are no production counts; the archbox log has one backfill run. The claims hold on the code:

1. **A page whose bytes were stored before is not stored again.** Every page read was stored
   raw before it was parsed: the walk's `MISS_LIMIT` (5) probes past the frontier every run,
   which answer the same site map until a bill is filed, and every calendared bill, read every
   run. The cursor now keeps, per BillId, the SHA-256 of the page bytes last stored
   (`stored`). Bytes that match are parsed without storing (they are stored already, rule 3);
   bytes that do not are stored before they are parsed. A page that must be committed and was
   not stored this run is stored then, so the commit names its raw object. The map keeps only
   known bills and ids at or past the frontier.
2. **Floor votes are read back from the raw store.** A changed page fetched and stored every
   floor vote page again. A vote page this source stored in the last 30 days (`REUSE_DAYS`)
   whose bytes match their SHA-256 is now read back; only a new roll call is fetched.

The watched (calendared) bills are still read every run: that is the 30-minute target of
decision 0168, and they no longer write anything when unchanged.

| Run (fixture test, 2026D session) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| April 29: HB 1D passes both chambers (2 new roll calls) | 14, 12 | 14, 3 |
| April 30: the same pages | 9, 7 | 9, 0 |
| HB 1D retried, its 2 roll calls stored | 11, 9 | 9, 1 |

### Washington (`wa-wslws`)

Washington is out of session (two runs in the archbox log, about 41 requests each, nearly all
the daily roster). In session the runner starts every 2 minutes, and the claims hold:

1. **An unchanged feed poll is not stored.** Every run stored its three change feeds (status
   changes, introductions, meetings), changed or not: about 2,160 raw objects a day in
   session. The cursor now keeps, per feed URL, the SHA-256 of the bytes last stored
   (`feeds`). Bytes that match are parsed without storing (they are stored already, rule 3).
2. **An unchanged roll call recheck is not stored.** A bill waiting for its roll call had its
   GetRollCalls payload read and stored every 10 minutes for up to 3 days. An unchanged one is
   the payload stored with the bill's last fetch, so it is no longer stored.
3. **A changed roll call is read once.** When it changed, the bill was fetched whole, with
   GetRollCalls a second time. The payload already read is now handed to the bill's fetch
   (`LiveAdapter.held`) and stored with the bill's other parts.

The bill fetch still reads all six endpoints: a change can be in any of them.

| Run (fixture test) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| A poll with nothing new | 3, 3 | 3, 0 |
| A roll call recheck, unchanged | 4, 4 | 4, 0 |
| A roll call recheck, changed (the bill read again) | 10, 10 | 9, 6 |

### Congress (`us-votes` and `govinfo-billstatus`, `congress/live.py`)

The archbox log's `votes` runs are quiet (Congress is in recess: the Senate menu answers 304).
The claim holds for a working week: a posted roll call whose bill is not stored yet waits in
the cursor's `retry` for up to 3 days (`PENDING_DAYS`), and every run fetched and stored it
again, though a posted roll call does not change.

1. **A waiting vote is read back.** Its retry entry now keeps the id of the raw object it was
   stored as. Later runs read the body back from the raw store and check its SHA-256; one the
   store cannot give back is fetched. A vote whose parse or commit failed is still fetched
   again on its retry.
2. **An unchanged BILLSTATUS feed is not stored.** Every run stored the govinfo batch feed. The
   cursor now keeps the SHA-256 of the feed last stored (`feed`); matching bytes are parsed
   without storing.

| Run (fixture test) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| Votes, two roll calls waiting for their bills | 4, 4 | 2, 2 |
| BILLSTATUS, the same feed again | 1, 1 | 1, 0 |

The remaining two vote requests are the probe for the next House roll call and the Senate menu.

### Massachusetts votes (`ma-malegislature-votes`)

The claim holds. The runner starts every hour, and the archbox log has the same run each time:
9 requests, 9 stored objects, nothing new. They are the Speaker's page, then for each of the
193rd (ended) and the 194th General Courts three House numbers not taken yet (404s, each
stored) and the Senate list. That is 216 requests and 216 stored objects a day.

1. **A past court is scanned once a day.** A court other than the latest is scanned on the
   first run of each local day (`scanned`), and not at all once its session ended more than 90
   days ago (`PAST_GRACE`), when its roll calls are complete. Its failed roll calls are still
   retried every run.
2. **A missing House number is not stored.** The House scan asks for the next three numbers;
   a 404 there means the House has not voted yet, and it is no longer stored.
3. **An unchanged Speaker page or Senate list is not stored.** The cursor keeps the SHA-256 of
   each one's bytes last stored (`shas`); matching bytes are parsed without storing.
4. **One query a court for the stored roll calls.** The scan asked core once per number
   whether it held the roll call; it now reads the court's keys once a run.

| Run (fixture test, the 193rd and the 194th in core) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| An hour later, nothing new | 9, 9 | 5, 0 |
| The next day, nothing new | 9, 9 | 9, 0 |
| The 193rd ended more than 90 days ago | 9, 9 | 5, 0 |

In production that is 216 requests and 216 stored objects a day before, about 124 requests
and none stored after, until the 195th convenes. A found roll call and a changed list are
still stored before they are parsed (rule 3).

### Minnesota votes (`mn-legislature-votes`)

The claim holds. The runner starts every hour, and every run in the archbox log is the same: 5
requests and 5 stored objects, nothing new. They are the House's session list, the Senate's
journal list, and one House vote list (a POST) for each session in core, every one stored,
for sessions that adjourned in May.

1. **An unchanged list is not stored.** The cursor keeps the SHA-256 of each list's bytes last
   stored (`shas`); matching bytes are parsed without storing (rule 3 holds: they are stored
   already). A changed list is stored before it is parsed.
2. **An ended session is read once a day.** A session whose end date is past is read on the
   first pass of each local day (`read_on`), and skipped by the day's later passes. That
   loses nothing: a recent bill or journal was already read again only once a day. A session
   with no end date, or one still sitting, is read every pass. When every session has ended,
   a later pass that day makes no request.

| Run (fixture test, the 2025-2026 session) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| The next hourly pass, nothing new | 3, 3 | 3, 0 |
| A later pass the same day, the session ended | 3, 3 | 0, 0 |
| The next day's first pass, the session ended | 3, 3 | 3, 0 |

In production that is 120 requests and 120 stored objects a day before. After, it is 5
requests a day and none stored while every session in core has ended, or about 74 requests and
none stored while one still lacks an end date.

### Vermont votes (`vt-legislature-votes`)

The claim holds, and the 404 probes are the smaller part. The runner starts every 3 hours; the
archbox log's last run made 15 requests at the site's 30 second `Crawl-delay` (7.5 minutes),
every one stored: the next 3 roll call numbers (404s), and 7 roll calls whose journals do not
add up, each read again (summary and journal) on every run for up to 84 runs (`MAX_CASTS`).
The summary pages carry a fresh script nonce on every request, so their bytes never match and
an unchanged summary cannot be told by its SHA-256.

1. **A 404 is not stored.** A roll call number not taken yet and a journal not posted yet are
   no longer stored.
2. **A journal that did not add up is not matched again while its bytes are the same.** The
   cursor's `waits` now also keeps, for such a roll call, the SHA-256 and raw object of the
   journal it was matched against. While the journal answers the same bytes, the summary is
   not read again (every `RECHECK` runs it is, as for a journal not posted, decision 0310), and
   the journal is not stored again: it is that raw object. A journal posted again with new
   bytes is matched again.
3. **An ended biennium is read once a day.** When every biennium's session has ended (its end
   date is past), the first pass of each day reads it and the day's later passes make no
   request and open no run.

| Run (fixture test, two roll calls whose journals do not add up) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| Three hours later, in session | 7, 7 | 5, 0 |
| A later pass the same day, the session ended | 7, 7 | 0, 0 |
| The next day, the session ended | 7, 7 | 5, 0 |

The production run above becomes 8 requests (4 minutes) and nothing stored, and once the
2025-2026 session has an end date in core, one such run a day instead of eight.

### Arkansas (`ar-arkleg-bills` and `ar-arkleg-votes`)

Arkansas is out of session: the archbox log has the bill runner "not due" (once a day) after
its backfill, and vote runs that fetch nothing (no bill acted in the last 7 days). The claims
hold for the session. Every arkleg page carries a fresh `__RequestVerificationToken` form
value on each request, so its bytes never match a stored copy; the print below leaves that
value out.

1. **An unchanged activity list is not stored.** The bill runner starts every 5 minutes in
   session and stored the day's `RecentActivities` list on every start, changed or not: 288
   objects a day. The cursor now keeps, per list day, the print (`page_print`, the SHA-256
   without the token) of the list last stored (`printed`); a list with the same print is parsed
   without storing.
2. **An unchanged bill page is not stored by the vote runner.** Each 2-hourly vote run reads
   the page of every bill acted on in the last 7 days to find new roll calls, and stored each
   one: in session, hundreds of pages a run. The cursor now keeps each recent bill page's print
   (`pages`, pruned to the recent and retried bills); a page with the same print is parsed
   without storing. Roll calls already stored were never fetched again.

The requests are unchanged: the list has no validators, and a bill page is how a new roll
call is found.

| Run (fixture test) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| Bills: the day's list again, a new form token only | 1, 1 | 1, 0 |
| Votes: four recent bill pages, unchanged | 4, 4 | 4, 0 |
| Votes: the same, one page with a new form token | 4, 4 | 4, 0 |

A list or page that changed is stored before it is parsed (rule 3): the tests check that too.

### Puerto Rico (`pr-sutra`)

SUTRA sits all year, so the runner starts every 5 minutes; the archbox log has each run read
one list page (today's events, empty) and store it: 288 stored objects a day of the same
bytes, plus the hourly lookback list. SUTRA sends no validators, so the requests stay.

The cursor now keeps, per list page, the SHA-256 of the bytes last stored (`lists`, pruned to
today's list and the current lookback list). A page with the same bytes is read without
storing. A measure page, and the probe's "Medida no encontrada" page, are still stored before
they are parsed: the shared runner (`run_refs`) stores every fetched measure, and K-287 owns
that path.

| Run (fixture test, a short day of 65 measures) | Before: requests, stored | After: requests, stored |
| --- | --- | --- |
| Five minutes on: today's two list pages and the probe | 3, 3 | 3, 1 |
| An hour on: the lists, the lookback list, 65 measures again, the probe | 69, 69 | 69, 66 |

### Already incremental: `us-schedules`

The House floor weeks, the Senate list (a conditional GET) and the House committee feeds are
each stored only when their bytes changed, and a week not posted yet is not stored: a quiet
start is 3 requests and nothing stored. No change.

## Consequence

- Missouri's House lists still cost three conditional GETs each half hour. A calendar bill is
  still a request at the 20 second `Crawl-delay` while its calendar is current; it stores
  nothing when unchanged.
- Fetching the Senate and the House at once would shorten a Missouri start. It is left until
  K-287 gives `http.py` per-host locks.
