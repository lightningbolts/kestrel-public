# 0161 The Michigan fast adapter

- Date: 2026-11-26
- Task: K-111
- Number: 0161, because open sibling branches already hold 0157 to 0160 (decision 0156)
- Builds on: decisions 0149 (fast adapter survey, section 1 and the MI row), 0150 (the shared
  framework), 0151 (survey amendment), 0014 (source precedence), 0102 (sponsor matching), 0118
  (committees named in action text)

## Context

Michigan bills reach Kestrel only through the Open States scraper, about every 6 hours. Decision
0149 ranks Michigan sixth: the Legislature publishes a change feed and a keyless API, so a fast
adapter can reach 5 minutes in session. On 2026-11-26 the owner approved the decision 0149 build
order and chose to build every adapter at once, each in its own session and pull request; this
is Michigan's. Decision 0151 changes nothing for Michigan.

### The source, checked on 2026-11-26

All three parts are official, free, and need no key (rule 1):

- `https://legislature.mi.gov/robots.txt` answers 404, so nothing is disallowed. The site's
  Automated Data Collection Policy (`/Home/AutomatedDataCollectionPolicy`) permits automated
  collection at up to one request per second, warns that it may block clients under high load,
  and names the three sources below as the way to avoid crawling. That is `PoliteClient`'s
  default pace (rule 12).
- `documents/publications/RssFeeds/billupdate.xml`: "Changes to bill status every 5 minutes
  during legislative session." Each build holds only the bills changed in its window (14 items on
  the day, all with the build's own time), each with a link to `Bills/Bill?ObjectName=2026-SB-1218`.
  The host sends an ETag and Last-Modified and answers a conditional GET with 304. The policy
  page warns that the feed also fires on spelling fixes.
- LITWebServices (`litwebservices/litwebservices.asmx`, the policy page's "public API"), over
  plain HTTP GET: GetBillGeneralInfo (the digest title), GetHistoryActionsForBill,
  GetDocumentsForBill, and GetAllSponsorsForBill. Each answers a `<string>` whose text is a second
  XML document. An unknown bill answers an empty string. The sponsor call answers one `<root>`
  per sponsor, one after another. The `BillYear` argument is not checked closely (HB 4961 of 2025
  answers under 2026 too), so the runner always sends the year from the bill's ObjectName.
- `documents/<biennium>/billintroduced/<House|Senate>/pdf/`, the directory listing of introduced
  bills: 2,489 House bills (HB 4001 to HB 6489) and 1,234 Senate bills on the day, about 3,700,
  not the 7,000 the survey guessed.

The Legislature had adjourned to December 1, so the live five-minute window was not observed in
session. The fixtures (tests/fixtures/mi_legislature/README.md) were recorded once that day.

## Decision

1. **Package.** `kestrel_ingest.adapters.mi_legislature` (`parse`, `adapter`, `live`, `record`),
   source `mi-legislature`, the primary source for Michigan in `fast.registry` and so in
   `pipeline.precedence` (decision 0014). Open States keeps running as the backstop.
2. **Bills only.** The adapter reads HB and SB. Resolutions, concurrent resolutions, and the
   lettered joint resolutions (HJR A, decision 0144) stay with Open States: the feed and the
   listings carry bills, and a resolution's alerts matter less to a lobbyist.
3. **Bill identity (rule 6).** Michigan numbers bills per Legislature, so the key is the biennium
   (`2025-2026`, Open States' session identifier), the type, and the number. The source key is the
   ObjectName (`2025-HB-4961`); the year in it is the year of introduction, used only to call the
   API. HB 4961 of 2025 and HB 6489 of 2026 are in one session; HB 4001 of 2027 is a new bill.
4. **One bill is four calls**, stored raw before the parse (rule 3): the title, the history, the
   documents, and the sponsors. The survey's "about 2 per bill" left out the title and the
   sponsors. They are needed because the primary source alone writes sponsors and a new bill
   needs a title. A burst of 75 bills takes about 5 minutes at one request per second.
5. **Actions.**
   - The history's `sequenceNo` gives the order, because a line's time can run backwards (HB 4961,
     October 3, 2025).
   - The date is the date part of `HistoryDate`, which the site prints in Michigan time (rule 7).
   - `JournalChamber` HJ is the House and SJ the Senate. Lines "by the Governor" or "to the
     Governor" are the executive with no chamber, as Open States stores them. The Secretary of
     State's filing and "assigned PA" are 'other'.
   - The Committee of the Whole is the floor, so its lines get no committee class or reference. A
     referral names its committee in `committee_ref` ("Finance"), for the committer to match
     (decision 0118).
   - "assigned PA 24'25" sets `session_law_cite` to "PA 24 of 2025".
   - The history's `ID` column is not used. It is not stable: a 2025 bill's rows carried higher
     ids than a 2026 bill's on the same day.
6. **No votes from this adapter.** The history prints each roll call's totals ("Roll Call #233
   Yeas 95 Nays 4 Excused 0 Not Voting 11"), but the names are only in the journals. A vote with
   totals and no names would stand beside Open States' named roll call from the journal as a
   second copy, because the committer matches roll calls by their casts. Michigan's votes stay
   with Open States, and a later task can add a journal-based roll call reader. The vote sums test
   therefore does not apply here (decision 0149, section 1, rule 7).
7. **Versions.** GetDocumentsForBill gives each version's ObjectName (the stable key), label, and
   PDF. The site serves HTTPS only, so `http://` links are stored as `https://`, and a space in a
   path ("billPublic Act") is stored as `%20`. "1/1/1900" means no date.
8. **Sponsors.** "Rep. A.  Bollin (49)" is stored as "A. Bollin" in the House, which the
   committer matches to a member by initial and family name (decision 0102). The first by
   `SequenceNo` is the primary sponsor.
9. **The run** (`live.py`; cron every 2 minutes under `flock -n`):
   - **Backfill.** With no cursor, the run reads the feed once, reads both listings, and commits
     every bill as a backfill (about 15,000 requests, 4 to 5 hours), saving progress every 25 bills
     (rule 5).
   - **Live.** A conditional GET of the feed. A new `lastBuildDate` means a new build, and every
     bill in it is fetched. The content hash keeps a spelling-fix build silent (rule 4). Bills that
     fail are retried at the next start, as Washington's are.
   - **The sweep.** It runs once a day, and after any start that comes more than 5 minutes after
     the last one (that poll may have missed a build), at the first start whose feed is quiet. It
     reads both listings and fetches any bill the runner has not seen. It also re-reads every
     Michigan bill that has an action in the last 3 days from any source: an action Open States
     found first is then read again from the Legislature. Bills seen in the feed in that time are
     re-read too. This is the task's "daily sweep of the day's bills". The journals were not used
     for it: they are documents published after the sitting, not a list of bills.
   - **Out of session**, one run a day (`fast.is_due`), which also sweeps. Michigan's Legislature
     meets all year, so in practice the Open States session dates decide.
10. **Shape checks.** The API and the feed can change without notice. A payload without the
    expected elements raises `ShapeChanged`: that bill fails, nothing is written from it, and it is
    retried (decision 0149, section 1, rule 9).
11. **Freshness.** `ingest.freshness_targets` gets `('mi-legislature', Michigan, 5 minutes, in
    session only)` by migration `k111_mi_fast`, and spec section 5 gets the same line.
12. **Cron.** The line is in `infra/cron/crontab`, commented out. It is not deployed to Kestrel-1
    or the archbox until the owner says so (decision 0149, section 1).

## Consequences

- A Michigan bill in a feed build is stored, with its events, in the same poll: one request when
  the feed is unchanged, then four per bill.
- When the adapter first takes a bill over from Open States, the backfill writes it silently. An
  Open States action whose text, date, or chamber differs from the Legislature's stays as Open
  States' row, as in Washington (decision 0014).
- Votes, resolutions, hearings, and committee meetings (`comschedule.xml`,
  `getMeetingsbyDateRangeChamberXML`) are not read by this adapter. The meetings call answered an
  empty document for the House from November 17 to 20, 2026, and its arguments were not checked
  further, so a hearings task needs to look at it again.
- **Needs a live run:** the first backfill against the real site, the five-minute window during a
  sitting (from December 1, 2026 or January 2027), and a check that the feed's builds hold only
  their own window.
